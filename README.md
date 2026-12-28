# MeshCore Home Assistant Panel v2

A comprehensive Home Assistant dashboard for [MeshCore](https://meshcore.co.uk/) mesh networking, featuring interactive maps, heatmaps, signal tracking, playback recording, and automated contact management.

![Heatmap Example](docs/images/last%20message.png)

## Features

### 📍 Interactive Maps

* **Node Map** - Shows all nodes by type (Repeater 📡, Client 📱, Room Server 💬)
* **Hop Frequency Heatmap** - Visualizes which repeaters handle the most traffic
* **Direct Links Heatmap** - Shows 1-hop direct connections between nodes

### ⏪ Playback Recording

* **24-hour history** - Snapshots recorded every 5 minutes
* **Timeline scrubbing** - Drag slider to view past network state
* **Playback controls** - Play, pause, and go live
* **Threshold filter slider** - Filter playback by time window (1h-48h or ALL)

![Direct Links Playback](docs/images/direct%20links.png)

### 📊 Signal Tracking

* SNR/RSSI monitoring per contact
* Hop count tracking with path visualization
* Multiple reception paths displayed
* Message history with timestamps

### 🤖 Automation

* **Auto-greeting** - Welcomes new companions on the channels you choose, with your own message
* **Auto-cleanup** - Removes old contacts (30+ days) from HA and device
* **Persistence** - Survives HA reboots (hops data, last messages, greeted list)

### 🗺️ Path Visualization

* Click node names to highlight message paths
* Dashed lines show routing through mesh
* Color-coded by hop count or traffic intensity

## Security

A cross-site scripting (XSS) vulnerability affecting `adv_name` and other mesh-sourced fields was reported by [Sasha Romijn](https://mxsasha.eu/posts/meshcore-xss-home-assistant/) in March 2026 and assigned CVE-2026-45323. The five HTML map files were first patched in June 2026, and the remaining `onclick` cases in December 2026:

* Added `escapeHtml()` helper to encode all mesh-sourced data before HTML interpolation
* Fixed all `bindPopup()`, `innerHTML`, `title` attribute, and `onclick` handler injection points
* Removed the broken partial escape (single-quote-only regex) that was previously present
* December 2026: `meshcore_nodemap.html`, `meshcore_heatmap_playback.html` and `meshcore_directlinks_playback.html` still placed escaped node names inside `onclick` code, where HTML escaping gives no protection. Names are now read from a `data-` attribute instead

If your HTML files are older than 20 December 2026, update immediately. The vulnerability allows anyone within radio range of any repeater in your mesh to inject arbitrary HTML/JavaScript into your HA dashboard session.

### Maps are no longer public

Home Assistant serves everything in `/config/www/` at `/local/` **without a login**. Earlier versions kept the maps and their data there, so anyone who could reach your Home Assistant address could open them, including node names, positions and your CARTO key.

Since 27 December 2026 nothing is written to `www`:

* `/config/meshcore/` holds the private data files
* `/config/meshcore/maps/` holds the map pages and their data, served by AppDaemon and shown through your Home Assistant login by [Hass Ingress](https://github.com/lovelylain/hass_ingress)

AppDaemon's port 5050 has no login of its own, so don't forward it on your router. Anyone on your home network can still open the maps through it.

If you are updating from an older version, follow [Updating from the www version](#updating-from-the-www-version).

## Requirements

* Home Assistant 2024.1+
* [MeshCore Integration](https://github.com/meshcore-dev/meshcore-ha) v2.3.0+
* [AppDaemon](https://appdaemon.readthedocs.io/) 4.4+
* [Hass Ingress](https://github.com/lovelylain/hass_ingress), installed through HACS, to show the maps behind your Home Assistant login
* HACS

### Optional HACS Cards

* `mushroom-cards` - For styled controls
* `auto-entities` - For dynamic entity lists
* `config-template-card` - For template-based cards
* `multiple-entity-row` - For the recent adverts and messages lists (full page only)
* `card-mod` - For the list headings (full page only)

## Installation

### 1. Install AppDaemon Add-on

1. Go to **Settings → Add-ons → Add-on Store**
2. Search for **AppDaemon** and install it
3. Start the add-on

### 2. Install AppDaemon Scripts

> ⚠️ **Important:** Always download files using `git clone` or the Raw file URLs below. Do **not** copy-paste from the GitHub file view page — you will get the HTML of the webpage, not the Python source, and AppDaemon will fail with a `SyntaxError: invalid character '·'` on every file.

Clone the repo (recommended):

```bash
git clone https://github.com/d3sbo/MeshCore-Home-Assistant-Panel-v2.git
```

Or download individual files using the raw URLs:

```bash
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_hops.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_paths.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_cleanup.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_greeter.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_heatmap_export.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_nodemap_export.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_directlinks_export.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_snapshot_recorder.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_map_config.py
wget https://raw.githubusercontent.com/d3sbo/MeshCore-Home-Assistant-Panel-v2/main/appdaemon/apps/meshcore_map.py
```

Copy the `.py` files to your AppDaemon apps folder:

**For Home Assistant OS (Add-on):**

```
/addon_configs/a0d7b954_appdaemon/apps/
```

**For Home Assistant Container/Core:**

```
/config/appdaemon/apps/
```

Files to copy:

```
meshcore_hops.py              # Signal & hop tracking
meshcore_paths.py             # Path visualization & hop markers
meshcore_cleanup.py           # Auto-cleanup old contacts
meshcore_greeter.py           # Auto-greet new contacts
meshcore_heatmap_export.py    # Heatmap data export
meshcore_nodemap_export.py    # Node map data export
meshcore_directlinks_export.py # Direct links data export
meshcore_snapshot_recorder.py  # Playback recording
meshcore_map_config.py         # Writes CARTO API key config for the maps
meshcore_map.py                # Lists contacts by type and age
```

You can copy files using:

* **File Editor add-on** - navigate to the folder and upload
* **Samba share** - if enabled
* **SSH/Terminal** - command line access

### 3. Configure AppDaemon

Edit `appdaemon.yaml` in the AppDaemon config folder:

**For Home Assistant OS:** `/addon_configs/a0d7b954_appdaemon/appdaemon.yaml`

#### Option A: Default (via Supervisor proxy) — simple but limited

The default AppDaemon add-on configuration connects via the HA Supervisor proxy. This is the easiest setup but has a **4MB WebSocket message size limit** that can cause crashes on larger installations.

```yaml
---
appdaemon:
  latitude: 51.5
  longitude: -0.1
  elevation: 10
  time_zone: Europe/London
  plugins:
    HASS:
      type: hass
http:
  url: http://0.0.0.0:5050
  static_dirs:
    meshcore_maps: /homeassistant/meshcore/maps
admin:
api:
hadashboard:
```

#### Option B: Direct connection (recommended for larger installations)

If you have many entities or see WebSocket message size errors, connect AppDaemon directly to Home Assistant using a long-lived token. This bypasses the Supervisor proxy and its 4MB limit.

```yaml
---
appdaemon:
  latitude: 51.5
  longitude: -0.1
  elevation: 10
  time_zone: Europe/London
  plugins:
    HASS:
      type: hass
      ha_url: http://192.168.0.250:8123
      token: YOUR_LONG_LIVED_TOKEN_HERE
http:
  url: http://0.0.0.0:5050
  static_dirs:
    meshcore_maps: /homeassistant/meshcore/maps
admin:
api:
hadashboard:
```

**To create a long-lived token:**

1. Go to your HA profile page (click your name in the bottom-left)
2. Scroll to **Long-Lived Access Tokens** at the bottom
3. Click **Create Token**, give it a name (e.g. "AppDaemon")
4. Copy the token and paste it into `appdaemon.yaml`

> ⚠️ **Security note:** If you have `ip_ban_enabled: true` in `configuration.yaml`, direct connections using a long-lived token may trigger IP bans after failed login attempts during testing. You can temporarily disable banning while setting up: set `ip_ban_enabled: false`, configure the direct connection, then re-enable it once AppDaemon is connecting successfully.

> ℹ️ **Note:** The `secrets:` reference in `appdaemon.yaml` only works when connecting via the Supervisor proxy. When using direct connection with `ha_url`, you must embed the token directly in `appdaemon.yaml` — `!secret` references are not resolved.

### 4. Configure Apps

Edit `apps.yaml` in the same folder as the Python files:

**For Home Assistant OS:** `/addon_configs/a0d7b954_appdaemon/apps/apps.yaml`

```yaml
meshcore_hops:
  module: meshcore_hops
  class: MeshCoreHops

meshcore_paths:
  module: meshcore_paths
  class: MeshCorePathMap
  my_pubkey: "YOUR_PUBKEY_HERE"

meshcore_cleanup:
  module: meshcore_cleanup
  class: MeshCoreCleanup

meshcore_greeter:
  module: meshcore_greeter
  class: MeshCoreGreeter
  my_name: "Your Repeater Name"
  hops_distant: 5
  greet_channel: 0

meshcore_heatmap_export:
  module: meshcore_heatmap_export
  class: MeshCoreHeatmapExport

meshcore_nodemap_export:
  module: meshcore_nodemap_export
  class: MeshCoreNodeMapExport

meshcore_directlinks_export:
  module: meshcore_directlinks_export
  class: MeshCoreDirectLinksExport

meshcore_snapshot_recorder:
  module: meshcore_snapshot_recorder
  class: MeshCoreSnapshotRecorder

meshcore_map:
  module: meshcore_map
  class: MeshCoreMapEntities

meshcore_map_config:
  module: meshcore_map_config
  class: MeshCoreMapConfig
  carto_api_key: "YOUR_CARTO_API_KEY"
```

> 🗝️ **CARTO API key (required for the maps):** CARTO's basemap tiles [now require a free API key](https://carto.com/basemaps/apikey/). Request one via the form (5M tiles/month free for non-commercial use — the key is emailed back instantly, no account needed) and paste it into the `meshcore_map_config` block above. The app writes it to `/config/meshcore/maps/meshcore_map_config.json`, where all five map pages pick it up. Without a key the maps fall back to keyless tile URLs, which CARTO may stop serving.

### 5. Install HTML Map Pages

> ⚠️ **Important:** Always download using `git clone` or the Raw file URLs. Do **not** copy-paste from the GitHub file view.

Create the folder `/config/meshcore/maps/` and copy the files from this repo's `www/` folder into it. Do this before starting the apps, because they save the map data there.

**Important:** Don't put them in `/config/www/`. That folder is public.

```
/config/meshcore/maps/meshcore_nodemap.html
/config/meshcore/maps/meshcore_heatmap.html
/config/meshcore/maps/meshcore_heatmap_playback.html
/config/meshcore/maps/meshcore_directlinks.html
/config/meshcore/maps/meshcore_directlinks_playback.html
```

The `static_dirs` lines in `appdaemon.yaml` (step 3) make AppDaemon serve this folder. AppDaemon sees `/config` as `/homeassistant`.

Then install [Hass Ingress](https://github.com/lovelylain/hass_ingress) through HACS and add this to your Home Assistant configuration:

```yaml
ingress:
  meshcore_maps:
    title: MeshCore Map
    icon: mdi:map-marker-radius
    url: http://YOUR_HOMEASSISTANT_IP:5050/meshcore_maps
    index: meshcore_nodemap.html
    show_in_sidebar: false
```

After changing it later, reload it from **Developer Tools → YAML → Ingress**.

### 6. Create Input Helpers

Go to **Settings → Devices & Services → Helpers → Create Helper**

#### Number Helpers

Create 3 number helpers with these settings:

| Name | Entity ID | Min | Max | Step | Initial |
| --- | --- | --- | --- | --- | --- |
| `meshcore_advert_threshold_hours` | `input_number.meshcore_advert_threshold_hours` | 0 | 336 | 1 | 12 |
| `meshcore_messages_threshold_hours` | `input_number.meshcore_messages_threshold_hours` | 1 | 48 | 1 | 24 |
| `meshcore_heatmap_threshold_hours` | `input_number.meshcore_heatmap_threshold_hours` | 0.5 | 168 | 0.5 | 168 |

#### Dropdown Helpers

Create 2 dropdown helpers:

| Name | Entity ID | Options |
| --- | --- | --- |
| `meshcore_sort_by` | `input_select.meshcore_sort_by` | `Last Advert`, `Last Message`, `Direct Links` |
| `meshcore_type` | `input_select.meshcore_type` | `All`, `Client`, `Repeater`, `Room Server` |

`meshcore_type` filters the contacts listed in `sensor.meshcore_map_entities`. The option names must match exactly.

#### Text Helper (optional)

| Name | Entity ID | Min length | Max length |
| --- | --- | --- | --- |
| `meshcore_contact_search` | `input_text.meshcore_contact_search` | 0 | 100 |

Only needed for the contact search on the full page, `dashboards/meshcore_page.yaml`. It searches both added and discovered contacts.

### 7. Configure Your Pubkey

Set your MeshCore device's pubkey in `apps.yaml`:

```yaml
meshcore_paths:
  module: meshcore_paths
  class: MeshCorePathMap
  my_pubkey: "Your pubkey"
```

**To find your pubkey:**

1. Go to **Developer Tools → States**
2. Search for `binary_sensor.meshcore_`
3. Find your device's contact sensor
4. Copy the `pubkey_prefix` attribute (first 12 characters)

This works for both Repeaters and Companion clients.

### 8. Restart AppDaemon

Go to **Settings → Add-ons → AppDaemon → Restart**

Check the logs for any errors: **Settings → Add-ons → AppDaemon → Log**

### 9. Add Dashboard Cards

Test with a simple iframe card first:

```yaml
type: iframe
url: /api/ingress/meshcore_maps/meshcore_heatmap_playback.html
aspect_ratio: "4:3"
```

If you see a map, the HTML files are working!

Then choose one:

* `dashboards/meshcore_dashboard.yaml` - A single card with just the maps
* `dashboards/meshcore_page.yaml` - The full page: maps, messaging, contact management and search, overview counts, and recent adverts and messages

**To add the full page:**

1. Install all the HACS cards listed under Requirements and create all the helpers in step 6, including the text helper
2. Copy `packages/meshcore.yaml` to `/config/packages/`. It creates the sensors for the overview counts. If you don't use packages yet, add this to `configuration.yaml`:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages/
   ```
3. Restart Home Assistant
4. Add a new view to your dashboard, open **Edit in YAML** for that view and paste in `dashboards/meshcore_page.yaml`

The messaging and contact controls (`select.meshcore_*` and `text.meshcore_message`) come from the MeshCore integration.

## Updating from the www version

1. Create `/config/meshcore/maps/` and copy the new `.html` files into it
2. Add `static_dirs` to `appdaemon.yaml` (step 3) and set up Hass Ingress (step 5)
3. To keep your playback history, move `meshcore_*_history.json` and `meshcore_*_history_meta.json` from `/config/www/` to `/config/meshcore/maps/`
4. Copy the new `.py` files over the old ones and restart AppDaemon. The apps move their saved data (greeted list, last messages, hops and direct links) out of `www` themselves
5. In your dashboard cards, change `/local/meshcore_` to `/api/ingress/meshcore_maps/meshcore_`
6. Once the maps work, delete the old `meshcore_*` files from `/config/www/`. **They stay public until you do**

## Configuration

### meshcore_greeter.py

Configure via `apps.yaml`:

```yaml
meshcore_greeter:
  module: meshcore_greeter
  class: MeshCoreGreeter
  my_name: "Your Repeater Name"   # Name shown in greeting messages
  hops_distant: 5                  # Max hops to greet (nodes further away ignored)
  greet_channel: 1,2               # Only greet people who post on these channels (0 = Public)
  greet_message: "Welcome to {channel} {name}! 👋 Hops: {hops}, from {my_name}"
```

**Note:** `my_name` is just a display name for greetings, not the pubkey.

* **`greet_channel`** takes one channel number or several, such as `1,2`. MeshCore adverts don't say which channels someone has, so people are greeted the first time they post there, on the channel they posted on. Senders who aren't a known contact yet are skipped until they are. Leave the line out to greet every new contact on Public.
* **`greet_message`** can use `{name}`, `{channel}`, `{my_name}` and `{hops}`. MeshCore messages are limited to 160 bytes including your node's name, so aim for under about 120 characters.
* Each person is greeted once. Their name, hops, channel and time are saved in `/config/meshcore/meshcore_greeted.json`.

#### Test Greeting

To test the greeter is working:

1. Go to **Developer Tools → Events**
2. Fire event: `meshcore_greeter_test`
3. You should see the test message in the first `greet_channel` (Public if not set)

### meshcore_cleanup.py

Configure via `apps.yaml`:

```yaml
meshcore_cleanup:
  module: meshcore_cleanup
  class: MeshCoreCleanup
  cleanup_time: "03:00:00"  # Daily run time
  threshold_days: 30        # Remove companion contacts not heard for this long
  discovered_days: 30       # Same, for discovered-only contacts (defaults to threshold_days)
  dry_run: true             # Only log what would be removed
```

`dry_run` defaults to `false`. Start with `true`, check the AppDaemon log, then set it to `false`. Clearing discovered contacts uses a service from meshcore-ha 3.x.

### Random-name filter

`meshcore_hops` and `meshcore_paths` skip channel senders whose names look randomly generated, such as `LCS4SO0V`. This is on by default. If real users are being skipped, set `ignore_random_senders: false` on both apps in `apps.yaml`.

### meshcore_snapshot_recorder.py

Default settings:
- **24 hours** of rolling history
- **288 snapshots** maximum (5-minute intervals)
- Snapshots only saved when data changes
- Links older than 24 hours are left out (change with `max_link_age_hours` in `apps.yaml`)

Update `meshcore_snapshot_recorder.py` and `meshcore_directlinks_playback.html` together: the history file uses a more compact format that older versions of the page cannot read.

## Playback Feature

The heatmap and direct links maps include playback controls:

### Controls

| Button | Function |
| --- | --- |
| ▶️ | Play through history |
| 🔴 LIVE | Return to live data |
| Timeline slider | Scrub through 24h history |
| Filter slider | Filter by time window (1h-48h or ALL) |

### How it works

1. `meshcore_snapshot_recorder.py` takes snapshots every 5 minutes
2. Snapshots are saved to `/config/meshcore/maps/meshcore_*_history.json`
3. Old snapshots (>24h) are automatically cleaned up
4. Playback HTML loads history and allows timeline scrubbing

## Data Persistence

The following data survives HA reboots:

| File | Data |
| --- | --- |
| `/config/meshcore/meshcore_hops_sensors.json` | Full hops sensor data |
| `/config/meshcore/meshcore_last_messages.json` | Last message times |
| `/config/meshcore/meshcore_hops_data.json` | Hop node use counts |
| `/config/meshcore/meshcore_greeted.json` | Greeted contacts list |
| `/config/meshcore/meshcore_directlinks_persist.json` | Direct link connections |
| `/config/meshcore/maps/meshcore_heatmap_history.json` | Heatmap playback history (24h) |
| `/config/meshcore/maps/meshcore_directlinks_history.json` | Direct links playback history (24h) |

Data older than 7 days is automatically cleaned up (except playback history which is 24h).

## Entities Created

### Sensors

* `sensor.meshcore_hops_<pubkey>` - Per-contact hop/signal data
* `sensor.meshcore_map_entities` - List of map entities
* `sensor.meshcore_path_entities` - List of path entities
* `sensor.meshcore_hop_entities` - List of hop node entities

### Device Trackers

* `device_tracker.meshcore_path_<n>` - Message path trackers
* `device_tracker.meshcore_hop_<n>` - Hop node markers

## Screenshots

### Hop Frequency Heatmap (with Playback)

![Heatmap](docs/images/last%20message.png)

### Node Type Map

![Node Map](docs/images/nodemap.png)

### Direct Links Map (with Playback)

![Direct Links](docs/images/direct%20links.png)

## Troubleshooting

### compile_error on all apps — `invalid character '·'`

This means you downloaded the GitHub **webpage HTML** instead of the raw Python files. The `·` character is part of GitHub's page title separator and ends up in the file if you copy from the browser.

**Fix:** Use `git clone` or the `wget` raw URLs listed in the installation section above. Never copy-paste Python files from the GitHub file viewer.

### AppDaemon keeps stopping (WebSocket message size error)

If you see this error in AppDaemon logs:

```
ERROR HASS: Error from aiohttp websocket: Message size XXXXXXX exceeds limit 4194304
```

The Supervisor proxy has a hard 4MB WebSocket message limit. On larger installations with many entities, HA state updates can exceed this. Fix it by switching to a direct connection — see **Option B** in the AppDaemon configuration section above.

Alternatively, add the following to `configuration.yaml` (works for both proxy and direct connections):

```yaml
# Configure a default setup of Home Assistant (frontend, api, etc)
default_config:

websocket_api:
  max_message_size: 33554432
```

Then restart **Home Assistant** (not just AppDaemon). The `websocket_api` block must be at the root level, not nested under `homeassistant:` or `http:`.

### AppDaemon callback queues growing continuously

If you see large and growing thread queue warnings in the AppDaemon logs like:

```
WARNING thread-3 queue size: 2000+ (meshcore_paths processing)
```

This is caused by `listen_state` listeners registered against broad entity domains (e.g. `"sensor"` or `"binary_sensor"`). These fire on every state change in HA, including changes made by the apps themselves, creating a feedback cascade.

All apps in this repo have been updated to use `listen_event("meshcore_raw_event")` directly instead of watching sensor state. If you are running older versions of the scripts, update to the latest versions.

You can monitor callback counts in the AppDaemon admin UI at `http://YOUR_HA_IP:5050` under the **Apps** tab.

### Maps not showing data

1. Check AppDaemon logs for errors: **Settings → Add-ons → AppDaemon → Log**
2. Verify JSON files exist in `/config/meshcore/maps/`
3. Clear browser cache or hard refresh (Ctrl+Shift+R)
4. Check browser console for JavaScript errors (F12)

### Maps load but tiles are grey/blank

CARTO basemaps [require an API key](https://carto.com/basemaps/apikey/). Check that:

* `meshcore_map_config.py` is in your AppDaemon apps folder and configured in `apps.yaml` with your `carto_api_key` (see step 4)
* `/config/meshcore/maps/meshcore_map_config.json` exists and contains your key (restart AppDaemon if not)
* You hard-refreshed the dashboard (Ctrl+Shift+R) after updating the HTML files

### Maps slow to load

The map pages use [CARTO dark tiles](https://carto.com/basemaps/) which load natively dark without any CSS filter. If maps are still slow:

* Use a dedicated browser profile without extensions — password manager extensions (e.g. Bitwarden) scan the DOM continuously and significantly slow down complex pages like HA
* The HTML files use `updateWhenIdle: true` so tiles only fetch when panning stops rather than continuously while moving

### HTML files not found

* Make sure files are in `/config/meshcore/maps/`
* Check `static_dirs` is in `appdaemon.yaml`, then restart AppDaemon
* Try AppDaemon directly: `http://YOUR_HA_IP:5050/meshcore_maps/meshcore_heatmap_playback.html`
* If that works but the dashboard card doesn't, check the Hass Ingress entry

### Input helpers not working

* Check the Entity ID matches exactly (case sensitive)
* Entity ID should be `input_number.meshcore_advert_threshold_hours` not `input_number.input_number.meshcore_...`

### Paths not appearing

1. Check that `meshcore_raw_event` events with `event_type: EventType.RX_LOG_DATA` are firing in **Developer Tools → Events**
2. Confirm the decrypted section contains `text` and `decrypted: true` — undecrypted packets are skipped
3. Check that contacts have coordinates (lat/lon) in their binary sensor attributes
4. Verify path has at least 2 nodes — direct (1-hop) messages don't produce a path line

### Cleanup not working

1. Check AppDaemon logs at 3am
2. Verify MeshCore services are available
3. Check `last_advert` and `last_message` attributes

### Greeter not sending messages

1. Check service name: `meshcore.send_channel_message`
2. Test manually in **Developer Tools → Services**
3. Fire test event: `meshcore_greeter_test` in **Developer Tools → Events**

### Playback not showing data

1. Wait for snapshots to accumulate (5 min intervals)
2. Check `/config/meshcore/maps/meshcore_heatmap_history.json` exists
3. Verify `meshcore_snapshot_recorder` in AppDaemon logs

## Credits

* [MeshCore](https://meshcore.co.uk/) - Mesh networking protocol
* [MeshCore HA Integration](https://github.com/meshcore-dev/meshcore-ha) - Home Assistant integration
* [Leaflet](https://leafletjs.com/) - Interactive maps
* [Leaflet.heat](https://github.com/Leaflet/Leaflet.heat) - Heatmap plugin

## License

MIT License - See [LICENSE](LICENSE) file

## Contributing

Contributions welcome! Please open an issue or pull request.
