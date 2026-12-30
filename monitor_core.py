#!/usr/bin/env python3
"""Core constants, state helpers and validation for the monitoring module."""

import copy
import re
import secrets
import time
import urllib.parse

MIN_INTERVAL = 20
MAX_INTERVAL = 7 * 24 * 3600
DEFAULT_COOLDOWN = 60
MAX_HISTORY_PER_ACCOUNT = 240
MAX_ERROR_LOG = 100
MAX_AUDIT_LOG = 200
MAX_PENDING_NOTIFICATIONS = 120

CATEGORIES = [
    ("availability", "Account availability", 60),
    ("ban_unban", "Ban / unban status", 60),
    ("profile_pic", "Profile picture", 120),
    ("username", "Username", 300),
    ("display_name", "Display name", 120),
    ("biography", "Biography", 120),
    ("followers", "Followers", 300),
    ("following", "Following", 300),
    ("visibility", "Visibility", 120),
    ("verification", "Verification", 300),
    ("link", "Profile link", 300),
    ("public_info", "Public account info", 300),
    ("datasource", "Data source health", 60),
]
CATEGORY_KEYS = [c[0] for c in CATEGORIES]
CATEGORY_LABELS = {c[0]: c[1] for c in CATEGORIES}
DEFAULT_INTERVALS = {c[0]: int(c[2]) for c in CATEGORIES}

INTERVAL_OPTIONS = [
    (20, "20 seconds"),
    (30, "30 seconds"),
    (60, "1 minute"),
    (120, "2 minutes"),
    (300, "5 minutes"),
    (600, "10 minutes"),
    (900, "15 minutes"),
    (1800, "30 minutes"),
    (3600, "1 hour"),
]

EVENT_LABELS = {
    "availability_unavailable": "Account appeared unavailable",
    "availability_available": "Account became available again",
    "availability_inaccessible": "Profile became inaccessible",
    "availability_unresolved": "Username no longer resolves",
    "availability_info_unavailable": "Account information unavailable",
    "potential_suspension": "Potential account suspension",
    "confirmed_suspension": "Confirmed account suspension",
    "account_restored": "Account restoration detected",
    "suspension_notice_changed": "Suspension notice changed",
    "profile_picture": "Profile picture changed",
    "username": "Username changed",
    "display_name": "Display name changed",
    "biography": "Biography changed",
    "followers": "Follower count changed",
    "following": "Following count changed",
    "visibility": "Account visibility changed",
    "verification": "Verification status changed",
    "link": "Profile link changed",
    "public_info": "Public account information changed",
    "data_source_failure": "Monitoring data source failure",
    "data_source_recovered": "Monitoring data source recovered",
}

EVENT_TYPES = list(EVENT_LABELS.keys())

PRIORITY_RANK = {"high": 3, "medium": 2, "low": 1}


def default_categories_notify():
    return {key: True for key in CATEGORY_KEYS}


def default_notify_prefs():
    return {
        "enabled": True,
        "mode": "combined",
        "cooldown_seconds": DEFAULT_COOLDOWN,
        "quiet_start": None,
        "quiet_end": None,
        "categories": default_categories_notify(),
    }


def default_user_prefs():
    prefs = default_notify_prefs()
    prefs.update(
        {
            "theme": "dark",
            "daily_report": False,
            "weekly_report": False,
        }
    )
    return prefs


def default_monitor_state():
    return {
        "version": 1,
        "global": {
            "paused": False,
            "default_interval": 60,
            "default_user_limit": 3,
            "provider_min_interval": MIN_INTERVAL,
            "rate_limit_until": 0,
            "backoff_seconds": 0,
        },
        "accounts": {},
        "history": {},
        "users": {},
        "pending_notifications": {},
        "audit": [],
        "errors": [],
        "usage": {
            "requests_total": 0,
            "success": 0,
            "failures": 0,
            "rate_limited": 0,
            "last_request_at": 0,
            "last_success_at": 0,
            "by_day": {},
        },
        "service": {
            "started_at": 0,
            "last_tick": 0,
            "last_success": 0,
            "last_error": "",
            "last_error_at": 0,
            "status": "operational",
            "checks_total": 0,
            "checks_failed": 0,
            "rate_limit_until": 0,
            "consecutive_failures": 0,
        },
    }


