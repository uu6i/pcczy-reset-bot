#!/usr/bin/env python3
# Instagram password-reset Telegram bot
# branding: @cummingniggas

import asyncio
import base64
import copy
import html
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import requests
from requests.exceptions import TooManyRedirects
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update

import monitor_core
import monitor_engine
import monitor_ui
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_USERNAME = "cummingniggas"
DATA_FILE = Path(os.environ.get("DATA_FILE", str(Path(__file__).with_name("ig_reset_data.json"))))

DEFAULT_COOKIES = os.environ.get("DEFAULT_COOKIES", "").strip()
UPDATED_AT = '30 Dec 2026, 10:59'

STATE_GITHUB_TOKEN = os.environ.get("STATE_GITHUB_TOKEN", "").strip()
STATE_GITHUB_REPO = os.environ.get("STATE_GITHUB_REPO", "").strip()
STATE_GITHUB_PATH = os.environ.get("STATE_GITHUB_PATH", "ig_reset_data.json").strip()
STATE_GITHUB_BRANCH = os.environ.get("STATE_GITHUB_BRANCH", "main").strip()
_STATE_LOCK = threading.Lock()
_SAVE_LOCK = threading.RLock()
_MONITOR_LOCK = threading.Lock()
MONITOR = None
_STATE_SHA = None

SEARCH_URL = "https://www.instagram.com/async/wbloks/fetch/?appid=com.bloks.www.caa.ar.search.async&type=action&__bkv=267deda8f69a9cc0fb28979c97e7be0752d19fff71f75baaa40176a08ac05b56"
CONFIRM_URL = "https://www.instagram.com/async/wbloks/fetch/?appid=com.bloks.www.caa.ar.authentication_confirmation&type=app&__bkv=267deda8f69a9cc0fb28979c97e7be0752d19fff71f75baaa40176a08ac05b56"
SEARCH_BODY = 'params=%7B%22params%22%3A%22%7B%5C%22server_params%5C%22%3A%7B%5C%22event_request_id%5C%22%3A%5C%224077daa2-ee1c-4206-8700-a83cf2b4af56%5C%22%2C%5C%22INTERNAL__latency_qpl_marker_id%5C%22%3A36707139%2C%5C%22INTERNAL__latency_qpl_instance_id%5C%22%3A%5C%22176834212300105%5C%22%2C%5C%22device_id%5C%22%3A%5C%22ay5bkgABAAEtuBDk3DnW3Ei1l37z%5C%22%2C%5C%22family_device_id%5C%22%3Anull%2C%5C%22offline_experiment_group%5C%22%3Anull%2C%5C%22layered_homepage_experiment_group%5C%22%3Anull%2C%5C%22is_platform_login%5C%22%3A0%2C%5C%22is_from_logged_in_switcher%5C%22%3A0%2C%5C%22is_from_logged_out%5C%22%3A0%2C%5C%22access_flow_version%5C%22%3A%5C%22pre_mt_behavior%5C%22%2C%5C%22login_surface%5C%22%3A%5C%22unknown%5C%22%2C%5C%22context_data%5C%22%3A%5C%22AdAQzzjGWlj6A3DerKo80z_vAvrJLTItQm8OBXgMmRaCazGz8AcxhoubMcvrhKGd5Qxx3vGfg1ngycI9kJNXYYh1Loq4sD_Uxo3BjAFYby3Z5aAuPCu92kl_a_amJBGA1VKYa4pBHxNnIV9ftZ3J7TrOy-g9mabdk9f3Td_yePdf9KMATvb3fYccixHamnkmQc_EysViYRO6KOfXodwmdWw0Y4BoMtxEg0mV-LJBx9A5JUIcBHp7wrE4qLWmRDRGZBhTEvgLGK2iYRBza07A0KokpfM62iMoAuFZuaQz-LthexA21e4uuBt9SVfzJlukea_rRA3xZPXsOWDSWNf-1a_ZB9h8k2j3kw7T3tf22yeTQmLLzjFiPVJdDn2XaLEd4u0c1hx0qo7oedmQyZLSHDwjFbCTS9LZOe06sLU-3o7nENwwYFHW71Mztzh8P2wJH_l1pPs5xfjtDTxZCgWH6Xmk_OTiadP164iizL4QANWQIgjbjubNl2ogrP-X5HnNMR1CyFnz3bmVVFlZX3HI4-B4svErrA1yRGudOzBYs5tI6ms%7Carm%5C%22%7D%2C%5C%22client_input_params%5C%22%3A%7B%5C%22zero_balance_state%5C%22%3Anull%2C%5C%22search_query%5C%22%3A%5C%22mhhffgb%40gmail.com%5C%22%2C%5C%22fetched_email_list%5C%22%3A%5B%5D%2C%5C%22fetched_email_token_list%5C%22%3A%7B%7D%2C%5C%22sso_accounts_auth_data%5C%22%3A%5B%5D%2C%5C%22sfdid%5C%22%3A%5C%22%5C%22%2C%5C%22text_input_id%5C%22%3A%5C%22t8tpij%3A101%5C%22%2C%5C%22encrypted_msisdn%5C%22%3A%5C%22%5C%22%2C%5C%22headers_infra_flow_id%5C%22%3A%5C%22%5C%22%2C%5C%22was_headers_prefill_available%5C%22%3A0%2C%5C%22was_headers_prefill_used%5C%22%3A0%2C%5C%22ig_oauth_token%5C%22%3A%5B%5D%2C%5C%22android_build_type%5C%22%3A%5C%22%5C%22%2C%5C%22is_whatsapp_installed%5C%22%3A0%2C%5C%22device_network_info%5C%22%3Anull%2C%5C%22accounts_list%5C%22%3A%5B%5D%2C%5C%22is_oauth_without_permission%5C%22%3A0%2C%5C%22search_screen_type%5C%22%3A%5C%22mobile%5C%22%2C%5C%22ig_vetted_device_nonce%5C%22%3A%5C%22%5C%22%2C%5C%22gms_incoming_call_retriever_eligibility%5C%22%3A%5C%22client_not_supported%5C%22%2C%5C%22auth_secure_device_id%5C%22%3A%5C%22%5C%22%2C%5C%22blocked_uids%5C%22%3A%5B%5D%2C%5C%22waterfall_id%5C%22%3A%5C%22edbf00a4-cd8e-41bb-bc9d-a8e2069337b0%5C%22%2C%5C%22cloud_trust_token%5C%22%3Anull%2C%5C%22network_bssid%5C%22%3Anull%2C%5C%22lois_settings%5C%22%3A%7B%5C%22lois_token%5C%22%3A%5C%22%5C%22%7D%2C%5C%22aac%5C%22%3A%5C%22%5C%22%7D%7D%22%7D&fb_dtsg=NAfySFaP2LlDlY_ddk36BhWGkephW_kTzeTvr-7NU_tOBXvo8cFLMIA%3A17843683195144578%3A1798274191&jazoest=26363&lsd=HNZ0whW0KGRW56ouoh40lS&__d=www&__a=1&__user=0&__req=9&__comet_req=7&__crn=comet.igweb.PolarisWebBloksAccountRecoveryRoute&__rev=1060937665&__ccg=GOOD&dpr=3&__hs=20815.HYP%3Ainstagram_web_pkg.2.1...0&__hsi=7724357321952038011&__s=xr7uvj%3A07yvxi%3Agrve8w'
CONFIRM_BODY = 'params=%7B%22params%22%3A%22%7B%5C%22server_params%5C%22%3A%7B%5C%22device_id%5C%22%3A%5C%22ay5bkgABAAEtuBDk3DnW3Ei1l37z%5C%22%2C%5C%22waterfall_id%5C%22%3A%5C%22edbf00a4-cd8e-41bb-bc9d-a8e2069337b0%5C%22%2C%5C%22is_platform_login%5C%22%3A0%2C%5C%22is_from_logged_out%5C%22%3A0%2C%5C%22access_flow_version%5C%22%3A%5C%22pre_mt_behavior%5C%22%2C%5C%22login_surface%5C%22%3A%5C%22account_recovery%5C%22%2C%5C%22login_entry_point%5C%22%3A%5C%22account_recovery%5C%22%2C%5C%22context_data%5C%22%3A%5C%22%5C%22%2C%5C%22back_nav_action%5C%22%3A%5C%22BACK%5C%22%2C%5C%22INTERNAL_INFRA_screen_id%5C%22%3Anull%7D%2C%5C%22client_input_params%5C%22%3A%7B%5C%22lois_settings%5C%22%3A%7B%5C%22lois_token%5C%22%3A%5C%22%5C%22%7D%2C%5C%22aac%5C%22%3A%5C%22%5C%22%7D%7D%22%7D&fb_dtsg=NAfySFaP2LlDlY_ddk36BhWGkephW_kTzeTvr-7NU_tOBXvo8cFLMIA%3A17843683195144578%3A1798274191&jazoest=26363&lsd=HNZ0whW0KGRW56ouoh40lS&__d=www&__a=1&__user=0&__req=c&__comet_req=7&__crn=comet.igweb.PolarisWebBloksAccountRecoveryRoute&__rev=1060937665&__ccg=GOOD&dpr=3&__hs=20815.HYP%3Ainstagram_web_pkg.2.1...0&__hsi=7724357321952038011&__s=xr7uvj%3A07yvxi%3Agrve8w'

UA = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36"
REQUEST_TIMEOUT = 25

STORE = {
    "cookies": DEFAULT_COOKIES,
    "cookies_updated": UPDATED_AT,
    "cookies_status": "loaded",
    "admins": [],
    "invites": {},
    "users": {},
    "reviews": {},
    "complaints": {},
    "stats": {},
    "monitor": monitor_core.default_monitor_state(),
}

STAT_KEYS = (
    "resets_total",
    "resets_ok",
    "resets_rate_limited",
    "resets_not_found",
    "resets_gated",
    "resets_invalid_cookies",
    "resets_error",
)

log = logging.getLogger("ig_reset_bot")


class CookieError(Exception):
    pass


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def _state_remote_enabled():
    return bool(STATE_GITHUB_TOKEN and STATE_GITHUB_REPO)


def _state_headers():
    return {
        "Authorization": "Bearer " + STATE_GITHUB_TOKEN,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _github_load_state():
    global _STATE_SHA
    if not _state_remote_enabled():
        return None
    url = (
        "https://api.github.com/repos/"
        + STATE_GITHUB_REPO
        + "/contents/"
        + urllib.parse.quote(STATE_GITHUB_PATH)
    )
    last_exc = None
    for attempt in range(2):
        try:
            resp = requests.get(
                url,
                headers=_state_headers(),
                params={"ref": STATE_GITHUB_BRANCH},
                timeout=20,
            )
            if resp.status_code != 200:
                log.warning("state load failed status=%s", resp.status_code)
                if resp.status_code >= 500 and attempt == 0:
                    time.sleep(0.5)
                    continue
                return None
            body = resp.json()
            raw = base64.b64decode(body.get("content", ""))
            data = json.loads(raw.decode("utf-8"))
            _STATE_SHA = body.get("sha")
            return data if isinstance(data, dict) else None
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.5)
    if last_exc is not None:
        log.warning("state load failed: %s", type(last_exc).__name__)
    return None


def _github_save_state(payload):
    global _STATE_SHA
    if not _state_remote_enabled():
        return
    url = (
        "https://api.github.com/repos/"
        + STATE_GITHUB_REPO
        + "/contents/"
        + urllib.parse.quote(STATE_GITHUB_PATH)
    )
    content = base64.b64encode(
        json.dumps(payload, indent=2).encode("utf-8")
    ).decode("ascii")
    with _STATE_LOCK:
        try:
            for attempt in range(2):
                if _STATE_SHA is None:
                    current = requests.get(
                        url,
                        headers=_state_headers(),
                        params={"ref": STATE_GITHUB_BRANCH},
                        timeout=20,
                    )
                    if current.status_code == 200:
                        _STATE_SHA = current.json().get("sha")
                    elif current.status_code != 404:
                        log.warning("state save lookup status=%s", current.status_code)
                        return
                body = {
                    "message": "Update reset bot state",
                    "content": content,
                    "branch": STATE_GITHUB_BRANCH,
                }
                if _STATE_SHA:
                    body["sha"] = _STATE_SHA
                resp = requests.put(
                    url, headers=_state_headers(), json=body, timeout=25
                )
                if resp.status_code in (200, 201):
                    _STATE_SHA = resp.json().get("content", {}).get("sha")
                    return
                if resp.status_code in (409, 422) and attempt == 0:
                    current = requests.get(
                        url,
                        headers=_state_headers(),
                        params={"ref": STATE_GITHUB_BRANCH},
                        timeout=20,
                    )
                    if current.status_code == 200:
                        _STATE_SHA = current.json().get("sha")
                        continue
                log.warning("state save failed status=%s", resp.status_code)
                return
        except Exception:
            log.exception("state save failed")


