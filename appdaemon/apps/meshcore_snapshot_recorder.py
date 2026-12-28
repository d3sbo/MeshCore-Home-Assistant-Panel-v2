import appdaemon.plugins.hass.hassapi as hass
import json
import os
import time
from datetime import datetime

class MeshCoreSnapshotRecorder(hass.Hass):
    """
    Records snapshots of heatmap and directlinks data every 5 minutes.
    Stores 24 hours of history server-side so playback works without browser.
    
    Records RAW data from persistence files (not threshold-filtered).
    Playback HTML applies threshold filtering client-side.
    """

    def initialize(self):
        self.log("MeshCoreSnapshotRecorder initialized")
        
        # File paths - use /homeassistant for HA OS Add-on
        self.maps_path = "/homeassistant/meshcore/maps"
        
        # RAW persistence files (contains ALL data, not threshold-filtered)
        self.hops_persist_file = "/homeassistant/meshcore/meshcore_hops_data.json"
        self.directlinks_persist_file = "/homeassistant/meshcore/meshcore_directlinks_persist.json"
        
        # Live export file (contains threshold-filtered paths)
        self.heatmap_export_file = f"{self.maps_path}/meshcore_heatmap_data.json"
        
        # History output files
        self.heatmap_history_file = f"{self.maps_path}/meshcore_heatmap_history.json"
        self.directlinks_history_file = f"{self.maps_path}/meshcore_directlinks_history.json"
        
        # Settings
        self.max_snapshots = 288  # 24 hours at 5-min intervals
        self.snapshot_interval = 5 * 60  # 5 minutes in seconds
        # Minimum seconds between snapshots. Matches the 5-min interval so the
        # 288-snapshot cap really covers 24 hours - at 30s, message activity
        # filled the cap in about 3 hours. Override with min_snapshot_gap in apps.yaml.
        self.min_snapshot_gap = int(self.args.get("min_snapshot_gap", self.snapshot_interval))
        self.last_snapshot_time = 0
        # Links older than this are left out of snapshots (playback covers 24h)
        self.max_link_age_hours = float(self.args.get("max_link_age_hours", 24))
        
        # Load existing history
        self.heatmap_history = self.load_history(self.heatmap_history_file)
        self.directlinks_history = [self.compact_directlinks_snapshot(s)
                                    for s in self.load_history(self.directlinks_history_file)]
        
        self.log(f"Loaded {len(self.heatmap_history)} heatmap snapshots")
        self.log(f"Loaded {len(self.directlinks_history)} directlinks snapshots")
        
        # Take initial snapshot
        self.run_in(self.take_snapshots, 10)
        
        # Schedule regular snapshots every 5 minutes
        self.run_every(self.take_snapshots, f"now+60", self.snapshot_interval)
        
        # Listen for MeshCore events to capture on message activity
        self.listen_event(self.on_meshcore_event, "meshcore_raw_event")

    def normalize_timestamp(self, ts):
        """Convert millisecond timestamps to seconds if needed"""
        if ts and isinstance(ts, (int, float)) and ts > 1e12:
            return ts / 1000.0
        return ts
        
    def load_history(self, filepath):
        """Load snapshot history from file"""
        try:
            if os.path.exists(filepath):
                with open(filepath, 'r') as f:
                    data = json.load(f)
                    snapshots = data.get("snapshots", [])
                    
                    # Clean old snapshots (older than 24 hours)
                    cutoff = time.time() - (24 * 60 * 60)
                    snapshots = [s for s in snapshots if s.get("timestamp", 0) > cutoff]
                    
                    return snapshots
        except Exception as e:
            self.log(f"Error loading history from {filepath}: {e}", level="WARNING")
        return []
    
    def save_history(self, filepath, snapshots):
        """Save snapshot history to file"""
        try:
            # Keep only last max_snapshots - trimmed IN PLACE so the in-memory
            # list stops growing too (it used to pass 300 while the file held 288)
            if len(snapshots) > self.max_snapshots:
                del snapshots[:-self.max_snapshots]
            
            data = {
                "snapshots": snapshots,
                "count": len(snapshots),
                "max_snapshots": self.max_snapshots,
                "snapshot_interval_minutes": self.snapshot_interval // 60,
                "last_updated": datetime.now().isoformat(),
                "version": int(time.time())  # Unix timestamp for cache busting
            }
            
            # Write to a temp file then swap it in, so a restart mid-write
            # can't leave a half-written (corrupt) history file
            # json.dumps uses Python's fast C encoder; json.dump(…, f) does not,
            # and was ~3x slower on the ~200MB directlinks history
            text = json.dumps(data, separators=(",", ":"))
            tmp_path = filepath + ".tmp"
            with open(tmp_path, 'w') as f:
                f.write(text)
            os.replace(tmp_path, filepath)

            # Small companion file so the playback page can check for new
            # snapshots every 30s without downloading the whole history
            meta_path = filepath[:-len(".json")] + "_meta.json"
            meta_tmp = meta_path + ".tmp"
            with open(meta_tmp, 'w') as f:
                json.dump({"count": len(snapshots), "version": data["version"],
                           "last_updated": data["last_updated"]}, f)
            os.replace(meta_tmp, meta_path)
            
            self.log(f"Saved history to {filepath} ({len(snapshots)} snapshots)")
                
        except Exception as e:
            self.log(f"Error saving history to {filepath}: {e}", level="ERROR")
    
    def compact_directlinks_snapshot(self, snapshot):
        """Convert an old-format snapshot (every link carrying both nodes' names
        and coordinates) to the compact format: links are
        [from_index, to_index, count, last_seen] pointing into the nodes list.
        Already-compact snapshots pass through unchanged."""
        links = snapshot.get("links") or []
        if not links or isinstance(links[0], list):
            return snapshot
        nodes = snapshot.get("nodes") or []
        index = {}
        for i, n in enumerate(nodes):
            index.setdefault((n.get("name"), n.get("lat"), n.get("lon")), i)
        compact = []
        for l in links:
            a = index.get((l.get("from_name"), l.get("from_lat"), l.get("from_lon")))
            b = index.get((l.get("to_name"), l.get("to_lat"), l.get("to_lon")))
            if a is None or b is None:
                continue
            compact.append([a, b, l.get("count", 1), int(l.get("last_seen", 0) or 0)])
        slim_nodes = [{"name": n.get("name"), "lat": n.get("lat"), "lon": n.get("lon"),
                       "node_type": n.get("node_type"), "link_count": n.get("link_count", 0),
                       "last_seen": int(n.get("last_seen", 0) or 0)} for n in nodes]
        return {"timestamp": snapshot.get("timestamp"), "nodes": slim_nodes,
                "links": compact, "threshold_hours": None}

    def _better_match(self, new, old):
        """True if `new` should replace `old` for a shared prefix: repeaters first, then newest advert"""
        new_rep = "repeater" in str(new.get("node_type", "")).lower()
        old_rep = "repeater" in str(old.get("node_type", "")).lower()
        if new_rep != old_rep:
            return new_rep
        return new.get("last_advert", 0) > old.get("last_advert", 0)

    def get_data_hash(self, nodes):
        """Create a simple hash to detect data changes"""
        if not nodes:
            return ""
        try:
            # Hash based on node count and first/last few nodes
            hash_str = str(len(nodes))
            if nodes:
                hash_str += json.dumps([(n.get("name", ""), n.get("use_count", n.get("link_count", 0))) for n in nodes[:10]])
            return hash_str
        except:
            return ""
    
    def take_snapshots(self, kwargs=None):
        """Take snapshots of both heatmap and directlinks data"""
        self.log("Taking snapshots...")
        self.take_heatmap_snapshot()
        self.take_directlinks_snapshot()
        self.last_snapshot_time = time.time()
    
    def on_meshcore_event(self, event_name, data, kwargs):
        """Handle MeshCore events - take snapshot on message activity"""
        try:
            event_type = data.get("event_type", "")
            
            # Only snapshot on actual message/data events - not NO_MORE_MSGS or battery polls
            if event_type in ("EventType.RX_LOG_DATA", "EventType.CONTACT_MSG_RECV", "EventType.CHANNEL_MSG_RECV"):
                # Rate limit - don't snapshot more than once per 30 seconds
                now = time.time()
                if (now - self.last_snapshot_time) >= self.min_snapshot_gap:
                    # Delay slightly to let other scripts update the data files first
                    self.run_in(self.take_snapshots_on_event, 5)
        except Exception as e:
            self.log(f"Error handling meshcore event: {e}", level="ERROR")
    
    def take_snapshots_on_event(self, kwargs=None):
        """Take snapshots triggered by event (with rate limiting)"""
        now = time.time()
        if (now - self.last_snapshot_time) >= self.min_snapshot_gap:
            self.log("Taking snapshot on message activity...")
            self.take_heatmap_snapshot()
            self.take_directlinks_snapshot()
            self.last_snapshot_time = now
    
    def take_heatmap_snapshot(self):
        """Take a snapshot of heatmap data from RAW persistence file"""
        try:
            # Try to read from hops persistence file (raw data)
            if not os.path.exists(self.hops_persist_file):
                self.log(f"Hops persistence file not found: {self.hops_persist_file}")
                return
            
            with open(self.hops_persist_file, 'r') as f:
                file_data = json.load(f)
            
            # Data is nested under 'hop_nodes_used' key
            raw_data = file_data.get("hop_nodes_used", file_data)
            
            if not raw_data or not isinstance(raw_data, dict):
                self.log("No valid data in hops persistence file")
                return
            
            # Convert raw persistence data to node list with coordinates
            nodes = []
            for pubkey, data in raw_data.items():
                if not isinstance(data, dict):
                    continue
                coords = data.get("coords", {})
                if coords and coords.get("lat") and coords.get("lon"):
                    nodes.append({
                        "name": coords.get("name", "Unknown"),
                        "lat": coords.get("lat"),
                        "lon": coords.get("lon"),
                        "use_count": data.get("use_count", 0),
                        "last_used": data.get("last_used", 0),
                        "node_type": coords.get("node_type", "Unknown"),
                        "pubkey": pubkey
                    })
            
            if not nodes:
                self.log("No nodes with coordinates in hops data")
                return
            
            # Check if data has changed
            current_hash = self.get_data_hash(nodes)
            if self.heatmap_history:
                last_hash = self.get_data_hash(self.heatmap_history[-1].get("nodes", []))
                if current_hash == last_hash:
                    self.log(f"Heatmap data unchanged, skipping snapshot ({len(self.heatmap_history)} total)")
                    return  # No change, skip
            
            # Read paths from the live heatmap export file
            paths = []
            try:
                if os.path.exists(self.heatmap_export_file):
                    with open(self.heatmap_export_file, 'r') as f:
                        export_data = json.load(f)
                    paths = export_data.get("paths", [])
            except Exception as e:
                self.log(f"Could not read paths from heatmap export: {e}", level="WARNING")

            # Create snapshot with ALL data (no threshold filtering)
            snapshot = {
                "timestamp": time.time(),
                "nodes": nodes,
                "paths": paths,
                "threshold_hours": None  # Raw data - no threshold applied
            }
            
            self.heatmap_history.append(snapshot)
            self.save_history(self.heatmap_history_file, self.heatmap_history)
            
            self.log(f"Heatmap snapshot taken: {len(self.heatmap_history)} total ({len(nodes)} nodes, {len(paths)} paths)")
            
        except Exception as e:
            self.log(f"Error taking heatmap snapshot: {e}", level="ERROR")
    
    def take_directlinks_snapshot(self):
        """Take a snapshot of directlinks data from RAW persistence file"""
        try:
            # Read from the raw persistence file
            if not os.path.exists(self.directlinks_persist_file):
                self.log(f"Directlinks persistence file not found: {self.directlinks_persist_file}")
                return
            
            with open(self.directlinks_persist_file, 'r') as f:
                file_data = json.load(f)
            
            # Data is nested under 'direct_links' key
            raw_links = file_data.get("direct_links", file_data)
            
            if not raw_links or not isinstance(raw_links, dict):
                self.log("No valid data in directlinks persistence file")
                return
            
            # Build coordinate lookup from contact sensors.
            # Keyed by every prefix length (2, 4, 6 ... 12 chars) so it matches
            # path hashes of any size (1-byte, 2-byte, 3-byte routes).
            # Where two nodes share a short prefix, repeaters win, then the
            # most recent advert - same rule as meshcore_directlinks_export.
            coord_lookup = {}
            try:
                all_states = self.get_state()
                for entity_id, state_data in all_states.items():
                    if not entity_id.startswith("binary_sensor.meshcore_"):
                        continue
                    attrs = (state_data or {}).get("attributes", {})
                    if not attrs.get("pubkey_prefix") or not attrs.get("last_advert"):
                        continue
                    pubkey = attrs.get("pubkey_prefix", "").lower()
                    # meshcore-ha 3.x documents latitude/longitude; adv_lat/adv_lon kept as fallback
                    lat = attrs.get("latitude")
                    lon = attrs.get("longitude")
                    if lat is None or lon is None:
                        lat = attrs.get("adv_lat")
                        lon = attrs.get("adv_lon")
                    if not pubkey or not lat or not lon:
                        continue
                    name = attrs.get("adv_name") or attrs.get("friendly_name", "Unknown").replace(" Contact", "")
                    node_type = attrs.get("node_type_str", "Unknown")
                    last_advert = self.normalize_timestamp(attrs.get("last_advert", 0)) or 0

                    entry = {
                        "name": name,
                        "lat": float(lat),
                        "lon": float(lon),
                        "node_type": node_type,
                        "pubkey": pubkey,
                        "last_advert": last_advert
                    }
                    for length in range(2, len(pubkey) + 1, 2):
                        key = pubkey[:length]
                        existing = coord_lookup.get(key)
                        if existing is None or self._better_match(entry, existing):
                            coord_lookup[key] = entry
            except Exception as e:
                self.log(f"Error building coord lookup: {e}", level="WARNING")
            
            # Build nodes and links lists.
            # Only links heard within max_link_age_hours are kept, and A->B / B->A
            # are merged into one link - otherwise every snapshot carries the full
            # 7-day persistence set (30k+ links) and the history file balloons.
            nodes = {}
            links = {}  # (key_a, key_b) sorted -> link dict
            current_time = time.time()
            max_age = self.max_link_age_hours * 3600

            node_index = {}  # node key -> position in nodes_list

            def node_entry(coords, prefix):
                return {
                    "name": coords.get("name", "Unknown"),
                    "lat": round(coords.get("lat"), 5),
                    "lon": round(coords.get("lon"), 5),
                    "node_type": coords.get("node_type", "Unknown"),
                    "link_count": 0,
                    "last_seen": int(coords.get("last_advert", current_time) or 0)
                }

            for from_prefix, targets in raw_links.items():
                if not isinstance(targets, dict):
                    continue
                from_prefix = from_prefix.lower()
                from_coords = coord_lookup.get(from_prefix, {})
                if not from_coords.get("lat"):
                    continue
                # Keyed by full pubkey so one node seen under different hash sizes counts once
                from_key = from_coords.get("pubkey", from_prefix)

                for to_prefix, link_data in targets.items():
                    if not isinstance(link_data, dict):
                        continue
                    last_seen = link_data.get("last_seen", 0) or 0
                    if current_time - last_seen > max_age:
                        continue
                    to_prefix = to_prefix.lower()
                    to_coords = coord_lookup.get(to_prefix, {})
                    if not to_coords.get("lat"):
                        continue
                    to_key = to_coords.get("pubkey", to_prefix)
                    if to_key == from_key:
                        continue  # both prefixes resolved to the same node

                    pair = tuple(sorted((from_key, to_key)))
                    count = link_data.get("count", 1)
                    existing = links.get(pair)
                    if existing:
                        existing[2] = max(existing[2], count)
                        existing[3] = max(existing[3], int(last_seen))
                        continue

                    for key, coords, prefix in ((from_key, from_coords, from_prefix),
                                                (to_key, to_coords, to_prefix)):
                        if key not in nodes:
                            nodes[key] = node_entry(coords, prefix)
                            node_index[key] = len(node_index)
                        nodes[key]["link_count"] += 1

                    # Compact link: indexes into nodes_list instead of repeating
                    # both nodes' names and coordinates on every link
                    links[pair] = [node_index[from_key], node_index[to_key], count, int(last_seen)]

            all_links = list(links.values())

            nodes_list = list(nodes.values())
            
            if not nodes_list:
                self.log("No nodes with coordinates in directlinks data")
                return
            
            # Check if data has changed
            current_hash = self.get_data_hash(nodes_list)
            if self.directlinks_history:
                last_hash = self.get_data_hash(self.directlinks_history[-1].get("nodes", []))
                if current_hash == last_hash:
                    self.log(f"Directlinks data unchanged, skipping snapshot ({len(self.directlinks_history)} total)")
                    return  # No change, skip
            
            # Create snapshot with ALL data (no threshold filtering).
            # links: [from_index, to_index, count, last_seen] into nodes
            snapshot = {
                "timestamp": time.time(),
                "nodes": nodes_list,
                "links": all_links,
                "threshold_hours": None  # Raw data - no threshold applied
            }
            
            self.directlinks_history.append(snapshot)
            self.save_history(self.directlinks_history_file, self.directlinks_history)
            
            self.log(f"Directlinks snapshot taken: {len(self.directlinks_history)} total ({len(nodes_list)} nodes, {len(all_links)} links)")
            
        except Exception as e:
            self.log(f"Error taking directlinks snapshot: {e}", level="ERROR")