def _as_int(value, default=0):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def normalize_state(state):
    """Merge persisted state with defaults without discarding unknown fields."""
    base = default_monitor_state()
    if not isinstance(state, dict):
        return base
    merged = copy.deepcopy(base)
    for key, value in state.items():
        if key not in merged:
            merged[key] = value
    for section in ("global", "usage", "service"):
        if isinstance(state.get(section), dict):
            merged[section].update(state[section])
    for key in ("accounts", "history", "users", "pending_notifications"):
        if isinstance(state.get(key), dict):
            merged[key] = state[key]
    for key in ("audit", "errors"):
        if isinstance(state.get(key), list):
            merged[key] = state[key]
    # Ensure collections / defaults exist.
    merged["global"]["default_interval"] = max(
        MIN_INTERVAL,
        _as_int(merged["global"].get("default_interval"), 60),
    )
    merged["global"]["default_user_limit"] = max(
        1, _as_int(merged["global"].get("default_user_limit"), 3)
    )
    merged["global"]["provider_min_interval"] = MIN_INTERVAL
    for uid, urec in list(merged["users"].items()):
        if not isinstance(urec, dict):
            merged["users"][uid] = {"prefs": default_user_prefs(), "collections": {}, "templates": {}}
            continue
        prefs = default_user_prefs()
        if isinstance(urec.get("prefs"), dict):
            prefs.update(urec["prefs"])
        cats = default_categories_notify()
        if isinstance(prefs.get("categories"), dict):
            cats.update(prefs["categories"])
        prefs["categories"] = cats
        prefs["mode"] = "individual" if prefs.get("mode") == "individual" else "combined"
        prefs["theme"] = "light" if prefs.get("theme") == "light" else "dark"
        prefs["cooldown_seconds"] = max(0, _as_int(prefs.get("cooldown_seconds"), DEFAULT_COOLDOWN))
        urec["prefs"] = prefs
        for sub in ("collections", "templates"):
            if not isinstance(urec.get(sub), dict):
                urec[sub] = {}
    for aid, arec in list(merged["accounts"].items()):
        if not isinstance(arec, dict):
            del merged["accounts"][aid]
            continue
        intervals = dict(DEFAULT_INTERVALS)
        if isinstance(arec.get("intervals"), dict):
            for cat in CATEGORY_KEYS:
                if cat in arec["intervals"]:
                    intervals[cat] = clamp_interval(arec["intervals"][cat], DEFAULT_INTERVALS[cat])
        arec["intervals"] = intervals
        notify = default_notify_prefs()
        if isinstance(arec.get("notify"), dict):
            notify.update(arec["notify"])
        cats = default_categories_notify()
        if isinstance(notify.get("categories"), dict):
            cats.update(notify["categories"])
        notify["categories"] = cats
        notify["mode"] = "individual" if notify.get("mode") == "individual" else "combined"
        notify["cooldown_seconds"] = max(0, _as_int(notify.get("cooldown_seconds"), DEFAULT_COOLDOWN))
        arec["notify"] = notify
        arec.setdefault("status", "active")
        if arec["status"] not in ("active", "paused", "stopped"):
            arec["status"] = "active"
        arec["category_last_checked"] = (
            arec.get("category_last_checked") if isinstance(arec.get("category_last_checked"), dict) else {}
        )
        arec["alert_state"] = (
            arec.get("alert_state") if isinstance(arec.get("alert_state"), dict) else {}
        )
        arec["collection_ids"] = (
            arec.get("collection_ids") if isinstance(arec.get("collection_ids"), list) else []
        )
        arec["total_checks"] = _as_int(arec.get("total_checks"), 0)
        arec["successful_checks"] = _as_int(arec.get("successful_checks"), 0)
        arec["added_at"] = _as_int(arec.get("added_at"), 0)
        arec["monitoring_started_at"] = _as_int(
            arec.get("monitoring_started_at"), arec["added_at"] or int(time.time())
        )
        arec["datasource_ok"] = bool(arec.get("datasource_ok", True))
    for aid, events in list(merged["history"].items()):
        if not isinstance(events, list):
            merged["history"][aid] = []
    return merged


def clamp_interval(value, default=DEFAULT_INTERVALS["availability"]):
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        seconds = int(default)
    return max(MIN_INTERVAL, min(MAX_INTERVAL, seconds))