def load_store():
    data = _github_load_state()
    if data is None and DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = None
    if not isinstance(data, dict):
        return
    cookies = data.get("cookies")
    if isinstance(cookies, str) and "sessionid=" in cookies:
        STORE["cookies"] = cookies
    STORE["cookies_updated"] = (
        data.get("cookies_updated") or data.get("updated_at") or UPDATED_AT
    )
    STORE["cookies_status"] = data.get("cookies_status") or "loaded"
    admins = []
    for item in data.get("admins", []):
        if str(item).isdigit():
            admins.append(int(item))
    STORE["admins"] = admins
    if isinstance(data.get("invites"), dict):
        STORE["invites"] = data["invites"]
    if isinstance(data.get("users"), dict):
        STORE["users"] = data["users"]
    if isinstance(data.get("reviews"), dict):
        STORE["reviews"] = data["reviews"]
    if isinstance(data.get("complaints"), dict):
        STORE["complaints"] = data["complaints"]
    if isinstance(data.get("stats"), dict):
        stats = {k: int(data["stats"].get(k, 0) or 0) for k in STAT_KEYS}
        STORE["stats"] = stats
    if isinstance(data.get("monitor"), dict):
        STORE["monitor"] = data["monitor"]
    else:
        STORE.setdefault("monitor", monitor_core.default_monitor_state())
    if MONITOR is not None:
        MONITOR.ensure_state()

    for part in os.environ.get("ADMIN_ID", "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in STORE["admins"]:
            STORE["admins"].append(int(part))


def save_store(remote=True):
    with _SAVE_LOCK:
        stats = {k: int(STORE.get("stats", {}).get(k, 0) or 0) for k in STAT_KEYS}
        STORE["stats"] = stats
        raw_monitor = STORE.get("monitor") or monitor_core.default_monitor_state()
        monitor_copy = raw_monitor
        for attempt in range(3):
            try:
                monitor_copy = copy.deepcopy(raw_monitor)
                break
            except Exception:
                if attempt == 2:
                    log.warning("monitor state copy failed; saving last reference")
                else:
                    time.sleep(0.02)
        payload = {
            "cookies": STORE["cookies"],
            "cookies_updated": STORE.get("cookies_updated"),
            "cookies_status": STORE.get("cookies_status", "loaded"),
            "admins": STORE.get("admins", []),
            "invites": STORE.get("invites", {}),
            "users": STORE.get("users", {}),
            "reviews": STORE.get("reviews", {}),
            "complaints": STORE.get("complaints", {}),
            "stats": stats,
            "monitor": monitor_copy,
        }
        serialized = None
        for attempt in range(3):
            try:
                serialized = json.dumps(payload, indent=2)
                break
            except Exception:
                if attempt == 2:
                    log.exception("state serialization failed")
                else:
                    time.sleep(0.05)
        if serialized is None:
            return
        tmp = DATA_FILE.with_name(DATA_FILE.name + ".tmp")
        try:
            tmp.write_text(serialized, encoding="utf-8")
            os.replace(tmp, DATA_FILE)
            try:
                os.chmod(DATA_FILE, 0o600)
            except OSError:
                pass
        except OSError:
            pass
        if remote:
            _github_save_state(payload)


def get_monitor():
    global MONITOR
    with _MONITOR_LOCK:
        if MONITOR is None:
            MONITOR = monitor_engine.MonitorEngine(
                STORE,
                save_store,
                notifier=monitor_ui.send_telegram_alert,
            )
        return MONITOR


def start_monitor_scheduler():
    engine = get_monitor()
    engine.ensure_state()
    engine.start()
    return engine


def is_admin(user):
    if user is None:
        return False
    username = (user.username or "").lower()
    if username == ADMIN_USERNAME.lower():
        if user.id not in STORE["admins"]:
            STORE["admins"].append(user.id)
            save_store()
        return True
    return user.id in STORE.get("admins", [])


def touch_user(user):
    if is_admin(user):
        return None
    uid = str(user.id)
    rec = STORE["users"].get(uid)
    changed = False
    if not isinstance(rec, dict):
        rec = {"first_seen": int(time.time())}
        STORE["users"][uid] = rec
        changed = True
    username = user.username or ""
    if username and rec.get("username") != username:
        rec["username"] = username
        changed = True
    if changed:
        save_store()
    return rec


def now_ts():
    return int(time.time())


def fmt_time(ts):
    try:
        return time.strftime("%d %b %Y, %H:%M", time.localtime(int(ts)))
    except Exception:
        return "-"


def fmt_day(ts):
    try:
        return time.strftime("%d %b", time.localtime(int(ts)))
    except Exception:
        return "-"


def fmt_duration(hours):
    hours = int(hours)
    if hours % 24 == 0:
        days = hours // 24
        return f"{days} day" if days == 1 else f"{days} days"
    return f"{hours} hour" if hours == 1 else f"{hours} hours"


def fmt_duration_short(hours):
    hours = int(hours)
    if hours % 24 == 0:
        return f"{hours // 24}d"
    return f"{hours}h"


def mask_email(value):
    if not value or "@" not in value:
        text = str(value or "")
        if len(text) <= 2:
            return "***"
        return text[0] + "***"
    local, domain = value.split("@", 1)
    keep = local[0] if local else ""
    return f"{keep}***@{domain}"


# ---------------------------------------------------------------------------
# Cookie parsing and Instagram reset engine
# ---------------------------------------------------------------------------


def parse_cookies(raw):
    raw = raw.strip().lstrip("\ufeff")
    if not raw:
        raise ValueError("Empty cookie input")

    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except Exception:
            data = None
        if isinstance(data, dict) and isinstance(data.get("cookies"), (list, dict)):
            data = data["cookies"]
        pairs = {}
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, (str, int, float)):
                    pairs[str(k)] = str(v)
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and "name" in item and "value" in item:
                    pairs[str(item["name"])] = str(item["value"])
        if pairs:
            return "; ".join(f"{k}={v}" for k, v in pairs.items())

    raw_lines = [ln for ln in raw.splitlines() if ln.strip()]
    tab_lines = []
    for ln in raw_lines:
        s = ln.strip()
        if s.startswith("#HttpOnly_"):
            s = s[len("#HttpOnly_"):]
        elif s.startswith("#"):
            continue
        if "\t" in s and len(s.split("\t")) >= 7:
            tab_lines.append(s)
    if tab_lines:
        pairs = {}
        for ln in tab_lines:
            parts = ln.split("\t")
            pairs[parts[5].strip()] = parts[6].strip()
        if pairs:
            return "; ".join(f"{k}={v}" for k, v in pairs.items())

    text = re.sub(r"(?im)^\s*cookie\s*:\s*", "", raw)
    text = "; ".join(ln.strip() for ln in text.splitlines() if ln.strip())
    pairs = {}
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        if not k or any(c in k for c in " \t\r\n"):
            continue
        pairs[k] = v.strip()
    if not pairs:
        raise ValueError("No cookies found in that input")
    return "; ".join(f"{k}={v}" for k, v in pairs.items())


def cookie_dict(cookie_str):
    out = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _get_headers(csrf, cookie_str):
    return {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": cookie_str,
        "X-CSRFToken": csrf,
        "X-IG-App-ID": "936619743392459",
        "X-Requested-With": "XMLHttpRequest",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
    }


def _post_headers(tokens, cookie_str):
    return {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "Origin": "https://www.instagram.com",
        "Referer": "https://www.instagram.com/accounts/password/reset/",
        "X-CSRFToken": tokens["csrf"],
        "X-IG-App-ID": "936619743392459",
        "X-Requested-With": "XMLHttpRequest",
        "sec-ch-ua": '"Chromium";v="159", "Not:A-Brand";v="24"',
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": '"Android"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "Cookie": cookie_str,
    }


