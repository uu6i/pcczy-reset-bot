#!/usr/bin/env python3
"""Telegram UI for the Account Monitoring System.""" 

import asyncio
import copy
import html
import io
import json
import logging
import re
import time
from datetime import datetime, timezone

import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.constants import ParseMode

import monitor_core as mc
import monitor_engine as me
import monitor_snapshot

log = logging.getLogger("ig_reset_bot.monitor_ui")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _b():
    import ig_reset_bot as b
    return b


def _eng():
    return _b().get_monitor()


def _esc(value):
    return html.escape(str(value), quote=False)


def _panel(title, rows=None, note=None):
    return _b().panel(title, rows, note)


def _fmt(ts):
    try:
        ts = int(ts or 0)
        if ts <= 0:
            return "-"
        return time.strftime("%d %b %Y, %H:%M UTC", time.gmtime(ts))
    except Exception:
        return "-"


def _fmt_short(ts):
    try:
        ts = int(ts or 0)
        if ts <= 0:
            return "-"
        return time.strftime("%d %b %H:%M", time.gmtime(ts))
    except Exception:
        return "-"


def _fmt_dur(seconds):
    return mc.fmt_duration_seconds(max(0, int(seconds or 0)))


def _user_label(user):
    return "@" + user.username if user.username else str(user.id)


def _can_access(user):
    b = _b()
    return b.is_admin(user) or bool(b.access_state(user).get("allowed"))


def _gen_ts():
    return mc.now_ts()


def get_account_copy(uid, aid):
    engine = _eng()
    with engine._lock:
        acct = engine._owned_account_locked(uid, aid, admin=False)
        return copy.deepcopy(acct) if isinstance(acct, dict) else None


def _account_list(uid):
    engine = _eng()
    with engine._lock:
        return copy.deepcopy(engine.list_accounts(uid, include_all=True))


def _set_state(context, kind, **extra):
    data = {"type": kind}
    data.update(extra)
    context.user_data["monitor_state"] = data


def _clear_state(context):
    context.user_data.pop("monitor_state", None)


def _clip(text, limit=3900):
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[: limit - 12] + "\n…"


def _event_label(ev):
    return mc.EVENT_LABELS.get(ev.get("event_type"), ev.get("field") or "Change")


def _availability_text(acct):
    snap = acct.get("snapshot") or {}
    av = snap.get("availability") or acct.get("availability") or "unknown"
    if av == "available":
        return "Available"
    if av == "unavailable":
        susp = snap.get("suspension")
        if susp == "confirmed":
            return "Unavailable / explicit suspension signal"
        return "Unavailable (unconfirmed)"
    return "Unknown"


def _status_text(acct):
    return str(acct.get("status", "active")).upper()


def _effective_refresh_text(engine, acct):
    intervals = acct.get("intervals") or {}
    values = [int(v) for v in intervals.values() if v]
    base = min(values) if values else int(engine.state.get("global", {}).get("default_interval", 60) or 60)
    if engine.state.get("global", {}).get("paused"):
        return f"Paused globally (configured minimum {mc.fmt_interval(base)})"
    now = mc.now_ts()
    rate_until = max(
        int(engine.state.get("global", {}).get("rate_limit_until", 0) or 0),
        int(engine.state.get("service", {}).get("rate_limit_until", 0) or 0),
    )
    if rate_until > now:
        return f"Throttled: backoff until {_fmt(rate_until)} (configured minimum {mc.fmt_interval(base)})"
    return f"~{mc.fmt_interval(base)} (scheduler polls every 2s; may be delayed by source limits)"


def _account_detail_text(uid, acct, note=None):
    engine = _eng()
    snap = acct.get("snapshot") or {}
    verified = snap.get("verified")
    v_obs = bool(snap.get("verified_observed")) or verified is not None
    verified_text = "Verified" if verified is True else ("Not verified" if verified is False and v_obs else "Not exposed")
    vis = snap.get("visibility") or "unknown"
    vis_text = {"public": "Public", "private": "Private"}.get(vis, "Not exposed / unknown")
    full_name = snap.get("full_name") or "(none)"
    bio = snap.get("biography")
    bio_text = mc.short(bio or "", 180) or "(empty)"
    rows = [
        ("ACCOUNT", "@" + str(acct.get("username", ""))),
        ("STATUS", _status_text(acct)),
        ("AVAILABILITY", _availability_text(acct)),
        ("VISIBILITY", vis_text),
        ("VERIFICATION", verified_text),
        ("DISPLAY NAME", mc.short(full_name, 60)),
        ("BIO", bio_text),
        ("FOLLOWERS", snap.get("followers") if snap.get("followers") is not None else "-"),
        ("FOLLOWING", snap.get("following") if snap.get("following") is not None else "-"),
        ("POSTS", snap.get("posts") if snap.get("posts") is not None else "-"),
        ("MONITORING SINCE", _fmt(acct.get("monitoring_started_at") or acct.get("added_at"))),
        ("MONITORING DURATION", _fmt_dur(mc.now_ts() - int(acct.get("monitoring_started_at") or acct.get("added_at") or mc.now_ts()))),
        ("LAST CHECK", _fmt(acct.get("last_check"))),
        ("LAST SUCCESS", _fmt(acct.get("last_success"))),
        ("LAST CHANGE", _fmt(acct.get("last_change_at"))),
        ("REFRESH", _effective_refresh_text(engine, acct)),
        ("DATA SOURCE", mc.short(snap.get("source") or "Instagram public profile page", 70)),
        ("CONFIDENCE", str(snap.get("confidence", "-")).upper()),
        ("CHECKS", f"{acct.get('total_checks', 0)} total / {acct.get('successful_checks', 0)} successful"),
        ("PROFILE LINK", snap.get("external_url") or "Not exposed by this source"),
        ("CATEGORY", snap.get("category") or "Not exposed by this source"),
        ("BUSINESS INFO", snap.get("business") or "Not exposed by this source"),
    ]
    if acct.get("last_error"):
        rows.append(("LAST ERROR", mc.short(acct.get("last_error"), 110)))
    if snap.get("availability_note"):
        rows.append(("NOTE", mc.short(snap.get("availability_note"), 180)))
    if snap.get("profile_updated_at"):
        rows.append(("PROFILE UPDATED", _fmt(snap.get("profile_updated_at"))))
    notes = []
    if note:
        notes.append(note)
    notes.append(
        "Unavailable profiles are not automatically treated as banned. Fields such as link, category, "
        "business info, or verification on private profiles are reported as not exposed when the authorized "
        "public source does not provide them."
    )
    return _panel("ACCOUNT MONITOR · @" + str(acct.get("username", "")), rows, "\n\n".join(notes))


def _account_keyboard(acct):
    aid = str(acct.get("id"))
    status = acct.get("status", "active")
    rows = [
        [
            InlineKeyboardButton("Refresh now", callback_data=f"mon:refresh:{aid}"),
            InlineKeyboardButton("Snapshot", callback_data=f"mon:snap:{aid}"),
        ],
        [
            InlineKeyboardButton("Snapshot compare", callback_data=f"mon:scomp:{aid}"),
            InlineKeyboardButton("Compare with", callback_data=f"mon:cmpsel:{aid}"),
        ],
        [
            InlineKeyboardButton("History", callback_data=f"mon:ahist:{aid}"),
            InlineKeyboardButton("Intervals", callback_data=f"mon:int:{aid}"),
        ],
        [
            InlineKeyboardButton("Notifications", callback_data=f"mon:anot:{aid}"),
            InlineKeyboardButton("Collections", callback_data=f"mon:acoll:{aid}"),
        ],
        [
            InlineKeyboardButton("Save template", callback_data=f"mon:tplsave:{aid}"),
            InlineKeyboardButton("Apply template", callback_data=f"mon:tplapply:{aid}"),
        ],
    ]
    if status == "active":
        rows.append([
            InlineKeyboardButton("Pause", callback_data=f"mon:act:{aid}:pause"),
            InlineKeyboardButton("Stop", callback_data=f"mon:act:{aid}:stop"),
        ])
    elif status == "paused":
        rows.append([
            InlineKeyboardButton("Resume", callback_data=f"mon:act:{aid}:resume"),
            InlineKeyboardButton("Stop", callback_data=f"mon:act:{aid}:stop"),
        ])
    else:
        rows.append([
            InlineKeyboardButton("Start", callback_data=f"mon:act:{aid}:start"),
            InlineKeyboardButton("Remove", callback_data=f"mon:rm:{aid}"),
        ])
    if status in ("active", "paused"):
        rows.append([InlineKeyboardButton("Remove account", callback_data=f"mon:rm:{aid}")])
    rows.append([InlineKeyboardButton("Back to accounts", callback_data="mon:list")])
    return InlineKeyboardMarkup(rows)


def _dashboard_text(user):
    engine = _eng()
    uid = str(user.id)
    accounts = _account_list(uid)
    now = mc.now_ts()
    active = sum(1 for a in accounts if a.get("status") == "active")
    paused = sum(1 for a in accounts if a.get("status") == "paused")
    stopped = sum(1 for a in accounts if a.get("status") == "stopped")
    issues = sum(
        1 for a in accounts
        if (a.get("snapshot") or {}).get("availability") == "unavailable"
        or not a.get("datasource_ok", True)
    )
    history = engine.history(uid, {})
    recent_24 = engine.history(uid, {"since_ts": now - 86400})
    last_success = max((int(a.get("last_success", 0) or 0) for a in accounts), default=0)
    health = engine.health(now)
    used, limit = engine.account_limit_info(uid, _b().is_admin(user))
    access = _b().access_state(user)
    if access.get("admin"):
        access_text = "ADMIN"
    elif access.get("allowed"):
        access_text = f"ACTIVE · {access.get('uses', 0)} credits · expires {_b().fmt_time(access.get('expires', 0))}"
    else:
        access_text = "INVITE REQUIRED"
    rows = [
        ("ACCESS", access_text),
        ("MONITORS", f"{used}/{limit} used"),
        ("ACTIVE", active),
        ("PAUSED / STOPPED", f"{paused} / {stopped}"),
        ("TOTAL CHANGES", len(history)),
        ("CHANGES 24H", len(recent_24)),
        ("AVAILABILITY ISSUES", issues),
        ("LAST SUCCESS", _fmt(last_success) if last_success else "Never"),
        ("SERVICE HEALTH", health.get("label", "Unknown")),
        ("THEME", str(monitor_core_prefs(uid).get("theme", "dark")).upper()),
    ]
    notes = []
    if history:
        lines = []
        for ev in history[:4]:
            lines.append(
                f"• @{_esc(ev.get('username', '-'))} · {_esc(_event_label(ev))} · {_esc(_fmt_short(ev.get('t')))}"
            )
        notes.append("<b>Recent changes</b>\n" + "\n".join(lines))
    else:
        notes.append("No profile changes detected yet. Add an account to start monitoring.")
    notes.append(
        "Source: authorized Instagram public profile page and public embed metadata. "
        "Unavailable is not assumed to be banned; explicit suspension is only reported when exposed."
    )
    return _panel("ACCOUNT MONITOR", rows, "\n\n".join(notes))


def monitor_core_prefs(uid):
    engine = _eng()
    with engine._lock:
        return copy.deepcopy(mc.user_prefs(engine.state, str(uid)))


def _dashboard_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Add account", callback_data="mon:add"),
                InlineKeyboardButton("My accounts", callback_data="mon:list"),
            ],
            [
                InlineKeyboardButton("Recent changes", callback_data="mon:chg"),
                InlineKeyboardButton("Availability issues", callback_data="mon:issues"),
            ],
            [
                InlineKeyboardButton("Timeline", callback_data="mon:timeline"),
                InlineKeyboardButton("History & export", callback_data="mon:hist"),
            ],
            [
                InlineKeyboardButton("Collections", callback_data="mon:coll"),
                InlineKeyboardButton("Templates", callback_data="mon:tpl"),
            ],
            [
                InlineKeyboardButton("Reports", callback_data="mon:rep"),
                InlineKeyboardButton("Compare accounts", callback_data="mon:cmp"),
            ],
            [
                InlineKeyboardButton("Notifications", callback_data="mon:notify"),
                InlineKeyboardButton("Preferences", callback_data="mon:prefs"),
            ],
            [
                InlineKeyboardButton("Service health", callback_data="mon:health"),
                InlineKeyboardButton("Home", callback_data="home"),
            ],
        ]
    )


# ---------------------------------------------------------------------------
# Screen builders
# ---------------------------------------------------------------------------


def _add_prompt_text():
    return _panel(
        "ADD ACCOUNT",
        [("INPUT", "Instagram username or profile URL"), ("LIMIT", "Per-user monitoring limit applies")],
        "Send the username you want to monitor. The bot fetches one initial public snapshot before adding it.",
    )


