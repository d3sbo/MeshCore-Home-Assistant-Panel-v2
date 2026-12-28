import appdaemon.plugins.hass.hassapi as hass
import json
import os
import re
import time
from datetime import datetime


DEFAULT_MESSAGE = "Welcome to the mesh {name}! 👋 from {my_name}"


class MeshCoreGreeter(hass.Hass):
    """
    Greets new companions/clients once.

    With `greet_channel` set in apps.yaml (one or more channel numbers, e.g.
    1 or 1,2 - 0 = Public), only people heard talking on those channels are
    greeted, once, on the channel they posted on. Adverts don't say which channels someone has, so a person is
    greeted when they post there, not when they first appear. Senders who
    aren't a known contact yet are skipped until they are.
    Without `greet_channel`, every new contact is greeted on Public.

    - Only greets clients/companions (not repeaters, room servers or sensors)
    - Only greets if within `hops_distant` hops (contacts with unknown hops are skipped)
    - Only greets once per device (persisted)
    - If the send fails (meshcore_message_send_failed, e.g. traffic policy),
      the contact is un-marked and retried after `retry_minutes`
      (with `greet_channel`: the next time they post after that)

    With `greet_channel`, the hop count is the one on their channel message.
    Otherwise it comes from the contact sensor itself (meshcore-ha 3.x):
      adv_path_len - hops the contact's last advert took to reach us
      out_path_len - stored route length (-1 = no route, 0 = direct)
    falling back to the sensor.meshcore_hops_* sensors from meshcore_hops.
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
        self.log("MeshCoreGreeter initialized")

        # Kept out of www, which Home Assistant serves without a login
        self.greeted_file = self.private_file("meshcore_greeted.json", "/homeassistant", "/homeassistant/www")
        self.greeted_pubkeys = set()
        # pubkey -> name, hops, channel, time (only for greetings since this was added)
        self.greeted_details = {}
        self.load_greeted()

        self.max_hops = int(self.args.get("hops_distant", 5))
        # No greet_channel = greet every new contact on Public
        self.channel_only = "greet_channel" in self.args
        self.greet_channels = [0]
        if self.channel_only:
            value = self.args["greet_channel"]
            try:
                # Accepts 1, "1,2" or [1, 2]
                items = value if isinstance(value, list) else str(value).split(",")
                self.greet_channels = [int(c) for c in items]
            except (TypeError, ValueError):
                self.log(f"greet_channel must be channel numbers like 1 or 1,2 - got {value!r} - "
                         f"greeter disabled", level="ERROR")
                return
        self.my_name = self.args.get("my_name", "MyRepeater")
        self.retry_minutes = int(self.args.get("retry_minutes", 10))

        # Greeting text; may use {name}, {channel}, {my_name} and {hops}
        self.greet_message = str(self.args.get("greet_message") or DEFAULT_MESSAGE)
        try:
            self.build_message("Test", "Public", 0)
        except Exception as e:
            self.log(f"greet_message is not valid ({e!r}) - using the default. "
                     f"Allowed: {{name}}, {{channel}}, {{my_name}}, {{hops}}", level="ERROR")
            self.greet_message = DEFAULT_MESSAGE

        # Greetings sent but not yet confirmed: pubkey -> {"message", "name", "sent_at"}
        self.pending = {}
        # Failed greetings waiting out the retry delay: pubkey -> failed_at
        self.failed_at = {}

        if self.channel_only:
            self.listen_event(self.handle_channel_message, "meshcore_message")
            self.log(f"Only greeting people who post on channel(s) {self.greet_channels}")
        else:
            self.listen_state(self.handle_contact_change, "binary_sensor", attribute="all")
            self.listen_event(self.handle_new_contact_event, "meshcore_raw_event")
        self.listen_event(self.handle_send_failed, "meshcore_message_send_failed")
        self.listen_event(self.handle_test_event, "meshcore_greeter_test")

        # Drop stale pending entries every few minutes
        self.run_every(self.expire_pending, "now+300", 300)

        self.log(f"Loaded {len(self.greeted_pubkeys)} previously greeted contacts")
        self.log(f"Greeter name: {self.my_name}, max hops: {self.max_hops}, retry after {self.retry_minutes} min")

    # -------------------------------------------------------------------------
    # Persistence
    # -------------------------------------------------------------------------

    def load_greeted(self):
        try:
            if os.path.exists(self.greeted_file):
                with open(self.greeted_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.greeted_pubkeys = set(data.get("greeted", []))
                    self.greeted_details = data.get("details", {})
        except Exception as e:
            self.log(f"Error loading greeted list: {e}", level="WARNING")
            self.greeted_pubkeys = set()

    def save_greeted(self):
        try:
            # Forget details of anyone no longer on the greeted list
            self.greeted_details = {k: v for k, v in self.greeted_details.items() if k in self.greeted_pubkeys}
            data = {
                "details": self.greeted_details,
                "greeted": list(self.greeted_pubkeys),
                "count": len(self.greeted_pubkeys),
                "last_updated": datetime.now().isoformat()
            }
            with open(self.greeted_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            self.log(f"Error saving greeted list: {e}", level="ERROR")

    # -------------------------------------------------------------------------
    # Events
    # -------------------------------------------------------------------------

    def handle_test_event(self, event_name, data, kwargs):
        self.log("Test greeting event received")
        self.test_greeting()

    def handle_new_contact_event(self, event_name, data, kwargs):
        """Log NEW_CONTACT events - the actual greeting happens on the contact sensor"""
        try:
            if data.get("event_type", "") != "EventType.NEW_CONTACT":
                return
            payload = data.get("payload", {})
            pubkey = payload.get("public_key", "")[:12]
            name = payload.get("adv_name", "Unknown")
            node_type = payload.get("type", 0)
            if node_type in (2, 3, 4) or not pubkey or pubkey in self.greeted_pubkeys:
                return
            self.log(f"New contact detected: {name} ({pubkey}), type={node_type} - waiting for its contact sensor")
        except Exception as e:
            self.log(f"Error handling new contact event: {e}", level="ERROR")

    def handle_send_failed(self, event_name, data, kwargs):
        """A send failed before leaving the companion - un-mark the greeting so it retries"""
        try:
            if not self.pending:
                return

            reason = data.get("reason", "unknown")
            failed_msg = data.get("message")

            # Match the failure to a pending greeting by message text if the event has it
            match = None
            if failed_msg:
                for pubkey, p in self.pending.items():
                    if p["message"] == failed_msg:
                        match = pubkey
                        break
            # Otherwise, if exactly one greeting went out in the last 30s, it's that one
            if match is None:
                recent = [pk for pk, p in self.pending.items() if time.time() - p["sent_at"] <= 30]
                if len(recent) == 1:
                    match = recent[0]

            if match is None:
                self.log(f"Send failed ({reason}) but couldn't match it to a greeting. Event data: {data}",
                         level="WARNING")
                return

            p = self.pending.pop(match)
            self.greeted_pubkeys.discard(match)
            self.save_greeted()
            self.failed_at[match] = time.time()
            self.log(f"Greeting to {p['name']} ({match}) failed: {reason} - "
                     f"will retry after {self.retry_minutes} min", level="WARNING")

        except Exception as e:
            self.log(f"Error handling send failure: {e}", level="ERROR")

    def expire_pending(self, kwargs=None):
        """A greeting with no failure after 2 minutes counts as sent"""
        now = time.time()
        for pk in [pk for pk, p in self.pending.items() if now - p["sent_at"] > 120]:
            del self.pending[pk]

    # -------------------------------------------------------------------------
    # Channel message handling (greet_channel set)
    # -------------------------------------------------------------------------

    def handle_channel_message(self, event_name, data, kwargs):
        """Greet the sender of a message on a greet_channel if they're new"""
        try:
            if data.get("message_type") != "channel" or data.get("outgoing"):
                return
            channel = self._to_int(data.get("channel_idx"))
            if channel not in self.greet_channels:
                return

            name = data.get("sender_name")
            pubkey = data.get("pubkey_prefix")
            if not name or not pubkey:
                self.log(f"{name} posted on channel {channel} but isn't a known contact yet - "
                         f"not greeting", level="DEBUG")
                return
            if pubkey in self.greeted_pubkeys or pubkey in self.pending:
                return

            # Still in the retry delay after a failed send?
            failed = self.failed_at.get(pubkey)
            if failed and time.time() - failed < self.retry_minutes * 60:
                return

            hops = self._to_int(data.get("hop_count"))
            if hops is None:
                return
            if hops > self.max_hops:
                self.log(f"{name} is {hops} hops away (>{self.max_hops}), not greeting")
                return

            self.failed_at.pop(pubkey, None)
            self.send_greeting(name, pubkey, hops, "channel message", channel,
                               data.get("channel"))

        except Exception as e:
            self.log(f"Error handling channel message: {e}", level="ERROR")

    # -------------------------------------------------------------------------
    # Contact sensor handling
    # -------------------------------------------------------------------------

    def handle_contact_change(self, entity, attribute, old, new, kwargs):
        try:
            if not entity.startswith("binary_sensor.meshcore_") or "_contact" not in entity:
                return
            if not new:
                return

            attrs = new.get("attributes", {}) if isinstance(new, dict) else {}
            if not attrs:
                full = self.get_state(entity, attribute="all")
                attrs = (full or {}).get("attributes", {})
            if not attrs:
                return

            pubkey = attrs.get("pubkey_prefix", "")
            name = attrs.get("adv_name") or attrs.get("friendly_name", "").replace(" Contact", "")
            node_type_str = str(attrs.get("node_type_str", "")).lower()

            # Only greet clients/companions
            if any(t in node_type_str for t in ("repeater", "room", "server", "sensor")):
                return
            if not pubkey or not name:
                return
            if pubkey in self.greeted_pubkeys or pubkey in self.pending:
                return

            # Still in the retry delay after a failed send?
            failed = self.failed_at.get(pubkey)
            if failed and time.time() - failed < self.retry_minutes * 60:
                return

            hops, source = self.get_hop_count(pubkey, name, attrs)

            if hops is None:
                # Not marked as greeted, so a later update with hop data re-checks it
                self.log(f"Contact {name} ({pubkey}) has no hop data yet - not greeting", level="DEBUG")
                return

            if hops > self.max_hops:
                self.log(f"Contact {name} is {hops} hops away (>{self.max_hops}, from {source}), not greeting")
                return

            self.failed_at.pop(pubkey, None)
            self.send_greeting(name, pubkey, hops, source, self.greet_channels[0])

        except Exception as e:
            self.log(f"Error handling contact change: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")

    def get_hop_count(self, pubkey, name, attrs):
        """Return (hops, source) or (None, None)"""
        # 1. Hops the contact's last advert took to reach us
        adv = self._to_int(attrs.get("adv_path_len"))
        if adv is not None and adv >= 0:
            return adv, "advert path"

        # 2. Stored route to the contact (-1 = no route)
        out = self._to_int(attrs.get("out_path_len"))
        if out is not None and out >= 0:
            return out, "stored route"

        # 3. Hops sensors from meshcore_hops (pubkey, then name)
        try:
            for sensor_id in (f"sensor.meshcore_hops_{pubkey}",
                              f"sensor.meshcore_hops_{self._safe_name(name)}"):
                val = self._to_int(self.get_state(sensor_id))
                if val is not None and val >= 0:
                    return val, "hops sensor"
        except Exception as e:
            self.log(f"Error reading hops sensor: {e}", level="WARNING")

        return None, None

    @staticmethod
    def _to_int(value):
        if value is None or value in ("unknown", "unavailable", ""):
            return None
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_name(name):
        safe = "".join(c if c.isalnum() or c == " " else "" for c in name.lower())
        safe = re.sub(r'\s+', '_', safe.strip())
        return re.sub(r'_+', '_', safe).strip('_')

    # -------------------------------------------------------------------------
    # Sending
    # -------------------------------------------------------------------------

    def build_message(self, name, channel_name, hops):
        return self.greet_message.format(name=name, channel=channel_name, my_name=self.my_name, hops=hops)

    def send_greeting(self, name, pubkey, hops, source, channel, channel_name=None):
        channel_name = channel_name or ("Public" if channel == 0 else f"channel {channel}")
        message = self.build_message(name, channel_name, hops)
        try:
            # Mark first to prevent double-greeting; un-marked again if the send fails
            self.greeted_pubkeys.add(pubkey)
            self.greeted_details[pubkey] = {
                "name": name,
                "hops": hops,
                "channel": channel_name,
                "greeted_at": datetime.now().isoformat(timespec="seconds")
            }
            self.save_greeted()
            self.pending[pubkey] = {"message": message, "name": name, "sent_at": time.time()}

            self.call_service(
                "meshcore/send_channel_message",
                channel_idx=channel,
                message=message
            )

            self.log(f"Greeted {name} ({pubkey}) - {hops} hops ({source}) - on channel {channel}")

            self.call_service(
                "notify/persistent_notification",
                title="🆕 New MeshCore Contact",
                message=f"**{name}**\nPubkey: {pubkey}\nHops: {hops} ({source})\n\nGreeted on channel {channel}"
            )

        except Exception as e:
            self.log(f"Error sending greeting: {e}", level="ERROR")
            self.pending.pop(pubkey, None)
            self.greeted_pubkeys.discard(pubkey)
            self.save_greeted()
            self.failed_at[pubkey] = time.time()

    def test_greeting(self, kwargs=None):
        channel = self.greet_channels[0]
        try:
            test_message = f"Test greeting from {self.my_name}! 👋 This is a test."
            self.call_service(
                "meshcore/send_channel_message",
                channel_idx=channel,
                message=test_message
            )
            self.log(f"Test greeting sent on channel {channel}")
            self.call_service(
                "notify/persistent_notification",
                title="🧪 Test Greeting Sent",
                message=f"Test message sent on channel {channel}:\n\n{test_message}"
            )
        except Exception as e:
            self.log(f"Error sending test greeting: {e}", level="ERROR")