def _session_cookie_str(base_cookie_str, session):
    merged = cookie_dict(base_cookie_str)
    for cookie in session.cookies:
        merged[cookie.name] = cookie.value
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def _solve_rd_challenge(session, cookie_str, resp):
    if resp.status_code != 403 or "__rd_verify_" not in resp.text:
        return cookie_str, resp
    match = re.search(r"fetch\('(/__rd_verify_[^']+)'", resp.text)
    if not match:
        return cookie_str, resp
    challenge_url = "https://www.instagram.com" + match.group(1)
    try:
        session.post(
            challenge_url,
            headers={
                "User-Agent": UA,
                "Referer": "https://www.instagram.com/accounts/password/reset/",
                "Cookie": cookie_str,
            },
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException:
        return cookie_str, resp
    updated = _session_cookie_str(cookie_str, session)
    try:
        retry = session.get(
            "https://www.instagram.com/accounts/password/reset/",
            headers=_get_headers(cookie_dict(updated).get("csrftoken", ""), updated),
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
        )
    except requests.RequestException:
        return updated, resp
    return updated, retry


def load_tokens(cookie_str):
    cookies = cookie_dict(cookie_str)
    csrf = cookies.get("csrftoken", "")
    if not cookies.get("sessionid"):
        raise CookieError("sessionid is missing")
    if not csrf:
        raise CookieError("csrftoken is missing")
    session = requests.Session()
    for key, value in cookies.items():
        session.cookies.set(key, value, domain=".instagram.com")
    try:
        resp = session.get(
            "https://www.instagram.com/accounts/password/reset/",
            headers=_get_headers(csrf, cookie_str),
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
        )
    except TooManyRedirects:
        raise CookieError("Instagram redirect loop detected — cookies may be expired or invalid.")
    except requests.RequestException as exc:
        raise CookieError("Network error while verifying cookies") from exc

    cookie_str, resp = _solve_rd_challenge(session, cookie_str, resp)
    if resp.status_code == 403:
        raise CookieError("Instagram rejected the request (HTTP 403)")
    if resp.status_code != 200:
        raise CookieError(f"Instagram returned HTTP {resp.status_code}")
    if "/accounts/password/reset" not in resp.url:
        raise CookieError("Session is logged out or expired")

    cookies = cookie_dict(cookie_str)
    csrf = cookies.get("csrftoken", csrf)
    text = resp.text
    m_fb = re.search(r'"DTSGIn(?:itial)?Data",\[\],\{"token":"([^"]+)"', text)
    m_lsd = re.search(r'"LSD",\[\],\{"token":"([^"]+)"', text)
    if not m_fb or not m_lsd:
        raise CookieError("Session tokens not found; cookies are invalid")

    fb_dtsg = m_fb.group(1)
    lsd = m_lsd.group(1)
    jazoest = "2" + str(sum(ord(c) for c in fb_dtsg))
    return {
        "fb_dtsg": fb_dtsg,
        "lsd": lsd,
        "jazoest": jazoest,
        "csrf": csrf,
        "cookie": cookie_str,
        "user_id": cookies.get("ds_user_id", ""),
    }


def _build_body(template_body, tokens, search_query=None, context_data=None):
    q = urllib.parse.parse_qs(template_body, keep_blank_values=True)
    q = {k: v[0] for k, v in q.items()}
    q["fb_dtsg"] = tokens["fb_dtsg"]
    q["jazoest"] = tokens["jazoest"]
    q["lsd"] = tokens["lsd"]

    outer = json.loads(q["params"])
    inner = json.loads(outer["params"])
    if search_query is not None:
        inner["client_input_params"]["search_query"] = search_query
    if context_data is not None:
        inner["server_params"]["context_data"] = context_data
    outer["params"] = json.dumps(inner, separators=(",", ":"))
    q["params"] = json.dumps(outer, separators=(",", ":"))
    return urllib.parse.urlencode(q)


def extract_contact(text):
    m = re.search(
        r"We sent a code to ([A-Za-z0-9._%+\-]+(?:\\u0040|@)[A-Za-z0-9.\-]+)",
        text,
    )
    return m.group(1).replace("\\u0040", "@").rstrip(".") if m else ""


def _is_html_response(resp):
    head = resp.text[:300].lstrip().lower()
    return head.startswith("<!doctype html") or head.startswith("<html")


def _json_error(text):
    try:
        head = text[:400]
        if head.startswith("for (;;);"):
            head = head[9:]
        m = re.search(r'"error"\s*:\s*(\d+)', head)
        if m and m.group(1) not in ("0",):
            return m.group(1)
    except Exception:
        pass
    return ""


def reset_account(target, cookie_str):
    try:
        tokens = load_tokens(cookie_str)
    except CookieError as exc:
        return {
            "status": "invalid_cookies",
            "message": str(exc),
            "contact": "",
        }

    cookie_str = tokens.get("cookie") or cookie_str
    headers = _post_headers(tokens, cookie_str)
    lookup = target.lower() if "@" not in target else target
    try:
        body = _build_body(SEARCH_BODY, tokens, search_query=lookup)
        r1 = requests.post(
            SEARCH_URL,
            data=body.encode(),
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
    except TooManyRedirects:
        return {
            "status": "invalid_cookies",
            "message": "Instagram redirect loop detected — cookies may be expired or invalid.",
            "contact": "",
        }
    except requests.RequestException as exc:
        return {
            "status": "error",
            "message": f"Network error during lookup: {exc.__class__.__name__}",
            "contact": "",
        }

    if r1.status_code == 403:
        return {
            "status": "invalid_cookies",
            "message": "Instagram rejected the lookup (HTTP 403)",
            "contact": "",
        }
    if r1.status_code != 200:
        return {
            "status": "error",
            "message": f"Lookup failed (HTTP {r1.status_code})",
            "contact": "",
        }
    if _is_html_response(r1) or not r1.url.startswith(SEARCH_URL.split("?")[0]):
        return {
            "status": "invalid_cookies",
            "message": "Session is logged out or expired",
            "contact": "",
        }

    text = r1.text
    if re.search(r'"error"\s*:\s*1357\d+', text[:500]):
        return {
            "status": "invalid_cookies",
            "message": "Instagram rejected the session cookies",
            "contact": "",
        }

    # Instagram blocks automatic code delivery after repeated requests for the
    # same account/session. The search response flags this before any code is
    # accepted for delivery, so report it honestly instead of claiming success.
    if "initiate_view_code_send_failure" in text or "code_send_fail" in text:
        return {
            "status": "rate_limited",
            "message": "Instagram temporarily blocked the reset code send",
            "contact": "",
        }
    if (
        "Confirm your account" in text
        or "account_recovery_lookup_uhl_eligible_only" in text
    ):
        return {
            "status": "gated",
            "message": "Instagram requires its secure confirmation step for this account",
            "contact": "",
        }
    if "couldn't find" in text or (
        "search_failure" in text
        and "authentication_confirmation" not in text
    ):
        return {
            "status": "not_found",
            "message": "Account not found or not eligible for reset",
            "contact": "",
        }
    if "com.bloks.www.caa.ar.authentication_confirmation" not in text:
        return {
            "status": "not_found",
            "message": "Account not found or not eligible for reset",
            "contact": "",
        }

    m_tok = re.search(r"(Ad[A-Za-z0-9_\-]+\|arm)", text)
    if not m_tok:
        return {
            "status": "error",
            "message": "Confirmation token missing from lookup response",
            "contact": "",
        }
    context_data = m_tok.group(1)

    try:
        confirm_body = _build_body(
            CONFIRM_BODY,
            tokens,
            context_data=context_data,
        )
        r2 = requests.post(
            CONFIRM_URL,
            data=confirm_body.encode(),
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
    except TooManyRedirects:
        return {
            "status": "invalid_cookies",
            "message": "Instagram redirect loop detected — cookies may be expired or invalid.",
            "contact": "",
        }
    except requests.RequestException as exc:
        return {
            "status": "error",
            "message": f"Network error during confirmation: {exc.__class__.__name__}",
            "contact": "",
        }

    if r2.status_code == 403:
        return {
            "status": "invalid_cookies",
            "message": "Instagram rejected the confirmation (HTTP 403)",
            "contact": "",
        }
    if r2.status_code != 200:
        return {
            "status": "error",
            "message": f"Confirmation failed (HTTP {r2.status_code})",
            "contact": "",
        }
    if _is_html_response(r2):
        return {
            "status": "invalid_cookies",
            "message": "Session is logged out or expired",
            "contact": "",
        }

    text2 = r2.text
    if "Confirm your account" in text2:
        return {
            "status": "gated",
            "message": "Instagram requires its secure confirmation step for this account",
            "contact": "",
        }
    if "code_send_fail" in text2 or "initiate_view_code_send_failure" in text2:
        return {
            "status": "rate_limited",
            "message": "Instagram temporarily blocked the reset code send",
            "contact": "",
        }
    err = _json_error(text2)
    if err:
        return {
            "status": "error",
            "message": f"Instagram returned error {err}",
            "contact": "",
        }
    if "We sent a code" in text2 or "Check your email" in text2:
        contact = extract_contact(text2) or target
        return {
            "status": "ok",
            "message": "Reset request accepted",
            "contact": contact,
        }
    return {
        "status": "error",
        "message": "Instagram did not confirm the reset request",
        "contact": "",
    }


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def normalize_target(text):
    t = text.strip()
    if t.startswith("@"):
        t = t[1:]
    if not t or len(t) > 120 or any(ch.isspace() for ch in t):
        return None
    if "@" in t:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", t):
            return None
    else:
        if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", t):
            return None
        if t in (".", ".."):
            return None
    return t


def looks_like_cookies(text):
    t = text.strip()
    if not t:
        return False
    if re.search(r"(?i)(?:^|[;\s\"'])sessionid\s*(?:=|[\"']\s*:)", t):
        return True
    if t.startswith("# Netscape") or "#HttpOnly_" in t:
        return True
    return False


def looks_like_invite_code(text):
    return bool(re.fullmatch(r"IG-[A-Z0-9]{4}-[A-Z0-9]{4}", text.strip().upper()))


def esc(value):
    return html.escape(str(value), quote=False)


def short(value, limit=160):
    value = " ".join(str(value).split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# Access and invites
# ---------------------------------------------------------------------------


def access_state(user):
    if is_admin(user):
        return {"allowed": True, "admin": True}
    rec = STORE["users"].get(str(user.id))
    now = now_ts()
    if not isinstance(rec, dict):
        return {"allowed": False, "reason": "none"}
    expires = int(rec.get("expires_at", 0) or 0)
    uses = int(rec.get("uses_left", 0) or 0)
    if expires <= now:
        return {
            "allowed": False,
            "reason": "expired",
            "expires": expires,
            "uses": uses,
        }
    if uses <= 0:
        return {
            "allowed": False,
            "reason": "uses",
            "expires": expires,
            "uses": 0,
        }
    return {
        "allowed": True,
        "expires": expires,
        "uses": uses,
        "total": int(rec.get("total_uses", uses) or uses),
    }


def decrement_use(user):
    rec = STORE["users"].get(str(user.id))
    if isinstance(rec, dict) and int(rec.get("uses_left", 0) or 0) > 0:
        rec["uses_left"] = int(rec["uses_left"]) - 1
        save_store()


def refund_use(user):
    rec = STORE["users"].get(str(user.id))
    if isinstance(rec, dict):
        rec["uses_left"] = int(rec.get("uses_left", 0) or 0) + 1
        save_store()


def generate_invite_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        code = "IG-" + "".join(secrets.choice(alphabet) for _ in range(4))
        code += "-" + "".join(secrets.choice(alphabet) for _ in range(4))
        if code not in STORE["invites"]:
            return code


def create_invite(duration_hours, uses, admin_id):
    code = generate_invite_code()
    STORE["invites"][code] = {
        "code": code,
        "duration_hours": int(duration_hours),
        "uses": int(uses),
        "created_at": now_ts(),
        "created_by": int(admin_id),
        "redeemed_by": None,
        "redeemed_at": None,
        "revoked": False,
    }
    save_store()
    return code


def invite_status(inv):
    if inv.get("revoked"):
        return "revoked"
    if inv.get("redeemed_by"):
        return "used"
    return "active"


def visible_users():
    admins = set(STORE.get("admins", []))
    out = []
    for uid, rec in STORE.get("users", {}).items():
        if not str(uid).isdigit() or int(uid) in admins:
            continue
        if isinstance(rec, dict):
            out.append((str(uid), rec))
    out.sort(key=lambda item: int(item[1].get("expires_at", 0) or 0), reverse=True)
    return out


def count_active_users():
    now = now_ts()
    count = 0
    for _, rec in visible_users():
        if int(rec.get("expires_at", 0) or 0) > now and int(rec.get("uses_left", 0) or 0) > 0:
            count += 1
    return count


def redeem_invite_for(user, raw_code):
    code = re.sub(r"\s+", "", raw_code.strip().upper())
    inv = STORE["invites"].get(code)
    if not isinstance(inv, dict):
        return False, "Invalid invite code."
    if inv.get("revoked"):
        return False, "This invite code has been revoked."
    if inv.get("redeemed_by"):
        if int(inv["redeemed_by"]) == user.id:
            return False, "You already redeemed this invite code."
        return False, "This invite code has already been used."

    now = now_ts()
    duration = int(inv.get("duration_hours", 24))
    uses = int(inv.get("uses", 1))
    rec = STORE["users"].setdefault(str(user.id), {"first_seen": now})
    if user.username:
        rec["username"] = user.username
    prev_exp = int(rec.get("expires_at", 0) or 0)
    prev_uses = int(rec.get("uses_left", 0) or 0) if prev_exp > now else 0
    new_exp = now + duration * 3600
    rec["expires_at"] = max(prev_exp, new_exp)
    rec["uses_left"] = prev_uses + uses
    rec["total_uses"] = rec["uses_left"]
    rec["invite"] = code
    inv["redeemed_by"] = user.id
    inv["redeemed_at"] = now
    save_store()
    return True, {
        "duration": duration,
        "uses": uses,
        "expires": rec["expires_at"],
    }


def record_reset(user, target, status):
    stats = STORE.setdefault("stats", {k: 0 for k in STAT_KEYS})
    stats["resets_total"] = int(stats.get("resets_total", 0)) + 1
    key = "resets_" + status
    if key not in stats:
        key = "resets_error"
    stats[key] = int(stats.get(key, 0)) + 1

    if not is_admin(user):
        rec = STORE["users"].get(str(user.id))
        if isinstance(rec, dict):
            hist = rec.get("history")
            if not isinstance(hist, list):
                hist = []
            hist.append({"t": now_ts(), "account": target, "status": status})
            rec["history"] = hist[-8:]
            rec["last_reset"] = now_ts()
    save_store()


def set_review(user, rating=None, comment=None):
    uid = str(user.id)
    rec = STORE["reviews"].get(uid)
    if not isinstance(rec, dict):
        rec = {"created_at": now_ts()}
    if user.username:
        rec["username"] = user.username
    if rating in ("up", "down"):
        rec["rating"] = rating
    if comment is not None:
        rec["comment"] = comment
    rec["updated_at"] = now_ts()
    STORE["reviews"][uid] = rec
    save_store()
    return rec


def review_counts():
    up = down = comments = 0
    for rec in STORE.get("reviews", {}).values():
        if not isinstance(rec, dict):
            continue
        if rec.get("rating") == "up":
            up += 1
        elif rec.get("rating") == "down":
            down += 1
        if rec.get("comment"):
            comments += 1
    return up, down, comments


def add_complaint(user, text):
    cid = secrets.token_hex(3).upper()
    while cid in STORE["complaints"]:
        cid = secrets.token_hex(3).upper()
    rec = {
        "id": cid,
        "uid": int(user.id),
        "username": user.username or "",
        "text": text[:1000],
        "created_at": now_ts(),
        "status": "open",
    }
    STORE["complaints"][cid] = rec
    save_store()
    return rec


def complaint_counts():
    items = STORE.get("complaints", {})
    open_count = sum(
        1 for rec in items.values()
        if isinstance(rec, dict) and rec.get("status") != "resolved"
    )
    return open_count, len(items)


async def notify_admins(context, text):
    admin_ids = set(STORE.get("admins", []))
    for uid in sorted(admin_ids):
        try:
            await context.bot.send_message(
                chat_id=int(uid),
                text=text,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# UI copy and keyboards
# ---------------------------------------------------------------------------

BRAND = "@cummingniggas"


def brand_header():
    return f"<b>INSTAGRAM RESET</b>\n<i>{BRAND}</i>"


def panel(title, rows=None, note=None):
    parts = [brand_header(), "", f"<b>{title}</b>"]
    if rows:
        width = max(len(str(k)) for k, _ in rows)
        body = "\n".join(f"{str(k).ljust(width)}  {v}" for k, v in rows)
        parts += ["", f"<pre>{esc(body)}</pre>"]
    if note:
        parts += ["", note]
    return "\n".join(parts)


def home_text(user):
    if is_admin(user):
        total = len(visible_users())
        active = count_active_users()
        cstatus = str(STORE.get("cookies_status", "loaded")).upper()
        open_issues, _ = complaint_counts()
        return panel(
            "OVERVIEW",
            [
                ("ROLE", "ADMIN"),
                ("COOKIES", cstatus),
                ("USERS", total),
                ("ACTIVE", active),
                ("OPEN ISSUES", open_issues),
            ],
            "Send a username or email to run a reset.",
        )
    state = access_state(user)
    if state["allowed"]:
        return panel(
            "ACCESS",
            [
                ("STATUS", "ACTIVE"),
                ("USES", state["uses"]),
                ("EXPIRES", fmt_time(state["expires"])),
            ],
            "Send a username or email to run a reset.",
        )
    return panel(
        "ACCESS",
        [("STATUS", "INVITE REQUIRED")],
        "Activate an invite code to unlock the bot.",
    )


def home_keyboard(user):
    if is_admin(user):
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Reset account", callback_data="reset"),
                    InlineKeyboardButton("Account monitor", callback_data="mon:home"),
                ],
                [
                    InlineKeyboardButton("Admin panel", callback_data="admin"),
                    InlineKeyboardButton("Instagram DMs", callback_data="dm:inbox"),
                ],
                [
                    InlineKeyboardButton("Review bot", callback_data="review"),
                    InlineKeyboardButton("Report issue", callback_data="complaint"),
                ],
                [InlineKeyboardButton("Help", callback_data="help")],
            ]
        )
    if access_state(user)["allowed"]:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Reset account", callback_data="reset"),
                    InlineKeyboardButton("Account monitor", callback_data="mon:home"),
                ],
                [InlineKeyboardButton("Redeem invite", callback_data="redeem")],
                [
                    InlineKeyboardButton("Review bot", callback_data="review"),
                    InlineKeyboardButton("Report issue", callback_data="complaint"),
                ],
                [
                    InlineKeyboardButton("Activity", callback_data="activity"),
                    InlineKeyboardButton("Help", callback_data="help"),
                ],
            ]
        )
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Account monitor", callback_data="mon:home")],
            [InlineKeyboardButton("Redeem invite", callback_data="redeem")],
            [
                InlineKeyboardButton("Review bot", callback_data="review"),
                InlineKeyboardButton("Report issue", callback_data="complaint"),
            ],
            [InlineKeyboardButton("Help", callback_data="help")],
        ]
    )