def _accounts_text(uid):
    accounts = _account_list(uid)
    used, limit = _eng().account_limit_info(uid, False)
    if not accounts:
        return _panel("MY ACCOUNTS", [("MONITORS", f"0/{limit}")], "No accounts monitored yet. Use Add account.")
    lines = ["ACCOUNT          STATUS     AVAILABILITY"]
    for acct in accounts[:14]:
        uname = ("@" + str(acct.get("username", "")))[:16]
        status = _status_text(acct)[:10]
        av = _availability_text(acct)
        av = "Available" if av == "Available" else ("Unavailable" if "Unavailable" in av else av)
        lines.append(f"{uname:<16} {status:<10} {av[:18]}")
    rows = [("MONITORS", f"{len(accounts)}/{limit}"), ("ACTIVE", sum(1 for a in accounts if a.get("status") == "active"))]
    return _panel("MY ACCOUNTS", rows, "<pre>" + _esc("\n".join(lines)) + "</pre>")


def _accounts_keyboard(uid):
    accounts = _account_list(uid)
    rows = []
    for acct in accounts[:18]:
        aid = str(acct.get("id"))
        label = f"@{acct.get('username')} · {_status_text(acct)}"
        if len(label) > 48:
            label = label[:47] + "…"
        rows.append([InlineKeyboardButton(label, callback_data=f"mon:acc:{aid}")])
    rows.append(
        [
            InlineKeyboardButton("Add account", callback_data="mon:add"),
            InlineKeyboardButton("Back", callback_data="mon:home"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _recent_changes_text(uid):
    events = _eng().history(uid, {})[:16]
    if not events:
        return _panel("RECENT CHANGES", None, "No changes have been detected yet.")
    lines = []
    for ev in events:
        lines.append(
            f"@{ev.get('username', '-')} · {_event_label(ev)}\n"
            f"  {mc.short(ev.get('prev', '-'), 60)} → {mc.short(ev.get('new', '-'), 60)}\n"
            f"  {_fmt_short(ev.get('t'))} · {ev.get('category', '-')} · confidence {ev.get('confidence', '-')} · "
            f"{'confirmed' if ev.get('confirmed') else 'unconfirmed'}"
        )
    return _panel("RECENT CHANGES", [("SHOWN", len(events))], "<pre>" + _esc(_clip("\n".join(lines), 3200)) + "</pre>")


def _issues_text(uid):
    accounts = _account_list(uid)
    bad = [
        a for a in accounts
        if (a.get("snapshot") or {}).get("availability") == "unavailable"
        or not a.get("datasource_ok", True)
    ]
    if not bad:
        return _panel("AVAILABILITY ISSUES", [("ISSUES", 0)], "No current availability or data-source issues.")
    lines = []
    for a in bad[:12]:
        lines.append(
            f"@{a.get('username')} · {_availability_text(a)} · source {'ok' if a.get('datasource_ok', True) else 'failing'}"
        )
    return _panel(
        "AVAILABILITY ISSUES",
        [("ISSUES", len(bad))],
        "<pre>" + _esc("\n".join(lines)) + "</pre>\n\nUnavailable profiles are not automatically confirmed bans.",
    )


def _interval_category_text(acct, cat):
    intervals = acct.get("intervals") or {}
    seconds = int(intervals.get(cat, mc.DEFAULT_INTERVALS[cat]) or mc.DEFAULT_INTERVALS[cat])
    return _panel(
        "CATEGORY INTERVAL · " + mc.CATEGORY_LABELS.get(cat, cat),
        [
            ("ACCOUNT", "@" + str(acct.get("username"))),
            ("CURRENT", mc.fmt_interval(seconds)),
            ("MINIMUM", f"{mc.MIN_INTERVAL} seconds"),
            ("EFFECTIVE REFRESH", _effective_refresh_text(_eng(), acct)),
        ],
        "Choose a preset or send a custom interval (for example 45s, 5m, 2h). Minimum 20 seconds; "
        "Instagram limits may delay actual refresh.",
    )


def _interval_category_keyboard(aid, cat):
    rows = []
    opts = mc.INTERVAL_OPTIONS
    for i in range(0, len(opts), 3):
        chunk = opts[i : i + 3]
        rows.append([
            InlineKeyboardButton(label, callback_data=f"mon:intset:{aid}:{cat}:{sec}")
            for sec, label in chunk
        ])
    rows.append(
        [
            InlineKeyboardButton("Custom interval", callback_data=f"mon:intcustom:{aid}:{cat}"),
            InlineKeyboardButton("Back", callback_data=f"mon:int:{aid}"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _interval_overview_text(acct):
    intervals = acct.get("intervals") or {}
    rows = []
    for cat, label in [(c[0], c[1]) for c in mc.CATEGORIES]:
        rows.append((label, mc.fmt_interval(int(intervals.get(cat, mc.DEFAULT_INTERVALS[cat]) or 0))))
    note = (
        "Effective refresh: " + _effective_refresh_text(_eng(), acct) + "\n"
        "Each category stores its own interval. The account is refreshed when any category is due. "
        "Minimum interval is 20 seconds."
    )
    return _panel("MONITORING INTERVALS · @" + str(acct.get("username")), rows, note)


def _interval_overview_keyboard(aid):
    rows = []
    cats = [(c[0], c[1]) for c in mc.CATEGORIES]
    for i in range(0, len(cats), 2):
        chunk = cats[i : i + 2]
        rows.append([
            InlineKeyboardButton(label, callback_data=f"mon:intc:{aid}:{key}")
            for key, label in chunk
        ])
    rows.append(
        [
            InlineKeyboardButton("Set all categories", callback_data=f"mon:intall:{aid}"),
            InlineKeyboardButton("Back", callback_data=f"mon:acc:{aid}"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _interval_all_keyboard(aid):
    rows = []
    opts = mc.INTERVAL_OPTIONS
    for i in range(0, len(opts), 3):
        chunk = opts[i : i + 3]
        rows.append([
            InlineKeyboardButton(label, callback_data=f"mon:intallset:{aid}:{sec}")
            for sec, label in chunk
        ])
    rows.append([InlineKeyboardButton("Back", callback_data=f"mon:int:{aid}")])
    return InlineKeyboardMarkup(rows)


def _notify_text(account=None, uid=None, prefix="ACCOUNT"):
    engine = _eng()
    with engine._lock:
        if account is not None:
            notify = copy.deepcopy(mc.default_notify_prefs())
            if isinstance(account.get("notify"), dict):
                notify.update(account["notify"])
            cats = mc.default_categories_notify()
            if isinstance(notify.get("categories"), dict):
                cats.update(notify["categories"])
            notify["categories"] = cats
            owner_uid = str(account.get("owner_id", ""))
            title = "ACCOUNT NOTIFICATIONS · @" + str(account.get("username"))
        else:
            prefs = mc.user_prefs(engine.state, str(uid))
            notify = copy.deepcopy(mc.default_notify_prefs())
            notify.update({k: prefs.get(k) for k in notify if k in prefs})
            cats = mc.default_categories_notify()
            if isinstance(prefs.get("categories"), dict):
                cats.update(prefs["categories"])
            notify["categories"] = cats
            owner_uid = str(uid)
            title = "NOTIFICATION PREFERENCES (ALL ACCOUNTS)"
    qs = notify.get("quiet_start")
    qe = notify.get("quiet_end")
    quiet_text = "Off" if qs is None or qe is None else f"{int(qs):02d}:00–{int(qe):02d}:00 UTC"
    enabled_cats = sum(1 for v in notify["categories"].values() if v)
    rows = [
        ("ENABLED", "YES" if notify.get("enabled") else "NO"),
        ("MODE", str(notify.get("mode", "combined")).upper()),
        ("COOLDOWN", f"{int(notify.get('cooldown_seconds', 60) or 0)}s"),
        ("QUIET HOURS", quiet_text),
        ("CATEGORIES ON", f"{enabled_cats}/{len(mc.CATEGORY_KEYS)}"),
        ("SNAPSHOTS", "Attached for relevant changes and profile picture changes"),
        ("DUPLICATES", "Suppressed with per-category cooldowns"),
    ]
    if account is not None:
        note = "These settings apply to this account. Changing user-level notifications updates all owned accounts."
    else:
        note = "These preferences apply to all of your monitored accounts."
    return _panel(title, rows, note)


def _notify_keyboard(account=None):
    if account is not None:
        aid = str(account.get("id"))
        base = f"mon:anot:{aid}"
    else:
        aid = None
        base = "mon:un"
    rows = [
        [
            InlineKeyboardButton("Toggle on/off", callback_data=base + ":en"),
            InlineKeyboardButton("Mode", callback_data=base + ":mode"),
        ],
        [
            InlineKeyboardButton("Cycle cooldown", callback_data=base + ":cd"),
            InlineKeyboardButton("Quiet hours", callback_data=base + ":quiet"),
        ],
        [InlineKeyboardButton("Categories", callback_data=base + ":cats")],
    ]
    if account is not None:
        rows.append([InlineKeyboardButton("Reset from user defaults", callback_data=base + ":reset")])
        rows.append([InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")])
    else:
        rows.append([InlineKeyboardButton("Back", callback_data="mon:home")])
    return InlineKeyboardMarkup(rows)


def _categories_keyboard(account=None, uid=None):
    if account is not None:
        aid = str(account.get("id"))
        prefix = f"mon:acat:{aid}:"
        notify = account.get("notify") or {}
        back = f"mon:anot:{aid}"
    else:
        prefix = "mon:ucat:"
        notify = {"categories": monitor_core_prefs(uid).get("categories") or {}}
        back = "mon:notify"
    cats = notify.get("categories") or {}
    rows = []
    cat_list = [(c[0], c[1]) for c in mc.CATEGORIES]
    for i in range(0, len(cat_list), 2):
        row = []
        for key, label in cat_list[i : i + 2]:
            mark = "ON" if cats.get(key, True) else "OFF"
            row.append(InlineKeyboardButton(f"{label[:22]} · {mark}", callback_data=prefix + key))
        rows.append(row)
    rows.append([InlineKeyboardButton("Back", callback_data=back)])
    return InlineKeyboardMarkup(rows)


def _categories_text(account=None, uid=None):
    if account is not None:
        title = "NOTIFICATION CATEGORIES · @" + str(account.get("username"))
        notify = account.get("notify") or {}
        cats = notify.get("categories") or {}
    else:
        title = "NOTIFICATION CATEGORIES"
        cats = monitor_core_prefs(uid).get("categories") or {}
    lines = [
        f"{label}: {'ON' if cats.get(key, True) else 'OFF'}"
        for key, label in [(c[0], c[1]) for c in mc.CATEGORIES]
    ]
    return _panel(title, None, "<pre>" + _esc("\n".join(lines)) + "</pre>")


def _prefs_text(uid):
    prefs = monitor_core_prefs(uid)
    rows = [
        ("THEME", str(prefs.get("theme", "dark")).upper()),
        ("AUTO DAILY REPORT", "ON" if prefs.get("daily_report") else "OFF"),
        ("AUTO WEEKLY REPORT", "ON" if prefs.get("weekly_report") else "OFF"),
        ("NOTIFY MODE", str(prefs.get("mode", "combined")).upper()),
    ]
    note = (
        "Theme applies to generated snapshot cards and comparisons.\n"
        "<b>Authorized source limits</b>\n"
        "Public profile pages expose name, bio, counts, picture and profile metadata. The public embed adds "
        "verification and visibility where available. External links, business/creator category info, and "
        "verification on private profiles are not exposed by this source and are shown as Not exposed rather "
        "than fabricated."
    )
    return _panel("MONITOR PREFERENCES", rows, note)


def _prefs_keyboard(uid):
    prefs = monitor_core_prefs(uid)
    theme = prefs.get("theme", "dark")
    next_theme = "light" if theme == "dark" else "dark"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"Theme: {theme.title()} → {next_theme.title()}", callback_data=f"mon:theme:{next_theme}"),
            ],
            [
                InlineKeyboardButton(
                    f"Auto daily: {'ON' if prefs.get('daily_report') else 'OFF'}",
                    callback_data="mon:rpt:day",
                ),
                InlineKeyboardButton(
                    f"Auto weekly: {'ON' if prefs.get('weekly_report') else 'OFF'}",
                    callback_data="mon:rpt:week",
                ),
            ],
            [
                InlineKeyboardButton("Notifications", callback_data="mon:notify"),
                InlineKeyboardButton("Reports", callback_data="mon:rep"),
            ],
            [InlineKeyboardButton("Back", callback_data="mon:home")],
        ]
    )


def _compare_text(left, right, left_label, right_label):
    rows_l = monitor_snapshot._compare_rows(left or {})
    rows_r = monitor_snapshot._compare_rows(right or {})
    lines = [f"{'FIELD':<14} {left_label[:14]:<16} {right_label[:16]}"]
    for i in range(len(rows_l)):
        a = str(rows_l[i][1])
        b = str(rows_r[i][1])
        mark = "*" if a != b else " "
        lines.append(f"{rows_l[i][0][:14]:<14} {a[:15]:<16} {b[:16]} {mark}")
    return "<pre>" + _esc(_clip("\n".join(lines), 3400)) + "</pre>\n* changed between sides"


def _snapshot_summary(snapshot):
    snap = snapshot or {}
    return _panel(
        "SNAPSHOT COMPARISON",
        None,
        _compare_text(snap.get("prev", {}), snap.get("current", {}), "PREVIOUS", "CURRENT"),
    )


def _history_filters(uid, context):
    engine = _eng()
    raw = context.user_data.get("mon_hist_filter") or {}
    now = mc.now_ts()
    since_key = raw.get("since_key", "all")
    filters = {}
    date_label = "All time"
    if since_key in ("24h", "7d", "30d"):
        delta = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}[since_key]
        filters["since_ts"] = now - delta
        date_label = {"24h": "Last 24 hours", "7d": "Last 7 days", "30d": "Last 30 days"}[since_key]
    elif since_key == "custom":
        filters["since_ts"] = int(raw.get("since_ts", 0) or 0)
        filters["until_ts"] = int(raw.get("until_ts", 0) or 0)
        date_label = raw.get("label") or "Custom date"
    if raw.get("category"):
        filters["category"] = raw["category"]
    if raw.get("event_type"):
        filters["event_type"] = raw["event_type"]
    if raw.get("account_id"):
        filters["account_id"] = raw["account_id"]
    label_parts = [f"Date: {date_label}"]
    if raw.get("category"):
        label_parts.append("Category: " + mc.CATEGORY_LABELS.get(raw["category"], raw["category"]))
    if raw.get("event_type"):
        label_parts.append("Event: " + mc.EVENT_LABELS.get(raw["event_type"], raw["event_type"]))
    if raw.get("account_id"):
        acct = get_account_copy(uid, raw["account_id"])
        label_parts.append("Account: @" + (str(acct.get("username")) if acct else raw["account_id"]))
    return filters, " · ".join(label_parts)


def _history_menu_text(uid, context):
    engine = _eng()
    filters, label = _history_filters(uid, context)
    events = engine.history(uid, filters)
    return _panel(
        "CHANGE HISTORY & EXPORT",
        [
            ("FILTERS", label),
            ("MATCHING EVENTS", len(events)),
            ("TOTAL EVENTS", len(engine.history(uid, {}))),
        ],
        "Use filters for date, category, account and event type. Export uses the active filters.",
    )


def _history_menu_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("View results", callback_data="mon:hlist:0"),
                InlineKeyboardButton("Date filter", callback_data="mon:hdate"),
            ],
            [
                InlineKeyboardButton("Category", callback_data="mon:hcat"),
                InlineKeyboardButton("Account", callback_data="mon:hacc"),
            ],
            [
                InlineKeyboardButton("Event type", callback_data="mon:hev"),
                InlineKeyboardButton("Clear filters", callback_data="mon:hclear"),
            ],
            [
                InlineKeyboardButton("Export JSON", callback_data="mon:hexp:json"),
                InlineKeyboardButton("Export CSV", callback_data="mon:hexp:csv"),
            ],
            [InlineKeyboardButton("Back to monitor", callback_data="mon:home")],
        ]
    )


def _history_list_text(uid, context, page):
    engine = _eng()
    filters, label = _history_filters(uid, context)
    events = engine.history(uid, filters)
    pages = max(1, (len(events) + 5) // 6)
    page = max(0, min(page, pages - 1))
    chunk = events[page * 6 : page * 6 + 6]
    if not chunk:
        return _panel("CHANGE HISTORY", [("FILTERS", label), ("EVENTS", 0)], "No events match the active filters."), page, pages
    lines = []
    for ev in chunk:
        lines.append(
            f"@{ev.get('username', '-')} · {_event_label(ev)}\n"
            f"  {mc.short(ev.get('prev', '-'), 54)} → {mc.short(ev.get('new', '-'), 54)}\n"
            f"  {_fmt_short(ev.get('t'))} · {ev.get('category', '-')} · {ev.get('confidence', '-')} · "
            f"{'confirmed' if ev.get('confirmed') else 'unconfirmed'} · {mc.short(ev.get('source', '-'), 40)}"
        )
    return (
        _panel(
            "CHANGE HISTORY",
            [("FILTERS", label), ("PAGE", f"{page + 1}/{pages}"), ("TOTAL", len(events))],
            "<pre>" + _esc(_clip("\n".join(lines), 3300)) + "</pre>",
        ),
        page,
        pages,
    )


def _history_list_keyboard(page, pages):
    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("Prev", callback_data=f"mon:hlist:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("Next", callback_data=f"mon:hlist:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("Filters & export", callback_data="mon:hist")])
    return InlineKeyboardMarkup(rows)


def _timeline_text(uid):
    events = _eng().timeline(uid, 30)
    if not events:
        return _panel("CHANGE TIMELINE", None, "No events in the timeline yet.")
    lines = []
    for ev in events:
        lines.append(
            f"{_fmt_short(ev.get('t'))} · @{ev.get('username', '-')} · {_event_label(ev)}: "
            f"{mc.short(ev.get('prev', '-'), 34)} → {mc.short(ev.get('new', '-'), 34)}"
        )
    return _panel(
        "CHANGE TIMELINE",
        [("EVENTS", len(events))],
        "<pre>" + _esc(_clip("\n".join(lines), 3400)) + "</pre>\nOldest to newest.",
    )


def _collections_text(uid):
    engine = _eng()
    colls = engine.collections(uid)
    if not colls:
        return _panel("COLLECTIONS", [("COLLECTIONS", 0)], "No collections yet. Create one to group accounts.")
    lines = []
    for cid, coll in sorted(colls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True):
        lines.append(f"{coll.get('name', 'Unnamed')[:32]:<33} {len(coll.get('accounts', []))} account(s)")
    return _panel("COLLECTIONS", [("COLLECTIONS", len(colls))], "<pre>" + _esc("\n".join(lines)) + "</pre>")


def _collections_keyboard(uid):
    engine = _eng()
    colls = engine.collections(uid)
    rows = []
    for cid, coll in sorted(colls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True)[:14]:
        label = f"{coll.get('name', 'Collection')[:30]} · {len(coll.get('accounts', []))}"
        rows.append([InlineKeyboardButton(label, callback_data=f"mon:collv:{cid}")])
    rows.append(
        [
            InlineKeyboardButton("New collection", callback_data="mon:collnew"),
            InlineKeyboardButton("Back", callback_data="mon:home"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _collection_view_text(coll, accounts):
    if not accounts:
        return _panel("COLLECTION · " + str(coll.get("name", "")), [("ACCOUNTS", 0)], "No accounts in this collection yet. Add them from an account's Collections menu.")
    lines = []
    for acct in accounts[:14]:
        lines.append(
            f"@{acct.get('username')} · {_status_text(acct)} · {_availability_text(acct)}"
        )
    return _panel("COLLECTION · " + str(coll.get("name", "")), [("ACCOUNTS", len(accounts))], "<pre>" + _esc("\n".join(lines)) + "</pre>")


def _collection_view_keyboard(cid, accounts):
    rows = []
    for acct in accounts[:10]:
        aid = str(acct.get("id"))
        rows.append(
            [
                InlineKeyboardButton(f"Open @{str(acct.get('username'))[:20]}", callback_data=f"mon:acc:{aid}"),
                InlineKeyboardButton("Remove", callback_data=f"mon:collrm:{cid}:{aid}"),
            ]
        )
    rows.append([InlineKeyboardButton("Delete collection", callback_data=f"mon:colldel:{cid}")])
    rows.append([InlineKeyboardButton("Back to collections", callback_data="mon:coll")])
    return InlineKeyboardMarkup(rows)


def _collections_for_account_keyboard(uid, aid):
    colls = _eng().collections(uid)
    rows = []
    for cid, coll in sorted(colls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True)[:14]:
        inside = aid in (coll.get("accounts") or [])
        mark = "Remove from" if inside else "Add to"
        label = f"{mark} {coll.get('name', 'Collection')[:26]}"
        rows.append([InlineKeyboardButton(label, callback_data=f"mon:colltoggle:{cid}:{aid}")])
    rows.append([InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")])
    return InlineKeyboardMarkup(rows)


def _templates_text(uid):
    tpls = _eng().templates(uid)
    if not tpls:
        return _panel("MONITORING TEMPLATES", [("TEMPLATES", 0)], "No templates yet. Open an account and use Save template.")
    lines = []
    for tid, tpl in sorted(tpls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True):
        intervals = tpl.get("intervals") or {}
        min_int = min((int(v) for v in intervals.values() if v), default=60)
        lines.append(f"{tpl.get('name', 'Template')[:32]:<33} min {mc.fmt_interval(min_int)}")
    return _panel("MONITORING TEMPLATES", [("TEMPLATES", len(tpls))], "<pre>" + _esc("\n".join(lines)) + "</pre>")


def _templates_keyboard(uid):
    tpls = _eng().templates(uid)
    rows = []
    for tid, tpl in sorted(tpls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True)[:14]:
        rows.append([InlineKeyboardButton(tpl.get("name", "Template")[:32], callback_data=f"mon:tplv:{tid}")])
    rows.append([InlineKeyboardButton("Back", callback_data="mon:home")])
    return InlineKeyboardMarkup(rows)


def _template_detail_text(tpl):
    intervals = tpl.get("intervals") or {}
    rows = [
        (mc.CATEGORY_LABELS.get(cat, cat), mc.fmt_interval(int(intervals.get(cat, mc.DEFAULT_INTERVALS[cat]) or 0)))
        for cat in mc.CATEGORY_KEYS
    ]
    notify = tpl.get("notify") or {}
    note = f"Notifications: {'enabled' if notify.get('enabled', True) else 'disabled'} · mode {notify.get('mode', 'combined')} · cooldown {int(notify.get('cooldown_seconds', 60) or 0)}s"
    return _panel("TEMPLATE · " + str(tpl.get("name", "")), rows, note)


def _templates_picker_keyboard(uid, aid):
    tpls = _eng().templates(uid)
    rows = []
    for tid, tpl in sorted(tpls.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True)[:14]:
        rows.append([InlineKeyboardButton(tpl.get("name", "Template")[:32], callback_data=f"mon:tplapply2:{aid}:{tid}")])
    rows.append([InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")])
    return InlineKeyboardMarkup(rows)


def _reports_text(uid):
    prefs = monitor_core_prefs(uid)
    rows = [
        ("AUTO DAILY", "ON" if prefs.get("daily_report") else "OFF"),
        ("AUTO WEEKLY", "ON" if prefs.get("weekly_report") else "OFF"),
    ]
    return _panel(
        "MONITORING REPORTS",
        rows,
        "Generate a report now or enable automatic delivery. Automatic reports respect quiet hours and "
        "are sent while the service is running.",
    )


def _reports_keyboard(uid):
    prefs = monitor_core_prefs(uid)
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Daily report now", callback_data="mon:rep:day"),
                InlineKeyboardButton("Weekly report now", callback_data="mon:rep:week"),
            ],
            [
                InlineKeyboardButton(f"Auto daily: {'ON' if prefs.get('daily_report') else 'OFF'}", callback_data="mon:rpt:day"),
                InlineKeyboardButton(f"Auto weekly: {'ON' if prefs.get('weekly_report') else 'OFF'}", callback_data="mon:rpt:week"),
            ],
            [InlineKeyboardButton("Back", callback_data="mon:home")],
        ]
    )


def _health_text():
    engine = _eng()
    overview = engine.admin_overview()
    svc = engine.state.get("service", {})
    usage = engine.state.get("usage", {})
    today = time.strftime("%Y-%m-%d", time.gmtime(mc.now_ts()))
    today_usage = (usage.get("by_day") or {}).get(today, {})
    rate_until = int(overview.get("rate_limit_until", 0) or 0)
    rows = [
        ("SERVICE", overview["service"].get("label", "Unknown")),
        ("DETAIL", overview["service"].get("detail", "-")),
        ("PAUSED", "YES" if overview.get("paused") else "NO"),
        ("LAST TICK", _fmt(svc.get("last_tick"))),
        ("LAST SUCCESS", _fmt(svc.get("last_success"))),
        ("CHECKS", f"{svc.get('checks_total', 0)} total / {svc.get('checks_failed', 0)} failed"),
        ("REQUESTS TOTAL", usage.get("requests_total", 0)),
        ("REQUESTS TODAY", today_usage.get("requests", 0)),
        ("SUCCESS / FAILURES", f"{usage.get('success', 0)} / {usage.get('failures', 0)}"),
        ("RATE LIMITED", usage.get("rate_limited", 0)),
        ("UPSTREAM BACKOFF", _fmt(rate_until) if rate_until > mc.now_ts() else "None"),
        ("UPTIME", _fmt_dur(overview.get("uptime_seconds", 0))),
    ]
    if svc.get("last_error"):
        rows.append(("LAST ERROR", mc.short(svc.get("last_error"), 110)))
    note = (
        "Monitoring uses the authorized logged-in Instagram session to read public profile pages and public "
        "embed metadata. Private account-control APIs are not used. Requests may be throttled by Instagram; "
        "the effective refresh interval is shown on account and interval screens."
    )
    return _panel("SERVICE HEALTH", rows, note)


def _admin_overview_text(user):
    engine = _eng()
    b = _b()
    overview = engine.admin_overview()
    total_users = len(b.visible_users())
    active_users = b.count_active_users()
    paused = overview.get("paused")
    rows = [
        ("OWNER", _user_label(user)),
        ("AUTHORIZED USERS", f"{active_users} active / {total_users} total"),
        ("MONITORED ACCOUNTS", overview.get("accounts_total", 0)),
        ("ACTIVE MONITORING JOBS", overview.get("active_jobs", 0)),
        ("IN-FLIGHT CHECKS", overview.get("in_flight", 0)),
        ("SERVICE", overview["service"].get("label", "Unknown")),
        ("GLOBAL PAUSE", "PAUSED" if paused else "RUNNING"),
        ("DEFAULT INTERVAL", mc.fmt_interval(overview.get("default_interval", 60))),
        ("DEFAULT USER LIMIT", overview.get("default_user_limit", 3)),
        ("REQUESTS TOTAL", overview["usage_total"].get("requests_total", 0)),
        ("SERVICE HEALTH", overview["service"].get("detail", "-")),
        ("LAST SUCCESS", _fmt(engine.state.get("service", {}).get("last_success"))),
        ("MEMORY", f"{overview.get('memory_mb', '-')} MB" if overview.get("memory_mb") is not None else "-"),
        ("CPU TIME", f"{overview.get('cpu_seconds', 0)}s"),
        ("THREADS", overview.get("threads", 0)),
        ("UPTIME", _fmt_dur(overview.get("uptime_seconds", 0))),
    ]
    note = "Admin panel shows operational state only. Cookie values, session tokens and private user data are never displayed here."
    return _panel("MONITOR ADMIN", rows, note)


def _admin_overview_keyboard():
    engine = _eng()
    paused = bool(engine.state.get("global", {}).get("paused"))
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Resume monitoring" if paused else "Pause monitoring", callback_data="mona:togglepause"),
            ],
            [
                InlineKeyboardButton("Default interval", callback_data="mona:dint"),
                InlineKeyboardButton("Default limit", callback_data="mona:dlimit"),
            ],
            [
                InlineKeyboardButton("Users & limits", callback_data="mona:users:0"),
                InlineKeyboardButton("Active jobs", callback_data="mona:jobs"),
            ],
            [
                InlineKeyboardButton("Errors", callback_data="mona:errors"),
                InlineKeyboardButton("Audit log", callback_data="mona:audit"),
            ],
            [
                InlineKeyboardButton("API usage", callback_data="mona:usage"),
                InlineKeyboardButton("Service health", callback_data="mona:service"),
            ],
            [
                InlineKeyboardButton("Refresh", callback_data="mona:home"),
                InlineKeyboardButton("Back admin", callback_data="admin"),
            ],
        ]
    )


def _admin_default_interval_text():
    engine = _eng()
    return _panel(
        "DEFAULT INTERVAL",
        [("CURRENT", mc.fmt_interval(engine.state.get("global", {}).get("default_interval", 60))), ("MINIMUM", "20 seconds")],
        "Applies to newly added accounts and as a reference for all categories.",
    )


def _admin_default_interval_keyboard():
    rows = []
    opts = [o for o in mc.INTERVAL_OPTIONS]
    for i in range(0, len(opts), 3):
        chunk = opts[i : i + 3]
        rows.append([InlineKeyboardButton(label, callback_data=f"mona:dint:{sec}") for sec, label in chunk])
    rows.append(
        [
            InlineKeyboardButton("Custom", callback_data="mona:dintc"),
            InlineKeyboardButton("Back", callback_data="mona:home"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _admin_default_limit_text():
    engine = _eng()
    return _panel(
        "DEFAULT USER MONITORING LIMIT",
        [("CURRENT", engine.state.get("global", {}).get("default_user_limit", 3))],
        "Maximum monitored accounts per invited user unless a per-user limit is set.",
    )


def _admin_default_limit_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("1", callback_data="mona:dlimit:1"),
                InlineKeyboardButton("3", callback_data="mona:dlimit:3"),
                InlineKeyboardButton("5", callback_data="mona:dlimit:5"),
                InlineKeyboardButton("10", callback_data="mona:dlimit:10"),
                InlineKeyboardButton("25", callback_data="mona:dlimit:25"),
            ],
            [
                InlineKeyboardButton("Custom", callback_data="mona:dlimc"),
                InlineKeyboardButton("Back", callback_data="mona:home"),
            ],
        ]
    )


def _admin_users_page(page):
    engine = _eng()
    rows_all = engine.admin_list_users()
    size = 8
    pages = max(1, (len(rows_all) + size - 1) // size)
    page = max(0, min(page, pages - 1))
    chunk = rows_all[page * size : page * size + size]
    lines = ["USER            ACTIVE  ACCTS LIMIT  EXPIRES"]
    for row in chunk:
        label = ("@" + row["username"]) if row.get("username") else row["uid"]
        label = label[:15]
        lines.append(
            f"{label:<15} {'yes' if row['active'] else 'no ':<7} {row['accounts']:<5} {row['limit']:<6} "
            f"{_fmt_short(row['expires']) if row['expires'] else '-'}"
        )
    if not rows_all:
        note = "No invited users yet."
    else:
        note = "<pre>" + _esc("\n".join(lines)) + "</pre>\nTotal authorized users listed: " + str(len(rows_all))
    kb_rows = []
    for row in chunk:
        label = ("@" + row["username"]) if row.get("username") else row["uid"]
        kb_rows.append(
            [
                InlineKeyboardButton(
                    f"{label[:22]} · {row['accounts']}/{row['limit']} · {'active' if row['active'] else 'inactive'}",
                    callback_data=f"mona:user:{row['uid']}",
                )
            ]
        )
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("Prev", callback_data=f"mona:users:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("Next", callback_data=f"mona:users:{page + 1}"))
    if nav:
        kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton("Back", callback_data="mona:home")])
    return _panel("USERS & MONITORING LIMITS", [("PAGE", f"{page + 1}/{pages}")], note), InlineKeyboardMarkup(kb_rows)


def _admin_user_detail(uid):
    engine = _eng()
    b = _b()
    with engine._lock:
        users = b.STORE.get("users", {})
        rec = users.get(str(uid)) if isinstance(users, dict) else None
        rec_copy = copy.deepcopy(rec) if isinstance(rec, dict) else {}
        accounts = [
            copy.deepcopy(a) for a in engine.state.get("accounts", {}).values()
            if isinstance(a, dict) and str(a.get("owner_id")) == str(uid)
        ]
        limit = mc.user_monitor_limit(engine.state, b.STORE, int(uid) if str(uid).isdigit() else uid)
        default_limit = engine.state.get("global", {}).get("default_user_limit", 3)
    now = mc.now_ts()
    expires = int(rec_copy.get("expires_at", 0) or 0)
    uses = int(rec_copy.get("uses_left", 0) or 0)
    active = expires > now and uses > 0
    username = rec_copy.get("username") or ""
    rows = [
        ("UID", uid),
        ("USERNAME", "@" + username if username else "-"),
        ("ACCESS", "ACTIVE" if active else "REVOKED / EXPIRED"),
        ("EXPIRES", _fmt(expires) if expires else "-"),
        ("CREDITS LEFT", uses),
        ("MONITORED ACCOUNTS", len(accounts)),
        ("LIMIT", f"{limit} ({'explicit' if rec_copy.get('monitor_limit') is not None else 'default ' + str(default_limit)})"),
        ("ACTIVE MONITORS", sum(1 for a in accounts if a.get("status") == "active")),
    ]
    note = (
        "Immediate revocation zeros this user's access expiry and credits, and monitoring stops on the next "
        "scheduler tick. Their monitoring settings are retained for admin review."
    )
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Limit 0", callback_data=f"mona:ulim:{uid}:0"),
                InlineKeyboardButton("1", callback_data=f"mona:ulim:{uid}:1"),
                InlineKeyboardButton("3", callback_data=f"mona:ulim:{uid}:3"),
                InlineKeyboardButton("5", callback_data=f"mona:ulim:{uid}:5"),
            ],
            [
                InlineKeyboardButton("10", callback_data=f"mona:ulim:{uid}:10"),
                InlineKeyboardButton("25", callback_data=f"mona:ulim:{uid}:25"),
                InlineKeyboardButton("Custom", callback_data=f"mona:ulimc:{uid}"),
            ],
            [InlineKeyboardButton("Revoke access immediately", callback_data=f"mona:urevoke:{uid}")],
            [InlineKeyboardButton("Back to users", callback_data="mona:users:0")],
        ]
    )
    return _panel("USER MONITORING · " + (("@" + username) if username else str(uid)), rows, note), kb


def _admin_jobs_text():
    engine = _eng()
    with engine._lock:
        accounts = [copy.deepcopy(a) for a in engine.state.get("accounts", {}).values() if isinstance(a, dict)]
    accounts.sort(key=lambda a: (a.get("status") != "active", -int(a.get("last_check", 0) or 0)))
    if not accounts:
        return _panel("ACTIVE MONITORING JOBS", [("ACCOUNTS", 0)], "No monitored accounts.")
    lines = ["ACCOUNT        STATUS   OWNER          AVAIL        FAIL  LAST CHECK"]
    active = 0
    for a in accounts[:30]:
        if a.get("status") == "active":
            active += 1
        uname = ("@" + str(a.get("username", "")))[:14]
        owner = str(a.get("owner_id", ""))[:14]
        av = _availability_text(a)
        av_short = "Available" if av == "Available" else ("Unavailable" if "Unavailable" in av else av[:12])
        lines.append(
            f"{uname:<14} {_status_text(a)[:7]:<8} {owner:<14} {av_short:<12} "
            f"{a.get('consecutive_failures', 0):<5} {_fmt_short(a.get('last_check'))}"
        )
    return _panel(
        "ACTIVE MONITORING JOBS",
        [("TOTAL ACCOUNTS", len(accounts)), ("ACTIVE", active)],
        "<pre>" + _esc(_clip("\n".join(lines), 3300)) + "</pre>",
    )


def _admin_errors_text():
    engine = _eng()
    errors = engine.recent_errors(20)
    if not errors:
        return _panel("ERROR LOG", None, "No errors recorded.")
    lines = []
    for e in errors:
        extra = f" · acct {e.get('account_id')}" if e.get("account_id") else ""
        lines.append(f"{_fmt_short(e.get('t'))} · {e.get('component', '-')}: {e.get('message', '-')}{extra}")
    return _panel("ERROR LOG", [("SHOWN", len(errors))], "<pre>" + _esc(_clip("\n".join(lines), 3300)) + "</pre>")


def _admin_audit_text():
    engine = _eng()
    entries = engine.recent_audit(30)
    if not entries:
        return _panel("ADMIN AUDIT LOG", None, "No audit entries yet.")
    lines = []
    for e in entries:
        lines.append(f"{_fmt_short(e.get('t'))} · admin {e.get('admin_id')} · {e.get('action')} · {e.get('detail')}")
    return _panel("ADMIN AUDIT LOG", [("SHOWN", len(entries))], "<pre>" + _esc(_clip("\n".join(lines), 3300)) + "</pre>")


def _admin_usage_text():
    engine = _eng()
    overview = engine.admin_overview()
    usage = overview.get("usage_total", {})
    today = time.strftime("%Y-%m-%d", time.gmtime(mc.now_ts()))
    days = usage.get("by_day") or {}
    rows = [
        ("REQUESTS TOTAL", usage.get("requests_total", 0)),
        ("SUCCESS", usage.get("success", 0)),
        ("FAILURES", usage.get("failures", 0)),
        ("RATE LIMITED", usage.get("rate_limited", 0)),
        ("LAST REQUEST", _fmt(usage.get("last_request_at"))),
    ]
    lines = []
    for day in sorted(days.keys(), reverse=True)[:10]:
        b = days.get(day) or {}
        lines.append(
            f"{day} · req {b.get('requests', 0)} · ok {b.get('success', 0)} · "
            f"fail {b.get('failures', 0)} · limited {b.get('rate_limited', 0)}"
        )
    note = "<pre>" + _esc("\n".join(lines)) + "</pre>" if lines else "No request usage recorded yet."
    return _panel("API USAGE", rows, note)


def _admin_service_text():
    engine = _eng()
    overview = engine.admin_overview()
    svc = engine.state.get("service", {})
    usage = engine.state.get("usage", {})
    rows = [
        ("STATUS", overview["service"].get("label", "Unknown")),
        ("DETAIL", overview["service"].get("detail", "-")),
        ("LAST TICK", _fmt(svc.get("last_tick"))),
        ("LAST SUCCESS", _fmt(svc.get("last_success"))),
        ("LAST ERROR", mc.short(svc.get("last_error") or "-", 110)),
        ("LAST ERROR AT", _fmt(svc.get("last_error_at"))),
        ("CHECKS", f"{svc.get('checks_total', 0)} total / {svc.get('checks_failed', 0)} failed"),
        ("CONSECUTIVE FAILURES", svc.get("consecutive_failures", 0)),
        ("REQUESTS", usage.get("requests_total", 0)),
        ("MEMORY", f"{overview.get('memory_mb')} MB" if overview.get("memory_mb") is not None else "-"),
        ("CPU TIME", f"{overview.get('cpu_seconds', 0)}s"),
        ("THREADS", overview.get("threads", 0)),
        ("UPTIME", _fmt_dur(overview.get("uptime_seconds", 0))),
    ]
    return _panel("SERVICE HEALTH (ADMIN)", rows, "Scheduler runs in the single Render webhook process and recovers state from GitHub/local storage.")


# ---------------------------------------------------------------------------
# Callback handler
# ---------------------------------------------------------------------------


async def _edit(q, text, kb=None):
    try:
        await q.edit_message_text(_clip(text, 4090), parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception as exc:
        if "message is not modified" not in str(exc).lower():
            log.exception("monitor edit failed")


async def _send_photo(context, chat_id, image_bytes, caption):
    if not image_bytes:
        return False
    try:
        await context.bot.send_photo(
            chat_id=chat_id,
            photo=InputFile(io.BytesIO(image_bytes), filename="snapshot.jpg"),
            caption=_clip(caption, 1000),
            parse_mode=ParseMode.HTML,
        )
        return True
    except Exception:
        log.exception("monitor photo send failed")
        return False


async def handle_callback(update, context, data):
    q = update.callback_query
    user = update.effective_user
    uid = str(user.id)
    admin = _b().is_admin(user)
    engine = _eng()
    chat_id = update.effective_chat.id if update.effective_chat else q.message.chat_id
    parts = data.split(":")
    if data.startswith("mona:"):
        if not admin:
            return
        await _handle_admin(q, context, data, parts, user)
        return
    if not (admin or _b().access_state(user).get("allowed")):
        await _edit(
            q,
            _b().access_required_text(_b().access_state(user)),
            _b().access_required_keyboard(),
        )
        return

    try:
        if data in ("mon:home", "mon:home:"):
            _clear_state(context)
            context.user_data.pop("mon_cmp_first", None)
            await _edit(q, _dashboard_text(user), _dashboard_keyboard())
        elif data == "mon:add":
            _clear_state(context)
            _set_state(context, "add_account")
            await _edit(
                q,
                _add_prompt_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:home")]]),
            )
        elif data == "mon:list":
            await _edit(q, _accounts_text(uid), _accounts_keyboard(uid))
        elif data == "mon:issues":
            accounts = _account_list(uid)
            bad = [
                a for a in accounts
                if (a.get("snapshot") or {}).get("availability") == "unavailable"
                or not a.get("datasource_ok", True)
            ]
            kb_rows = [
                [InlineKeyboardButton("@" + str(a.get("username"))[:30], callback_data=f"mon:acc:{a.get('id')}")]
                for a in bad[:12]
            ]
            kb_rows.append([InlineKeyboardButton("Back", callback_data="mon:home")])
            await _edit(q, _issues_text(uid), InlineKeyboardMarkup(kb_rows))
        elif data == "mon:chg":
            await _edit(
                q,
                _recent_changes_text(uid),
                InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("History & export", callback_data="mon:hist")],
                        [InlineKeyboardButton("Back", callback_data="mon:home")],
                    ]
                ),
            )
        elif data.startswith("mon:acc:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("ACCOUNT", None, "Account not found or not owned by you."), _dashboard_keyboard())
            else:
                await _edit(q, _account_detail_text(uid, acct), _account_keyboard(acct))
        elif data.startswith("mon:refresh:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("ACCOUNT", None, "Account not found."), _dashboard_keyboard())
                return
            if acct.get("status") == "stopped":
                await _edit(
                    q,
                    _account_detail_text(uid, acct, note="Start monitoring before refreshing this account."),
                    _account_keyboard(acct),
                )
                return
            await _edit(q, _panel("REFRESHING", [("ACCOUNT", "@" + str(acct.get("username")))], "Checking the public profile source."))
            try:
                result = await asyncio.to_thread(engine.refresh_account_now, uid, aid, False)
            except Exception:
                log.exception("monitor refresh failed")
                result = {"ok": False, "error": "Refresh failed unexpectedly.", "events": []}
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("ACCOUNT", None, "Account was removed."), _dashboard_keyboard())
                return
            if result.get("error"):
                note = "Refresh error: " + _esc(result["error"])
            else:
                events = result.get("events") or []
                if events:
                    note = "Refreshed. Detected changes: " + ", ".join(_esc(_event_label(e)) for e in events[:5])
                else:
                    note = "Refreshed. No change was detected."
            await _edit(q, _account_detail_text(uid, acct, note=note), _account_keyboard(acct))
        elif data.startswith("mon:snap:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("SNAPSHOT", None, "Account not found."), _dashboard_keyboard())
                return
            engine = _eng()
            image = await asyncio.to_thread(engine.render_account_snapshot, uid, aid)
            if image is None:
                await _edit(
                    q,
                    _panel(
                        "SNAPSHOT UNAVAILABLE",
                        [("ACCOUNT", "@" + str(acct.get("username")))],
                        "Snapshot rendering is unavailable on this instance (Pillow not installed or render failed).",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")]]),
                )
                return
            ok = await _send_photo(
                context,
                chat_id,
                image,
                "<b>ACCOUNT SNAPSHOT</b>\n@" + _esc(str(acct.get("username"))) + " · @cummingniggas monitor",
            )
            if not ok:
                await _edit(q, _panel("SNAPSHOT", None, "Could not send the snapshot image. Try again."), _account_keyboard(acct))
        elif data.startswith("mon:scomp:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("SNAPSHOT COMPARISON", None, "Account not found."), _dashboard_keyboard())
                return
            prev = acct.get("prev_snapshot") or {}
            if not prev:
                await _edit(
                    q,
                    _panel(
                        "SNAPSHOT COMPARISON",
                        [("ACCOUNT", "@" + str(acct.get("username")))],
                        "No previous snapshot is saved yet. A previous snapshot is captured when a profile update is detected.",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")]]),
                )
                return
            image = await asyncio.to_thread(engine.render_snapshot_comparison, uid, aid)
            if image is None:
                text = _panel(
                    "SNAPSHOT COMPARISON · @" + str(acct.get("username")),
                    None,
                    _compare_text(prev, acct.get("snapshot") or {}, "PREVIOUS", "CURRENT"),
                )
                await _edit(q, text, InlineKeyboardMarkup([[InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")]]))
                return
            await _send_photo(
                context,
                chat_id,
                image,
                "<b>SNAPSHOT COMPARISON</b>\n@" + _esc(str(acct.get("username"))) + " · previous vs current",
            )
        elif data.startswith("mon:cmpsel:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("COMPARE", None, "Account not found."), _dashboard_keyboard())
                return
            others = [a for a in _account_list(uid) if str(a.get("id")) != aid]
            rows = [
                [InlineKeyboardButton("@" + str(a.get("username"))[:30], callback_data=f"mon:cmp2:{aid}:{a.get('id')}")]
                for a in others[:14]
            ]
            rows.append([InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")])
            text = _panel(
                "COMPARE ACCOUNTS",
                [("FIRST", "@" + str(acct.get("username")))],
                "Choose a second account to compare against it." if others else "Add another account to compare.",
            )
            await _edit(q, text, InlineKeyboardMarkup(rows))
        elif data.startswith("mon:cmp2:"):
            if len(parts) < 4:
                await _edit(q, _panel("COMPARE", None, "Invalid selection."), _dashboard_keyboard())
                return
            aid1, aid2 = parts[2], parts[3]
            info = engine.compare_accounts(uid, aid1, aid2)
            if not info:
                await _edit(q, _panel("COMPARE", None, "Account not found."), _dashboard_keyboard())
                return
            image = await asyncio.to_thread(engine.render_accounts_comparison, uid, aid1, aid2)
            if image is None:
                text = _panel(
                    "ACCOUNT COMPARISON",
                    [("LEFT", "@" + str(info["first_username"])), ("RIGHT", "@" + str(info["second_username"]))],
                    _compare_text(info["first"], info["second"], "@" + str(info["first_username"]), "@" + str(info["second_username"])),
                )
                await _edit(q, text, InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mon:cmp")]]))
                return
            await _send_photo(
                context,
                chat_id,
                image,
                "<b>ACCOUNT COMPARISON</b>\n@" + _esc(str(info["first_username"])) + " vs @" + _esc(str(info["second_username"])),
            )
        elif data == "mon:cmp":
            accounts = _account_list(uid)
            if len(accounts) < 2:
                await _edit(
                    q,
                    _panel("COMPARE ACCOUNTS", [("ACCOUNTS", len(accounts))], "Monitor at least two accounts to compare them."),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mon:home")]]),
                )
                return
            rows = [
                [InlineKeyboardButton("@" + str(a.get("username"))[:30], callback_data=f"mon:cmppick:{a.get('id')}")]
                for a in accounts[:14]
            ]
            rows.append([InlineKeyboardButton("Back", callback_data="mon:home")])
            await _edit(q, _panel("COMPARE ACCOUNTS", None, "Choose the first account."), InlineKeyboardMarkup(rows))
        elif data.startswith("mon:cmppick:"):
            aid1 = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid1)
            if not acct:
                await _edit(q, _panel("COMPARE", None, "Account not found."), _dashboard_keyboard())
                return
            context.user_data["mon_cmp_first"] = aid1
            others = [a for a in _account_list(uid) if str(a.get("id")) != aid1]
            rows = [
                [InlineKeyboardButton("@" + str(a.get("username"))[:30], callback_data=f"mon:cmpgo:{a.get('id')}")]
                for a in others[:14]
            ]
            rows.append([InlineKeyboardButton("Back", callback_data="mon:cmp")])
            await _edit(
                q,
                _panel("COMPARE ACCOUNTS", [("FIRST", "@" + str(acct.get("username")))], "Choose the second account."),
                InlineKeyboardMarkup(rows),
            )
        elif data.startswith("mon:cmpgo:"):
            aid2 = parts[2] if len(parts) > 2 else ""
            aid1 = context.user_data.get("mon_cmp_first")
            if not aid1:
                await _edit(q, _panel("COMPARE", None, "Selection expired. Start again."), _dashboard_keyboard())
                return
            info = engine.compare_accounts(uid, aid1, aid2)
            if not info:
                await _edit(q, _panel("COMPARE", None, "Account not found."), _dashboard_keyboard())
                return
            image = await asyncio.to_thread(engine.render_accounts_comparison, uid, aid1, aid2)
            if image is None:
                text = _panel(
                    "ACCOUNT COMPARISON",
                    [("LEFT", "@" + str(info["first_username"])), ("RIGHT", "@" + str(info["second_username"]))],
                    _compare_text(info["first"], info["second"], "@" + str(info["first_username"]), "@" + str(info["second_username"])),
                )
                await _edit(q, text, InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mon:cmp")]]))
                return
            await _send_photo(
                context,
                chat_id,
                image,
                "<b>ACCOUNT COMPARISON</b>\n@" + _esc(str(info["first_username"])) + " vs @" + _esc(str(info["second_username"])),
            )
        elif data.startswith("mon:act:"):
            if len(parts) < 4:
                await _edit(q, _panel("ACCOUNT", None, "Invalid action."), _dashboard_keyboard())
                return
            aid, action = parts[2], parts[3]
            ok, msg = engine.set_account_status(uid, aid, action, is_admin=False)
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("ACCOUNT", None, _esc(msg)), _dashboard_keyboard())
            else:
                await _edit(q, _account_detail_text(uid, acct, note=_esc(msg)), _account_keyboard(acct))
        elif data.startswith("mon:rm:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("REMOVE ACCOUNT", None, "Account not found."), _dashboard_keyboard())
                return
            await _edit(
                q,
                _panel(
                    "REMOVE ACCOUNT",
                    [("ACCOUNT", "@" + str(acct.get("username")))],
                    "This removes the account, its saved snapshots and its change history from monitoring. This cannot be undone.",
                ),
                InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("Remove permanently", callback_data=f"mon:rmc:{aid}"),
                            InlineKeyboardButton("Cancel", callback_data=f"mon:acc:{aid}"),
                        ]
                    ]
                ),
            )
        elif data.startswith("mon:rmc:"):
            aid = parts[2] if len(parts) > 2 else ""
            engine.set_account_status(uid, aid, "remove", is_admin=False)
            await _edit(q, _accounts_text(uid), _accounts_keyboard(uid))
        elif data.startswith("mon:int:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("INTERVALS", None, "Account not found."), _dashboard_keyboard())
                return
            await _edit(q, _interval_overview_text(acct), _interval_overview_keyboard(aid))
        elif data.startswith("mon:intc:"):
            if len(parts) < 4:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            aid, cat = parts[2], parts[3]
            acct = get_account_copy(uid, aid)
            if not acct or cat not in mc.CATEGORY_KEYS:
                await _edit(q, _panel("INTERVALS", None, "Account or category not found."), _dashboard_keyboard())
                return
            await _edit(q, _interval_category_text(acct, cat), _interval_category_keyboard(aid, cat))
        elif data.startswith("mon:intset:"):
            if len(parts) < 5:
                await _edit(q, _panel("INTERVALS", None, "Invalid interval selection."), _dashboard_keyboard())
                return
            aid, cat = parts[2], parts[3]
            try:
                seconds = int(parts[4])
            except ValueError:
                seconds = 0
            ok, msg = engine.set_interval(uid, aid, cat, seconds, is_admin=False)
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("INTERVALS", None, _esc(msg)), _dashboard_keyboard())
                return
            if cat in mc.CATEGORY_KEYS:
                await _edit(q, _interval_category_text(acct, cat), _interval_category_keyboard(aid, cat))
            else:
                await _edit(q, _interval_overview_text(acct), _interval_overview_keyboard(aid))
        elif data.startswith("mon:intcustom:"):
            if len(parts) < 4:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            aid, cat = parts[2], parts[3]
            acct = get_account_copy(uid, aid)
            if not acct or cat not in mc.CATEGORY_KEYS:
                await _edit(q, _panel("INTERVALS", None, "Account or category not found."), _dashboard_keyboard())
                return
            _set_state(context, "int_custom", aid=aid, cat=cat)
            await _edit(
                q,
                _panel(
                    "CUSTOM INTERVAL · " + mc.CATEGORY_LABELS.get(cat, cat),
                    [("INPUT", "20s to 7d (for example 45s, 5m, 2h)")],
                    "Send the interval for this category.",
                ),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mon:intc:{aid}:{cat}")]]),
            )
        elif data.startswith("mon:intall:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("INTERVALS", None, "Account not found."), _dashboard_keyboard())
                return
            await _edit(
                q,
                _panel(
                    "SET ALL CATEGORY INTERVALS · @" + str(acct.get("username")),
                    [("MINIMUM", "20 seconds")],
                    "Choose a preset to apply to every monitoring category on this account.",
                ),
                _interval_all_keyboard(aid),
            )
        elif data.startswith("mon:intallset:"):
            if len(parts) < 4:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            aid = parts[2]
            try:
                seconds = int(parts[3])
            except ValueError:
                seconds = 0
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("INTERVALS", None, "Account not found."), _dashboard_keyboard())
                return
            last_msg = ""
            for cat in mc.CATEGORY_KEYS:
                ok, msg = engine.set_interval(uid, aid, cat, seconds, is_admin=False)
                last_msg = msg
            acct = get_account_copy(uid, aid)
            await _edit(
                q,
                _interval_overview_text(acct),
                _interval_overview_keyboard(aid),
            )
        elif data.startswith("mon:anot:"):
            if len(parts) < 3:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            aid = parts[2]
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("NOTIFICATIONS", None, "Account not found."), _dashboard_keyboard())
                return
            sub = parts[3] if len(parts) > 3 else ""
            if not sub:
                await _edit(q, _notify_text(account=acct), _notify_keyboard(account=acct))
            elif sub == "en":
                engine.set_account_notify(uid, aid, {"enabled": not bool((acct.get("notify") or {}).get("enabled", True))})
                acct = get_account_copy(uid, aid)
                await _edit(q, _notify_text(account=acct), _notify_keyboard(account=acct))
            elif sub == "mode":
                current = (acct.get("notify") or {}).get("mode", "combined")
                engine.set_account_notify(uid, aid, {"mode": "individual" if current == "combined" else "combined"})
                acct = get_account_copy(uid, aid)
                await _edit(q, _notify_text(account=acct), _notify_keyboard(account=acct))
            elif sub == "cd":
                current = int((acct.get("notify") or {}).get("cooldown_seconds", 60) or 0)
                cycle = [0, 30, 60, 300, 900, 1800]
                try:
                    idx = cycle.index(current)
                except ValueError:
                    idx = -1
                nxt = cycle[(idx + 1) % len(cycle)]
                engine.set_account_notify(uid, aid, {"cooldown_seconds": nxt})
                acct = get_account_copy(uid, aid)
                await _edit(q, _notify_text(account=acct), _notify_keyboard(account=acct))
            elif sub == "quiet":
                _set_state(context, "quiet_account", aid=aid)
                await _edit(
                    q,
                    _panel(
                        "QUIET HOURS · @" + str(acct.get("username")),
                        [("FORMAT", "23-7 or 23:00-07:00 UTC"), ("DISABLE", "off")],
                        "Send the quiet hours range in UTC.",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mon:anot:{aid}")]]),
                )
            elif sub == "cats":
                await _edit(
                    q,
                    _categories_text(account=acct),
                    _categories_keyboard(account=acct),
                )
            elif sub == "reset":
                prefs = monitor_core_prefs(uid)
                engine.set_account_notify(
                    uid,
                    aid,
                    {
                        "enabled": bool(prefs.get("enabled", True)),
                        "mode": prefs.get("mode", "combined"),
                        "cooldown_seconds": int(prefs.get("cooldown_seconds", 60) or 60),
                        "quiet_start": prefs.get("quiet_start"),
                        "quiet_end": prefs.get("quiet_end"),
                    },
                )
                # Reset category switches to user defaults too.
                for cat in mc.CATEGORY_KEYS:
                    engine.set_account_notify(
                        uid, aid, {"category": cat, "value": bool((prefs.get("categories") or {}).get(cat, True))}
                    )
                acct = get_account_copy(uid, aid)
                await _edit(q, _notify_text(account=acct), _notify_keyboard(account=acct))
        elif data.startswith("mon:acat:"):
            if len(parts) < 4:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            aid, cat = parts[2], parts[3]
            acct = get_account_copy(uid, aid)
            if not acct or cat not in mc.CATEGORY_KEYS:
                await _edit(q, _panel("NOTIFICATIONS", None, "Account or category not found."), _dashboard_keyboard())
                return
            current = bool((((acct.get("notify") or {}).get("categories") or {}).get(cat, True)))
            engine.set_account_notify(uid, aid, {"category": cat, "value": not current})
            acct = get_account_copy(uid, aid)
            await _edit(q, _categories_text(account=acct), _categories_keyboard(account=acct))
        elif data == "mon:notify":
            await _edit(q, _notify_text(uid=uid), _notify_keyboard())
        elif data.startswith("mon:un:"):
            sub = parts[2] if len(parts) > 2 else ""
            prefs = monitor_core_prefs(uid)
            if sub == "en":
                engine.set_user_pref(uid, {"enabled": not bool(prefs.get("enabled", True))})
                await _edit(q, _notify_text(uid=uid), _notify_keyboard())
            elif sub == "mode":
                engine.set_user_pref(uid, {"mode": "individual" if prefs.get("mode", "combined") == "combined" else "combined"})
                await _edit(q, _notify_text(uid=uid), _notify_keyboard())
            elif sub == "cd":
                current = int(prefs.get("cooldown_seconds", 60) or 0)
                cycle = [0, 30, 60, 300, 900, 1800]
                try:
                    idx = cycle.index(current)
                except ValueError:
                    idx = -1
                engine.set_user_pref(uid, {"cooldown_seconds": cycle[(idx + 1) % len(cycle)]})
                await _edit(q, _notify_text(uid=uid), _notify_keyboard())
            elif sub == "quiet":
                _set_state(context, "quiet_user")
                await _edit(
                    q,
                    _panel(
                        "QUIET HOURS (ALL ACCOUNTS)",
                        [("FORMAT", "23-7 or 23:00-07:00 UTC"), ("DISABLE", "off")],
                        "Send the quiet hours range in UTC.",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:notify")]]),
                )
            elif sub == "cats":
                prefs = monitor_core_prefs(uid)
                await _edit(
                    q,
                    _categories_text(uid=uid),
                    _categories_keyboard(account=None, uid=uid),
                )
            elif sub == "reset":
                engine.set_user_pref(
                    uid,
                    {
                        "reset_quiet": True,
                        "reset_categories": True,
                        "mode": "combined",
                        "cooldown_seconds": 60,
                        "enabled": True,
                    },
                )
                await _edit(q, _notify_text(uid=uid), _notify_keyboard())
        elif data.startswith("mon:ucat:"):
            cat = parts[2] if len(parts) > 2 else ""
            if cat not in mc.CATEGORY_KEYS:
                await _edit(q, _dashboard_text(user), _dashboard_keyboard())
                return
            prefs = monitor_core_prefs(uid)
            current = bool((prefs.get("categories") or {}).get(cat, True))
            engine.set_user_pref(uid, {"category": cat, "value": not current})
            await _edit(q, _categories_text(uid=uid), _categories_keyboard(account=None, uid=uid))
        elif data == "mon:prefs":
            await _edit(q, _prefs_text(uid), _prefs_keyboard(uid))
        elif data.startswith("mon:theme:"):
            theme = parts[2] if len(parts) > 2 else "dark"
            engine.set_user_pref(uid, {"theme": "light" if theme == "light" else "dark"})
            await _edit(q, _prefs_text(uid), _prefs_keyboard(uid))
        elif data.startswith("mon:rpt:"):
            kind = parts[2] if len(parts) > 2 else ""
            if kind not in ("day", "week"):
                await _edit(q, _reports_text(uid), _reports_keyboard(uid))
                return
            prefs = monitor_core_prefs(uid)
            key = "daily_report" if kind == "day" else "weekly_report"
            engine.set_user_pref(uid, {key: not bool(prefs.get(key))})
            await _edit(q, _reports_text(uid), _reports_keyboard(uid))
        elif data == "mon:rep":
            await _edit(q, _reports_text(uid), _reports_keyboard(uid))
        elif data.startswith("mon:rep:") and len(parts) >= 3 and parts[2] in ("day", "week"):
            period = 86400 if parts[2] == "day" else 7 * 86400
            text, _ = engine.generate_report(uid, period)
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("Daily", callback_data="mon:rep:day"),
                        InlineKeyboardButton("Weekly", callback_data="mon:rep:week"),
                    ],
                    [InlineKeyboardButton("Back to reports", callback_data="mon:rep")],
                ]
            )
            await _edit(q, text, kb)
        elif data == "mon:hist":
            await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
        elif data == "mon:hclear":
            context.user_data.pop("mon_hist_filter", None)
            await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
        elif data == "mon:hdate":
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("All time", callback_data="mon:hdate:all"),
                        InlineKeyboardButton("Last 24h", callback_data="mon:hdate:24h"),
                    ],
                    [
                        InlineKeyboardButton("Last 7d", callback_data="mon:hdate:7d"),
                        InlineKeyboardButton("Last 30d", callback_data="mon:hdate:30d"),
                    ],
                    [InlineKeyboardButton("Custom date range", callback_data="mon:hdate:custom")],
                    [InlineKeyboardButton("Back", callback_data="mon:hist")],
                ]
            )
            await _edit(
                q,
                _panel(
                    "DATE FILTER",
                    None,
                    "Choose a preset or custom UTC date range (YYYY-MM-DD or YYYY-MM-DD to YYYY-MM-DD).",
                ),
                kb,
            )
        elif data.startswith("mon:hdate:"):
            key = parts[2] if len(parts) > 2 else "all"
            flt = context.user_data.setdefault("mon_hist_filter", {})
            if key == "custom":
                _set_state(context, "hist_date")
                await _edit(
                    q,
                    _panel(
                        "CUSTOM DATE RANGE",
                        [("FORMAT", "YYYY-MM-DD or YYYY-MM-DD to YYYY-MM-DD")],
                        "Send the UTC date range for history filtering.",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:hist")]]),
                )
            elif key in ("all", "24h", "7d", "30d"):
                flt["since_key"] = key
                for k in ("since_ts", "until_ts", "label"):
                    flt.pop(k, None)
                await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
        elif data == "mon:hcat":
            rows = [[InlineKeyboardButton("Any category", callback_data="mon:hset:cat:any")]]
            cats = [(c[0], c[1]) for c in mc.CATEGORIES]
            for i in range(0, len(cats), 2):
                chunk = cats[i : i + 2]
                rows.append([
                    InlineKeyboardButton(label[:26], callback_data=f"mon:hset:cat:{key}")
                    for key, label in chunk
                ])
            rows.append([InlineKeyboardButton("Back", callback_data="mon:hist")])
            await _edit(q, _panel("CATEGORY FILTER", None, "Choose a category."), InlineKeyboardMarkup(rows))
        elif data == "mon:hacc":
            accounts = _account_list(uid)
            rows = [[InlineKeyboardButton("Any account", callback_data="mon:hset:acc:any")]]
            for a in accounts[:14]:
                rows.append(
                    [InlineKeyboardButton("@" + str(a.get("username"))[:30], callback_data=f"mon:hset:acc:{a.get('id')}")]
                )
            rows.append([InlineKeyboardButton("Back", callback_data="mon:hist")])
            await _edit(q, _panel("ACCOUNT FILTER", None, "Choose an account."), InlineKeyboardMarkup(rows))
        elif data == "mon:hev":
            rows = [[InlineKeyboardButton("Any event type", callback_data="mon:hset:ev:any")]]
            evs = mc.EVENT_TYPES
            for i in range(0, len(evs), 2):
                chunk = evs[i : i + 2]
                rows.append([
                    InlineKeyboardButton(mc.EVENT_LABELS.get(ev, ev)[:26], callback_data=f"mon:hset:ev:{i}")
                    for ev in chunk
                ])
            rows.append([InlineKeyboardButton("Back", callback_data="mon:hist")])
            await _edit(q, _panel("EVENT TYPE FILTER", None, "Choose an event type."), InlineKeyboardMarkup(rows))
        elif data.startswith("mon:hset:"):
            if len(parts) < 4:
                await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
                return
            kind, val = parts[2], parts[3]
            flt = context.user_data.setdefault("mon_hist_filter", {})
            if kind == "cat":
                if val == "any":
                    flt.pop("category", None)
                elif val in mc.CATEGORY_KEYS:
                    flt["category"] = val
            elif kind == "acc":
                if val == "any":
                    flt.pop("account_id", None)
                else:
                    flt["account_id"] = val
            elif kind == "ev":
                if val == "any":
                    flt.pop("event_type", None)
                else:
                    try:
                        idx = int(val)
                        flt["event_type"] = mc.EVENT_TYPES[idx]
                    except (ValueError, IndexError):
                        pass
            await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
        elif data.startswith("mon:hlist"):
            try:
                page = int(parts[2]) if len(parts) > 2 else 0
            except ValueError:
                page = 0
            text, page, pages = _history_list_text(uid, context, page)
            await _edit(q, text, _history_list_keyboard(page, pages))
        elif data.startswith("mon:hexp:"):
            fmt = parts[2] if len(parts) > 2 else "json"
            if fmt not in ("json", "csv"):
                fmt = "json"
            filters, label = _history_filters(uid, context)
            count = len(engine.history(uid, filters))
            content, filename, mime = engine.export_history(uid, fmt, filters)
            try:
                await context.bot.send_document(
                    chat_id=chat_id,
                    document=InputFile(io.BytesIO(content), filename=filename),
                    caption=f"<b>CHANGE HISTORY EXPORT</b>\n{_esc(label)}\nEvents: {count}",
                    parse_mode=ParseMode.HTML,
                )
                await _edit(
                    q,
                    _panel(
                        "EXPORT SENT",
                        [("FORMAT", fmt.upper()), ("EVENTS", count), ("FILTERS", label)],
                        "The export file was sent to this chat.",
                    ),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back to history", callback_data="mon:hist")]]),
                )
            except Exception:
                log.exception("history export send failed")
                await _edit(
                    q,
                    _panel("EXPORT FAILED", None, "Could not send the export file. Try again."),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back to history", callback_data="mon:hist")]]),
                )
        elif data.startswith("mon:ahist:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("HISTORY", None, "Account not found."), _dashboard_keyboard())
                return
            context.user_data.setdefault("mon_hist_filter", {})["account_id"] = aid
            await _edit(q, _history_menu_text(uid, context), _history_menu_keyboard())
        elif data == "mon:timeline":
            await _edit(
                q,
                _timeline_text(uid),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mon:home")]]),
            )
        elif data == "mon:coll":
            await _edit(q, _collections_text(uid), _collections_keyboard(uid))
        elif data == "mon:collnew":
            _set_state(context, "coll_name")
            await _edit(
                q,
                _panel("NEW COLLECTION", [("INPUT", "2-40 characters")], "Send a name for the collection."),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:coll")]]),
            )
        elif data.startswith("mon:collv:"):
            cid = parts[2] if len(parts) > 2 else ""
            coll, accounts = engine.collection_accounts(uid, cid)
            if not coll:
                await _edit(q, _collections_text(uid), _collections_keyboard(uid))
                return
            await _edit(
                q,
                _collection_view_text(coll, accounts),
                _collection_view_keyboard(cid, accounts),
            )
        elif data.startswith("mon:collrm:"):
            if len(parts) < 4:
                await _edit(q, _collections_text(uid), _collections_keyboard(uid))
                return
            cid, aid = parts[2], parts[3]
            engine.remove_from_collection(uid, cid, aid)
            coll, accounts = engine.collection_accounts(uid, cid)
            if not coll:
                await _edit(q, _collections_text(uid), _collections_keyboard(uid))
            else:
                await _edit(q, _collection_view_text(coll, accounts), _collection_view_keyboard(cid, accounts))
        elif data.startswith("mon:colldel:"):
            cid = parts[2] if len(parts) > 2 else ""
            colls = engine.collections(uid)
            coll = colls.get(cid)
            if not coll:
                await _edit(q, _collections_text(uid), _collections_keyboard(uid))
                return
            await _edit(
                q,
                _panel("DELETE COLLECTION", [("NAME", coll.get("name", ""))], "The accounts stay monitored; only the collection is removed."),
                InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("Delete collection", callback_data=f"mon:colldelc:{cid}"),
                            InlineKeyboardButton("Cancel", callback_data=f"mon:collv:{cid}"),
                        ]
                    ]
                ),
            )
        elif data.startswith("mon:colldelc:"):
            cid = parts[2] if len(parts) > 2 else ""
            engine.delete_collection(uid, cid)
            await _edit(q, _collections_text(uid), _collections_keyboard(uid))
        elif data.startswith("mon:acoll:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("COLLECTIONS", None, "Account not found."), _dashboard_keyboard())
                return
            colls = engine.collections(uid)
            text = _panel(
                "ACCOUNT COLLECTIONS · @" + str(acct.get("username")),
                [("COLLECTIONS", len(colls))],
                "Tap a collection to add or remove this account."
                if colls
                else "No collections exist yet. Create one from the Collections menu first.",
            )
            await _edit(q, text, _collections_for_account_keyboard(uid, aid))
        elif data.startswith("mon:colltoggle:"):
            if len(parts) < 4:
                await _edit(q, _collections_text(uid), _collections_keyboard(uid))
                return
            cid, aid = parts[2], parts[3]
            coll, accounts = engine.collection_accounts(uid, cid)
            acct = get_account_copy(uid, aid)
            if not coll or not acct:
                await _edit(q, _panel("COLLECTIONS", None, "Collection or account not found."), _dashboard_keyboard())
                return
            if any(str(a.get("id")) == aid for a in accounts):
                engine.remove_from_collection(uid, cid, aid)
            else:
                engine.add_to_collection(uid, cid, aid)
            colls = engine.collections(uid)
            text = _panel(
                "ACCOUNT COLLECTIONS · @" + str(acct.get("username")),
                [("COLLECTIONS", len(colls))],
                "Tap a collection to add or remove this account.",
            )
            await _edit(q, text, _collections_for_account_keyboard(uid, aid))
        elif data == "mon:tpl":
            await _edit(q, _templates_text(uid), _templates_keyboard(uid))
        elif data.startswith("mon:tplsave:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("TEMPLATE", None, "Account not found."), _dashboard_keyboard())
                return
            _set_state(context, "tpl_name", aid=aid)
            await _edit(
                q,
                _panel(
                    "SAVE MONITORING TEMPLATE",
                    [("ACCOUNT", "@" + str(acct.get("username"))), ("INPUT", "2-40 characters")],
                    "Send a template name. It saves the account's intervals and notification settings.",
                ),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mon:acc:{aid}")]]),
            )
        elif data.startswith("mon:tplapply:"):
            aid = parts[2] if len(parts) > 2 else ""
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("TEMPLATE", None, "Account not found."), _dashboard_keyboard())
                return
            tpls = engine.templates(uid)
            if not tpls:
                await _edit(
                    q,
                    _panel("APPLY TEMPLATE", None, "No templates saved yet. Open an account and use Save template."),
                    InlineKeyboardMarkup([[InlineKeyboardButton("Back to account", callback_data=f"mon:acc:{aid}")]]),
                )
                return
            await _edit(
                q,
                _panel("APPLY TEMPLATE", [("ACCOUNT", "@" + str(acct.get("username")))], "Choose a template to apply."),
                _templates_picker_keyboard(uid, aid),
            )
        elif data.startswith("mon:tplapply2:"):
            if len(parts) < 4:
                await _edit(q, _panel("TEMPLATE", None, "Invalid selection."), _dashboard_keyboard())
                return
            aid, tid = parts[2], parts[3]
            ok, msg = engine.apply_template(uid, aid, tid)
            acct = get_account_copy(uid, aid)
            if not acct:
                await _edit(q, _panel("TEMPLATE", None, _esc(msg)), _dashboard_keyboard())
                return
            await _edit(q, _account_detail_text(uid, acct, note=_esc(msg)), _account_keyboard(acct))
        elif data.startswith("mon:tplv:"):
            tid = parts[2] if len(parts) > 2 else ""
            tpl = engine.templates(uid).get(tid)
            if not tpl:
                await _edit(q, _templates_text(uid), _templates_keyboard(uid))
                return
            await _edit(
                q,
                _template_detail_text(tpl),
                InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("Delete template", callback_data=f"mon:tplrm:{tid}"),
                            InlineKeyboardButton("Back", callback_data="mon:tpl"),
                        ]
                    ]
                ),
            )
        elif data.startswith("mon:tplrm:"):
            tid = parts[2] if len(parts) > 2 else ""
            engine.delete_template(uid, tid)
            await _edit(q, _templates_text(uid), _templates_keyboard(uid))
        elif data == "mon:health":
            await _edit(
                q,
                _health_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mon:home")]]),
            )
        else:
            await _edit(q, _dashboard_text(user), _dashboard_keyboard())
    except Exception:
        log.exception("monitor callback failed data=%s", data[:40])
        try:
            await _edit(
                q,
                _panel("MONITOR", None, "Something went wrong. Open the monitor home and try again."),
                InlineKeyboardMarkup([[InlineKeyboardButton("Monitor home", callback_data="mon:home")]]),
            )
        except Exception:
            pass


async def _handle_admin(q, context, data, parts, user):
    engine = _eng()
    uid = str(user.id)
    try:
        if data == "mona:home":
            await _edit(q, _admin_overview_text(user), _admin_overview_keyboard())
        elif data == "mona:togglepause":
            paused = bool(engine.state.get("global", {}).get("paused"))
            engine.admin_set_paused(not paused, user.id)
            await _edit(q, _admin_overview_text(user), _admin_overview_keyboard())
        elif data == "mona:dint":
            await _edit(q, _admin_default_interval_text(), _admin_default_interval_keyboard())
        elif data.startswith("mona:dint:"):
            val = parts[2] if len(parts) > 2 else ""
            try:
                seconds = int(val)
            except ValueError:
                seconds = 0
            ok, msg = engine.admin_set_default_interval(seconds, user.id)
            await _edit(q, _admin_default_interval_text(), _admin_default_interval_keyboard())
        elif data == "mona:dintc":
            _set_state(context, "admin_dint")
            await _edit(
                q,
                _panel("DEFAULT INTERVAL", [("INPUT", "20s to 7d (for example 30s, 5m, 1h)")], "Send the new default interval."),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mona:dint")]]),
            )
        elif data == "mona:dlimit":
            await _edit(q, _admin_default_limit_text(), _admin_default_limit_keyboard())
        elif data.startswith("mona:dlimit:"):
            val = parts[2] if len(parts) > 2 else ""
            try:
                limit = int(val)
            except ValueError:
                limit = 0
            ok, msg = engine.admin_set_default_limit(limit, user.id)
            await _edit(q, _admin_default_limit_text(), _admin_default_limit_keyboard())
        elif data == "mona:dlimc":
            _set_state(context, "admin_dlimit")
            await _edit(
                q,
                _panel("DEFAULT USER LIMIT", [("INPUT", "1-100")], "Send the new default monitoring limit."),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mona:dlimit")]]),
            )
        elif data.startswith("mona:users"):
            try:
                page = int(parts[2]) if len(parts) > 2 else 0
            except ValueError:
                page = 0
            text, kb = _admin_users_page(page)
            await _edit(q, text, kb)
        elif data.startswith("mona:user:"):
            target = parts[2] if len(parts) > 2 else ""
            if not target:
                text, kb = _admin_users_page(0)
                await _edit(q, text, kb)
                return
            text, kb = _admin_user_detail(target)
            await _edit(q, text, kb)
        elif data.startswith("mona:ulim:"):
            if len(parts) < 4:
                text, kb = _admin_users_page(0)
                await _edit(q, text, kb)
                return
            target, limit_raw = parts[2], parts[3]
            try:
                limit = int(limit_raw)
            except ValueError:
                limit = -1
            engine.admin_set_user_limit(target, limit, user.id)
            text, kb = _admin_user_detail(target)
            await _edit(q, text, kb)
        elif data.startswith("mona:ulimc:"):
            target = parts[2] if len(parts) > 2 else ""
            if not target:
                text, kb = _admin_users_page(0)
                await _edit(q, text, kb)
                return
            _set_state(context, "admin_ulimit", target=target)
            await _edit(
                q,
                _panel(
                    "USER MONITORING LIMIT",
                    [("USER", target), ("INPUT", "0-100")],
                    "Send the new monitoring limit for this user.",
                ),
                InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mona:user:{target}")]]),
            )
        elif data.startswith("mona:urevoke:"):
            target = parts[2] if len(parts) > 2 else ""
            if target:
                with engine._lock:
                    rec = _b().STORE.get("users", {}).get(str(target))
                    if isinstance(rec, dict):
                        rec["expires_at"] = 0
                        rec["uses_left"] = 0
                    mc.audit_log(engine.state, user.id, "monitor_revoke_access", f"uid {target}")
                engine._save(remote=True)
            text, kb = _admin_user_detail(target)
            await _edit(
                q,
                _panel(
                    "ACCESS REVOKED",
                    [("UID", target)],
                    "User access was revoked immediately. Monitoring for this user stops on the next scheduler tick.",
                ),
                kb,
            )
        elif data == "mona:jobs":
            await _edit(
                q,
                _admin_jobs_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mona:home")]]),
            )
        elif data == "mona:errors":
            await _edit(
                q,
                _admin_errors_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mona:home")]]),
            )
        elif data == "mona:audit":
            await _edit(
                q,
                _admin_audit_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mona:home")]]),
            )
        elif data == "mona:usage":
            await _edit(
                q,
                _admin_usage_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mona:home")]]),
            )
        elif data == "mona:service":
            await _edit(
                q,
                _admin_service_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("Back", callback_data="mona:home")]]),
            )
        else:
            await _edit(q, _admin_overview_text(user), _admin_overview_keyboard())
    except Exception:
        log.exception("monitor admin callback failed data=%s", data[:40])
        try:
            await _edit(
                q,
                _panel("MONITOR ADMIN", None, "Something went wrong. Open monitor admin again."),
                InlineKeyboardMarkup([[InlineKeyboardButton("Monitor admin", callback_data="mona:home")]]),
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Text state handler
# ---------------------------------------------------------------------------


async def _reply_account(message, uid, aid, note=None):
    acct = get_account_copy(uid, aid)
    if not acct:
        await message.reply_text(
            _panel("ACCOUNT", None, "Account was not found."),
            parse_mode=ParseMode.HTML,
            reply_markup=_dashboard_keyboard(),
        )
        return
    await message.reply_text(
        _account_detail_text(uid, acct, note=note),
        parse_mode=ParseMode.HTML,
        reply_markup=_account_keyboard(acct),
    )


async def _handle_add_username(message, user, raw_username):
    engine = _eng()
    uid = str(user.id)
    progress = await message.reply_text(
        _panel("ADDING ACCOUNT", [("USERNAME", str(raw_username)[:40])], "Fetching the initial public profile snapshot."),
        parse_mode=ParseMode.HTML,
    )
    try:
        ok, data = await asyncio.to_thread(engine.add_account, uid, raw_username, _b().is_admin(user))
    except Exception:
        log.exception("monitor add failed")
        ok, data = False, "Could not add the account due to an unexpected error."
    if not ok:
        await progress.edit_text(
            _panel("ACCOUNT NOT ADDED", [("REASON", data)], "Check the username, your monitoring limit, or try again later."),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Try again", callback_data="mon:add")],
                    [InlineKeyboardButton("Monitor home", callback_data="mon:home")],
                ]
            ),
        )
        return
    acct = get_account_copy(uid, str(data.get("id")))
    if not acct:
        await progress.edit_text(
            _panel("ACCOUNT ADDED", [("USERNAME", "@" + str(data.get("username")))], "Open My accounts."),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("My accounts", callback_data="mon:list")]]),
        )
        return
    await progress.edit_text(
        _account_detail_text(uid, acct, note="Account added and initial snapshot captured."),
        parse_mode=ParseMode.HTML,
        reply_markup=_account_keyboard(acct),
    )


