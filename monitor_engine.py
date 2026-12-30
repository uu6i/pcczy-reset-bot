#!/usr/bin/env python3
"""Persistent account monitoring engine, change detection and notification delivery."""

import copy
import csv
import html
import io
import json
import logging
import resource
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import monitor_snapshot
from monitor_core import (
    CATEGORIES,
    CATEGORY_KEYS,
    CATEGORY_LABELS,
    DEFAULT_COOLDOWN,
    DEFAULT_INTERVALS,
    EVENT_LABELS,
    EVENT_TYPES,
    MAX_AUDIT_LOG,
    MAX_ERROR_LOG,
    MAX_HISTORY_PER_ACCOUNT,
    MAX_PENDING_NOTIFICATIONS,
    MIN_INTERVAL,
    PRIORITY_RANK,
    account_owner_id,
    audit_log,
    clamp_interval,
    default_categories_notify,
    default_monitor_state,
    default_notify_prefs,
    default_user_prefs,
    fmt_duration_seconds,
    fmt_interval,
    is_admin_id,
    is_quiet,
    log_error,
    new_id,
    normalize_state,
    now_ts,
    owner_allowed,
    sanitize_error,
    sanitize_username,
    short,
    user_monitor_limit,
    user_prefs,
    user_record,
)
from monitor_source import InstagramProfileSource

log = logging.getLogger("ig_reset_bot.monitor")

RELEVANT_PHOTO_CATEGORIES = {
    "profile_pic",
    "availability",
    "ban_unban",
    "visibility",
    "verification",
    "username",
}


def fmt_utc(ts):
    try:
        return time.strftime("%d %b %Y, %H:%M:%S UTC", time.gmtime(int(ts)))
    except Exception:
        return "-"


def _count_change_text(old, new):
    try:
        diff = int(new) - int(old)
    except (TypeError, ValueError):
        return ""
    if diff > 0:
        return f"Net change: +{diff}"
    if diff < 0:
        return f"Net change: {diff}"
    return ""