def review_text(user):
    rec = STORE.get("reviews", {}).get(str(user.id))
    rating = "-"
    comment = "-"
    if isinstance(rec, dict):
        if rec.get("rating") == "up":
            rating = "LIKED"
        elif rec.get("rating") == "down":
            rating = "DISLIKED"
        if rec.get("comment"):
            comment = rec["comment"]
    rows = [("YOUR RATING", rating)]
    if comment != "-":
        rows.append(("YOUR REVIEW", short(comment, 80)))
    note = "Tell us how the bot is doing. Feedback helps improve reliability and delivery."
    if comment == "-":
        note += " Add a comment to leave a written review."
    return panel("REVIEW BOT", rows, note)


def review_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Like", callback_data="rev:up"),
                InlineKeyboardButton("Dislike", callback_data="rev:down"),
            ],
            [
                InlineKeyboardButton("Write a review", callback_data="rev:comment"),
                InlineKeyboardButton("Back", callback_data="home"),
            ],
        ]
    )


def complaint_prompt_text():
    return panel(
        "REPORT AN ISSUE",
        [
            ("LENGTH", "5-1000 characters"),
            ("PRIVACY", "Do not include passwords or codes"),
        ],
        "Describe what went wrong. Your report is sent to the admin with your username.",
    )


def complaint_sent_text(cid):
    return panel(
        "REPORT RECEIVED",
        [("TICKET", cid), ("STATUS", "OPEN")],
        "The admin has been notified. Keep the ticket ID for follow-up.",
    )


def activity_text(user):
    if is_admin(user):
        return panel("ACTIVITY", [("ROLE", "ADMIN")], "Admin actions are not listed here.")
    rec = STORE.get("users", {}).get(str(user.id))
    hist = rec.get("history") if isinstance(rec, dict) else None
    if not isinstance(hist, list) or not hist:
        return panel("ACTIVITY", [("LOOKUPS", 0)], "Your recent lookups will appear here.")
    lines = ["WHEN        ACCOUNT               STATUS"]
    status_labels = {
        "ok": "ACCEPTED",
        "rate_limited": "BLOCKED",
        "not_found": "NO MATCH",
        "gated": "GATED",
        "invalid_cookies": "SESSION",
        "error": "ERROR",
    }
    for item in reversed(hist[-8:]):
        when = fmt_day(item.get("t", 0))
        acct = str(item.get("account", ""))
        acct = acct if len(acct) <= 21 else acct[:20] + "…"
        label = status_labels.get(item.get("status"), "ERROR")
        lines.append(f"{when:<11} {acct:<21} {label}")
    rec_data = [("LOOKUPS", len(hist))]
    return panel(
        "ACTIVITY",
        rec_data,
        "<pre>" + esc("\n".join(lines)) + "</pre>",
    )


def reset_prompt_text():
    return panel(
        "RESET ACCOUNT",
        [("USERNAME", "@username"), ("EMAIL", "name@example.com")],
        "Send the username or email of the account.",
    )


def redeem_prompt_text():
    return panel(
        "REDEEM INVITE",
        [("FORMAT", "IG-XXXX-XXXX")],
        "Send your invite code.",
    )


def help_text(user=None):
    rows = [
        ("01", "Activate access with an invite"),
        ("02", "Send a username or email"),
        ("03", "The bot requests the reset code"),
        ("04", "Check the inbox and spam folder"),
    ]
    rows.append(("05", "Use Account monitor to track public profiles"))
    if user is not None and not is_admin(user):
        rows.append(("06", "Review the bot or report an issue"))
    return panel(
        "HELP",
        rows,
        "Each reset lookup uses one access credit. If Instagram blocks the code send, the credit is refunded. "
        "Accepted requests can take a few minutes to arrive. Monitoring is invitation-only and tracks public source changes; "
        "unavailable profiles are not automatically treated as banned.",
    )


def access_required_text(state):
    reason = state.get("reason")
    if reason == "expired":
        return panel(
            "ACCESS EXPIRED",
            [("EXPIRED", fmt_time(state.get("expires", 0)))],
            "Redeem a new invite to continue.",
        )
    if reason == "uses":
        return panel(
            "NO USES LEFT",
            [("USES", 0)],
            "Redeem a new invite to continue.",
        )
    return panel(
        "ACCESS REQUIRED",
        [("STATUS", "INVITE REQUIRED")],
        "Redeem an invite code to use the bot.",
    )


def access_required_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Redeem invite", callback_data="redeem")],
            [InlineKeyboardButton("Help", callback_data="help")],
        ]
    )


def cookies_text():
    count = len(cookie_dict(STORE["cookies"]))
    status = str(STORE.get("cookies_status", "loaded")).upper()
    updated = STORE.get("cookies_updated") or "default"
    return panel(
        "COOKIES",
        [
            ("STATUS", status),
            ("ITEMS", count),
            ("UPDATED", updated),
        ],
        "Cookie values stay hidden. Update them whenever the session expires.",
    )


def cookies_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Change cookies", callback_data="cookie_change")],
            [InlineKeyboardButton("Back", callback_data="admin")],
        ]
    )


def change_cookies_text():
    return panel(
        "CHANGE COOKIES",
        [
            ("REQUIRED", "sessionid, csrftoken, ds_user_id"),
            ("FORMATS", "header string / JSON / Netscape .txt"),
        ],
        "The example file is attached. Edit it with fresh cookies or paste the cookie string here. New cookies are verified before replacing the active session.",
    )


COOKIE_EXAMPLE = """INSTAGRAM COOKIE FORMAT
=======================

REQUIRED COOKIES
  sessionid      Logged-in session token
  csrftoken      CSRF token for the session
  ds_user_id     Numeric Instagram account id

RECOMMENDED COOKIES
  mid            Device identifier
  ig_did         Device identifier
  datr           Browser fingerprint cookie
  rur            Region/session cookie

OPTIONAL COOKIES
  wd, dpr, ps_l, ps_n, mcd, and other browser cookies

ACCEPTED FORMATS
----------------
1. Cookie header string
   sessionid=YOUR_SESSIONID; csrftoken=YOUR_CSRFTOKEN; ds_user_id=YOUR_USER_ID; mid=YOUR_MID; ig_did=YOUR_IG_DID; datr=YOUR_DATR; rur=YOUR_RUR

2. JSON object
   {"sessionid":"YOUR_SESSIONID","csrftoken":"YOUR_CSRFTOKEN","ds_user_id":"YOUR_USER_ID","mid":"YOUR_MID","ig_did":"YOUR_IG_DID"}

3. Netscape cookie file
   Export cookies.txt from a browser extension and upload it directly.

HOW TO SEND
-----------
Upload the edited .txt or .json file, or paste the cookie string in the chat.
The bot verifies the cookies before replacing the active session.
Do not share your cookie file with anyone.
"""


def admin_panel_text():
    total = len(visible_users())
    active = count_active_users()
    invites = list(STORE.get("invites", {}).values())
    inv_active = sum(1 for inv in invites if invite_status(inv) == "active")
    cstatus = str(STORE.get("cookies_status", "loaded")).upper()
    up, down, _ = review_counts()
    open_issues, all_issues = complaint_counts()
    return panel(
        "ADMIN PANEL",
        [
            ("ROLE", "ADMIN"),
            ("COOKIES", cstatus),
            ("USERS", total),
            ("ACTIVE", active),
            ("INVITES", f"{inv_active} active / {len(invites)} total"),
            ("REVIEWS", f"{up} like / {down} dislike"),
            ("ISSUES", f"{open_issues} open / {all_issues} total"),
        ],
    )


def admin_panel_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Create invite", callback_data="adm:invite"),
                InlineKeyboardButton("Invites", callback_data="adm:list"),
            ],
            [
                InlineKeyboardButton("Users", callback_data="adm:users"),
                InlineKeyboardButton("Cookies", callback_data="cookies"),
            ],
            [
                InlineKeyboardButton("Reviews", callback_data="adm:reviews"),
                InlineKeyboardButton("Complaints", callback_data="adm:complaints"),
            ],
            [
                InlineKeyboardButton("Instagram DMs", callback_data="dm:inbox"),
                InlineKeyboardButton("Monitor admin", callback_data="mona:home"),
            ],
            [
                InlineKeyboardButton("Stats", callback_data="adm:stats"),
                InlineKeyboardButton("Back", callback_data="home"),
            ],
        ]
    )


def admin_stats_text():
    stats = STORE.get("stats", {})
    total = int(stats.get("resets_total", 0) or 0)
    ok = int(stats.get("resets_ok", 0) or 0)
    rate = f"{round(ok * 100 / total)}%" if total else "-"
    up, down, comments = review_counts()
    open_issues, all_issues = complaint_counts()
    return panel(
        "STATISTICS",
        [
            ("RESETS", total),
            ("ACCEPTED", ok),
            ("ACCEPT RATE", rate),
            ("BLOCKED", int(stats.get("resets_rate_limited", 0) or 0)),
            ("NOT FOUND", int(stats.get("resets_not_found", 0) or 0)),
            ("GATED", int(stats.get("resets_gated", 0) or 0)),
            ("ERRORS", int(stats.get("resets_error", 0) or 0)),
            ("LIKES", up),
            ("DISLIKES", down),
            ("REVIEWS", comments),
            ("ISSUES", f"{open_issues} open / {all_issues} total"),
        ],
    )


def admin_stats_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Reviews", callback_data="adm:reviews"),
                InlineKeyboardButton("Complaints", callback_data="adm:complaints"),
            ],
            [InlineKeyboardButton("Back", callback_data="admin")],
        ]
    )


def reviews_admin_text():
    reviews = STORE.get("reviews", {})
    up, down, comments = review_counts()
    lines = ["USER           RATING  COMMENT"]
    shown = 0
    items = sorted(
        reviews.items(),
        key=lambda kv: int(kv[1].get("updated_at", 0) or 0) if isinstance(kv[1], dict) else 0,
        reverse=True,
    )
    for uid, rec in items:
        if not isinstance(rec, dict):
            continue
        user_label = f"@{rec.get('username')}" if rec.get("username") else uid
        user_label = user_label if len(user_label) <= 13 else user_label[:12] + "…"
        rating = "LIKE" if rec.get("rating") == "up" else ("DISLIKE" if rec.get("rating") == "down" else "-")
        comment = short(rec.get("comment", ""), 24) or "-"
        lines.append(f"{user_label:<14} {rating:<6}  {comment}")
        shown += 1
        if shown >= 12:
            break
    if shown == 0:
        return panel("REVIEWS", [("LIKES", up), ("DISLIKES", down)], "No reviews yet.")
    return panel(
        "REVIEWS",
        [("LIKES", up), ("DISLIKES", down), ("COMMENTS", comments)],
        "<pre>" + esc("\n".join(lines)) + "</pre>",
    )


def reviews_admin_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Complaints", callback_data="adm:complaints"),
                InlineKeyboardButton("Back", callback_data="admin"),
            ]
        ]
    )


def complaints_admin_text():
    items = sorted(
        STORE.get("complaints", {}).values(),
        key=lambda rec: int(rec.get("created_at", 0) or 0) if isinstance(rec, dict) else 0,
        reverse=True,
    )
    if not items:
        return panel("COMPLAINTS", None, "No complaints submitted.")
    lines = ["ID      USER           STATUS   WHEN"]
    for rec in items[:12]:
        cid = str(rec.get("id", ""))
        user_label = f"@{rec.get('username')}" if rec.get("username") else str(rec.get("uid", ""))
        user_label = user_label if len(user_label) <= 13 else user_label[:12] + "…"
        status = str(rec.get("status", "open")).upper()
        lines.append(f"{cid:<7} {user_label:<14} {status:<8} {fmt_day(rec.get('created_at', 0))}")
    return panel("COMPLAINTS", None, "<pre>" + esc("\n".join(lines)) + "</pre>")


def complaints_admin_keyboard():
    rows = []
    items = sorted(
        STORE.get("complaints", {}).values(),
        key=lambda rec: int(rec.get("created_at", 0) or 0) if isinstance(rec, dict) else 0,
        reverse=True,
    )
    for rec in items[:8]:
        if not isinstance(rec, dict):
            continue
        cid = str(rec.get("id", ""))
        mark = "View" if rec.get("status") != "resolved" else "Reopen"
        rows.append(
            [InlineKeyboardButton(f"{mark} {cid}", callback_data=f"adm:comp:{cid}")]
        )
    rows.append([InlineKeyboardButton("Back", callback_data="admin")])
    return InlineKeyboardMarkup(rows)


def complaint_detail_text(rec):
    open_ = rec.get("status") != "resolved"
    user_label = f"@{rec.get('username')}" if rec.get("username") else str(rec.get("uid", ""))
    return panel(
        "COMPLAINT " + str(rec.get("id", "")),
        [
            ("USER", user_label),
            ("UID", rec.get("uid", "")),
            ("STATUS", "OPEN" if open_ else "RESOLVED"),
            ("TIME", fmt_time(rec.get("created_at", 0))),
        ],
        f"<pre>{esc(short(rec.get('text', ''), 900))}</pre>",
    )