def _parse_quiet(raw):
    text = str(raw or "").strip().lower()
    if text in ("off", "none", "disable", "disabled", "clear"):
        return True, (None, None)
    match = re.fullmatch(r"(\d{1,2})(?::\d{2})?\s*(?:-|–|to)\s*(\d{1,2})(?::\d{2})?", text)
    if not match:
        return False, None
    start = int(match.group(1))
    end = int(match.group(2))
    if not (0 <= start <= 23 and 0 <= end <= 23):
        return False, None
    if start == end:
        return False, None
    return True, (start, end)


def _parse_date_range(raw):
    dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", str(raw or ""))
    if not dates or len(dates) > 2:
        return None
    try:
        d1 = datetime.strptime(dates[0], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        since_ts = int(d1.timestamp())
        if len(dates) == 2:
            d2 = datetime.strptime(dates[1], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            until_ts = int(d2.timestamp()) + 86399
        else:
            until_ts = 0
    except ValueError:
        return None
    if until_ts and since_ts > until_ts:
        return None
    label = f"{dates[0]} to {dates[1]}" if len(dates) == 2 else f"From {dates[0]}"
    return {"since_ts": since_ts, "until_ts": until_ts, "label": label}


async def handle_text_state(update, context):
    user = update.effective_user
    uid = str(user.id)
    state = context.user_data.get("monitor_state")
    if not isinstance(state, dict):
        context.user_data.pop("monitor_state", None)
        return False
    kind = state.get("type")
    message = update.message
    text = (message.text or "").strip()
    if not _can_access(user):
        _clear_state(context)
        await message.reply_text(
            _b().access_required_text(_b().access_state(user)),
            parse_mode=ParseMode.HTML,
            reply_markup=_b().access_required_keyboard(),
        )
        return True
    engine = _eng()

    if kind == "add_account":
        _clear_state(context)
        await _handle_add_username(message, user, text)
        return True

    if kind == "int_custom":
        aid, cat = state.get("aid"), state.get("cat")
        seconds = mc.parse_interval_input(text)
        acct = get_account_copy(uid, aid)
        if seconds is None:
            await message.reply_text(
                _panel(
                    "INVALID INTERVAL",
                    [("INPUT", "20s to 7d (for example 45s, 5m, 2h)")],
                    "Send a valid interval for this category.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mon:intc:{aid}:{cat}")]]),
            )
            return True
        if not acct or cat not in mc.CATEGORY_KEYS:
            _clear_state(context)
            await message.reply_text(_panel("INTERVALS", None, "Account or category not found."), parse_mode=ParseMode.HTML)
            return True
        engine.set_interval(uid, aid, cat, seconds, is_admin=False)
        _clear_state(context)
        acct = get_account_copy(uid, aid)
        await message.reply_text(
            _interval_category_text(acct, cat),
            parse_mode=ParseMode.HTML,
            reply_markup=_interval_category_keyboard(aid, cat),
        )
        return True

    if kind == "hist_date":
        parsed = _parse_date_range(text)
        if not parsed:
            await message.reply_text(
                _panel(
                    "INVALID DATE RANGE",
                    [("FORMAT", "YYYY-MM-DD or YYYY-MM-DD to YYYY-MM-DD")],
                    "Send a valid UTC date or date range.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:hist")]]),
            )
            return True
        flt = context.user_data.setdefault("mon_hist_filter", {})
        flt["since_key"] = "custom"
        flt.update(parsed)
        _clear_state(context)
        await message.reply_text(
            _history_menu_text(uid, context),
            parse_mode=ParseMode.HTML,
            reply_markup=_history_menu_keyboard(),
        )
        return True

    if kind in ("quiet_user", "quiet_account"):
        ok, parsed = _parse_quiet(text)
        back = "mon:notify" if kind == "quiet_user" else f"mon:anot:{state.get('aid')}"
        if not ok:
            await message.reply_text(
                _panel(
                    "INVALID QUIET HOURS",
                    [("FORMAT", "23-7 or 23:00-07:00 UTC"), ("DISABLE", "off")],
                    "Send the quiet hours again.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=back)]]),
            )
            return True
        start, end = parsed
        if kind == "quiet_user":
            engine.set_user_pref(uid, {"quiet_start": start, "quiet_end": end})
            _clear_state(context)
            await message.reply_text(
                _notify_text(uid=uid),
                parse_mode=ParseMode.HTML,
                reply_markup=_notify_keyboard(),
            )
        else:
            aid = state.get("aid")
            acct = get_account_copy(uid, aid)
            if not acct:
                _clear_state(context)
                await message.reply_text(_panel("NOTIFICATIONS", None, "Account not found."), parse_mode=ParseMode.HTML)
                return True
            engine.set_account_notify(uid, aid, {"quiet_start": start, "quiet_end": end})
            _clear_state(context)
            acct = get_account_copy(uid, aid)
            await message.reply_text(
                _notify_text(account=acct),
                parse_mode=ParseMode.HTML,
                reply_markup=_notify_keyboard(account=acct),
            )
        return True

    if kind == "coll_name":
        ok, msg = engine.create_collection(uid, text)
        if not ok:
            await message.reply_text(
                _panel("NEW COLLECTION", [("ERROR", msg)], "Send the collection name again."),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mon:coll")]]),
            )
            return True
        _clear_state(context)
        await message.reply_text(
            _collections_text(uid),
            parse_mode=ParseMode.HTML,
            reply_markup=_collections_keyboard(uid),
        )
        return True

    if kind == "tpl_name":
        aid = state.get("aid")
        ok, msg = engine.create_template_from_account(uid, aid, text)
        if not ok:
            await message.reply_text(
                _panel("SAVE TEMPLATE", [("ERROR", msg)], "Send the template name again."),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mon:acc:{aid}")]]),
            )
            return True
        _clear_state(context)
        await _reply_account(message, uid, aid, note="Template saved.")
        return True

    if kind == "admin_dint":
        if not _b().is_admin(user):
            _clear_state(context)
            return True
        seconds = mc.parse_interval_input(text)
        if seconds is None:
            await message.reply_text(
                _panel(
                    "INVALID INTERVAL",
                    [("INPUT", "20s to 7d")],
                    "Send the default interval again.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mona:dint")]]),
            )
            return True
        engine.admin_set_default_interval(seconds, user.id)
        _clear_state(context)
        await message.reply_text(
            _admin_default_interval_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=_admin_default_interval_keyboard(),
        )
        return True

    if kind == "admin_dlimit":
        if not _b().is_admin(user):
            _clear_state(context)
            return True
        try:
            limit = int(text)
        except ValueError:
            limit = -1
        ok, msg = engine.admin_set_default_limit(limit, user.id)
        if not ok:
            await message.reply_text(
                _panel("DEFAULT USER LIMIT", [("ERROR", msg), ("INPUT", "1-100")], "Send the limit again."),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="mona:dlimit")]]),
            )
            return True
        _clear_state(context)
        await message.reply_text(
            _admin_default_limit_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=_admin_default_limit_keyboard(),
        )
        return True

    if kind == "admin_ulimit":
        if not _b().is_admin(user):
            _clear_state(context)
            return True
        target = state.get("target")
        try:
            limit = int(text)
        except ValueError:
            limit = -1
        ok, msg = engine.admin_set_user_limit(target, limit, user.id)
        if not ok:
            await message.reply_text(
                _panel("USER MONITORING LIMIT", [("ERROR", msg), ("INPUT", "0-100")], "Send the limit again."),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data=f"mona:user:{target}")]]),
            )
            return True
        _clear_state(context)
        panel_text, kb = _admin_user_detail(target)
        await message.reply_text(panel_text, parse_mode=ParseMode.HTML, reply_markup=kb)
        return True

    _clear_state(context)
    return False


