import appdaemon.plugins.hass.hassapi as hass
import time


class MeshCoreCleanup(hass.Hass):
    """
    Removes contacts from the MeshCore COMPANION that haven't been heard in
    `threshold_days` (default 30). Checks BOTH last_advert AND last_message -
    only removes if BOTH are old (or missing).

    meshcore-ha 3.x split of work:
      - Discovered contacts (not on the companion): cleared by calling the
        integration's meshcore.clear_discovered_contacts service with
        days_threshold - it removes discovered contacts whose record hasn't
        changed in that many days, plus orphaned contact entities.
      - Contacts ON the companion: removed with remove_contact, then the
        leftover unavailable entities are cleaned up.

    apps.yaml options:
      cleanup_time:   "03:00:00"  (daily run time)
      threshold_days: 30
      discovered_days: 30   (threshold for discovered contacts; defaults to threshold_days)
      dry_run:        false       (true = log what would be removed, change nothing)
    """

    def initialize(self):
        self.log("MeshCoreCleanup initialized")

        self.cleanup_time = self.args.get("cleanup_time", "03:00:00")
        self.threshold_days = int(self.args.get("threshold_days", 30))
        self.discovered_days = int(self.args.get("discovered_days", self.threshold_days))
        self.dry_run = bool(self.args.get("dry_run", False))

        self.run_daily(self.cleanup_old_contacts, self.cleanup_time)

        self.log(f"Cleanup scheduled daily at {self.cleanup_time}, "
                 f"threshold {self.threshold_days} days, dry_run={self.dry_run}")

    def normalize_timestamp(self, ts):
        """Convert millisecond timestamps to seconds if needed"""
        if ts and isinstance(ts, (int, float)) and ts > 1e12:
            return ts / 1000.0
        return ts

    @staticmethod
    def fmt_age(days):
        """Format an age in days, or 'none' if there isn't one"""
        return f"{days:.1f}d" if isinstance(days, (int, float)) else "none"

    def is_on_companion(self, state_data, attrs):
        """True if the contact is stored on the companion (not just discovered)"""
        added = attrs.get("added_to_node")
        if isinstance(added, bool):
            return added
        # Fallback for older attribute sets: 'discovered' state = not on companion
        return (state_data or {}).get("state") != "discovered"

    def cleanup_old_contacts(self, kwargs=None):
        try:
            now_ts = time.time()
            threshold_sec = self.threshold_days * 24 * 3600

            all_states = self.get_state()
            removed_count = 0
            checked_count = 0
            kept_count = 0
            skipped_discovered = 0

            for entity_id, state_data in list(all_states.items()):
                if not (entity_id.startswith("binary_sensor.meshcore_") and
                        entity_id.endswith("_contact")):
                    continue

                attrs = (state_data or {}).get("attributes", {})

                # Discovered-only contacts are the integration's job now
                if not self.is_on_companion(state_data, attrs):
                    skipped_discovered += 1
                    continue

                checked_count += 1
                pubkey_prefix = attrs.get("pubkey_prefix")
                name = attrs.get("adv_name") or attrs.get("friendly_name", entity_id)

                # Last advert
                advert_age_days = None
                last_advert = self.normalize_timestamp(attrs.get("last_advert"))
                if isinstance(last_advert, (int, float)) and last_advert > 0:
                    advert_age_days = max(0, (now_ts - last_advert) / 86400)

                # Last message - newest of the contact attribute and the hops sensor
                message_age_days = None
                last_message = self.normalize_timestamp(attrs.get("last_message"))
                candidates = []
                if isinstance(last_message, (int, float)) and last_message > 0:
                    candidates.append(last_message)
                if pubkey_prefix:
                    hops_state = all_states.get(f"sensor.meshcore_hops_{pubkey_prefix}")
                    if hops_state:
                        hops_last = hops_state.get("attributes", {}).get("last_message_time")
                        if isinstance(hops_last, (int, float)) and hops_last > 0:
                            candidates.append(hops_last)
                if candidates:
                    message_age_days = max(0, (now_ts - max(candidates)) / 86400)

                advert_old = advert_age_days is None or advert_age_days * 86400 > threshold_sec
                message_old = message_age_days is None or message_age_days * 86400 > threshold_sec

                age_info = f"advert: {self.fmt_age(advert_age_days)}, message: {self.fmt_age(message_age_days)}"

                if not (advert_old and message_old):
                    self.log(f"Keeping {name} ({age_info})", level="DEBUG")
                    kept_count += 1
                    continue

                if not pubkey_prefix:
                    self.log(f"Would remove {name} but it has no pubkey_prefix - skipping", level="WARNING")
                    continue

                if self.dry_run:
                    self.log(f"[dry run] Would remove {name} ({pubkey_prefix}): {age_info}")
                    removed_count += 1
                    continue

                self.log(f"Removing {name} ({pubkey_prefix}) from companion: {age_info}")
                try:
                    self.call_service(
                        "meshcore/execute_command",
                        command=f"remove_contact {pubkey_prefix}"
                    )
                    removed_count += 1
                except Exception as e:
                    # meshcore-ha 3.x refuses some commands - if remove_contact is
                    # one of them it shows up here
                    self.log(f"  - remove_contact failed for {pubkey_prefix}: {e}", level="WARNING")

            # Discovered contacts: let the integration clear the stale ones
            if self.dry_run:
                self.log(f"[dry run] Would call clear_discovered_contacts (days_threshold={self.discovered_days})")
            else:
                try:
                    self.call_service("meshcore/clear_discovered_contacts",
                                      days_threshold=self.discovered_days)
                    self.log(f"Cleared discovered contacts older than {self.discovered_days} days")
                except Exception as e:
                    self.log(f"clear_discovered_contacts failed: {e}", level="WARNING")

            # Tidy up entities left unavailable by the removals
            if removed_count > 0 and not self.dry_run:
                try:
                    self.call_service("meshcore/cleanup_unavailable_contacts")
                    self.log("Cleaned up unavailable contact sensors")
                except Exception as e:
                    self.log(f"Failed to cleanup unavailable contacts: {e}", level="WARNING")

            verb = "would remove" if self.dry_run else "removed"
            self.log(f"Cleanup complete: checked {checked_count} companion contacts, {verb} {removed_count}, "
                     f"kept {kept_count}, skipped {skipped_discovered} discovered "
                     f"(threshold: {self.threshold_days} days)")

        except Exception as e:
            self.log(f"Error during cleanup: {e}", level="ERROR")
            import traceback
            self.log(traceback.format_exc(), level="ERROR")