def complaint_detail_keyboard(rec):
    cid = str(rec.get("id", ""))
    resolved = rec.get("status") == "resolved"
    label = "Reopen" if resolved else "Mark resolved"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(label, callback_data=f"adm:ctog:{cid}")],
            [InlineKeyboardButton("Back", callback_data="adm:complaints")],
        ]
    )


def duration_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("1 day", callback_data="adm:inv:dur:24"),
                InlineKeyboardButton("3 days", callback_data="adm:inv:dur:72"),
                InlineKeyboardButton("7 days", callback_data="adm:inv:dur:168"),
            ],
            [
                InlineKeyboardButton("30 days", callback_data="adm:inv:dur:720"),
                InlineKeyboardButton("Custom", callback_data="adm:inv:dur:custom"),
            ],
            [InlineKeyboardButton("Cancel", callback_data="admin")],
        ]
    )


def usage_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("5", callback_data="adm:inv:use:5"),
                InlineKeyboardButton("10", callback_data="adm:inv:use:10"),
                InlineKeyboardButton("25", callback_data="adm:inv:use:25"),
            ],
            [
                InlineKeyboardButton("50", callback_data="adm:inv:use:50"),
                InlineKeyboardButton("100", callback_data="adm:inv:use:100"),
                InlineKeyboardButton("Custom", callback_data="adm:inv:use:custom"),
            ],
            [InlineKeyboardButton("Cancel", callback_data="admin")],
        ]
    )


def create_invite_duration_text():
    return panel("CREATE INVITE", None, "Select how long the access should last after redemption.")


def create_invite_usage_text(hours):
    return panel(
        "CREATE INVITE",
        [("DURATION", fmt_duration(hours))],
        "Select the maximum number of resets.",
    )


def custom_duration_text():
    return panel(
        "CREATE INVITE",
        [("INPUT", "1-8760 hours or 7d")],
        "Send the access duration.",
    )


def custom_usage_text():
    return panel(
        "CREATE INVITE",
        [("INPUT", "1-100000")],
        "Send the maximum usage limit.",
    )


def invites_text():
    invites = sorted(
        STORE.get("invites", {}).values(),
        key=lambda inv: int(inv.get("created_at", 0) or 0),
        reverse=True,
    )
    if not invites:
        return panel("INVITES", None, "No invites created yet.")
    lines = ["CODE          TIME  USES  STATUS"]
    for inv in invites[:12]:
        code = str(inv.get("code", ""))
        dur = fmt_duration_short(inv.get("duration_hours", 0))
        uses = str(inv.get("uses", 0))
        status = invite_status(inv).upper()
        lines.append(f"{code:<13} {dur:<5} {uses:<5} {status}")
    return panel("INVITES", None, "<pre>" + esc("\n".join(lines)) + "</pre>")