def parse_interval_input(text):
    raw = str(text or "").strip().lower().replace(" ", "")
    if not raw:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)?", raw)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "s")[0]
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit)
    if mult is None:
        return None
    seconds = int(num * mult)
    if seconds < MIN_INTERVAL or seconds > MAX_INTERVAL:
        return None
    return seconds


def fmt_interval(seconds):
    seconds = max(0, _as_int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        mins = seconds / 60
        return f"{int(mins)}m" if mins == int(mins) else f"{mins:.1f}m"
    if seconds < 86400:
        hours = seconds / 3600
        return f"{int(hours)}h" if hours == int(hours) else f"{hours:.1f}h"
    days = seconds / 86400
    return f"{int(days)}d" if days == int(days) else f"{days:.1f}d"


def fmt_duration_seconds(seconds):
    seconds = max(0, _as_int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec}s" if sec else f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h" if hours else f"{days}d"


def sanitize_username(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    if "instagram.com/" in text:
        try:
            parsed = urllib.parse.urlparse(text if "://" in text else "https://" + text)
            path = parsed.path.strip("/")
            text = path.split("/")[0]
        except Exception:
            return ""
    text = text.strip().lstrip("@").strip("/")
    if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", text):
        return ""
    return text.lower()


def new_id(prefix="m"):
    return prefix + secrets.token_hex(4)


def now_ts():
    return int(time.time())


def is_quiet(prefs, now=None):
    start = prefs.get("quiet_start")
    end = prefs.get("quiet_end")
    if start is None or end is None:
        return False
    try:
        start = int(start) % 24
        end = int(end) % 24
    except (TypeError, ValueError):
        return False
    if start == end:
        return False
    hour = time.gmtime(now if now is not None else now_ts()).tm_hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def short(value, limit=180):
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def sanitize_error(value):
    text = short(value, 240)
    text = re.sub(r"sessionid=[^;\s]+", "sessionid=[hidden]", text, flags=re.I)
    text = re.sub(r"csrftoken=[^;\s]+", "csrftoken=[hidden]", text, flags=re.I)
    return text


def log_error(state, component, message, account_id=""):
    state.setdefault("errors", [])
    entry = {
        "t": now_ts(),
        "component": short(component, 40),
        "message": sanitize_error(message),
    }
    if account_id:
        entry["account_id"] = str(account_id)
    state["errors"].append(entry)
    del state["errors"][:-MAX_ERROR_LOG]
    svc = state.setdefault("service", {})
    svc["last_error"] = entry["message"]
    svc["last_error_at"] = entry["t"]


def audit_log(state, admin_id, action, detail=""):
    state.setdefault("audit", [])
    state["audit"].append(
        {
            "t": now_ts(),
            "admin_id": int(admin_id) if str(admin_id).isdigit() else str(admin_id),
            "action": short(action, 60),
            "detail": short(detail, 180),
        }
    )
    del state["audit"][:-MAX_AUDIT_LOG]


def account_owner_id(account):
    return str(account.get("owner_id", ""))


def user_record(state, uid):
    uid = str(uid)
    rec = state.setdefault("users", {}).setdefault(uid, {})
    if not isinstance(rec.get("prefs"), dict):
        rec["prefs"] = default_user_prefs()
    if not isinstance(rec.get("collections"), dict):
        rec["collections"] = {}
    if not isinstance(rec.get("templates"), dict):
        rec["templates"] = {}
    return rec


def user_prefs(state, uid):
    return user_record(state, uid)["prefs"]


def is_admin_id(store, uid):
    try:
        return int(uid) in {int(x) for x in store.get("admins", [])}
    except (TypeError, ValueError):
        return False


def owner_allowed(store, uid):
    """Invitation / admin access check for monitoring ownership."""
    if is_admin_id(store, uid):
        return True
    rec = (store.get("users") or {}).get(str(uid))
    if not isinstance(rec, dict):
        return False
    now = now_ts()
    expires = _as_int(rec.get("expires_at"), 0)
    if expires <= now:
        return False
    if _as_int(rec.get("uses_left"), 0) <= 0:
        return False
    return True


def user_monitor_limit(state, store, uid):
    if is_admin_id(store, uid):
        return 100
    rec = (store.get("users") or {}).get(str(uid))
    if isinstance(rec, dict) and rec.get("monitor_limit") is not None:
        try:
            return max(0, min(100, int(rec.get("monitor_limit"))))
        except (TypeError, ValueError):
            pass
    return max(1, _as_int(state.get("global", {}).get("default_user_limit"), 3))