class MonitorEngine:
    def __init__(self, store, save_store_cb, notifier=None, source=None):
        self.store = store
        self._save_cb = save_store_cb
        self.notifier = notifier
        self.source = source or InstagramProfileSource(lambda: self.store.get("cookies", ""))
        self._lock = threading.RLock()
        self._in_flight = set()
        self._stop_event = threading.Event()
        self._thread = None
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="monitor")
        self._routine_dirty = False
        self._last_remote_flush = 0
        self._started = False
        self.ensure_state()

    # ------------------------------------------------------------------
    # State / persistence
    # ------------------------------------------------------------------

    def ensure_state(self):
        with self._lock:
            if not isinstance(self.store.get("monitor"), dict):
                self.store["monitor"] = normalize_state(None)
            else:
                self.store["monitor"] = normalize_state(self.store["monitor"])
            state = self.store["monitor"]
            svc = state["service"]
            if not svc.get("started_at"):
                svc["started_at"] = now_ts()
            return state

    @property
    def state(self):
        if not isinstance(self.store.get("monitor"), dict):
            return self.ensure_state()
        return self.store["monitor"]

    def _trim_state_for_storage_locked(self):
        """Keep the persisted monitoring state comfortably below GitHub Contents API limits."""
        state = self.state
        limit = 680_000

        def size():
            try:
                return len(json.dumps(state, indent=2).encode("utf-8"))
            except Exception:
                return 0

        if size() <= limit:
            return False
        trimmed = False
        # 1) Trim oldest history from the accounts with the most events.
        for _ in range(16):
            if size() <= limit:
                break
            candidates = []
            for aid, events in (state.get("history") or {}).items():
                if isinstance(events, list) and events:
                    candidates.append((len(events), str(aid), events))
            if not candidates:
                break
            candidates.sort(key=lambda item: item[0], reverse=True)
            n, aid, events = candidates[0]
            drop = max(1, n // 5)
            del events[:drop]
            trimmed = True
        # 2) Drop saved previous avatars (comparison falls back to initials).
        if size() > limit:
            for acct in (state.get("accounts") or {}).values():
                if isinstance(acct, dict) and isinstance(acct.get("prev_snapshot"), dict):
                    if acct["prev_snapshot"].pop("avatar_b64", None) is not None:
                        trimmed = True
        # 3) Drop current saved avatars as a last resort.
        if size() > limit:
            for acct in (state.get("accounts") or {}).values():
                if isinstance(acct, dict) and isinstance(acct.get("snapshot"), dict):
                    if acct["snapshot"].pop("avatar_b64", None) is not None:
                        trimmed = True
        if trimmed:
            log.warning("monitor state exceeded storage budget; trimmed oldest history/avatars")
        return trimmed

    def _save(self, remote=True):
        with self._lock:
            try:
                self._trim_state_for_storage_locked()
            except Exception:
                log.exception("monitor state trim failed")
            try:
                try:
                    self._save_cb(remote=remote)
                except TypeError:
                    self._save_cb()
            except Exception as exc:
                log.warning("monitor state save failed: %s", type(exc).__name__)

    def _persist_routine(self):
        self._save(remote=False)
        self._routine_dirty = True

    def _flush_routine(self, now=None, force=False):
        now = now or now_ts()
        if not self._routine_dirty:
            return False
        if not force and now - self._last_remote_flush < 60:
            return False
        self._save(remote=True)
        self._routine_dirty = False
        self._last_remote_flush = now
        return True

    # ------------------------------------------------------------------
    # Logging / usage / health
    # ------------------------------------------------------------------

    def _error(self, component, message, account_id=""):
        with self._lock:
            log_error(self.state, component, message, account_id)
        log.warning("monitor %s: %s", component, sanitize_error(message))

    def audit(self, admin_id, action, detail=""):
        with self._lock:
            audit_log(self.state, admin_id, action, detail)
        self._save(remote=True)

    def _record_usage_locked(self, ok, result=None):
        state = self.state
        now = now_ts()
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        usage = state["usage"]
        usage["requests_total"] = int(usage.get("requests_total", 0)) + 1
        usage["last_request_at"] = now
        if ok:
            usage["success"] = int(usage.get("success", 0)) + 1
            usage["last_success_at"] = now
        else:
            usage["failures"] = int(usage.get("failures", 0)) + 1
        rate_limited = bool(result and result.get("rate_limited"))
        if rate_limited:
            usage["rate_limited"] = int(usage.get("rate_limited", 0)) + 1
        days = usage.setdefault("by_day", {})
        bucket = days.setdefault(day, {"requests": 0, "success": 0, "failures": 0, "rate_limited": 0})
        bucket["requests"] += 1
        if ok:
            bucket["success"] += 1
        else:
            bucket["failures"] += 1
        if rate_limited:
            bucket["rate_limited"] += 1
        if len(days) > 21:
            for key in sorted(days.keys())[:-21]:
                days.pop(key, None)
        svc = state["service"]
        svc["checks_total"] = int(svc.get("checks_total", 0)) + 1
        if not ok:
            svc["checks_failed"] = int(svc.get("checks_failed", 0)) + 1
            svc["consecutive_failures"] = int(svc.get("consecutive_failures", 0)) + 1
        else:
            svc["consecutive_failures"] = 0
            svc["last_success"] = now
        return rate_limited

    def health(self, now=None):
        now = now or now_ts()
        state = self.state
        g = state.get("global", {})
        svc = state.get("service", {})
        rate_until = max(int(g.get("rate_limit_until", 0) or 0), int(svc.get("rate_limit_until", 0) or 0))
        if g.get("paused"):
            return {
                "status": "paused",
                "label": "Paused",
                "detail": "Monitoring is paused globally by the owner.",
                "rate_limit_until": rate_until,
            }
        if rate_until > now:
            return {
                "status": "delayed",
                "label": "Delayed",
                "detail": "Data source is throttling requests; automatic backoff is active.",
                "rate_limit_until": rate_until,
            }
        min_interval = max(MIN_INTERVAL, int(g.get("provider_min_interval", MIN_INTERVAL) or MIN_INTERVAL))
        last_success = int(svc.get("last_success", 0) or 0)
        if int(svc.get("consecutive_failures", 0) or 0) >= 2:
            return {
                "status": "degraded",
                "label": "Data source problems",
                "detail": "Recent profile data requests failed. Last known snapshots were kept.",
                "rate_limit_until": 0,
            }
        if last_success and now - last_success > max(180, min_interval * 4):
            return {
                "status": "delayed",
                "label": "Delayed",
                "detail": "No successful monitoring check recently. Scheduler may be delayed.",
                "rate_limit_until": 0,
            }
        return {
            "status": "operational",
            "label": "Operational",
            "detail": "Monitoring scheduler is running.",
            "rate_limit_until": 0,
        }

    # ------------------------------------------------------------------
    # Access / account access helpers
    # ------------------------------------------------------------------

    def can_user_monitor(self, uid, is_admin=False):
        return bool(is_admin) or owner_allowed(self.store, uid)

    def _owned_account_locked(self, uid, aid, admin=False):
        acct = self.state.get("accounts", {}).get(str(aid))
        if not isinstance(acct, dict):
            return None
        if admin:
            return acct
        if str(acct.get("owner_id")) != str(uid):
            return None
        return acct

    def list_accounts(self, uid, include_all=True):
        with self._lock:
            accounts = [
                acct
                for acct in self.state.get("accounts", {}).values()
                if isinstance(acct, dict)
                and str(acct.get("owner_id")) == str(uid)
                and (include_all or acct.get("status") != "stopped")
            ]
            accounts.sort(key=lambda a: int(a.get("added_at", 0) or 0), reverse=True)
            return accounts

    def account_limit_info(self, uid, is_admin=False):
        with self._lock:
            state = self.state
            limit = user_monitor_limit(state, self.store, uid)
            used = len(self.list_accounts(uid, include_all=True))
            return used, limit

    # ------------------------------------------------------------------
    # Account lifecycle
    # ------------------------------------------------------------------

    def add_account(self, uid, raw_username, is_admin=False):
        username = sanitize_username(raw_username)
        if not username:
            return False, "Enter a valid Instagram username (letters, numbers, periods, underscores)."
        if not self.can_user_monitor(uid, is_admin):
            return False, "Invitation required. Redeem an active invite to use monitoring."
        with self._lock:
            for acct in self.state.get("accounts", {}).values():
                if (
                    isinstance(acct, dict)
                    and str(acct.get("owner_id")) == str(uid)
                    and str(acct.get("username", "")).lower() == username
                ):
                    return False, f"@{username} is already in your monitor list."
            used = len(self.list_accounts(uid, include_all=True))
            limit = user_monitor_limit(self.state, self.store, uid)
            if used >= limit:
                return False, f"Monitoring limit reached ({used}/{limit}). Remove an account or ask the owner for a higher limit."
            state = self.state
            default_interval = int(state.get("global", {}).get("default_interval", 60) or 60)
            default_interval = max(MIN_INTERVAL, default_interval)
            prefs = copy.deepcopy(user_prefs(state, uid))
            notify = {
                "enabled": bool(prefs.get("enabled", True)),
                "mode": prefs.get("mode", "combined"),
                "cooldown_seconds": int(prefs.get("cooldown_seconds", DEFAULT_COOLDOWN) or DEFAULT_COOLDOWN),
                "quiet_start": prefs.get("quiet_start"),
                "quiet_end": prefs.get("quiet_end"),
                "categories": default_categories_notify(),
            }
        try:
            result = self.source.fetch_profile(username, need_embed=True)
        except Exception as exc:
            self._error("source", "Initial profile lookup failed: " + type(exc).__name__)
            return False, "Could not reach the Instagram profile source. Try again."
        if not result.get("ok"):
            msg = short(result.get("error") or "Profile source request failed.", 180)
            return False, f"Could not check @{username}: {html.escape(msg)}"
        if not result.get("available") or not result.get("profile"):
            return False, f"@{username} did not resolve as an available public profile, so it was not added."
        profile = result["profile"]
        now = now_ts()
        old_snapshot = None
        avatar_b64 = monitor_snapshot.fetch_avatar_b64(profile.get("profile_pic_url"))
        snapshot = self._build_available_snapshot(username, profile, result, old_snapshot, avatar_b64, now)
        with self._lock:
            # Re-check limit/duplicate after the network request.
            for acct in self.state.get("accounts", {}).values():
                if (
                    isinstance(acct, dict)
                    and str(acct.get("owner_id")) == str(uid)
                    and str(acct.get("username", "")).lower() == username
                ):
                    return False, f"@{username} is already in your monitor list."
            used = len(self.list_accounts(uid, include_all=True))
            limit = user_monitor_limit(self.state, self.store, uid)
            if used >= limit:
                return False, f"Monitoring limit reached ({used}/{limit})."
            aid = new_id("m")
            while aid in self.state.get("accounts", {}):
                aid = new_id("m")
            rec = {
                "id": aid,
                "username": username,
                "owner_id": int(uid) if str(uid).isdigit() else uid,
                "added_at": now,
                "monitoring_started_at": now,
                "status": "active",
                "intervals": {cat: default_interval for cat in CATEGORY_KEYS},
                "notify": notify,
                "snapshot": snapshot,
                "prev_snapshot": None,
                "availability": snapshot.get("availability"),
                "visibility": snapshot.get("visibility"),
                "last_check": now,
                "last_success": now,
                "last_error": "",
                "last_error_at": 0,
                "last_change_at": 0,
                "last_profile_update": now,
                "datasource_ok": True,
                "consecutive_failures": 0,
                "category_last_checked": {cat: now for cat in CATEGORY_KEYS},
                "total_checks": 1,
                "successful_checks": 1,
                "alert_state": {},
                "collection_ids": [],
            }
            self.state["accounts"][aid] = rec
            self.state.setdefault("history", {})[aid] = []
            self._record_usage_locked(True, result)
            self._save(remote=True)
            self._last_remote_flush = now
            self._routine_dirty = False
            return True, dict(rec)

    def set_account_status(self, uid, aid, action, is_admin=False):
        with self._lock:
            acct = self._owned_account_locked(uid, aid, admin=is_admin)
            if not acct:
                return False, "Account not found."
            now = now_ts()
            if action == "pause":
                acct["status"] = "paused"
                acct["paused_at"] = now
            elif action in ("resume", "start"):
                acct["status"] = "active"
                acct["started_at"] = now
                acct["paused_at"] = 0
                if action == "start":
                    acct["monitoring_started_at"] = acct.get("monitoring_started_at") or now
                    acct["category_last_checked"] = {}
            elif action == "stop":
                acct["status"] = "stopped"
                acct["stopped_at"] = now
            elif action == "remove":
                self.state["accounts"].pop(str(aid), None)
                self.state.get("history", {}).pop(str(aid), None)
                for urec in self.state.get("users", {}).values():
                    if not isinstance(urec, dict):
                        continue
                    for coll in (urec.get("collections") or {}).values():
                        if isinstance(coll, dict) and isinstance(coll.get("accounts"), list):
                            coll["accounts"] = [x for x in coll["accounts"] if x != aid]
                pending = self.state.get("pending_notifications") or {}
                for p_uid, entries in list(pending.items()):
                    if not isinstance(entries, list):
                        pending.pop(p_uid, None)
                        continue
                    kept = [
                        e for e in entries
                        if isinstance(e, dict) and str(e.get("account_id")) != str(aid)
                    ]
                    if kept:
                        pending[p_uid] = kept
                    else:
                        pending.pop(p_uid, None)
                self._save(remote=True)
                return True, "Account removed from monitoring."
            else:
                return False, "Unknown action."
            self._save(remote=True)
            return True, "Account updated."

    def refresh_account_now(self, uid, aid, is_admin=False):
        with self._lock:
            acct = self._owned_account_locked(uid, aid, admin=is_admin)
            if not acct:
                return {"ok": False, "error": "Account not found.", "events": [], "messages": []}
            if acct.get("status") == "stopped":
                return {"ok": False, "error": "Start monitoring before refreshing.", "events": [], "messages": []}
        return self.check_account(aid, manual=True)

    # ------------------------------------------------------------------
    # Snapshot builders / comparison
    # ------------------------------------------------------------------

    def _build_available_snapshot(self, username, profile, result, old_snapshot, avatar_b64, now):
        old = old_snapshot or {}
        verified_observed = bool(profile.get("verified_observed"))
        verified = profile.get("verified") if verified_observed else old.get("verified")
        visibility_observed = bool(profile.get("visibility_observed"))
        if visibility_observed:
            visibility = profile.get("visibility") or "unknown"
        else:
            visibility = old.get("visibility", "unknown")
        avatar = avatar_b64 or old.get("avatar_b64", "")
        snapshot = {
            "username": profile.get("username") or username,
            "full_name": profile.get("full_name") or "",
            "biography": profile.get("biography") or "",
            "followers": profile.get("followers") if profile.get("followers") is not None else old.get("followers"),
            "following": profile.get("following") if profile.get("following") is not None else old.get("following"),
            "posts": profile.get("posts") if profile.get("posts") is not None else old.get("posts"),
            "profile_pic_url": profile.get("profile_pic_url") or "",
            "profile_pic_key": profile.get("profile_pic_key") or "",
            "avatar_b64": avatar,
            "verified": verified,
            "verified_observed": verified_observed or bool(old.get("verified_observed")),
            "visibility": visibility,
            "visibility_observed": visibility_observed,
            "category": profile.get("category") if profile.get("category") is not None else old.get("category"),
            "external_url": profile.get("external_url") if profile.get("external_url") is not None else old.get("external_url"),
            "business": profile.get("business") if profile.get("business") is not None else old.get("business"),
            "available": True,
            "availability": "available",
            "availability_note": "",
            "suspension": "none",
            "profile_updated_at": now,
            "captured_at": now,
            "source": result.get("data_source") or profile.get("source") or "Instagram public profile page",
            "confidence": result.get("confidence") or profile.get("confidence") or "high",
            "confirmed": True,
        }
        return snapshot

    def _build_unavailable_snapshot(self, result, old_snapshot, username, now):
        old = old_snapshot or {}
        snapshot = copy.deepcopy(old)
        snapshot.setdefault("username", username)
        snapshot.setdefault("full_name", "")
        snapshot.setdefault("biography", "")
        snapshot.setdefault("followers", None)
        snapshot.setdefault("following", None)
        snapshot.setdefault("posts", None)
        snapshot.setdefault("avatar_b64", "")
        snapshot.setdefault("profile_pic_url", "")
        snapshot.setdefault("profile_pic_key", "")
        snapshot.setdefault("verified", None)
        snapshot.setdefault("verified_observed", False)
        snapshot.setdefault("visibility", "unknown")
        snapshot["available"] = False
        snapshot["availability"] = "unavailable"
        snapshot["availability_note"] = result.get("availability_note") or (
            "Profile is not publicly resolvable; this is not a confirmed ban."
        )
        snapshot["suspension"] = "confirmed" if result.get("suspension_confirmed") else "potential"
        snapshot["captured_at"] = now
        snapshot["source"] = result.get("data_source") or "Instagram public profile page"
        snapshot["confidence"] = result.get("confidence") or "medium"
        snapshot["confirmed"] = bool(result.get("confirmed"))
        return snapshot

    def _make_event(
        self,
        account,
        category,
        event_type,
        field,
        prev,
        new,
        now,
        result=None,
        confidence="high",
        confirmed=True,
        priority="medium",
        detail="",
    ):
        return {
            "id": new_id("e"),
            "t": int(now),
            "account_id": str(account.get("id", "")),
            "username": str(account.get("username", "")),
            "category": category,
            "event_type": event_type,
            "field": field,
            "prev": short(prev, 220),
            "new": short(new, 220),
            "detail": short(detail, 260),
            "source": short(
                (result or {}).get("data_source")
                or (account.get("snapshot") or {}).get("source")
                or "Instagram public profile page",
                80,
            ),
            "confidence": confidence,
            "confirmed": bool(confirmed),
            "priority": priority if priority in PRIORITY_RANK else "medium",
        }

    def _detect_changes(self, account, old, new, due_cats, now, result):
        events = []
        due = set(due_cats)

        def add(category, etype, field, prev, nxt, priority="medium", confidence="high", confirmed=True, detail=""):
            if str(prev) == str(nxt):
                return
            events.append(
                self._make_event(
                    account, category, etype, field, prev, nxt, now, result,
                    confidence=confidence, confirmed=confirmed, priority=priority, detail=detail,
                )
            )

        old_av = old.get("availability") or ("available" if old.get("available", True) else "unavailable")
        new_av = new.get("availability") or ("available" if new.get("available", True) else "unavailable")
        old_susp = old.get("suspension") or "none"
        new_susp = new.get("suspension") or "none"
        if "availability" in due:
            if old_av != new_av:
                if new_av == "available":
                    add(
                        "availability", "availability_available", "Account availability",
                        "Unavailable", "Available", priority="high", confidence="high", confirmed=True,
                        detail="The public profile resolved again.",
                    )
                else:
                    add(
                        "availability", "availability_unavailable", "Account availability",
                        "Available", "Unavailable (unconfirmed)", priority="high",
                        confidence=old.get("confidence", "medium") if False else "medium", confirmed=False,
                        detail=new.get("availability_note") or "Availability loss is not a confirmed ban.",
                    )
        if "ban_unban" in due:
            if old_susp != new_susp:
                if new_susp == "confirmed":
                    add(
                        "ban_unban", "confirmed_suspension", "Suspension status",
                        "No confirmed suspension", "Confirmed suspension", priority="high",
                        confidence="high", confirmed=True,
                        detail="An explicit suspension indication was exposed by the authorized source.",
                    )
                elif new_susp == "potential":
                    add(
                        "ban_unban", "potential_suspension", "Suspension status",
                        "No known suspension", "Potential suspension (unconfirmed)", priority="high",
                        confidence="medium", confirmed=False,
                        detail="Possible explanations include deactivation, username change, privacy change, or a temporary platform issue. Not a confirmed ban.",
                    )
                elif new_susp == "none" and old_susp in ("potential", "confirmed"):
                    add(
                        "ban_unban", "account_restored", "Suspension status",
                        "Confirmed suspension" if old_susp == "confirmed" else "Potential suspension (unconfirmed)",
                        "Restored / resolvable", priority="high", confidence="high", confirmed=True,
                        detail="The public profile is available again.",
                    )
        if "profile_pic" in due:
            old_key = old.get("profile_pic_key") or old.get("profile_pic_url") or ""
            new_key = new.get("profile_pic_key") or new.get("profile_pic_url") or ""
            if old_key and new_key and old_key != new_key:
                add(
                    "profile_pic", "profile_picture", "Profile picture",
                    "Previous image", "Updated image", priority="high", confidence="high", confirmed=True,
                    detail="Saved avatar snapshot; visual before-and-after comparison attached when available.",
                )
        if "username" in due:
            if str(old.get("username") or "").lower() != str(new.get("username") or "").lower():
                add(
                    "username", "username", "Username",
                    "@" + str(old.get("username") or ""), "@" + str(new.get("username") or ""),
                    priority="high",
                )
        if "display_name" in due:
            if (old.get("full_name") or "") != (new.get("full_name") or ""):
                add(
                    "display_name", "display_name", "Display name",
                    old.get("full_name") or "(empty)", new.get("full_name") or "(empty)",
                    priority="medium",
                )
        if "biography" in due:
            if (old.get("biography") or "") != (new.get("biography") or ""):
                add(
                    "biography", "biography", "Biography",
                    old.get("biography") or "(empty)", new.get("biography") or "(empty)",
                    priority="medium", detail="Public biography text changed.",
                )
        if "followers" in due:
            if old.get("followers") != new.get("followers") and new.get("followers") is not None:
                detail = _count_change_text(old.get("followers"), new.get("followers"))
                add(
                    "followers", "followers", "Follower count",
                    old.get("followers") if old.get("followers") is not None else "-",
                    new.get("followers"), priority="medium", detail=detail,
                )
        if "following" in due:
            if old.get("following") != new.get("following") and new.get("following") is not None:
                detail = _count_change_text(old.get("following"), new.get("following"))
                add(
                    "following", "following", "Following count",
                    old.get("following") if old.get("following") is not None else "-",
                    new.get("following"), priority="low", detail=detail,
                )
        if "visibility" in due:
            if bool(new.get("visibility_observed")) and old.get("visibility") != new.get("visibility"):
                old_vis = str(old.get("visibility") or "unknown")
                new_vis = str(new.get("visibility") or "unknown")
                label_map = {"public": "Public", "private": "Private", "unknown": "Not publicly exposed"}
                confirmed = new_vis in ("public", "private")
                detail = "Account visibility metadata changed on the public source."
                if new_vis == "unknown":
                    detail = "Public visibility data is no longer exposed; could be privacy, restriction, rename, or a temporary source issue."
                add(
                    "visibility", "visibility", "Account visibility",
                    label_map.get(old_vis, old_vis), label_map.get(new_vis, new_vis),
                    priority="high", confidence="high" if confirmed else "medium",
                    confirmed=confirmed, detail=detail,
                )
        if "verification" in due:
            if bool(new.get("verified_observed")) and old.get("verified") != new.get("verified"):
                def vlabel(v):
                    if v is True:
                        return "Verified"
                    if v is False:
                        return "Not verified"
                    return "Not exposed"
                add(
                    "verification", "verification", "Verification status",
                    vlabel(old.get("verified")), vlabel(new.get("verified")),
                    priority="high", confidence="high", confirmed=True,
                )
        if "link" in due:
            if (old.get("external_url") or "") != (new.get("external_url") or ""):
                old_link = old.get("external_url") or ""
                new_link = new.get("external_url") or ""
                confirmed = bool(old_link and new_link)
                add(
                    "link", "link", "Profile link",
                    old_link or "(not exposed)", new_link or "(not exposed)",
                    priority="medium", confidence="high" if confirmed else "low", confirmed=confirmed,
                    detail="External link metadata changed." if confirmed else "Link visibility/availability changed on the public source.",
                )
        if "public_info" in due:
            if old.get("posts") != new.get("posts") and new.get("posts") is not None:
                add(
                    "public_info", "public_info", "Posts count",
                    old.get("posts") if old.get("posts") is not None else "-",
                    new.get("posts"), priority="medium",
                    detail=_count_change_text(old.get("posts"), new.get("posts")),
                )
            if (old.get("category") or None) != (new.get("category") or None):
                add(
                    "public_info", "public_info", "Category",
                    old.get("category") or "(not exposed)", new.get("category") or "(not exposed)",
                    priority="low", confidence="high" if new.get("category") else "low",
                    confirmed=bool(new.get("category")),
                )
            if (old.get("business") or None) != (new.get("business") or None):
                add(
                    "public_info", "public_info", "Business / creator info",
                    old.get("business") or "(not exposed)", new.get("business") or "(not exposed)",
                    priority="low", confidence="high" if new.get("business") else "low",
                    confirmed=bool(new.get("business")),
                )
        return events

    def _append_history_locked(self, aid, events):
        hist = self.state.setdefault("history", {}).setdefault(str(aid), [])
        hist.extend(events)
        if len(hist) > MAX_HISTORY_PER_ACCOUNT:
            del hist[:-MAX_HISTORY_PER_ACCOUNT]

    # ------------------------------------------------------------------
    # Notification delivery
    # ------------------------------------------------------------------

    def _format_alert_text(self, account, events, monitoring_status):
        username = account.get("username", "unknown")
        combined = len(events) > 1
        highest = max((PRIORITY_RANK.get(e.get("priority"), 2) for e in events), default=2)
        if any(e.get("category") in ("availability", "ban_unban") for e in events):
            title = "ACCOUNT AVAILABILITY ALERT"
        elif any(e.get("event_type") == "profile_picture" for e in events):
            title = "PROFILE PICTURE CHANGE"
        elif combined:
            title = "ACCOUNT CHANGES DETECTED"
        else:
            title = "PROFILE CHANGE DETECTED"
        priority_label = "HIGH" if highest == 3 else ("MEDIUM" if highest == 2 else "LOW")
        lines = [
            "<b>ACCOUNT MONITOR</b>",
            "<i>@cummingniggas</i>",
            "",
            f"<b>{html.escape(title)}</b>",
            f"Priority: {priority_label}",
            f"Account: @{html.escape(str(username))}",
            f"Monitoring: {html.escape(str(monitoring_status or 'ACTIVE').upper())}",
        ]
        shown = events[:6]
        for ev in shown:
            lines.append("")
            label = EVENT_LABELS.get(ev.get("event_type"), ev.get("field") or "Change")
            field = ev.get("field") or label
            if combined:
                lines.append(f"<b>{html.escape(str(label))}</b>")
                if field and field != label:
                    lines.append(f"Changed information: {html.escape(str(field))}")
            else:
                lines.append(f"<b>{html.escape(str(label))}</b>")
                lines.append(f"Changed information: {html.escape(str(field))}")
            lines.append(f"Previous: {html.escape(str(ev.get('prev', '-')))}")
            lines.append(f"Current: {html.escape(str(ev.get('new', '-')))}")
            if ev.get("detail"):
                lines.append(f"Note: {html.escape(str(ev.get('detail')))}")
            lines.append(f"Detected: {html.escape(fmt_utc(ev.get('t', now_ts())))}")
            lines.append(f"Category: {html.escape(CATEGORY_LABELS.get(ev.get('category'), ev.get('category', '-')))}")
            lines.append(f"Confidence: {html.escape(str(ev.get('confidence', 'medium')).upper())} · Confirmed: {'yes' if ev.get('confirmed') else 'no'}")
        if len(events) > len(shown):
            lines.append("")
            lines.append(f"+{len(events) - len(shown)} more event(s) saved in change history.")
        username_row = f"Account: @{html.escape(str(username))}"
        if username_row not in lines:
            lines.append(username_row)
        text = "\n".join(lines)
        if len(text) > 3900:
            text = text[:3880] + "\n…"
        return text

    def _prepare_notifications_locked(self, account, events, now):
        if not events:
            return [], False
        uid = account_owner_id(account)
        if not owner_allowed(self.store, uid):
            return [], False
        state = self.state
        prefs = user_prefs(state, uid)
        notify = copy.deepcopy(default_notify_prefs())
        if isinstance(account.get("notify"), dict):
            notify.update(account["notify"])
        cats = default_categories_notify()
        if isinstance(notify.get("categories"), dict):
            cats.update(notify["categories"])
        notify["categories"] = cats
        notify["enabled"] = bool(notify.get("enabled", True))
        notify["mode"] = "individual" if notify.get("mode") == "individual" else "combined"
        notify["cooldown_seconds"] = max(0, int(notify.get("cooldown_seconds", DEFAULT_COOLDOWN) or 0))
        if not notify["enabled"]:
            return [], False
        filtered = []
        seen = set()
        alert_state = account.setdefault("alert_state", {})
        cooldown = notify["cooldown_seconds"]
        for ev in events:
            cat = ev.get("category")
            if not cats.get(cat, True):
                continue
            dup_key = (cat, ev.get("event_type"), ev.get("prev"), ev.get("new"))
            if dup_key in seen:
                continue
            seen.add(dup_key)
            key = f"{cat}:{ev.get('event_type')}"
            previous = alert_state.get(key)
            if isinstance(previous, dict) and now - int(previous.get("t", 0) or 0) < cooldown:
                sig = f"{ev.get('prev')}|{ev.get('new')}"
                if previous.get("sig") == sig or cooldown > 0:
                    continue
            alert_state[key] = {"t": now, "sig": f"{ev.get('prev')}|{ev.get('new')}"}
            filtered.append(ev)
        if len(alert_state) > 120:
            for key in sorted(alert_state, key=lambda k: alert_state[k].get("t", 0) if isinstance(alert_state.get(key), dict) else 0)[:-80]:
                alert_state.pop(key, None)
        if not filtered:
            return [], False
        filtered.sort(key=lambda e: PRIORITY_RANK.get(e.get("priority"), 2), reverse=True)
        if is_quiet(notify, now):
            pending = state.setdefault("pending_notifications", {}).setdefault(uid, [])
            pending.append(
                {
                    "t": now,
                    "account_id": str(account.get("id")),
                    "username": account.get("username"),
                    "events": filtered,
                }
            )
            if len(pending) > MAX_PENDING_NOTIFICATIONS:
                del pending[:-MAX_PENDING_NOTIFICATIONS]
            return [], True

        theme = prefs.get("theme", "dark")
        account_view = {
            "id": account.get("id"),
            "username": account.get("username"),
            "status": account.get("status", "active"),
            "snapshot": copy.deepcopy(account.get("snapshot") or {}),
            "monitoring_started_at": account.get("monitoring_started_at"),
            "added_at": account.get("added_at"),
            "last_success": account.get("last_success"),
        }
        prev_snapshot = copy.deepcopy(account.get("prev_snapshot") or {})
        chat_id = int(uid) if str(uid).isdigit() else uid
        messages = []
        if notify["mode"] == "combined":
            text = self._format_alert_text(account, filtered, account.get("status"))
            relevant = any(ev.get("category") in RELEVANT_PHOTO_CATEGORIES for ev in filtered)
            pfp_change = any(ev.get("event_type") == "profile_picture" for ev in filtered) and bool(prev_snapshot.get("avatar_b64"))
            messages.append(
                {
                    "chat_id": chat_id,
                    "text": text,
                    "need_photo": relevant,
                    "pfp_change": pfp_change,
                    "prev_snapshot": prev_snapshot,
                    "account_view": copy.deepcopy(account_view),
                    "username": account.get("username"),
                    "theme": theme,
                }
            )
        else:
            photo_assigned = False
            for ev in filtered:
                text = self._format_alert_text(account, [ev], account.get("status"))
                relevant = ev.get("category") in RELEVANT_PHOTO_CATEGORIES
                need_photo = bool(relevant and not photo_assigned)
                if need_photo:
                    photo_assigned = True
                pfp_change = bool(need_photo and ev.get("event_type") == "profile_picture" and prev_snapshot.get("avatar_b64"))
                messages.append(
                    {
                        "chat_id": chat_id,
                        "text": text,
                        "need_photo": need_photo,
                        "pfp_change": pfp_change,
                        "prev_snapshot": prev_snapshot,
                        "account_view": copy.deepcopy(account_view),
                        "username": account.get("username"),
                        "theme": theme,
                    }
                )
        return messages, False

    def _deliver_message(self, msg):
        if not self.notifier:
            return True
        photo = None
        if msg.get("need_photo"):
            try:
                if msg.get("pfp_change"):
                    photo = monitor_snapshot.render_pfp_change(
                        msg.get("prev_snapshot"), msg.get("account_view", {}).get("snapshot"), msg.get("username"), msg.get("theme")
                    )
                else:
                    photo = monitor_snapshot.render_snapshot(msg.get("account_view"), msg.get("theme"))
            except Exception as exc:
                self._error("snapshot", "Snapshot generation failed: " + type(exc).__name__)
                photo = None
        try:
            self.notifier(chat_id=msg["chat_id"], text=msg["text"], photo=photo)
            return True
        except Exception as exc:
            self._error("notifier", "Notification delivery failed: " + type(exc).__name__)
            return False

    def _deliver_messages(self, messages):
        for msg in messages or []:
            self._deliver_message(msg)

    def _flush_quiet_locked(self, now):
        state = self.state
        pending_map = state.get("pending_notifications", {})
        messages = []
        changed = False
        for uid, entries in list(pending_map.items()):
            if not entries:
                pending_map.pop(uid, None)
                continue
            prefs = user_prefs(state, uid)
            if not owner_allowed(self.store, uid):
                pending_map.pop(uid, None)
                changed = True
                continue
            released = []
            kept = []
            for entry in entries:
                if not isinstance(entry, dict):
                    changed = True
                    continue
                acct = state.get("accounts", {}).get(str(entry.get("account_id")))
                if not isinstance(acct, dict):
                    changed = True
                    continue
                notify = acct.get("notify") if isinstance(acct.get("notify"), dict) else prefs
                if is_quiet(notify, now):
                    kept.append(entry)
                else:
                    released.append(entry)
            if not released:
                continue
            if kept:
                pending_map[uid] = kept
            else:
                pending_map.pop(uid, None)
            changed = True
            lines = [
                "<b>ACCOUNT MONITOR</b>",
                "<i>@cummingniggas</i>",
                "",
                "<b>QUIET HOURS SUMMARY</b>",
                "Changes detected while notifications were quiet:",
            ]
            count = 0
            first_account = None
            first_events = []
            for entry in released[:120]:
                username = entry.get("username") or "unknown"
                acct = state.get("accounts", {}).get(str(entry.get("account_id")))
                if isinstance(acct, dict) and first_account is None:
                    first_account = acct
                    first_events = entry.get("events") or []
                for ev in entry.get("events") or []:
                    label = EVENT_LABELS.get(ev.get("event_type"), ev.get("field") or "Change")
                    lines.append(
                        f"• @{html.escape(str(username))} — {html.escape(str(label))}: "
                        f"{html.escape(str(ev.get('prev', '-')))} → {html.escape(str(ev.get('new', '-')))} "
                        f"({html.escape(fmt_utc(ev.get('t', now)))})"
                    )
                    count += 1
                    if count >= 30:
                        break
                if count >= 30:
                    break
            if count >= 30:
                lines.append("…more events are available in change history.")
            chat_id = int(uid) if str(uid).isdigit() else uid
            msg = {
                "chat_id": chat_id,
                "text": "\n".join(lines),
                "need_photo": False,
                "pfp_change": False,
                "prev_snapshot": {},
                "account_view": {},
                "username": "",
                "theme": prefs.get("theme", "dark"),
            }
            if isinstance(first_account, dict) and any(
                ev.get("category") in RELEVANT_PHOTO_CATEGORIES for ev in first_events
            ):
                msg["need_photo"] = True
                msg["account_view"] = {
                    "username": first_account.get("username"),
                    "status": first_account.get("status", "active"),
                    "snapshot": copy.deepcopy(first_account.get("snapshot") or {}),
                    "monitoring_started_at": first_account.get("monitoring_started_at"),
                    "added_at": first_account.get("added_at"),
                    "last_success": first_account.get("last_success"),
                }
                msg["pfp_change"] = any(
                    ev.get("event_type") == "profile_picture" for ev in first_events
                ) and bool((first_account.get("prev_snapshot") or {}).get("avatar_b64"))
                msg["prev_snapshot"] = copy.deepcopy(first_account.get("prev_snapshot") or {})
                msg["username"] = first_account.get("username")
            messages.append(msg)
        if changed:
            self._save(remote=True)
        return messages

    # ------------------------------------------------------------------
    # Account checking
    # ------------------------------------------------------------------

    def check_account(self, aid, manual=False, initial=False, force_all=False):
        aid = str(aid)
        now = now_ts()
        with self._lock:
            account = self.state.get("accounts", {}).get(aid)
            if not isinstance(account, dict):
                return {"ok": False, "events": [], "messages": [], "error": "Account not found.", "available": None}
            if account.get("status") == "stopped" and not manual:
                return {"ok": True, "events": [], "messages": [], "error": "", "available": None}
            old_snapshot = copy.deepcopy(account.get("snapshot")) if isinstance(account.get("snapshot"), dict) else None
            username = account.get("username", "")
            intervals = account.get("intervals") or {}
            last_checked = account.get("category_last_checked") or {}
            if initial or manual or force_all:
                due_cats = list(CATEGORY_KEYS)
            else:
                due_cats = [
                    cat
                    for cat in CATEGORY_KEYS
                    if now - int(last_checked.get(cat, 0) or 0) >= int(intervals.get(cat, DEFAULT_INTERVALS[cat]) or 0)
                ]
            if not due_cats:
                return {"ok": True, "events": [], "messages": [], "error": "", "available": None}
            need_embed = bool(initial or manual or force_all) or any(
                cat in ("verification", "visibility", "public_info") for cat in due_cats
            )
        try:
            result = self.source.fetch_profile(username, need_embed=need_embed)
        except Exception as exc:
            result = {
                "ok": False,
                "rate_limited": False,
                "error": "Profile source error: " + type(exc).__name__,
                "fetched_at": now_ts(),
            }
        avatar_b64 = ""
        if result.get("ok") and result.get("available") and result.get("profile"):
            old_pic = (old_snapshot or {}).get("profile_pic_key") or ""
            new_pic = result["profile"].get("profile_pic_key") or ""
            if old_snapshot and old_snapshot.get("avatar_b64") and old_pic and old_pic == new_pic:
                avatar_b64 = old_snapshot.get("avatar_b64", "")
            else:
                avatar_b64 = monitor_snapshot.fetch_avatar_b64(result["profile"].get("profile_pic_url"))
        now = now_ts()
        messages = []
        queued = False
        events = []
        with self._lock:
            account = self.state.get("accounts", {}).get(aid)
            if not isinstance(account, dict):
                return {"ok": False, "events": [], "messages": [], "error": "Account removed.", "available": None}
            state = self.state
            now = now_ts()
            account["last_check"] = now
            account["total_checks"] = int(account.get("total_checks", 0) or 0) + 1
            for cat in due_cats:
                account.setdefault("category_last_checked", {})[cat] = now
            ok_flag = bool(result.get("ok"))
            self._record_usage_locked(ok_flag, result)
            if ok_flag:
                if not account.get("datasource_ok", True):
                    events.append(
                        self._make_event(
                            account, "datasource", "data_source_recovered", "Data source",
                            "Source request failed", "Source request recovered", now, result,
                            confidence="high", confirmed=True, priority="medium",
                            detail="Monitoring data source is responding again.",
                        )
                    )
                account["datasource_ok"] = True
                account["last_error"] = ""
                account["last_error_at"] = 0
                account["consecutive_failures"] = 0
                account["last_success"] = now
                account["successful_checks"] = int(account.get("successful_checks", 0) or 0) + 1
                if result.get("available") and result.get("profile"):
                    new_snapshot = self._build_available_snapshot(
                        username, result["profile"], result, old_snapshot, avatar_b64, now
                    )
                else:
                    new_snapshot = self._build_unavailable_snapshot(result, old_snapshot, username, now)
                if old_snapshot and not initial:
                    events.extend(self._detect_changes(account, old_snapshot, new_snapshot, due_cats, now, result))
                if old_snapshot and any(ev.get("category") != "datasource" for ev in events):
                    account["prev_snapshot"] = copy.deepcopy(old_snapshot)
                account["snapshot"] = new_snapshot
                if result.get("available") and new_snapshot.get("username"):
                    account["username"] = str(new_snapshot.get("username")).lower()
                account["availability"] = new_snapshot.get("availability")
                account["visibility"] = new_snapshot.get("visibility")
                if result.get("available"):
                    account["last_profile_update"] = now
            else:
                failure_error = result.get("error") or "Data source request failed."
                was_ok = bool(account.get("datasource_ok", True))
                account["datasource_ok"] = False
                account["last_error"] = sanitize_error(failure_error)
                account["last_error_at"] = now
                account["consecutive_failures"] = int(account.get("consecutive_failures", 0) or 0) + 1
                if was_ok:
                    events.append(
                        self._make_event(
                            account, "datasource", "data_source_failure", "Data source",
                            "Healthy", account["last_error"], now, result,
                            confidence="high", confirmed=True, priority="medium",
                            detail="Profile source request failed; last known snapshot was kept.",
                        )
                    )
                if result.get("rate_limited"):
                    backoff = min(900, 60 * (2 ** min(3, max(0, account["consecutive_failures"] - 1))))
                    state["global"]["rate_limit_until"] = now + backoff
                    state["global"]["backoff_seconds"] = backoff
                    state["service"]["rate_limit_until"] = now + backoff
                    state["service"]["consecutive_failures"] = int(account["consecutive_failures"])
                    self._error("source", "Instagram rate limit detected; backing off for " + str(backoff) + "s", aid)
                else:
                    self._error("source", account["last_error"], aid)
            if events:
                account["last_change_at"] = now
                self._append_history_locked(aid, events)
            messages, queued = self._prepare_notifications_locked(account, events, now)
            if events or initial or manual:
                self._save(remote=True)
                self._last_remote_flush = now
                self._routine_dirty = False
            else:
                self._save(remote=False)
                self._routine_dirty = True
            if queued:
                self._save(remote=True)
        self._deliver_messages(messages)
        return {
            "ok": bool(result.get("ok")),
            "events": events,
            "messages": messages,
            "error": "" if result.get("ok") else result.get("error", ""),
            "available": result.get("available") if result.get("ok") else None,
        }

    # ------------------------------------------------------------------
    # Scheduler
    # ------------------------------------------------------------------

    def start(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="monitor-scheduler", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop_event.set()

    def _run_loop(self):
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:
                self._error("scheduler", "Scheduler tick failed: " + type(exc).__name__)
            self._stop_event.wait(2.0)

    def _run_check_job(self, aid):
        try:
            self.check_account(aid, manual=False)
        except Exception as exc:
            self._error("scheduler", "Account check failed: " + type(exc).__name__, aid)
        finally:
            with self._lock:
                self._in_flight.discard(str(aid))

    def _due_accounts_locked(self, now):
        state = self.state
        if state.get("global", {}).get("paused"):
            return []
        rate_until = max(
            int(state.get("global", {}).get("rate_limit_until", 0) or 0),
            int(state.get("service", {}).get("rate_limit_until", 0) or 0),
        )
        if rate_until > now:
            return []
        due = []
        for aid, account in state.get("accounts", {}).items():
            if not isinstance(account, dict) or account.get("status") != "active":
                continue
            if aid in self._in_flight:
                continue
            if not owner_allowed(self.store, account_owner_id(account)):
                continue
            intervals = account.get("intervals") or {}
            last_checked = account.get("category_last_checked") or {}
            for cat in CATEGORY_KEYS:
                interval = int(intervals.get(cat, DEFAULT_INTERVALS[cat]) or DEFAULT_INTERVALS[cat])
                last = int(last_checked.get(cat, 0) or 0)
                if last <= 0 or now - last >= max(MIN_INTERVAL, interval):
                    due.append(aid)
                    break
        return due

    def _auto_reports(self, now):
        messages = []
        changed = False
        with self._lock:
            state = self.state
            for uid, urec in list(state.get("users", {}).items()):
                if not isinstance(urec, dict):
                    continue
                prefs = urec.get("prefs") or {}
                if not owner_allowed(self.store, uid):
                    continue
                if is_quiet(prefs, now):
                    continue
                want_daily = bool(prefs.get("daily_report")) and now - int(urec.get("last_daily", 0) or 0) >= 86400
                want_weekly = bool(prefs.get("weekly_report")) and now - int(urec.get("last_weekly", 0) or 0) >= 7 * 86400
                if not (want_daily or want_weekly):
                    continue
                chat_id = int(uid) if str(uid).isdigit() else uid
                if want_daily:
                    text, _ = self.generate_report(uid, 24 * 3600, locked=True)
                    messages.append({"chat_id": chat_id, "text": text, "need_photo": False})
                    urec["last_daily"] = now
                    changed = True
                if want_weekly:
                    text, _ = self.generate_report(uid, 7 * 24 * 3600, locked=True)
                    messages.append({"chat_id": chat_id, "text": text, "need_photo": False})
                    urec["last_weekly"] = now
                    changed = True
            if changed:
                self._save(remote=True)
        return messages

    def tick(self):
        now = now_ts()
        with self._lock:
            state = self.ensure_state()
            state["service"]["last_tick"] = now
            quiet_messages = self._flush_quiet_locked(now)
            report_messages = self._auto_reports(now)
            health = self.health(now)
            state["service"]["status"] = health["status"]
            self._flush_routine(now)
            due = self._due_accounts_locked(now)
            for aid in due:
                self._in_flight.add(aid)
            active_jobs = len(self._in_flight)
            last_local = int(state["service"].get("last_local_flush", 0) or 0)
            if now - last_local >= 30:
                state["service"]["last_local_flush"] = now
                self._save(remote=False)
        for msg in quiet_messages + report_messages:
            self._deliver_message(msg)
        for aid in due:
            try:
                self._executor.submit(self._run_check_job, aid)
            except Exception as exc:
                with self._lock:
                    self._in_flight.discard(aid)
                self._error("scheduler", "Could not schedule check: " + type(exc).__name__, aid)
        return {"due": len(due), "active_jobs": active_jobs}

    # ------------------------------------------------------------------
    # Configuration methods (user / account)
    # ------------------------------------------------------------------

    def set_interval(self, uid, aid, category, seconds, is_admin=False):
        if category not in CATEGORY_KEYS:
            return False, "Unknown monitoring category."
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            return False, "Invalid interval."
        if seconds < MIN_INTERVAL:
            return False, f"Minimum interval is {MIN_INTERVAL} seconds."
        seconds = min(seconds, 7 * 24 * 3600)
        with self._lock:
            acct = self._owned_account_locked(uid, aid, admin=is_admin)
            if not acct:
                return False, "Account not found."
            acct.setdefault("intervals", {})[category] = seconds
            acct.setdefault("category_last_checked", {})[category] = 0
            self._save(remote=True)
            return True, f"Interval for {CATEGORY_LABELS[category]} set to {fmt_interval(seconds)}."

    def set_account_notify(self, uid, aid, changes, is_admin=False):
        with self._lock:
            acct = self._owned_account_locked(uid, aid, admin=is_admin)
            if not acct:
                return False, "Account not found."
            notify = acct.setdefault("notify", default_notify_prefs())
            if "enabled" in changes:
                notify["enabled"] = bool(changes["enabled"])
            if "mode" in changes and changes["mode"] in ("combined", "individual"):
                notify["mode"] = changes["mode"]
            if "cooldown_seconds" in changes:
                try:
                    notify["cooldown_seconds"] = max(0, min(86400, int(changes["cooldown_seconds"])))
                except (TypeError, ValueError):
                    pass
            if "quiet_start" in changes:
                notify["quiet_start"] = changes["quiet_start"]
            if "quiet_end" in changes:
                notify["quiet_end"] = changes["quiet_end"]
            if "category" in changes and "value" in changes:
                cat = changes["category"]
                if cat in CATEGORY_KEYS:
                    notify.setdefault("categories", default_categories_notify())[cat] = bool(changes["value"])
            if "reset_quiet" in changes and changes["reset_quiet"]:
                notify["quiet_start"] = None
                notify["quiet_end"] = None
            self._save(remote=True)
            return True, "Notification settings updated."

    def set_user_pref(self, uid, changes):
        with self._lock:
            state = self.state
            urec = user_record(state, uid)
            prefs = urec["prefs"]
            notify_keys = ("enabled", "mode", "cooldown_seconds", "quiet_start", "quiet_end", "categories")
            propagate = {}
            if "theme" in changes and changes["theme"] in ("dark", "light"):
                prefs["theme"] = changes["theme"]
            if "daily_report" in changes:
                prefs["daily_report"] = bool(changes["daily_report"])
            if "weekly_report" in changes:
                prefs["weekly_report"] = bool(changes["weekly_report"])
            if "enabled" in changes:
                prefs["enabled"] = bool(changes["enabled"])
                propagate["enabled"] = prefs["enabled"]
            if "mode" in changes and changes["mode"] in ("combined", "individual"):
                prefs["mode"] = changes["mode"]
                propagate["mode"] = prefs["mode"]
            if "cooldown_seconds" in changes:
                try:
                    prefs["cooldown_seconds"] = max(0, min(86400, int(changes["cooldown_seconds"])))
                    propagate["cooldown_seconds"] = prefs["cooldown_seconds"]
                except (TypeError, ValueError):
                    pass
            if changes.get("reset_quiet"):
                prefs["quiet_start"] = None
                prefs["quiet_end"] = None
                propagate["quiet_start"] = None
                propagate["quiet_end"] = None
            elif "quiet_start" in changes and "quiet_end" in changes:
                try:
                    prefs["quiet_start"] = None if changes["quiet_start"] is None else int(changes["quiet_start"]) % 24
                    prefs["quiet_end"] = None if changes["quiet_end"] is None else int(changes["quiet_end"]) % 24
                    propagate["quiet_start"] = prefs["quiet_start"]
                    propagate["quiet_end"] = prefs["quiet_end"]
                except (TypeError, ValueError):
                    pass
            if changes.get("reset_categories"):
                prefs["categories"] = default_categories_notify()
                propagate["categories"] = default_categories_notify()
            if "category" in changes and "value" in changes:
                cat = changes["category"]
                if cat in CATEGORY_KEYS:
                    prefs.setdefault("categories", default_categories_notify())[cat] = bool(changes["value"])
                    propagate["categories"] = copy.deepcopy(prefs["categories"])
            if propagate:
                for aid, acct in state.get("accounts", {}).items():
                    if isinstance(acct, dict) and str(acct.get("owner_id")) == str(uid):
                        notify = acct.setdefault("notify", default_notify_prefs())
                        for key, value in propagate.items():
                            notify[key] = copy.deepcopy(value)
            self._save(remote=True)
            return True, "Settings updated."

    # ------------------------------------------------------------------
    # History / exports / timeline / reports / comparison
    # ------------------------------------------------------------------

    def _filtered_history_locked(self, uid, filters=None):
        filters = filters or {}
        owned = {
            str(a.get("id")): a
            for a in self.state.get("accounts", {}).values()
            if isinstance(a, dict) and str(a.get("owner_id")) == str(uid)
        }
        wanted_aid = filters.get("account_id")
        if wanted_aid and str(wanted_aid) not in owned:
            return []
        category = filters.get("category")
        event_type = filters.get("event_type")
        since = int(filters.get("since_ts", 0) or 0)
        until = int(filters.get("until_ts", 0) or 0)
        out = []
        for aid, events in self.state.get("history", {}).items():
            if str(aid) not in owned:
                continue
            if wanted_aid and str(aid) != str(wanted_aid):
                continue
            acct = owned[str(aid)]
            for ev in events or []:
                if not isinstance(ev, dict):
                    continue
                if category and ev.get("category") != category:
                    continue
                if event_type and ev.get("event_type") != event_type:
                    continue
                t = int(ev.get("t", 0) or 0)
                if since and t < since:
                    continue
                if until and t > until:
                    continue
                item = dict(ev)
                item["account_id"] = str(aid)
                item["username"] = acct.get("username") or item.get("username")
                out.append(item)
        out.sort(key=lambda e: (int(e.get("t", 0) or 0), str(e.get("id", ""))), reverse=True)
        return out

    def history(self, uid, filters=None):
        with self._lock:
            return self._filtered_history_locked(uid, filters)

    def timeline(self, uid, limit=30):
        with self._lock:
            events = self._filtered_history_locked(uid, {})
            events = list(reversed(events))[-limit:]
            return events

    def history_counts(self, uid):
        with self._lock:
            events = self._filtered_history_locked(uid, {})
            by_cat = {}
            for ev in events:
                cat = ev.get("category")
                by_cat[cat] = by_cat.get(cat, 0) + 1
            return len(events), by_cat

    def export_history(self, uid, fmt="json", filters=None):
        with self._lock:
            events = self._filtered_history_locked(uid, filters)
        if fmt == "csv":
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow([
                "account_id", "username", "detected_at", "detected_ts", "category",
                "category_label", "event_type", "event_label", "field",
                "previous", "current", "detail", "source", "confidence", "confirmed", "priority",
            ])
            for ev in events:
                writer.writerow([
                    ev.get("account_id", ""),
                    ev.get("username", ""),
                    fmt_utc(ev.get("t", 0)),
                    ev.get("t", 0),
                    ev.get("category", ""),
                    CATEGORY_LABELS.get(ev.get("category"), ev.get("category", "")),
                    ev.get("event_type", ""),
                    EVENT_LABELS.get(ev.get("event_type"), ev.get("event_type", "")),
                    ev.get("field", ""),
                    ev.get("prev", ""),
                    ev.get("new", ""),
                    ev.get("detail", ""),
                    ev.get("source", ""),
                    ev.get("confidence", ""),
                    "yes" if ev.get("confirmed") else "no",
                    ev.get("priority", ""),
                ])
            return out.getvalue().encode("utf-8"), "monitor_history.csv", "text/csv"
        payload = {
            "exported_at": fmt_utc(now_ts()),
            "filters": filters or {},
            "count": len(events),
            "events": events,
        }
        return (json.dumps(payload, indent=2).encode("utf-8"), "monitor_history.json", "application/json")

    def generate_report(self, uid, period=86400, locked=False):
        def build():
            now = now_ts()
            events = self._filtered_history_locked(uid, {"since_ts": now - int(period)})
            accounts = [
                a for a in self.state.get("accounts", {}).values()
                if isinstance(a, dict) and str(a.get("owner_id")) == str(uid)
            ]
            active = sum(1 for a in accounts if a.get("status") == "active")
            paused = sum(1 for a in accounts if a.get("status") == "paused")
            stopped = sum(1 for a in accounts if a.get("status") == "stopped")
            issues = sum(
                1 for a in accounts
                if (a.get("snapshot") or {}).get("availability") == "unavailable"
                or not a.get("datasource_ok", True)
            )
            by_cat = {}
            by_account = {}
            for ev in events:
                cat = ev.get("category")
                by_cat[cat] = by_cat.get(cat, 0) + 1
                uname = ev.get("username") or "-"
                by_account[uname] = by_account.get(uname, 0) + 1
            health = self.health(now)
            label = "DAILY REPORT" if int(period) <= 24 * 3600 else "WEEKLY REPORT"
            lines = [
                "<b>ACCOUNT MONITOR</b>",
                "<i>@cummingniggas</i>",
                "",
                f"<b>{label}</b>",
                f"Period: last {fmt_duration_seconds(int(period))}",
                f"Generated: {fmt_utc(now)}",
                "",
                f"Monitored accounts: {len(accounts)}",
                f"Active: {active} · Paused: {paused} · Stopped: {stopped}",
                f"Availability / source issues: {issues}",
                f"Detected changes: {len(events)}",
                f"Service health: {health['label']}",
            ]
            if by_cat:
                lines.append("")
                lines.append("<b>Changes by category</b>")
                for cat, count in sorted(by_cat.items(), key=lambda kv: kv[1], reverse=True)[:8]:
                    lines.append(f"• {CATEGORY_LABELS.get(cat, cat)}: {count}")
            if by_account:
                lines.append("")
                lines.append("<b>Most active accounts</b>")
                for uname, count in sorted(by_account.items(), key=lambda kv: kv[1], reverse=True)[:6]:
                    lines.append(f"• @{html.escape(str(uname))}: {count} change(s)")
            if not events:
                lines.append("")
                lines.append("No public profile changes were detected in this period.")
            if period <= 86400 and events:
                lines.append("")
                lines.append("<b>Latest changes</b>")
                for ev in events[:8]:
                    label_ev = EVENT_LABELS.get(ev.get("event_type"), ev.get("field", "Change"))
                    lines.append(
                        f"• @{html.escape(str(ev.get('username', '-')))} — {html.escape(label_ev)} "
                        f"({html.escape(fmt_utc(ev.get('t', now)))})"
                    )
            text = "\n".join(lines)
            if len(text) > 3900:
                text = text[:3880] + "\n…"
            return text, {
                "events": len(events),
                "accounts": len(accounts),
                "active": active,
                "issues": issues,
                "by_category": by_cat,
                "health": health,
            }

        if locked:
            return build()
        with self._lock:
            return build()

    def compare_accounts(self, uid, aid1, aid2):
        with self._lock:
            a1 = self._owned_account_locked(uid, aid1)
            a2 = self._owned_account_locked(uid, aid2)
            if not a1 or not a2:
                return None
            s1 = copy.deepcopy(a1.get("snapshot") or {})
            s2 = copy.deepcopy(a2.get("snapshot") or {})
            return {
                "first": s1,
                "second": s2,
                "first_username": a1.get("username"),
                "second_username": a2.get("username"),
            }

    def get_snapshot_bundle(self, uid, aid, preview=False):
        with self._lock:
            acct = self._owned_account_locked(uid, aid)
            if not acct:
                return None
            prefs = user_prefs(self.state, uid)
            bundle = {
                "account": copy.deepcopy(acct),
                "snapshot": copy.deepcopy(acct.get("snapshot") or {}),
                "prev_snapshot": copy.deepcopy(acct.get("prev_snapshot") or {}),
                "theme": prefs.get("theme", "dark"),
            }
        return bundle

    def render_account_snapshot(self, uid, aid):
        bundle = self.get_snapshot_bundle(uid, aid)
        if not bundle:
            return None
        return monitor_snapshot.render_snapshot(bundle["account"], bundle["theme"])

    def render_snapshot_comparison(self, uid, aid):
        bundle = self.get_snapshot_bundle(uid, aid)
        if not bundle:
            return None
        prev = bundle["prev_snapshot"]
        curr = bundle["snapshot"]
        if not prev:
            return None
        return monitor_snapshot.render_compare(
            prev, curr, "Snapshot comparison", bundle["theme"], "PREVIOUS", "CURRENT"
        )

    def render_accounts_comparison(self, uid, aid1, aid2):
        info = self.compare_accounts(uid, aid1, aid2)
        if not info:
            return None
        with self._lock:
            prefs = user_prefs(self.state, uid)
        return monitor_snapshot.render_compare(
            info["first"], info["second"], "Account comparison", prefs.get("theme", "dark"),
            "@" + str(info["first_username"]), "@" + str(info["second_username"]),
        )

    # ------------------------------------------------------------------
    # Collections / templates
    # ------------------------------------------------------------------

    def collections(self, uid):
        with self._lock:
            return copy.deepcopy(user_record(self.state, uid).get("collections", {}))

    def create_collection(self, uid, name):
        name = short(name, 40)
        if len(name) < 2:
            return False, "Collection name is too short."
        with self._lock:
            rec = user_record(self.state, uid)
            cid = new_id("c")
            rec.setdefault("collections", {})[cid] = {
                "id": cid,
                "name": name,
                "accounts": [],
                "created_at": now_ts(),
            }
            self._save(remote=True)
            return True, "Collection created."

    def delete_collection(self, uid, cid):
        with self._lock:
            rec = user_record(self.state, uid)
            if cid in rec.get("collections", {}):
                rec["collections"].pop(cid, None)
                self._save(remote=True)
                return True, "Collection deleted."
            return False, "Collection not found."

    def add_to_collection(self, uid, cid, aid):
        with self._lock:
            rec = user_record(self.state, uid)
            coll = rec.get("collections", {}).get(cid)
            acct = self._owned_account_locked(uid, aid)
            if not coll or not acct:
                return False, "Collection or account not found."
            accounts = coll.setdefault("accounts", [])
            if aid not in accounts:
                accounts.append(aid)
                self._save(remote=True)
            return True, "Added to collection."

    def remove_from_collection(self, uid, cid, aid):
        with self._lock:
            rec = user_record(self.state, uid)
            coll = rec.get("collections", {}).get(cid)
            if not coll:
                return False, "Collection not found."
            accounts = coll.setdefault("accounts", [])
            if aid in accounts:
                accounts.remove(aid)
                self._save(remote=True)
            return True, "Removed from collection."

    def collection_accounts(self, uid, cid):
        with self._lock:
            rec = user_record(self.state, uid)
            coll = rec.get("collections", {}).get(cid)
            if not coll:
                return None, []
            out = []
            for aid in coll.get("accounts", []):
                acct = self._owned_account_locked(uid, aid)
                if acct:
                    out.append(acct)
            return copy.deepcopy(coll), out

    def templates(self, uid):
        with self._lock:
            return copy.deepcopy(user_record(self.state, uid).get("templates", {}))

    def create_template_from_account(self, uid, aid, name):
        name = short(name, 40)
        if len(name) < 2:
            return False, "Template name is too short."
        with self._lock:
            acct = self._owned_account_locked(uid, aid)
            if not acct:
                return False, "Account not found."
            rec = user_record(self.state, uid)
            tid = new_id("t")
            rec.setdefault("templates", {})[tid] = {
                "id": tid,
                "name": name,
                "intervals": copy.deepcopy(acct.get("intervals", DEFAULT_INTERVALS)),
                "notify": copy.deepcopy(acct.get("notify", default_notify_prefs())),
                "created_at": now_ts(),
            }
            self._save(remote=True)
            return True, "Template saved."

    def delete_template(self, uid, tid):
        with self._lock:
            rec = user_record(self.state, uid)
            if tid in rec.get("templates", {}):
                rec["templates"].pop(tid, None)
                self._save(remote=True)
                return True, "Template deleted."
            return False, "Template not found."

    def apply_template(self, uid, aid, tid):
        with self._lock:
            rec = user_record(self.state, uid)
            tpl = rec.get("templates", {}).get(tid)
            acct = self._owned_account_locked(uid, aid)
            if not tpl or not acct:
                return False, "Template or account not found."
            intervals = copy.deepcopy(tpl.get("intervals") or {})
            for cat in CATEGORY_KEYS:
                acct.setdefault("intervals", {})[cat] = clamp_interval(
                    intervals.get(cat, DEFAULT_INTERVALS[cat]), DEFAULT_INTERVALS[cat]
                )
            notify = acct.setdefault("notify", default_notify_prefs())
            tpl_notify = tpl.get("notify") or {}
            for key in ("enabled", "mode", "cooldown_seconds", "quiet_start", "quiet_end"):
                if key in tpl_notify:
                    notify[key] = copy.deepcopy(tpl_notify[key])
            if isinstance(tpl_notify.get("categories"), dict):
                cats = default_categories_notify()
                cats.update(tpl_notify["categories"])
                notify["categories"] = cats
            acct["category_last_checked"] = {}
            self._save(remote=True)
            return True, "Template applied."

    # ------------------------------------------------------------------
    # Admin / owner controls
    # ------------------------------------------------------------------

    def admin_overview(self):
        with self._lock:
            state = self.state
            now = now_ts()
            accounts = [a for a in state.get("accounts", {}).values() if isinstance(a, dict)]
            active_jobs = sum(
                1 for a in accounts
                if a.get("status") == "active"
                and owner_allowed(self.store, a.get("owner_id"))
            )
            uptime = max(0, now - int(state.get("service", {}).get("started_at", now) or now))
            usage = state.get("usage", {})
            today = time.strftime("%Y-%m-%d", time.gmtime(now))
            today_usage = (usage.get("by_day") or {}).get(today, {})
            mem_mb = None
            try:
                with open("/proc/self/status", "r", encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("VmRSS:"):
                            mem_mb = round(int(line.split()[1]) / 1024, 1)
                            break
            except Exception:
                pass
            ru = resource.getrusage(resource.RUSAGE_SELF)
            return {
                "accounts_total": len(accounts),
                "active_jobs": active_jobs,
                "in_flight": len(self._in_flight),
                "service": self.health(now),
                "uptime_seconds": uptime,
                "usage_total": dict(usage),
                "usage_today": today_usage,
                "memory_mb": mem_mb,
                "cpu_seconds": round(ru.ru_utime + ru.ru_stime, 2),
                "threads": threading.active_count(),
                "paused": bool(state.get("global", {}).get("paused")),
                "default_interval": state.get("global", {}).get("default_interval", 60),
                "default_user_limit": state.get("global", {}).get("default_user_limit", 3),
                "errors": list(state.get("errors", []))[-20:],
                "audit": list(state.get("audit", []))[-40:],
                "rate_limit_until": int(state.get("service", {}).get("rate_limit_until", 0) or 0),
            }

    def admin_set_paused(self, paused, admin_id):
        with self._lock:
            self.state["global"]["paused"] = bool(paused)
            audit_log(self.state, admin_id, "monitor_global_pause" if paused else "monitor_global_resume", "global monitoring pause toggled")
            self._save(remote=True)
            return True

    def admin_set_default_interval(self, seconds, admin_id):
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            return False, "Invalid interval."
        if seconds < MIN_INTERVAL:
            return False, f"Minimum interval is {MIN_INTERVAL} seconds."
        seconds = min(seconds, 7 * 24 * 3600)
        with self._lock:
            self.state["global"]["default_interval"] = seconds
            audit_log(self.state, admin_id, "monitor_default_interval", f"set to {seconds}s")
            self._save(remote=True)
            return True, "Default monitoring interval updated."

    def admin_set_default_limit(self, limit, admin_id):
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return False, "Invalid limit."
        if limit < 1 or limit > 100:
            return False, "Limit must be between 1 and 100."
        with self._lock:
            self.state["global"]["default_user_limit"] = limit
            audit_log(self.state, admin_id, "monitor_default_limit", f"set to {limit}")
            self._save(remote=True)
            return True, "Default user monitoring limit updated."

    def admin_set_user_limit(self, uid, limit, admin_id):
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return False, "Invalid limit."
        if limit < 0 or limit > 100:
            return False, "Limit must be between 0 and 100."
        with self._lock:
            rec = self.store.setdefault("users", {}).setdefault(str(uid), {})
            rec["monitor_limit"] = limit
            audit_log(self.state, admin_id, "monitor_user_limit", f"uid {uid} limit {limit}")
            self._save(remote=True)
            return True, "User monitoring limit updated."

    def admin_list_users(self):
        with self._lock:
            state = self.state
            now = now_ts()
            admins = {int(x) for x in self.store.get("admins", []) if str(x).isdigit()}
            rows = []
            for uid, rec in (self.store.get("users") or {}).items():
                if not str(uid).isdigit() or int(uid) in admins:
                    continue
                rec = rec if isinstance(rec, dict) else {}
                count = len([
                    a for a in state.get("accounts", {}).values()
                    if isinstance(a, dict) and str(a.get("owner_id")) == str(uid)
                ])
                rows.append(
                    {
                        "uid": str(uid),
                        "username": rec.get("username") or "",
                        "limit": user_monitor_limit(state, self.store, uid),
                        "explicit_limit": rec.get("monitor_limit"),
                        "accounts": count,
                        "active": int(rec.get("expires_at", 0) or 0) > now
                        and int(rec.get("uses_left", 0) or 0) > 0,
                        "expires": int(rec.get("expires_at", 0) or 0),
                    }
                )
            rows.sort(key=lambda r: (not r["active"], r["username"] or r["uid"]))
            return rows

    def recent_errors(self, limit=20):
        with self._lock:
            return list(self.state.get("errors", []))[-limit:][::-1]

    def recent_audit(self, limit=50):
        with self._lock:
            return list(self.state.get("audit", []))[-limit:][::-1]