def invites_keyboard():
    rows = []
    invites = sorted(
        STORE.get("invites", {}).values(),
        key=lambda inv: int(inv.get("created_at", 0) or 0),
        reverse=True,
    )
    active = [inv for inv in invites if invite_status(inv) == "active"][:8]
    for inv in active:
        code = str(inv.get("code", ""))
        rows.append(
            [InlineKeyboardButton(f"Revoke {code}", callback_data=f"adm:revoke:{code}")]
        )
    rows.append(
        [
            InlineKeyboardButton("Create invite", callback_data="adm:invite"),
            InlineKeyboardButton("Back", callback_data="admin"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def users_text():
    users = visible_users()
    if not users:
        return panel("USERS", None, "No users yet.")
    now = now_ts()
    lines = ["USER           USES  EXPIRES"]
    for uid, rec in users[:12]:
        username = rec.get("username")
        label = f"@{username}" if username else uid
        label = label if len(label) <= 13 else label[:12] + "…"
        uses = int(rec.get("uses_left", 0) or 0)
        expires = int(rec.get("expires_at", 0) or 0)
        exp_label = "expired" if expires <= now else fmt_day(expires)
        if uses <= 0 and expires > now:
            exp_label = "no uses"
        lines.append(f"{label:<14} {uses:<5} {exp_label}")
    return panel("USERS", None, "<pre>" + esc("\n".join(lines)) + "</pre>")


def users_keyboard():
    rows = []
    now = now_ts()
    active = []
    for uid, rec in visible_users():
        if int(rec.get("expires_at", 0) or 0) > now and int(rec.get("uses_left", 0) or 0) > 0:
            active.append((uid, rec))
    for uid, rec in active[:8]:
        username = rec.get("username")
        label = f"@{username}" if username else uid
        rows.append(
            [InlineKeyboardButton(f"Revoke {label}", callback_data=f"adm:urevoke:{uid}")]
        )
    rows.append(
        [
            InlineKeyboardButton("Invites", callback_data="adm:list"),
            InlineKeyboardButton("Back", callback_data="admin"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def invite_created_text(code):
    inv = STORE["invites"][code]
    return panel(
        "INVITE CREATED",
        [
            ("CODE", code),
            ("DURATION", fmt_duration(inv["duration_hours"])),
            ("USES", inv["uses"]),
            ("STATUS", "ACTIVE"),
        ],
        "Share this code. The recipient redeems it with /redeem.",
    )


def invite_created_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Create another", callback_data="adm:invite"),
                InlineKeyboardButton("Admin panel", callback_data="admin"),
            ]
        ]
    )


def reset_result_text(user, target, result):
    status = result["status"]
    admin = is_admin(user)
    uses_row = None
    if not admin:
        rec = STORE["users"].get(str(user.id))
        if isinstance(rec, dict):
            uses_row = ("USES LEFT", int(rec.get("uses_left", 0) or 0))

    if status == "ok":
        contact = str(result.get("contact") or "").strip()
        rows = [("ACCOUNT", target)]
        if contact and contact.lower() != target.lower():
            rows.append(("SENT TO", contact))
        rows.append(("STATUS", "ACCEPTED"))
        if uses_row:
            rows.append(uses_row)
        return panel(
            "REQUEST ACCEPTED",
            rows,
            "Instagram accepted the reset request. Check the inbox, spam, and all mail folders; delivery can take a few minutes. If no code arrives, wait before retrying.",
        )

    if status == "rate_limited":
        rows = [("ACCOUNT", target), ("STATUS", "TEMPORARILY BLOCKED")]
        if uses_row:
            rows.append(uses_row)
        return panel(
            "TRY AGAIN LATER",
            rows,
            "Instagram blocked the reset code send for this account or session. Wait a few minutes before trying again. No credit was used.",
        )

    if status == "gated":
        rows = [("ACCOUNT", target), ("STATUS", "CONFIRMATION REQUIRED")]
        if uses_row:
            rows.append(uses_row)
        return panel(
            "RESET UNAVAILABLE",
            rows,
            "Instagram requires its secure <b>Confirm your account</b> step for this account, so no reset code was sent.",
        )

    if status == "not_found":
        rows = [("ACCOUNT", target), ("STATUS", "NO MATCH")]
        if uses_row:
            rows.append(uses_row)
        return panel(
            "ACCOUNT NOT FOUND",
            rows,
            "Check the spelling or try the email address instead.",
        )

    if status == "invalid_cookies":
        return panel(
            "SESSION EXPIRED",
            [("STATUS", "UNAVAILABLE")],
            "The reset session is temporarily unavailable. Please try again later.",
        )

    rows = [("STATUS", "ERROR")]
    detail = short(result.get("message", "unknown error"))
    if detail:
        rows.append(("DETAIL", detail))
    if uses_row:
        rows.append(uses_row)
    return panel("REQUEST FAILED", rows, "Please try again.")


def reset_result_keyboard(user, result):
    rows = []
    if result["status"] == "invalid_cookies" and is_admin(user):
        rows.append([InlineKeyboardButton("Cookies", callback_data="cookies")])
    rows.append(
        [
            InlineKeyboardButton("Like", callback_data="rev:up"),
            InlineKeyboardButton("Dislike", callback_data="rev:down"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton("Report issue", callback_data="complaint"),
            InlineKeyboardButton("Home", callback_data="home"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def admin_only_text():
    return panel("ADMIN ONLY", None, "This action is restricted to the bot admin.")


# ---------------------------------------------------------------------------
# Instagram Direct messages (GraphQL web API)
# ---------------------------------------------------------------------------

DM_INBOX_DOC_ID = "30244333481851968"
DM_INBOX_FRIENDLY = "PolarisDirectInboxMobileQuery"
DM_THREAD_DOC_ID = "29373939912287140"
DM_THREAD_FRIENDLY = "IGDThreadDetailQuery"
DM_SEND_DOC_ID = "28737274835943013"
DM_SEND_FRIENDLY = "IGDirectTextSendMutation"
DM_PAGE_SIZE = 8
DM_MAX_MESSAGES = 15

DTSG_RE = re.compile(r'\["DTSGInitialData",\[\],\{"token":"([^"]+)"\}')
LSD_RE = re.compile(r'\["LSD",\[\],\{"token":"([^"]+)"\}')


class InstagramDMError(Exception):
    pass


class InstagramSessionError(InstagramDMError):
    pass


def fmt_dm_time(ts_ms):
    try:
        ts = int(ts_ms) / 1000
        return time.strftime("%d %b %H:%M", time.localtime(ts))
    except Exception:
        return "-"


def _dm_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _dm_content_label(content_type, text=""):
    labels = {
        "TEXT": "",
        "MESSAGE_INLINE_SHARE": "shared post",
        "MONTAGE_SHARE_XMA": "reel",
        "XMA": "attachment",
        "LINK": "link",
        "STORY_SHARE": "story",
        "REEL_SHARE": "reel",
        "CLIP": "reel",
        "MEDIA": "media",
        "MEDIA_SHARE": "media",
        "VOICE_MEDIA": "voice note",
        "AUDIO": "audio",
    }
    label = labels.get(content_type or "", (content_type or "message").replace("_", " ").lower())
    if label:
        if text:
            return f"[{label}] {text}"
        return f"[{label}]"
    return text or "[message]"


class InstagramDMClient:
    def __init__(self):
        self._lock = threading.RLock()
        self._session = None
        self._cookie_str = None
        self._fb = ""
        self._lsd = ""
        self._jz = ""
        self._device_id = str(uuid.uuid4())
        self._viewer_username = ""

    def _reset_session_locked(self):
        self._session = None
        self._cookie_str = None
        self._fb = ""
        self._lsd = ""
        self._jz = ""

    def _ensure_session_locked(self):
        cookie_str = str(STORE.get("cookies") or "")
        cookies = cookie_dict(cookie_str)
        if not cookies.get("sessionid") or not cookies.get("csrftoken") or not cookies.get("ds_user_id"):
            raise InstagramDMError(
                "Instagram cookies are missing sessionid, csrftoken or ds_user_id."
            )
        if self._session is not None and self._cookie_str == cookie_str and self._fb and self._lsd:
            return

        session = requests.Session()
        session.cookies.update(cookies)
        get_headers = {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
        }
        try:
            resp = session.get(
                "https://www.instagram.com/direct/inbox/",
                headers=get_headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise InstagramDMError(
                "Could not reach Instagram: " + type(exc).__name__
            ) from exc
        if resp.status_code != 200:
            raise InstagramDMError(
                f"Instagram returned HTTP {resp.status_code} while loading the inbox."
            )
        page = resp.text or ""
        mfb = DTSG_RE.search(page)
        mlsd = LSD_RE.search(page)
        if not mfb or not mlsd:
            raise InstagramDMError(
                "Instagram session is not logged in or cookies expired. Update cookies from Admin panel -> Cookies."
            )
        self._session = session
        self._cookie_str = cookie_str
        self._fb = mfb.group(1)
        self._lsd = mlsd.group(1)
        self._jz = "2" + str(sum(ord(ch) for ch in self._fb))

    def _gql_locked(self, doc_id, friendly, variables, referer=None):
        referer = referer or "https://www.instagram.com/direct/inbox/"
        cookies = cookie_dict(self._cookie_str or "")
        csrf = cookies.get("csrftoken", "")
        body = {
            "doc_id": doc_id,
            "variables": json.dumps(variables, separators=(",", ":")),
            "fb_api_req_friendly_name": friendly,
            "fb_api_caller_class": "RelayModern",
            "server_timestamps": "true",
            "fb_dtsg": self._fb,
            "jazoest": self._jz,
            "lsd": self._lsd,
        }
        headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://www.instagram.com",
            "Referer": referer,
            "X-CSRFToken": csrf,
            "X-IG-App-ID": "936619743392459",
            "X-Requested-With": "XMLHttpRequest",
            "X-ASBD-ID": "129477",
            "X-IG-WWW-Claim": "0",
            "X-FB-LSD": self._lsd,
            "X-FB-Friendly-Name": friendly,
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
        }
        try:
            resp = self._session.post(
                "https://www.instagram.com/api/graphql",
                data=body,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise InstagramDMError(
                "Instagram request failed: " + type(exc).__name__
            ) from exc
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                raise InstagramSessionError("Instagram rejected the session.")
            if resp.status_code == 429:
                raise InstagramDMError("Instagram rate-limited the request. Try again later.")
            raise InstagramDMError(f"Instagram returned HTTP {resp.status_code}.")
        text = resp.text or ""
        if text.startswith("for (;;);"):
            text = text[9:]
        try:
            data = json.loads(text)
        except Exception:
            raise InstagramSessionError("Instagram returned an unexpected response.")
        if not isinstance(data, dict):
            raise InstagramSessionError("Instagram returned an unexpected response.")
        if data.get("error") or data.get("errors"):
            code = data.get("error")
            msg = data.get("errorSummary") or data.get("errorDescription") or ""
            errors = data.get("errors")
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                code = errors[0].get("code", code)
                msg = errors[0].get("summary") or errors[0].get("description") or msg
            if code in (1357004, 1357054):
                raise InstagramSessionError("Instagram rejected the session token.")
            if not msg:
                msg = "Instagram rejected the request."
            raise InstagramDMError(str(msg)[:200])
        return data

    def _gql(self, doc_id, friendly, variables, referer=None):
        with self._lock:
            try:
                self._ensure_session_locked()
                return self._gql_locked(doc_id, friendly, variables, referer)
            except InstagramSessionError:
                self._reset_session_locked()
                try:
                    self._ensure_session_locked()
                    return self._gql_locked(doc_id, friendly, variables, referer)
                except InstagramSessionError as exc:
                    raise InstagramDMError(
                        "Instagram session was rejected. Update cookies from Admin panel -> Cookies."
                    ) from exc

    def fetch_inbox(self):
        variables = {
            "device_id_for_iris_subscription": self._device_id,
            "__relay_internal__pv__IGDIsProfessionalAccountGKrelayprovider": False,
            "__relay_internal__pv__IGDPinnedThreadsRenderEnabledGKrelayprovider": True,
            "__relay_internal__pv__IGDMaxUnreadMessagesCountrelayprovider": 5,
            "__relay_internal__pv__IGDThreadListActionsEnabledGKrelayprovider": True,
        }
        data = self._gql(
            DM_INBOX_DOC_ID, DM_INBOX_FRIENDLY, variables,
            "https://www.instagram.com/direct/inbox/",
        )
        root = (data.get("data") or {}).get("get_slide_mailbox_for_iris_subscription") or {}
        edges = ((root.get("threads_by_folder") or {}).get("edges") or [])
        threads = []
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            node = edge.get("node") or {}
            thread = node.get("as_ig_direct_thread") if isinstance(node, dict) else None
            if not isinstance(thread, dict):
                thread = node if isinstance(node, dict) and node.get("thread_fbid") else None
            if not isinstance(thread, dict):
                continue
            thread_fbid = str(thread.get("thread_fbid") or thread.get("id") or "")
            if not thread_fbid:
                continue
            users = [u for u in (thread.get("users") or []) if isinstance(u, dict)]
            usernames = []
            for u in users:
                name = u.get("username")
                if name and name not in usernames:
                    usernames.append(str(name))
            title = str(thread.get("thread_title") or (usernames[0] if usernames else "Chat"))
            slide_edges = ((thread.get("slide_messages") or {}).get("edges") or [])
            last = {}
            if slide_edges and isinstance(slide_edges[0], dict):
                last = slide_edges[0].get("node") or {}
            preview = ""
            if isinstance(last, dict):
                preview = last.get("igd_snippet") or last.get("text_body") or ""
                if not preview:
                    content = last.get("content") if isinstance(last.get("content"), dict) else {}
                    preview = _dm_content_label(last.get("content_type"), str(content.get("xma_text_body") or ""))
                if preview:
                    preview = str(preview).replace("\n", " ").strip()
            ts = _dm_int(
                (last.get("timestamp_ms") if isinstance(last, dict) else 0)
                or thread.get("last_activity_timestamp_ms")
            )
            threads.append(
                {
                    "thread_fbid": thread_fbid,
                    "thread_igid": str(thread.get("id") or thread_fbid),
                    "title": title,
                    "usernames": usernames,
                    "is_group": bool(thread.get("is_group")),
                    "preview": preview,
                    "timestamp_ms": ts,
                    "marked_unread": bool(thread.get("marked_as_unread")),
                }
            )
        threads.sort(key=lambda t: t["timestamp_ms"], reverse=True)
        return threads

    def fetch_thread(self, thread_fbid):
        thread_fbid = str(thread_fbid)
        variables = {
            "min_uq_seq_id": None,
            "thread_fbid": thread_fbid,
            "__relay_internal__pv__IGDEnableOffMsysChatThemesQErelayprovider": False,
            "__relay_internal__pv__IGDInitialMessagePageCountrelayprovider": 20,
            "__relay_internal__pv__IGDStoryReplyGroupingEnabledrelayprovider": False,
            "__relay_internal__pv__IGDHideSeenWhenReadReceiptsOffGKrelayprovider": False,
            "__relay_internal__pv__IGDSafetyNoticesWebEnabledrelayprovider": True,
        }
        data = self._gql(
            DM_THREAD_DOC_ID, DM_THREAD_FRIENDLY, variables,
            f"https://www.instagram.com/direct/t/{thread_fbid}/",
        )
        holder = (data.get("data") or {}).get("get_slide_thread_nullable") or {}
        thread = holder.get("as_ig_direct_thread") if isinstance(holder, dict) else None
        if not isinstance(thread, dict):
            raise InstagramDMError("That chat could not be found.")

        viewer = thread.get("viewer") if isinstance(thread.get("viewer"), dict) else {}
        viewer_username = str(viewer.get("username") or "")
        viewer_fbid = str(viewer.get("interop_messaging_user_fbid") or "")
        if viewer_username:
            self._viewer_username = viewer_username
        users = [u for u in (thread.get("users") or []) if isinstance(u, dict)]
        usernames = []
        fbid_to_username = {}
        for u in users:
            name = str(u.get("username") or "")
            if name and name not in usernames:
                usernames.append(name)
            fb = str(u.get("interop_messaging_user_fbid") or "")
            if fb and name:
                fbid_to_username[fb] = name
        if viewer_fbid and viewer_username:
            fbid_to_username[viewer_fbid] = viewer_username

        messages = []
        edge_list = ((thread.get("slide_messages") or {}).get("edges") or [])
        for edge in reversed(edge_list):
            if not isinstance(edge, dict):
                continue
            node = edge.get("node") or {}
            if not isinstance(node, dict):
                continue
            sender = node.get("sender") if isinstance(node.get("sender"), dict) else {}
            sender_username = ""
            user_dict = sender.get("user_dict") if isinstance(sender.get("user_dict"), dict) else {}
            if user_dict.get("username"):
                sender_username = str(user_dict.get("username"))
            if not sender_username and sender.get("name"):
                sender_username = str(sender.get("name"))
            sender_fbid = str(node.get("sender_fbid") or "")
            if not sender_username:
                sender_username = fbid_to_username.get(sender_fbid, "")
            is_self = (
                (viewer_fbid and sender_fbid == viewer_fbid)
                or (viewer_username and sender_username == viewer_username)
            )
            if is_self:
                label = "You"
            elif sender_username:
                label = "@" + sender_username
            else:
                label = "Instagram user"

            content_type = str(node.get("content_type") or "TEXT")
            text = str(node.get("text_body") or "")
            if not text:
                content = node.get("content") if isinstance(node.get("content"), dict) else {}
                for key in ("xma_text_body", "title", "subtitle"):
                    if content.get(key):
                        text = str(content.get(key))
                        break
            text = _dm_content_label(content_type, text.strip())
            messages.append(
                {
                    "id": str(node.get("message_id") or node.get("id") or ""),
                    "label": label,
                    "username": sender_username,
                    "is_self": bool(is_self),
                    "text": text,
                    "content_type": content_type,
                    "timestamp_ms": _dm_int(node.get("timestamp_ms")),
                }
            )
        title = str(thread.get("thread_title") or (usernames[0] if usernames else "Chat"))
        return {
            "thread_fbid": str(thread.get("thread_fbid") or thread_fbid),
            "thread_igid": str(thread.get("id") or thread_fbid),
            "title": title,
            "usernames": usernames,
            "is_group": bool(thread.get("is_group")),
            "viewer_username": viewer_username,
            "messages": messages,
        }

    def send_text(self, thread_igid, text):
        thread_igid = str(thread_igid)
        text = str(text)
        offline_id = str(int(time.time() * 1000)) + str(secrets.randbelow(10**6)).zfill(6)
        variables = {
            "ig_thread_igid": thread_igid,
            "offline_threading_id": offline_id,
            "recipient_igids": None,
            "replied_to_client_context": None,
            "replied_to_item_id": None,
            "reply_to_message_id": None,
            "sampled": None,
            "text": {"sensitive_string_value": text},
            "mentions": [],
            "mentioned_user_ids": [],
            "commands": None,
            "forwarded_from_thread_id": None,
            "is_forwarded_from_own_message": None,
            "send_attribution": "igd_web_chat_tab:in_thread",
        }
        data = self._gql(
            DM_SEND_DOC_ID, DM_SEND_FRIENDLY, variables,
            f"https://www.instagram.com/direct/t/{thread_igid}/",
        )
        result = (
            (data.get("data") or {}).get("xig_direct_text_send_with_slide_messaging_response")
            or {}
        )
        if not isinstance(result, dict) or not result.get("message_id"):
            raise InstagramDMError("Instagram did not confirm the message.")
        return result


DM_CLIENT = InstagramDMClient()


def dm_error_text(exc):
    return panel(
        "INSTAGRAM DMs",
        [("ERROR", short(str(exc), 220))],
        "Check the Instagram cookies or try again.",
    )


def dm_inbox_text(threads, page=0):
    total = len(threads)
    pages = max(1, (total + DM_PAGE_SIZE - 1) // DM_PAGE_SIZE)
    return panel(
        "INSTAGRAM DMs",
        [
            ("CHATS", total),
            ("PAGE", f"{page + 1} / {pages}"),
        ],
        "Choose a chat to read messages and reply. Use Refresh to load new replies.",
    )


def dm_inbox_keyboard(threads, page=0):
    rows = []
    start = page * DM_PAGE_SIZE
    chunk = threads[start:start + DM_PAGE_SIZE]
    for thread in chunk:
        usernames = thread.get("usernames") or []
        title = thread.get("title") or "Chat"
        if usernames:
            label = "@" + usernames[0]
            if len(usernames) > 1:
                label += f" +{len(usernames) - 1}"
            if title and title not in usernames and not title.startswith("Instagram User"):
                label += f" · {title}"
        else:
            label = title
        if thread.get("marked_unread"):
            label = "• " + label
        if len(label) > 48:
            label = label[:45] + "..."
        rows.append(
            [
                InlineKeyboardButton(
                    label,
                    callback_data=f"dm:open:{thread['thread_fbid']}",
                )
            ]
        )
    pages = max(1, (len(threads) + DM_PAGE_SIZE - 1) // DM_PAGE_SIZE)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("Prev", callback_data=f"dm:inbox:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("Next", callback_data=f"dm:inbox:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            InlineKeyboardButton("Refresh", callback_data=f"dm:inbox:{page}"),
            InlineKeyboardButton("Back", callback_data="admin"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def dm_thread_text(thread, note=None):
    usernames = thread.get("usernames") or []
    title = thread.get("title") or "Chat"
    kind = "GROUP" if thread.get("is_group") else "CHAT"
    lines = [
        brand_header(),
        "",
        f"<b>{esc(title)}</b>",
    ]
    if usernames:
        lines.append("<i>" + esc(" ".join("@" + u for u in usernames[:5])) + "</i>")
    lines.append(f"<i>{kind}</i>")
    if note:
        lines.append(f"<i>{esc(note)}</i>")
    lines.append("")

    messages = thread.get("messages") or []
    if not messages:
        lines.append("No messages in this chat yet.")
    else:
        chosen = []
        size = 0
        for msg in reversed(messages):
            block = (
                f"<b>{esc(msg['label'])}</b>  "
                f"<i>{esc(fmt_dm_time(msg['timestamp_ms']))}</i>\n"
                f"{esc(short(msg['text'], 600))}"
            )
            if chosen and size + len(block) > 3000:
                break
            chosen.append(block)
            size += len(block) + 2
            if len(chosen) >= DM_MAX_MESSAGES:
                break
        chosen.reverse()
        if len(chosen) < len(messages):
            lines.append(f"<i>Showing last {len(chosen)} of {len(messages)} messages</i>")
            lines.append("")
        lines.append("\n\n".join(chosen))
    return "\n".join(lines)


def dm_thread_keyboard(thread):
    tid = thread.get("thread_fbid") or ""
    igid = thread.get("thread_igid") or tid
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Send message",
                    callback_data=f"dm:send:{tid}:{igid}",
                )
            ],
            [
                InlineKeyboardButton("Refresh", callback_data=f"dm:open:{tid}"),
                InlineKeyboardButton("All chats", callback_data="dm:inbox"),
            ],
            [InlineKeyboardButton("Home", callback_data="home")],
        ]
    )


def dm_loading_kb():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Back", callback_data="dm:inbox")]]
    )


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    touch_user(user)
    await update.message.reply_text(
        home_text(user),
        parse_mode=ParseMode.HTML,
        reply_markup=home_keyboard(user),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        help_text(update.effective_user),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Back", callback_data="home")]]
        ),
    )


async def cmd_redeem(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    touch_user(user)
    args = context.args or []
    if args:
        await redeem_message(update.message, user, " ".join(args))
        return
    context.user_data["awaiting_redeem"] = True
    await update.message.reply_text(
        redeem_prompt_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Back", callback_data="home")]]
        ),
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    for key in (
        "awaiting_redeem",
        "admin_state",
        "inv_duration",
        "awaiting_complaint",
        "awaiting_review_comment",
        "dm_pending",
        "monitor_state",
    ):
        context.user_data.pop(key, None)
    user = update.effective_user
    await update.message.reply_text(
        "Cancelled.\n\n" + home_text(user),
        parse_mode=ParseMode.HTML,
        reply_markup=home_keyboard(user),
    )


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_admin(user):
        await update.message.reply_text(
            admin_only_text(),
            parse_mode=ParseMode.HTML,
        )
        return
    context.user_data.pop("admin_state", None)
    await update.message.reply_text(
        admin_panel_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=admin_panel_keyboard(),
    )


async def cmd_cookies(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user):
        await update.message.reply_text(
            admin_only_text(),
            parse_mode=ParseMode.HTML,
        )
        return
    await update.message.reply_text(
        cookies_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=cookies_keyboard(),
    )


async def cmd_dm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_admin(user):
        await update.message.reply_text(
            admin_only_text(),
            parse_mode=ParseMode.HTML,
        )
        return
    context.user_data.pop("dm_pending", None)
    progress = await update.message.reply_text(
        panel("INSTAGRAM DMs", [("STATUS", "LOADING")], "Fetching chats..."),
        parse_mode=ParseMode.HTML,
    )
    try:
        threads = await asyncio.to_thread(DM_CLIENT.fetch_inbox)
    except Exception as exc:
        if not isinstance(exc, InstagramDMError):
            log.exception("dm inbox failed")
        await progress.edit_text(
            dm_error_text(exc),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Retry", callback_data="dm:inbox")],
                    [InlineKeyboardButton("Admin panel", callback_data="admin")],
                ]
            ),
        )
        return
    await progress.edit_text(
        dm_inbox_text(threads, 0),
        parse_mode=ParseMode.HTML,
        reply_markup=dm_inbox_keyboard(threads, 0),
    )


async def redeem_message(message, user, raw_code):
    ok, data = redeem_invite_for(user, raw_code)
    if not ok:
        text = panel(
            "INVITE NOT ACCEPTED",
            [("REASON", data)],
            "Check the code and try again.",
        )
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Redeem invite", callback_data="redeem")],
                [InlineKeyboardButton("Back", callback_data="home")],
            ]
        )
    else:
        text = panel(
            "ACCESS ACTIVATED",
            [
                ("DURATION", fmt_duration(data["duration"])),
                ("USES", data["uses"]),
                ("EXPIRES", fmt_time(data["expires"])),
            ],
            "Send a username or email to run a reset.",
        )
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Reset account", callback_data="reset")],
                [InlineKeyboardButton("Back", callback_data="home")],
            ]
        )
    await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = update.effective_user
    data = q.data or "home"

    if data in ("rev:up", "rev:down"):
        touch_user(user)
        set_review(user, rating="up" if data == "rev:up" else "down")
        try:
            await q.answer("Thanks for the feedback!")
        except Exception:
            pass
        try:
            msg_text = q.message.text or "" if q.message else ""
            if "REVIEW BOT" in msg_text:
                await q.edit_message_text(
                    review_text(user),
                    parse_mode=ParseMode.HTML,
                    reply_markup=review_keyboard(),
                )
            elif q.message:
                await q.edit_message_reply_markup(
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton("Review bot", callback_data="review"),
                                InlineKeyboardButton("Home", callback_data="home"),
                            ]
                        ]
                    )
                )
        except Exception:
            pass
        return

    if data.startswith("mon:") or data.startswith("mona:"):
        if data.startswith("mona:") and not is_admin(user):
            try:
                await q.answer("Not authorized", show_alert=True)
            except Exception:
                pass
            return
        if (
            data.startswith("mon:")
            and not is_admin(user)
            and not access_state(user)["allowed"]
        ):
            try:
                await q.answer()
            except Exception:
                pass
            try:
                await q.edit_message_text(
                    access_required_text(access_state(user)),
                    parse_mode=ParseMode.HTML,
                    reply_markup=access_required_keyboard(),
                )
            except Exception:
                pass
            return
        try:
            await q.answer()
        except Exception:
            pass
        try:
            await monitor_ui.handle_callback(update, context, data)
        except Exception:
            log.exception("monitor callback handling failed")
        return

    admin_only = (
        data in ("admin", "cookies", "cookie_change")
        or data.startswith("adm:")
        or data.startswith("dm:")
    )
    if admin_only and not is_admin(user):
        try:
            await q.answer("Not authorized", show_alert=True)
        except Exception:
            pass
        return
    try:
        await q.answer()
    except Exception:
        pass

    async def edit(text, kb=None):
        try:
            await q.edit_message_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        except Exception as exc:
            if "message is not modified" not in str(exc).lower():
                log.exception("callback edit failed")

    try:
        if data == "home":
            for key in (
                "awaiting_redeem",
                "admin_state",
                "awaiting_complaint",
                "awaiting_review_comment",
                "dm_pending",
                "monitor_state",
            ):
                context.user_data.pop(key, None)
            touch_user(user)
            await edit(home_text(user), home_keyboard(user))
        elif data == "help":
            await edit(
                help_text(user),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back", callback_data="home")]]
                ),
            )
        elif data == "review":
            context.user_data.pop("awaiting_complaint", None)
            touch_user(user)
            await edit(review_text(user), review_keyboard())
        elif data == "rev:comment":
            context.user_data.pop("admin_state", None)
            context.user_data["awaiting_review_comment"] = True
            await edit(
                panel(
                    "REVIEW BOT",
                    [("INPUT", "5-500 characters")],
                    "Send your review as a message.",
                ),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="review")]]
                ),
            )
        elif data == "complaint":
            context.user_data.pop("admin_state", None)
            context.user_data["awaiting_complaint"] = True
            await edit(
                complaint_prompt_text(),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
        elif data == "activity":
            await edit(
                activity_text(user),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back", callback_data="home")]]
                ),
            )
        elif data == "reset":
            context.user_data.pop("awaiting_redeem", None)
            context.user_data.pop("awaiting_complaint", None)
            context.user_data.pop("awaiting_review_comment", None)
            if not is_admin(user) and not access_state(user)["allowed"]:
                await edit(
                    access_required_text(access_state(user)),
                    access_required_keyboard(),
                )
            else:
                await edit(
                    reset_prompt_text(),
                    InlineKeyboardMarkup(
                        [[InlineKeyboardButton("Back", callback_data="home")]]
                    ),
                )
        elif data == "redeem":
            context.user_data["awaiting_redeem"] = True
            await edit(
                redeem_prompt_text(),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back", callback_data="home")]]
                ),
            )
        elif data == "admin":
            context.user_data.pop("admin_state", None)
            await edit(admin_panel_text(), admin_panel_keyboard())
        elif data == "cookies":
            await edit(cookies_text(), cookies_keyboard())
        elif data == "cookie_change":
            context.user_data.pop("admin_state", None)
            await edit(
                change_cookies_text(),
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back", callback_data="cookies")]]
                ),
            )
            chat_id = update.effective_chat.id
            await context.bot.send_document(
                chat_id=chat_id,
                document=InputFile(
                    io.BytesIO(COOKIE_EXAMPLE.encode("utf-8")),
                    filename="cookies_example.txt",
                ),
                caption=(
                    "<b>Cookie format example</b>\n"
                    "Required: <code>sessionid</code>, <code>csrftoken</code>, <code>ds_user_id</code>"
                ),
                parse_mode=ParseMode.HTML,
            )
        elif data == "dm:inbox" or data.startswith("dm:inbox:"):
            page = 0
            if data.startswith("dm:inbox:"):
                try:
                    page = int(data.split(":", 2)[2])
                except ValueError:
                    page = 0
            page = max(0, page)
            context.user_data.pop("dm_pending", None)
            await edit(
                panel("INSTAGRAM DMs", [("STATUS", "LOADING")], "Fetching chats...")
            )
            try:
                threads = await asyncio.to_thread(DM_CLIENT.fetch_inbox)
            except Exception as exc:
                if not isinstance(exc, InstagramDMError):
                    log.exception("dm inbox failed")
                await edit(
                    dm_error_text(exc),
                    InlineKeyboardMarkup(
                        [
                            [InlineKeyboardButton("Retry", callback_data="dm:inbox")],
                            [InlineKeyboardButton("Admin panel", callback_data="admin")],
                        ]
                    ),
                )
                return
            pages = max(1, (len(threads) + DM_PAGE_SIZE - 1) // DM_PAGE_SIZE)
            if page >= pages:
                page = pages - 1
            await edit(
                dm_inbox_text(threads, page),
                dm_inbox_keyboard(threads, page),
            )
        elif data.startswith("dm:open:"):
            thread_fbid = data.split(":", 2)[2]
            if not thread_fbid:
                await edit(admin_panel_text(), admin_panel_keyboard())
                return
            context.user_data.pop("dm_pending", None)
            await edit(
                panel("INSTAGRAM DM", [("STATUS", "LOADING")], "Loading conversation...")
            )
            try:
                thread = await asyncio.to_thread(DM_CLIENT.fetch_thread, thread_fbid)
            except Exception as exc:
                if not isinstance(exc, InstagramDMError):
                    log.exception("dm thread failed")
                await edit(
                    dm_error_text(exc),
                    InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "Retry", callback_data=f"dm:open:{thread_fbid}"
                                )
                            ],
                            [InlineKeyboardButton("All chats", callback_data="dm:inbox")],
                        ]
                    ),
                )
                return
            context.user_data["dm_target"] = {
                "thread_fbid": thread["thread_fbid"],
                "thread_igid": thread["thread_igid"],
                "title": thread["title"],
            }
            await edit(dm_thread_text(thread), dm_thread_keyboard(thread))
        elif data.startswith("dm:send:"):
            parts = data.split(":")
            if len(parts) < 3 or not parts[2]:
                await edit(admin_panel_text(), admin_panel_keyboard())
                return
            thread_fbid = parts[2]
            thread_igid = parts[3] if len(parts) > 3 and parts[3] else thread_fbid
            target = context.user_data.get("dm_target") or {}
            title = (
                target.get("title")
                if target.get("thread_fbid") == thread_fbid
                else thread_fbid
            ) or thread_fbid
            context.user_data["dm_pending"] = {
                "thread_fbid": thread_fbid,
                "thread_igid": thread_igid,
                "title": title,
            }
            await edit(
                panel(
                    "SEND MESSAGE",
                    [("CHAT", title), ("INPUT", "1-1000 characters")],
                    "Send the message as text. Use /cancel to stop.",
                ),
                InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Cancel", callback_data=f"dm:open:{thread_fbid}"
                            )
                        ]
                    ]
                ),
            )
        elif data == "adm:invite":
            context.user_data.pop("admin_state", None)
            context.user_data.pop("inv_duration", None)
            await edit(create_invite_duration_text(), duration_keyboard())
        elif data == "adm:list":
            await edit(invites_text(), invites_keyboard())
        elif data == "adm:users":
            await edit(users_text(), users_keyboard())
        elif data == "adm:reviews":
            await edit(reviews_admin_text(), reviews_admin_keyboard())
        elif data == "adm:complaints":
            await edit(complaints_admin_text(), complaints_admin_keyboard())
        elif data == "adm:stats":
            await edit(admin_stats_text(), admin_stats_keyboard())
        elif data.startswith("adm:comp:"):
            cid = data.split(":", 2)[2]
            rec = STORE.get("complaints", {}).get(cid)
            if isinstance(rec, dict):
                await edit(
                    complaint_detail_text(rec),
                    complaint_detail_keyboard(rec),
                )
            else:
                await edit(complaints_admin_text(), complaints_admin_keyboard())
        elif data.startswith("adm:ctog:"):
            cid = data.split(":", 2)[2]
            rec = STORE.get("complaints", {}).get(cid)
            if isinstance(rec, dict):
                rec["status"] = (
                    "open" if rec.get("status") == "resolved" else "resolved"
                )
                rec["updated_at"] = now_ts()
                save_store()
                await edit(
                    complaint_detail_text(rec),
                    complaint_detail_keyboard(rec),
                )
            else:
                await edit(complaints_admin_text(), complaints_admin_keyboard())
        elif data.startswith("adm:inv:dur:"):
            value = data.split(":", 3)[3]
            if value == "custom":
                context.user_data["admin_state"] = "inv_dur_custom"
                await edit(
                    custom_duration_text(),
                    InlineKeyboardMarkup(
                        [[InlineKeyboardButton("Cancel", callback_data="admin")]]
                    ),
                )
            else:
                try:
                    hours = int(value)
                except ValueError:
                    await edit(admin_panel_text(), admin_panel_keyboard())
                    return
                if hours < 1 or hours > 8760:
                    await edit(admin_panel_text(), admin_panel_keyboard())
                    return
                context.user_data["inv_duration"] = hours
                context.user_data.pop("admin_state", None)
                await edit(create_invite_usage_text(hours), usage_keyboard())
        elif data.startswith("adm:inv:use:"):
            value = data.split(":", 3)[3]
            if value == "custom":
                context.user_data["admin_state"] = "inv_use_custom"
                await edit(
                    custom_usage_text(),
                    InlineKeyboardMarkup(
                        [[InlineKeyboardButton("Cancel", callback_data="admin")]]
                    ),
                )
            else:
                try:
                    uses = int(value)
                except ValueError:
                    await edit(admin_panel_text(), admin_panel_keyboard())
                    return
                if uses < 1 or uses > 100000:
                    await edit(admin_panel_text(), admin_panel_keyboard())
                    return
                hours = int(context.user_data.pop("inv_duration", 24) or 24)
                code = create_invite(hours, uses, user.id)
                await edit(invite_created_text(code), invite_created_keyboard())
        elif data.startswith("adm:revoke:"):
            code = data.split(":", 2)[2]
            inv = STORE["invites"].get(code)
            if isinstance(inv, dict) and not inv.get("redeemed_by"):
                inv["revoked"] = True
                save_store()
            await edit(invites_text(), invites_keyboard())
        elif data.startswith("adm:urevoke:"):
            uid = data.split(":", 2)[2]
            rec = STORE["users"].get(uid)
            if isinstance(rec, dict):
                rec["expires_at"] = 0
                rec["uses_left"] = 0
                save_store()
            await edit(users_text(), users_keyboard())
        else:
            await edit(home_text(user), home_keyboard(user))
    except Exception:
        log.exception("callback handling failed")


