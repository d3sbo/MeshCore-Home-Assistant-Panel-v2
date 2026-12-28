import appdaemon.plugins.hass.hassapi as hass
import time
import json
import re
import os
import unicodedata
from datetime import datetime

# Node type suffixes the integration adds to contact names
TYPE_SUFFIX_RE = re.compile(r'\s*\((Client|Repeater|Room Server|Room|Server|Sensor)\)\s*$', re.IGNORECASE)

# Data sources that hold real message data - advert/contact updates must not overwrite these
MESSAGE_SOURCES = ("direct_message", "channel_message", "rx_log_data")

# Senders with random-looking names (e.g. "QY,DTT#7", ")1J2DK(Q", "LCS4SO0V") -
# a bot/fuzzer flooding the Public channel. A name counts as random when it is
# 7-10 chars, has no lowercase letters and no spaces, and either contains an
# unusual symbol (_ - . don't count), or is exactly 8 chars with 2+ digits.
_SPAM_SYMBOLS = set(",#%<>*+/$=()!?&@^~|;:[]{}\\'\"`")


def looks_random_name(name):
    n = (name or "").strip()
    if not 7 <= len(n) <= 10:
        return False
    if any(c.islower() or c.isspace() for c in n):
        return False
    if any(c in _SPAM_SYMBOLS for c in n):
        return True
    return len(n) == 8 and sum(c.isdigit() for c in n) >= 2