# ---------------------------------------------------------------------------
# Command + notification delivery
# ---------------------------------------------------------------------------


async def cmd_monitor(update, context):
    user = update.effective_user
    _b().touch_user(user)
    if not _can_access(user):
        state = _b().access_state(user)
        await update.message.reply_text(
            _b().access_required_text(state),
            parse_mode=ParseMode.HTML,
            reply_markup=_b().access_required_keyboard(),
        )
        return
    args = context.args or []
    if args:
        await _handle_add_username(update.message, user, " ".join(args))
        return
    await update.message.reply_text(
        _dashboard_text(user),
        parse_mode=ParseMode.HTML,
        reply_markup=_dashboard_keyboard(),
    )


def send_telegram_alert(chat_id, text, photo=None):
    """Sync Telegram Bot API delivery for background monitoring alerts."""
    b = _b()
    token = b.BOT_TOKEN
    if not token:
        log.warning("telegram alert skipped: BOT_TOKEN missing")
        return False
    base = "https://api.telegram.org/bot" + token + "/"
    try:
        if photo:
            if len(text) <= 900:
                resp = requests.post(
                    base + "sendPhoto",
                    data={"chat_id": chat_id, "caption": text, "parse_mode": "HTML"},
                    files={"photo": ("snapshot.jpg", photo, "image/jpeg")},
                    timeout=30,
                )
                if resp.status_code == 200:
                    return True
                log.warning("telegram alert photo failed status=%s", resp.status_code)
                # Fall through to send the alert as text if the photo failed.
            else:
                resp = requests.post(
                    base + "sendPhoto",
                    data={"chat_id": chat_id},
                    files={"photo": ("snapshot.jpg", photo, "image/jpeg")},
                    timeout=30,
                )
                if resp.status_code != 200:
                    log.warning("telegram alert photo failed status=%s", resp.status_code)
        resp = requests.post(
            base + "sendMessage",
            json={
                "chat_id": chat_id,
                "text": str(text)[:4096],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            log.warning("telegram alert failed status=%s", resp.status_code)
            return False
        return True
    except Exception as exc:
        log.warning("telegram alert error %s", type(exc).__name__)
        return False