async def handle_admin_state(update, context):
    user = update.effective_user
    state = context.user_data.get("admin_state")
    if not state:
        return False
    text = (update.message.text or "").strip()

    if state == "inv_dur_custom":
        m = re.fullmatch(r"(\d+)\s*([hd]?)", text.lower())
        hours = None
        if m:
            num = int(m.group(1))
            unit = m.group(2)
            hours = num * 24 if unit == "d" else num
        if not hours or hours < 1 or hours > 8760:
            await update.message.reply_text(
                panel(
                    "INVALID DURATION",
                    [("INPUT", "1-8760 hours or 7d")],
                    "Send the access duration again.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="admin")]]
                ),
            )
            return True
        context.user_data["inv_duration"] = hours
        context.user_data.pop("admin_state", None)
        await update.message.reply_text(
            create_invite_usage_text(hours),
            parse_mode=ParseMode.HTML,
            reply_markup=usage_keyboard(),
        )
        return True

    if state == "inv_use_custom":
        try:
            uses = int(text)
        except ValueError:
            uses = None
        if not uses or uses < 1 or uses > 100000:
            await update.message.reply_text(
                panel(
                    "INVALID USAGE LIMIT",
                    [("INPUT", "1-100000")],
                    "Send the maximum usage limit again.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="admin")]]
                ),
            )
            return True
        hours = int(context.user_data.pop("inv_duration", 24) or 24)
        context.user_data.pop("admin_state", None)
        code = create_invite(hours, uses, user.id)
        await update.message.reply_text(
            invite_created_text(code),
            parse_mode=ParseMode.HTML,
            reply_markup=invite_created_keyboard(),
        )
        return True

    context.user_data.pop("admin_state", None)
    return False