class MeshCoreHops(hass.Hass):
    """
    Tracks hop count, signal and path for every MeshCore sender as
    sensor.meshcore_hops_<pubkey> (or sensor.meshcore_hops_<name> when the
    sender is not one of our contacts - normal for channel traffic, since
    channel packets carry only the sender's name, never their key).

    Rewrite, Dec 2026 - sensor names and attributes are unchanged:
      - one cached contact lookup instead of scanning every HA entity 3-4
        times per message; refreshed by contact updates
      - senders with no pubkey are normal: logged at DEBUG, no warnings
      - last-message times kept for every sender (keyed by pubkey, or
        "name:<sender>" when there is no pubkey)
      - DM sensors are persisted too
      - sensors restored at startup without the per-entity "not found" warnings
      - files written atomically and compactly; saved on app reload/shutdown
    """

    def private_file(self, name, *old_dirs):
        """Path in /homeassistant/meshcore (not served to the web like www is),
        moving the file there first if it's still in one of old_dirs"""
        folder = "/homeassistant/meshcore"
        path = f"{folder}/{name}"
        for old in (f"{d}/{name}" for d in old_dirs):
            if os.path.exists(old) and not os.path.exists(path):
                try:
                    os.makedirs(folder, exist_ok=True)
                    os.rename(old, path)
                    self.log(f"Moved {old} to {path}")
                except OSError as e:
                    self.log(f"Could not move {old}, still using it there: {e}", level="WARNING")
                    return old
        os.makedirs(folder, exist_ok=True)
        return path

    def initialize(self):
        self.log("MeshCoreHops initialized")

        self.persistence_file = self.private_file("meshcore_last_messages.json", "/homeassistant/www")
        self.sensors_persistence_file = self.private_file("meshcore_hops_sensors.json", "/homeassistant/www")
        self.max_age_sec = int(self.args.get("max_age_days", 7)) * 24 * 3600
        # Ignore channel senders with random-looking names (unless they're a known contact)
        self.ignore_random_senders = bool(self.args.get("ignore_random_senders", True))
        self._ignored_senders = set()

        # RX_LOG_DATA receptions, grouped per message so all paths are kept
        self.rx_log_cache = {}
        self.rx_log_cache_timeout = 10  # seconds

        # Contact lookup (see build_contact_cache)
        self.contacts = {}          # pubkey -> {"entity_id", "name", "lat", "lon"}
        self.name_to_pubkey = {}    # name variants (exact, lower, sanitized) -> pubkey
        self.location_by_name = {}  # pubkey -> (clean name, lat, lon) for the name fallback
        self._last_cache_rebuild = 0
        self.cache_rebuild_min_gap = 600  # seconds between full rebuilds on a lookup miss
        self.build_contact_cache()

        self.last_message_times = {}  # pubkey or "name:<sender>" -> timestamp
        self.hops_sensors_data = {}   # sensor_id -> {"state", "attributes"}
        self.load_persisted_data()

        self.listen_event(self.handle_raw_event, "meshcore_raw_event")
        self.listen_state(self.handle_contact_update, "binary_sensor", attribute="all")

        self.run_every(self.save_persisted_data, "now+120", 300)

        self.run_in(self.restore_hops_sensors, 10)
        self.run_in(self.restore_last_messages, 15)

    def terminate(self):
        """Called by AppDaemon on reload/shutdown - don't lose up to 5 minutes of data"""
        self.save_persisted_data()

    # -------------------------------------------------------------------------
    # Persistence
    # -------------------------------------------------------------------------

    def _write_json_atomic(self, path, data):
        text = json.dumps(data, separators=(",", ":"))
        tmp_path = path + ".tmp"
        with open(tmp_path, 'w') as f:
            f.write(text)
        os.replace(tmp_path, path)

    def load_persisted_data(self):
        try:
            if os.path.exists(self.persistence_file):
                with open(self.persistence_file, 'r') as f:
                    self.last_message_times = json.load(f).get("last_messages", {})
                self.log(f"Loaded {len(self.last_message_times)} last message times from persistence")
            if os.path.exists(self.sensors_persistence_file):
                with open(self.sensors_persistence_file, 'r') as f:
                    self.hops_sensors_data = json.load(f).get("sensors", {})
                if self.ignore_random_senders:
                    junk = [sid for sid, d in self.hops_sensors_data.items()
                            if not d.get("attributes", {}).get("pubkey_prefix")
                            and looks_random_name(d.get("attributes", {}).get("sender_name", ""))]
                    for sid in junk:
                        del self.hops_sensors_data[sid]
                    if junk:
                        self.log(f"Dropped {len(junk)} saved hops sensors from random-name senders")
                self.log(f"Loaded {len(self.hops_sensors_data)} hops sensors from persistence")
        except Exception as e:
            self.log(f"Error loading persisted data: {e}", level="WARNING")

    def save_persisted_data(self, kwargs=None):
        try:
            now_ts = time.time()

            before = len(self.last_message_times)
            self.last_message_times = {k: ts for k, ts in self.last_message_times.items()
                                       if (now_ts - ts) <= self.max_age_sec}
            removed_messages = before - len(self.last_message_times)

            before = len(self.hops_sensors_data)
            cleaned = {}
            for sensor_id, sensor_data in self.hops_sensors_data.items():
                attrs = sensor_data.get("attributes", {})
                last = attrs.get("last_message_time") or attrs.get("last_seen", 0)
                if last and (now_ts - last) <= self.max_age_sec:
                    cleaned[sensor_id] = sensor_data
            self.hops_sensors_data = cleaned
            removed_sensors = before - len(cleaned)

            if removed_messages or removed_sensors:
                self.log(f"Cleaned up {removed_messages} old messages, {removed_sensors} old sensors "
                         f"(>{self.max_age_sec // 86400} days)")

            stamp = {"saved_at": now_ts, "saved_at_formatted": datetime.now().isoformat()}
            self._write_json_atomic(self.persistence_file, {
                "last_messages": self.last_message_times,
                "count": len(self.last_message_times), **stamp})
            self._write_json_atomic(self.sensors_persistence_file, {
                "sensors": self.hops_sensors_data,
                "count": len(self.hops_sensors_data), **stamp})

            self.log(f"Saved {len(self.last_message_times)} last messages, {len(self.hops_sensors_data)} hops sensors")
        except Exception as e:
            self.log(f"Error saving persisted data: {e}", level="ERROR")

    def _set_new_state(self, entity_id, state, attributes):
        """set_state without AppDaemon's 'Entity not found' warning - our hops
        sensors are created by us, so not existing yet is expected"""
        self.set_state(entity_id, state=state, attributes=attributes, check_existence=False)

    def restore_hops_sensors(self, kwargs=None):
        try:
            restored = 0
            for sensor_id, sensor_data in self.hops_sensors_data.items():
                attrs = sensor_data.get("attributes", {})
                if attrs:
                    self._set_new_state(sensor_id, str(sensor_data.get("state", "0")), attrs)
                    restored += 1
            self.log(f"Restored {restored} hops sensors")
        except Exception as e:
            self.log(f"Error restoring hops sensors: {e}", level="ERROR")

    def track_hops_sensor(self, sensor_id, state, attributes):
        self.hops_sensors_data[sensor_id] = {"state": state, "attributes": attributes}

    def restore_last_messages(self, kwargs=None):
        """Put last_message back on contact sensors (pubkey-keyed entries only)"""
        try:
            restored = 0
            for pubkey, ts in self.last_message_times.items():
                if pubkey.startswith("name:"):
                    continue
                if self.set_contact_last_message(pubkey, ts):
                    restored += 1
            self.log(f"Restored last_message to {restored} contact sensors "
                     f"({len(self.last_message_times)} senders tracked)")
        except Exception as e:
            self.log(f"Error restoring last messages: {e}", level="ERROR")

    def record_last_message(self, pubkey, sender_name, timestamp):
        """Track last message time for every sender; saved by the 5-minute save"""
        if pubkey:
            self.last_message_times[pubkey] = timestamp
            self.set_contact_last_message(pubkey, timestamp)
        elif sender_name:
            self.last_message_times[f"name:{self.sanitize_entity_name(sender_name)}"] = timestamp

    # -------------------------------------------------------------------------
    # Contact lookup cache
    # -------------------------------------------------------------------------

    @staticmethod
    def _is_contact(entity_id):
        return entity_id.startswith("binary_sensor.meshcore_") and "_contact" in entity_id

    def _clean_name(self, name):
        return TYPE_SUFFIX_RE.sub('', (name or "").replace(" Contact", "").strip()).strip()

    def _index_contact(self, entity_id, attrs):
        pubkey = attrs.get("pubkey_prefix")
        if not pubkey:
            return
        lat = attrs.get("adv_lat") or attrs.get("latitude")
        lon = attrs.get("adv_lon") or attrs.get("longitude")
        display = (attrs.get("name") or attrs.get("friendly_name", "")).replace(" Contact", "").strip()
        self.contacts[pubkey] = {"entity_id": entity_id, "name": display, "lat": lat, "lon": lon}

        for raw in (attrs.get("name"), attrs.get("adv_name"), attrs.get("friendly_name")):
            if not raw:
                continue
            for variant in (raw.replace(" Contact", "").strip(), self._clean_name(raw)):
                if variant:
                    self.name_to_pubkey[variant] = pubkey
                    self.name_to_pubkey[variant.lower()] = pubkey
                    self.name_to_pubkey["~" + self.sanitize_entity_name(variant)] = pubkey

        if lat is not None and lon is not None:
            loc_name = self._clean_name(attrs.get("adv_name") or attrs.get("friendly_name", ""))
            if loc_name:
                self.location_by_name[pubkey] = (loc_name, lat, lon)

    def build_contact_cache(self):
        try:
            self.contacts, self.name_to_pubkey, self.location_by_name = {}, {}, {}
            for entity_id, state_data in self.get_state().items():
                if self._is_contact(entity_id):
                    self._index_contact(entity_id, (state_data or {}).get("attributes", {}))
            self._last_cache_rebuild = time.time()
            self.log(f"Contact cache built: {len(self.contacts)} contacts, {len(self.name_to_pubkey)} name variants")
        except Exception as e:
            self.log(f"Error building contact cache: {e}", level="WARNING")

    def _lookup_name(self, sender_name):
        for key in (sender_name, sender_name.lower(), "~" + self.sanitize_entity_name(sender_name)):
            pubkey = self.name_to_pubkey.get(key)
            if pubkey:
                return pubkey
        return None

    def get_pubkey_for_sender(self, sender_name):
        """Pubkey for a channel sender, or None. None is normal - channel
        senders who aren't in our contacts have no key we can know."""
        pubkey = self._lookup_name(sender_name)
        if pubkey:
            return pubkey
        # Contacts are added live via handle_contact_update, so a full rebuild
        # is only a safety net - at most every 10 minutes
        if (time.time() - self._last_cache_rebuild) > self.cache_rebuild_min_gap:
            self.build_contact_cache()
            pubkey = self._lookup_name(sender_name)
            if pubkey:
                return pubkey
        self.log(f"Sender '{sender_name}' is not a known contact - using name-based sensor", level="DEBUG")
        return None

    def get_contact_name(self, pubkey_prefix):
        contact = self.contacts.get(pubkey_prefix)
        if contact and contact["name"]:
            return contact["name"]
        return f"Unknown ({pubkey_prefix[:8] if pubkey_prefix else 'N/A'})"

    def get_contact_location(self, pubkey_prefix=None, sender_name=None):
        if pubkey_prefix:
            contact = self.contacts.get(pubkey_prefix)
            if contact and contact["lat"] is not None and contact["lon"] is not None:
                return {"latitude": contact["lat"], "longitude": contact["lon"]}
        elif sender_name:
            # Exact name first, then the old "name contained in contact name" fallback
            for name, lat, lon in self.location_by_name.values():
                if name == sender_name:
                    return {"latitude": lat, "longitude": lon}
            for name, lat, lon in self.location_by_name.values():
                if sender_name in name:
                    return {"latitude": lat, "longitude": lon}
        return {"latitude": None, "longitude": None}

    def set_contact_last_message(self, pubkey_prefix, timestamp):
        """Add last_message to the contact's binary_sensor. Returns True if found."""
        contact = self.contacts.get(pubkey_prefix)
        if not contact:
            return False
        try:
            entity_id = contact["entity_id"]
            full = self.get_state(entity_id, attribute="all")
            if not full:
                return False
            attrs = dict(full.get("attributes", {}))
            attrs["last_message"] = timestamp
            attrs["last_message_formatted"] = datetime.fromtimestamp(timestamp).isoformat()
            self.set_state(entity_id, state=full.get("state"), attributes=attrs)
            return True
        except Exception as e:
            self.log(f"Error updating contact last_message: {e}", level="WARNING")
            return False

    # -------------------------------------------------------------------------
    # Events
    # -------------------------------------------------------------------------

    def handle_raw_event(self, event_name, data, kwargs):
        try:
            event_type = data.get("event_type", "")
            payload = data.get("payload", {})

            if event_type not in ("EventType.BATTERY", "EventType.NO_MORE_MSGS", "EventType.OK",
                                  "EventType.MESSAGES_WAITING", "EventType.RX_LOG_DATA"):
                self.log(f"Raw event: {event_type}")

            if event_type == "EventType.RX_LOG_DATA":
                self.process_rx_log_data(payload)
            elif event_type == "EventType.CONTACT_MSG_RECV":
                self.process_direct_message(payload)
            elif event_type == "EventType.CHANNEL_MSG_RECV":
                self.process_channel_message(payload)
            elif event_type == "EventType.ADVERTISEMENT":
                self.process_advertisement(payload)
        except Exception as e:
            self.log(f"Error handling raw event: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")

    def _ignore_sender(self, sender_name):
        """True for random-looking channel senders that aren't known contacts"""
        if not self.ignore_random_senders or not looks_random_name(sender_name):
            return False
        if self._lookup_name(sender_name):
            return False  # a real contact that happens to have an odd name
        if sender_name not in self._ignored_senders:
            if len(self._ignored_senders) < 1000:
                self._ignored_senders.add(sender_name)
            self.log(f"Ignoring random-looking sender '{sender_name}'")
        return True

    def _sensor_id_for(self, pubkey, sender_name):
        if pubkey:
            return f"sensor.meshcore_hops_{pubkey}"
        return f"sensor.meshcore_hops_{self.sanitize_entity_name(sender_name)}"

    def process_rx_log_data(self, payload):
        """RX_LOG_DATA has the richest signal data. Collect ALL receptions of a
        message so every path it took is kept."""
        try:
            snr = payload.get("snr")
            rssi = payload.get("rssi")
            parsed = payload.get("parsed", {})
            decrypted = payload.get("decrypted", {})

            if not decrypted:
                self.log(f"RX_LOG: Undecrypted packet, SNR: {snr}, RSSI: {rssi}", level="DEBUG")
                return

            text = decrypted.get("text", "")
            if ": " not in text:
                self.log("RX_LOG: no sender name in decrypted packet, skipping", level="DEBUG")
                return
            sender_name, message_text = text.split(": ", 1)
            if self._ignore_sender(sender_name):
                return

            channel_idx = decrypted.get("channel_idx")
            timestamp = decrypted.get("timestamp")
            path_len = parsed.get("path_len", 0)
            path_nodes = parsed.get("path_nodes", [])

            cache_key = f"{channel_idx}_{timestamp}_{sender_name}"
            entry = self.rx_log_cache.setdefault(cache_key, {
                "sender_name": sender_name, "channel_idx": channel_idx, "text": text,
                "message_text": message_text, "timestamp": timestamp,
                "receptions": [], "first_seen": time.time()})
            entry["receptions"].append({
                "hops": path_len, "snr": snr, "rssi": rssi,
                "path": parsed.get("path", ""), "path_nodes": path_nodes,
                "received_at": time.time()})

            self.clean_rx_log_cache()
            self.update_sensor_from_cache(cache_key)

            path_str = ' → '.join(path_nodes) if path_nodes else 'direct'
            self.log(f"RX_LOG: {sender_name} - {path_len} hops, SNR: {snr}, RSSI: {rssi}, path: {path_str}")
        except Exception as e:
            self.log(f"Error processing RX_LOG_DATA: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")

    def update_sensor_from_cache(self, cache_key):
        try:
            cache_data = self.rx_log_cache.get(cache_key)
            if not cache_data or not cache_data["receptions"]:
                return
            sender_name = cache_data["sender_name"]
            message_text = cache_data["message_text"]
            receptions = cache_data["receptions"]

            # Best reception: direct preferred, then highest SNR at the same hop count
            best = None
            for r in receptions:
                if best is None:
                    best = r
                elif r["hops"] == 0 and best["hops"] > 0:
                    best = r
                elif r["hops"] == best["hops"] and (r["snr"] or 0) > (best["snr"] or 0):
                    best = r
            longest_path = max(receptions, key=lambda r: r["hops"])

            current_ts = time.time()
            pubkey = self.get_pubkey_for_sender(sender_name)
            sensor_id = self._sensor_id_for(pubkey, sender_name)
            location = self.get_contact_location(pubkey_prefix=pubkey, sender_name=sender_name)

            sensor_attrs = {
                "friendly_name": f"{sender_name} Hops",
                "sender_name": sender_name,
                "pubkey_prefix": pubkey or "",
                "message_type": "channel",
                "channel_idx": cache_data["channel_idx"],
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "path_length": best["hops"],
                "snr": best["snr"] if best["snr"] is not None else 0,
                "rssi": best["rssi"] if best["rssi"] is not None else 0,
                "path_nodes": longest_path["path_nodes"],
                "max_hops": longest_path["hops"],
                "longest_path": ' → '.join(longest_path["path_nodes"]) if longest_path["path_nodes"] else "direct",
                "receptions": [{"hops": r["hops"], "snr": r["snr"], "rssi": r["rssi"],
                                "path": ' → '.join(r["path_nodes"]) if r["path_nodes"] else "direct"}
                               for r in receptions],
                "reception_count": len(receptions),
                "last_message_text": message_text[:100] if message_text else "",
                "last_message_time": current_ts,
                "last_message_formatted": datetime.fromtimestamp(current_ts).isoformat(),
                "icon": "mdi:routes",
                "unit_of_measurement": "hops",
                "data_source": "rx_log_data"
            }

            self._set_new_state(sensor_id, str(best["hops"]), sensor_attrs)
            self.track_hops_sensor(sensor_id, best["hops"], sensor_attrs)
            self.record_last_message(pubkey, sender_name, current_ts)
        except Exception as e:
            self.log(f"Error updating sensor from cache: {e}", level="ERROR")

    def clean_rx_log_cache(self):
        now = time.time()
        for k in [k for k, v in self.rx_log_cache.items()
                  if now - v.get("first_seen", 0) > self.rx_log_cache_timeout]:
            del self.rx_log_cache[k]

    def sanitize_entity_name(self, name):
        """Convert a name to a valid entity_id component - ASCII only"""
        normalized = unicodedata.normalize('NFKD', name or "")
        sanitized = ''.join(c if (c.isalnum() and ord(c) < 128) or c == ' ' else '' for c in normalized)
        sanitized = re.sub(r'\s+', '_', sanitized.strip()).lower().strip('_')
        sanitized = re.sub(r'_+', '_', sanitized)
        return sanitized or "unknown"

    def process_direct_message(self, payload):
        try:
            snr = payload.get("SNR")
            rssi = payload.get("RSSI")
            pubkey_prefix = payload.get("pubkey_prefix", "")
            text = payload.get("text", "")
            path_len = payload.get("path_len", 0)

            if not pubkey_prefix:
                self.log("No pubkey_prefix in direct message", level="DEBUG")
                return

            sender_name = self.get_contact_name(pubkey_prefix)

            for cache_data in self.rx_log_cache.values():
                if cache_data.get("text", "")[:20] == text[:20]:
                    if cache_data.get("rssi"):
                        rssi = cache_data.get("rssi")
                    break

            current_ts = time.time()
            sensor_id = f"sensor.meshcore_hops_{pubkey_prefix}"
            location = self.get_contact_location(pubkey_prefix=pubkey_prefix)
            sensor_attrs = {
                "friendly_name": f"{sender_name} Hops",
                "sender_name": sender_name,
                "pubkey_prefix": pubkey_prefix,
                "message_type": "direct",
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "path_length": path_len if path_len is not None else 0,
                "snr": snr if snr is not None else 0,
                "rssi": rssi if rssi is not None else 0,
                "last_message_text": text[:100] if text else "",
                "last_message_time": current_ts,
                "last_message_formatted": datetime.fromtimestamp(current_ts).isoformat(),
                "icon": "mdi:routes",
                "unit_of_measurement": "hops",
                "data_source": "direct_message"
            }
            state = str(path_len) if path_len is not None else "0"
            self._set_new_state(sensor_id, state, sensor_attrs)
            self.track_hops_sensor(sensor_id, state, sensor_attrs)  # DM sensors now survive restarts
            self.record_last_message(pubkey_prefix, sender_name, current_ts)

            self.log(f"DM from {sender_name}: {path_len} hops, SNR: {snr}, RSSI: {rssi}")
        except Exception as e:
            self.log(f"Error processing direct message: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")

    def process_channel_message(self, payload):
        try:
            snr = payload.get("SNR")
            channel_idx = payload.get("channel_idx", 0)
            text = payload.get("text", "")
            sender_timestamp = payload.get("sender_timestamp")
            path_len = payload.get("path_len", 0)

            sender_name, message_text = "Unknown", text
            if ": " in text:
                sender_name, message_text = text.split(": ", 1)
            if self._ignore_sender(sender_name):
                return

            cache_data = self.rx_log_cache.get(f"{channel_idx}_{sender_timestamp}_{sender_name}")
            if cache_data and cache_data.get("receptions"):
                # Already handled by RX_LOG_DATA with full reception data
                self.log(f"Channel {channel_idx} from {sender_name}: {len(cache_data['receptions'])} receptions captured")
                return

            # No RX_LOG data - build the sensor from the message alone (less detail)
            current_ts = time.time()
            pubkey = self.get_pubkey_for_sender(sender_name)
            sensor_id = self._sensor_id_for(pubkey, sender_name)
            location = self.get_contact_location(pubkey_prefix=pubkey, sender_name=sender_name)

            sensor_attrs = {
                "friendly_name": f"{sender_name} Hops",
                "sender_name": sender_name,
                "pubkey_prefix": pubkey or "",
                "message_type": "channel",
                "channel_idx": channel_idx,
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "path_length": path_len,
                "snr": snr if snr is not None else 0,
                "rssi": 0,  # Not available in CHANNEL_MSG_RECV
                "receptions": [{"hops": path_len, "snr": snr, "rssi": None, "path": "unknown"}],
                "reception_count": 1,
                "last_message_text": message_text[:100] if message_text else "",
                "last_message_time": current_ts,
                "last_message_formatted": datetime.fromtimestamp(current_ts).isoformat(),
                "icon": "mdi:routes",
                "unit_of_measurement": "hops",
                "data_source": "channel_message"
            }
            self._set_new_state(sensor_id, str(path_len), sensor_attrs)
            self.track_hops_sensor(sensor_id, path_len, sensor_attrs)
            self.record_last_message(pubkey, sender_name, current_ts)

            self.log(f"Channel {channel_idx} from {sender_name}: {path_len} hops, SNR: {snr} (no RX_LOG data)")
        except Exception as e:
            self.log(f"Error processing channel message: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")

    def process_advertisement(self, payload):
        try:
            snr = payload.get("SNR") or payload.get("snr")
            rssi = payload.get("RSSI") or payload.get("rssi")
            pubkey_prefix = payload.get("pubkey_prefix", "")
            if not pubkey_prefix:
                return

            sensor_id = f"sensor.meshcore_hops_{pubkey_prefix}"
            existing = self.get_state(sensor_id, attribute="all")
            if existing and existing.get("attributes", {}).get("data_source") in MESSAGE_SOURCES:
                return  # don't overwrite message data with advert data

            sender_name = self.get_contact_name(pubkey_prefix)
            current_ts = time.time()
            sensor_attrs = {
                "friendly_name": f"{sender_name} Signal",
                "sender_name": sender_name,
                "pubkey_prefix": pubkey_prefix,
                "path_length": 0,
                "snr": snr if snr is not None else 0,
                "rssi": rssi if rssi is not None else 0,
                "last_seen": current_ts,
                "last_seen_formatted": datetime.fromtimestamp(current_ts).isoformat(),
                "icon": "mdi:signal",
                "unit_of_measurement": "hops",
                "data_source": "advertisement"
            }
            self._set_new_state(sensor_id, "0", sensor_attrs)
            self.track_hops_sensor(sensor_id, 0, sensor_attrs)
            self.log(f"Advert from {sender_name}: SNR: {snr}, RSSI: {rssi}")
        except Exception as e:
            self.log(f"Error processing advertisement: {e}", level="ERROR")

    def handle_contact_update(self, entity, attribute, old, new, kwargs):
        """Contact sensor changed - keep the lookup cache current, and track
        SNR/RSSI for contacts we have no message data for"""
        try:
            if not self._is_contact(entity) or not new or "attributes" not in new:
                return
            attrs = new.get("attributes", {})
            pubkey_prefix = attrs.get("pubkey_prefix")
            if not pubkey_prefix:
                return

            self._index_contact(entity, attrs)

            last_snr = attrs.get("last_snr")
            last_rssi = attrs.get("last_rssi")
            if last_snr is None and last_rssi is None:
                return

            sensor_id = f"sensor.meshcore_hops_{pubkey_prefix}"
            existing = self.get_state(sensor_id, attribute="all")
            if existing and existing.get("attributes", {}).get("data_source") in MESSAGE_SOURCES:
                return

            sender_name = attrs.get("friendly_name", "Unknown").replace(" Contact", "").strip()
            current_ts = time.time()
            self._set_new_state(sensor_id, "0", {
                "friendly_name": f"{sender_name} Signal",
                "sender_name": sender_name,
                "pubkey_prefix": pubkey_prefix,
                "entity_id": entity,
                "path_length": 0,
                "snr": last_snr if last_snr is not None else 0,
                "rssi": last_rssi if last_rssi is not None else 0,
                "last_seen": current_ts,
                "last_seen_formatted": datetime.fromtimestamp(current_ts).isoformat(),
                "icon": "mdi:signal",
                "unit_of_measurement": "hops",
                "data_source": "contact_sensor"
            })
        except Exception as e:
            self.log(f"Error handling contact update: {e}", level="ERROR")
