# Installation Guide

## Prerequisites

1. **Home Assistant** 2024.1 or newer
2. **MeshCore Integration** installed via HACS
   - Repository: https://github.com/meshcore-dev/meshcore-ha
3. **AppDaemon** add-on installed and running
4. **HACS** (optional, for mushroom cards)

## Step-by-Step Installation

### Step 1: Install AppDaemon Scripts

1. Connect to your Home Assistant via SSH or File Editor
2. Navigate to `/config/appdaemon/apps/`
3. Copy all `.py` files from the `appdaemon/apps/` folder:
   - `meshcore_hops.py`
   - `meshcore_paths.py`
   - `meshcore_cleanup.py`
   - `meshcore_greeter.py`
   - `meshcore_heatmap_export.py`
   - `meshcore_nodemap_export.py`
   - `meshcore_directlinks_export.py`
   - `meshcore_snapshot_recorder.py`
   - `meshcore_map_config.py`
   - `meshcore_map.py`

### Step 2: Configure AppDaemon

1. Open `/config/appdaemon/apps/apps.yaml`
2. Add the contents from `apps.yaml.example`:

```yaml
meshcore_hops:
  module: meshcore_hops
  class: MeshCoreHops

meshcore_paths:
  module: meshcore_paths
  class: MeshCorePathMap

# ... (see apps.yaml.example for full config)
```

3. Restart AppDaemon

### Step 3: Install HTML Map Files

1. Create the folder `/config/meshcore/maps/` (not `/config/www/`, which is public)
2. Copy all `.html` files from this repo's `www/` folder into it
3. Set up `static_dirs` in `appdaemon.yaml` and Hass Ingress as described in the [README](../README.md#5-install-html-map-pages)

### Step 4: Create Input Helpers

Go to **Settings → Devices & Services → Helpers → Create Helper**

Create these Number helpers:

| Name | Entity ID | Min | Max | Step |
|------|-----------|-----|-----|------|
| MeshCore Advert Threshold Hours | `input_number.meshcore_advert_threshold_hours` | 0 | 336 | 1 |
| MeshCore Messages Threshold Hours | `input_number.meshcore_messages_threshold_hours` | 1 | 48 | 1 |
| MeshCore Heatmap Threshold Hours | `input_number.meshcore_heatmap_threshold_hours` | 0.5 | 168 | 0.5 |

Create these Dropdown helpers:

| Name | Entity ID | Options |
|------|-----------|---------|
| MeshCore Sort By | `input_select.meshcore_sort_by` | Last Advert, Last Message, Direct Links |
| MeshCore Type | `input_select.meshcore_type` | All, Client, Repeater, Room Server |

Optional Text helper, only for the contact search on the full page: `input_text.meshcore_contact_search`, 0 to 100 characters.

### Step 5: Configure Your Repeater

Edit `meshcore_paths.py` line 17:

```python
self.my_repeater_pubkey = "YOUR_PUBKEY_HERE"
```

Find your pubkey in the MeshCore contact sensor attributes.

### Step 6: Add Dashboard Cards

1. Go to your dashboard
2. Edit dashboard → Add Card → Manual
3. Paste YAML from `dashboards/meshcore_dashboard.yaml`

For the full page with messaging, contacts and recent lists, use `dashboards/meshcore_page.yaml` instead. See "Add Dashboard Cards" in the README.

Or add a simple iframe card:

```yaml
type: iframe
url: /api/ingress/meshcore_maps/meshcore_heatmap.html
aspect_ratio: "4:3"
```

### Step 7: Verify Installation

1. Check AppDaemon logs for errors:
   - Settings → Add-ons → AppDaemon → Log
2. Verify JSON files are created in `/config/meshcore/maps/`:
   - `meshcore_heatmap_data.json`
   - `meshcore_nodemap_data.json`
   - `meshcore_directlinks_data.json`
3. Open the maps in browser to test

## Optional: Install HACS Cards

For the best dashboard experience, install via HACS:

1. **Mushroom Cards** - Beautiful styled cards
2. **Auto Entities** - Dynamic entity lists
3. **Config Template Card** - Template-based cards
4. **Multiple Entity Row** - Recent adverts and messages lists (full page only)
5. **card-mod** - List headings (full page only)

## Updating

1. Download latest release
2. Replace files in `/config/appdaemon/apps/` and `/config/meshcore/maps/` (from an older version, see [Updating from the www version](../README.md#updating-from-the-www-version))
3. Restart AppDaemon
4. Hard refresh browser (Ctrl+Shift+R)

## Uninstalling

1. Remove entries from `apps.yaml`
2. Delete `.py` files from `/config/appdaemon/apps/`
3. Delete the `/config/meshcore/` folder
4. Remove the Hass Ingress entry and `static_dirs`
5. Remove input helpers if desired