async def handle_cookie_update(message, raw_text):
    status_msg = await message.reply_text(
        panel("COOKIES", [("STATUS", "VERIFYING")], "Checking the new session."),
        parse_mode=ParseMode.HTML,
    )
    try:
        cookie_str = parse_cookies(raw_text)
        tokens = await asyncio.to_thread(load_tokens, cookie_str)
        cookie_str = tokens.get("cookie", cookie_str)
    except (ValueError, CookieError) as exc:
        await status_msg.edit_text(
            panel(
                "COOKIES NOT UPDATED",
                [("ERROR", short(exc))],
                "Check that the input has fresh <code>sessionid</code>, <code>csrftoken</code> and <code>ds_user_id</code>, then try again.",
            ),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Change cookies", callback_data="cookie_change")],
                    [InlineKeyboardButton("Back", callback_data="cookies")],
                ]
            ),
        )
        return
    except Exception as exc:
        log.exception("cookie verification failed")
        await status_msg.edit_text(
            panel(
                "COOKIES NOT UPDATED",
                [("ERROR", short(type(exc).__name__ + ": " + str(exc)))],
                "Please try again.",
            ),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Change cookies", callback_data="cookie_change")],
                    [InlineKeyboardButton("Back", callback_data="cookies")],
                ]
            ),
        )
        return

    STORE["cookies"] = cookie_str
    STORE["cookies_updated"] = time.strftime("%d %b %Y, %H:%M")
    STORE["cookies_status"] = "verified"
    save_store()
    count = len(cookie_dict(cookie_str))
    await status_msg.edit_text(
        panel(
            "COOKIES UPDATED",
            [
                ("STATUS", "VERIFIED"),
                ("ITEMS", count),
                ("UPDATED", STORE["cookies_updated"]),
            ],
            "The new session is active.",
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Reset account", callback_data="reset"),
                    InlineKeyboardButton("Admin panel", callback_data="admin"),
                ]
            ]
        ),
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_admin(user):
        await update.message.reply_text(
            admin_only_text(),
            parse_mode=ParseMode.HTML,
        )
        return
    doc = update.message.document
    if doc.file_size and doc.file_size > 200_000:
        await update.message.reply_text(
            panel(
                "FILE TOO LARGE",
                [("LIMIT", "200 KB")],
                "Cookie files must be under 200 KB.",
            ),
            parse_mode=ParseMode.HTML,
        )
        return
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        raw_bytes = await tg_file.download_as_bytearray()
        raw_text = bytes(raw_bytes).decode("utf-8", errors="replace")
    except Exception as exc:
        log.exception("document download failed")
        await update.message.reply_text(
            panel(
                "COULD NOT READ FILE",
                [("ERROR", short(exc))],
                "Upload the cookie file again.",
            ),
            parse_mode=ParseMode.HTML,
        )
        return
    await handle_cookie_update(update.message, raw_text)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    text = (update.message.text or "").strip()
    if not text:
        return

    touch_user(user)

    if context.user_data.get("monitor_state"):
        try:
            handled = await monitor_ui.handle_text_state(update, context)
        except Exception:
            log.exception("monitor text state failed")
            context.user_data.pop("monitor_state", None)
            await update.message.reply_text(
                panel("MONITOR", None, "Something went wrong. Please try again."),
                parse_mode=ParseMode.HTML,
                reply_markup=home_keyboard(user),
            )
            return
        if handled:
            return

    if context.user_data.get("dm_pending"):
        pending = context.user_data.get("dm_pending") or {}
        if not is_admin(user):
            context.user_data.pop("dm_pending", None)
        else:
            if len(text) > 1000:
                await update.message.reply_text(
                    panel(
                        "SEND MESSAGE",
                        [("LENGTH", "1-1000 characters")],
                        "Message is too long. Send a shorter message.",
                    ),
                    parse_mode=ParseMode.HTML,
                )
                return
            context.user_data.pop("dm_pending", None)
            thread_fbid = str(pending.get("thread_fbid") or "")
            thread_igid = str(pending.get("thread_igid") or thread_fbid)
            title = pending.get("title") or thread_fbid
            progress = await update.message.reply_text(
                panel(
                    "SENDING MESSAGE",
                    [("CHAT", title)],
                    "Delivering your message.",
                ),
                parse_mode=ParseMode.HTML,
            )
            try:
                await asyncio.to_thread(DM_CLIENT.send_text, thread_igid, text)
            except Exception as exc:
                if not isinstance(exc, InstagramDMError):
                    log.exception("dm send failed")
                await progress.edit_text(
                    dm_error_text(exc),
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "Back to chat",
                                    callback_data=f"dm:open:{thread_fbid}",
                                )
                            ],
                            [InlineKeyboardButton("All chats", callback_data="dm:inbox")],
                        ]
                    ),
                )
                return
            try:
                thread = await asyncio.to_thread(DM_CLIENT.fetch_thread, thread_fbid)
                context.user_data["dm_target"] = {
                    "thread_fbid": thread["thread_fbid"],
                    "thread_igid": thread["thread_igid"],
                    "title": thread["title"],
                }
                await progress.edit_text(
                    dm_thread_text(thread, note="Message sent."),
                    parse_mode=ParseMode.HTML,
                    reply_markup=dm_thread_keyboard(thread),
                )
            except Exception:
                log.exception("dm refresh failed")
                await progress.edit_text(
                    panel(
                        "MESSAGE SENT",
                        [("CHAT", title)],
                        "Open the chat to refresh it.",
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "Open chat",
                                    callback_data=f"dm:open:{thread_fbid}",
                                )
                            ],
                            [InlineKeyboardButton("All chats", callback_data="dm:inbox")],
                        ]
                    ),
                )
            return

    if context.user_data.get("awaiting_complaint"):
        if len(text) < 5 or len(text) > 1000:
            await update.message.reply_text(
                panel(
                    "REPORT AN ISSUE",
                    [("LENGTH", "5-1000 characters")],
                    "Send a short description of the issue.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return
        context.user_data.pop("awaiting_complaint", None)
        rec = add_complaint(user, text)
        label = f"@{user.username}" if user.username else str(user.id)
        await notify_admins(
            context,
            panel(
                "NEW COMPLAINT " + rec["id"],
                [
                    ("USER", label),
                    ("UID", user.id),
                    ("STATUS", "OPEN"),
                ],
                f"<pre>{esc(short(text, 900))}</pre>",
            ),
        )
        await update.message.reply_text(
            complaint_sent_text(rec["id"]),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Review bot", callback_data="review")],
                    [InlineKeyboardButton("Home", callback_data="home")],
                ]
            ),
        )
        return

    if context.user_data.get("awaiting_review_comment"):
        if len(text) < 3 or len(text) > 500:
            await update.message.reply_text(
                panel(
                    "REVIEW BOT",
                    [("INPUT", "3-500 characters")],
                    "Send your review as a message.",
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="review")]]
                ),
            )
            return
        context.user_data.pop("awaiting_review_comment", None)
        set_review(user, comment=text)
        await update.message.reply_text(
            review_text(user),
            parse_mode=ParseMode.HTML,
            reply_markup=review_keyboard(),
        )
        return

    if context.user_data.get("awaiting_redeem"):
        context.user_data.pop("awaiting_redeem", None)
        await redeem_message(update.message, user, text)
        return

    if is_admin(user) and await handle_admin_state(update, context):
        return

    if looks_like_invite_code(text):
        await redeem_message(update.message, user, text)
        return

    if looks_like_cookies(text):
        if not is_admin(user):
            await update.message.reply_text(
                admin_only_text(),
                parse_mode=ParseMode.HTML,
            )
            return
        await handle_cookie_update(update.message, text)
        return

    target = normalize_target(text)
    if not target:
        await update.message.reply_text(
            panel(
                "INVALID INPUT",
                [("FORMAT", "@username or name@example.com")],
                "Send a valid username or email address.",
            ),
            parse_mode=ParseMode.HTML,
            reply_markup=home_keyboard(user),
        )
        return

    state = access_state(user)
    if not state["allowed"]:
        await update.message.reply_text(
            access_required_text(state),
            parse_mode=ParseMode.HTML,
            reply_markup=access_required_keyboard(),
        )
        return

    admin = is_admin(user)
    if not admin:
        decrement_use(user)

    progress = await update.message.reply_text(
        panel("LOOKING UP", [("ACCOUNT", target)], "Requesting the reset code."),
        parse_mode=ParseMode.HTML,
    )
    try:
        result = await asyncio.to_thread(
            reset_account, target, STORE["cookies"]
        )
    except Exception as exc:
        log.exception("reset failed")
        result = {
            "status": "error",
            "message": f"{type(exc).__name__}: {exc}",
            "contact": "",
        }

    if result["status"] == "invalid_cookies":
        STORE["cookies_status"] = "expired"
        save_store()
    if not admin and result["status"] in (
        "invalid_cookies",
        "error",
        "rate_limited",
    ):
        refund_use(user)
    record_reset(user, target, result["status"])
    log.info("reset result status=%s", result["status"])

    try:
        await progress.edit_text(
            reset_result_text(user, target, result),
            parse_mode=ParseMode.HTML,
            reply_markup=reset_result_keyboard(user, result),
        )
    except Exception as exc:
        if "message is not modified" not in str(exc).lower():
            log.exception("result edit failed")


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("unhandled error", exc_info=context.error)
    try:
        if isinstance(update, Update) and update.effective_message:
            await update.effective_message.reply_text(
                panel("REQUEST FAILED", None, "Please try again."),
                parse_mode=ParseMode.HTML,
            )
    except Exception:
        pass


def build_application(webhook=False):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is required")
    builder = Application.builder().token(BOT_TOKEN)
    if webhook:
        builder = builder.updater(None)
    app = builder.build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("redeem", cmd_redeem))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("cookies", cmd_cookies))
    app.add_handler(CommandHandler("dm", cmd_dm))
    app.add_handler(CommandHandler("monitor", monitor_ui.cmd_monitor))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(on_error)
    return app


def main():
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    load_store()
    try:
        start_monitor_scheduler()
    except Exception:
        log.exception("monitor scheduler failed to start")
    app = build_application(webhook=False)
    log.info("IG Reset Bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
