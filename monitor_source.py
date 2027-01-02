#!/usr/bin/env python3
"""Public Instagram profile data source for the monitoring module.

Uses the normal public profile page and its public embed page through the
configured logged-in web session. It does not call private account-control APIs
and it never attempts to identify individual followers/unfollowers.
"""

import html
import json
import re
import threading
import time
import urllib.parse

import requests
from requests.exceptions import TooManyRedirects

UA = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36"
)
REQUEST_TIMEOUT = 25
DATA_SOURCE = "Instagram public profile page"


def parse_cookie_string(raw):
    cookies = {}
    for part in str(raw or "").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        if key:
            cookies[key] = value.strip()
    return cookies


def _meta_content(page, prop):
    patterns = [
        rf'<meta[^>]+property=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']*)["\']',
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']{re.escape(prop)}["\']',
        rf'<meta[^>]+name=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']*)["\']',
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+name=["\']{re.escape(prop)}["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, page, flags=re.I | re.S)
        if match:
            return html.unescape(match.group(1)).strip()
    return ""


def _parse_count(raw):
    text = str(raw or "").strip().replace(",", "").replace(" ", "")
    if not text:
        return None
    multiplier = 1
    suffix = text[-1].upper()
    if suffix in ("K", "M", "B"):
        multiplier = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix]
        text = text[:-1]
    try:
        return int(round(float(text) * multiplier))
    except (TypeError, ValueError):
        return None


def _parse_counts(text):
    pattern = re.compile(
        r"([\d.,]+\s*[KMB]?)\s+Followers?,\s*([\d.,]+\s*[KMB]?)\s+Following,\s*([\d.,]+\s*[KMB]?)\s+Posts?",
        flags=re.I,
    )
    match = pattern.search(text or "")
    if not match:
        return None
    followers = _parse_count(match.group(1))
    following = _parse_count(match.group(2))
    posts = _parse_count(match.group(3))
    if followers is None or following is None or posts is None:
        return None
    return followers, following, posts


def _extract_context_json(page):
    match = re.search(r'"contextJSON":"((?:\\.|[^"\\])*)"', page)
    if not match:
        return None
    raw = match.group(1)
    if raw == "null":
        return None
    try:
        decoded = json.loads('"' + raw + '"')
        if not decoded or decoded == "null":
            return None
        parsed = json.loads(decoded)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _find_owner_private_flag(obj, username, found):
    if isinstance(obj, dict):
        if obj.get("username") == username and "is_private" in obj:
            found.append(obj.get("is_private"))
            return
        for value in obj.values():
            _find_owner_private_flag(value, username, found)
    elif isinstance(obj, list):
        for value in obj:
            _find_owner_private_flag(value, username, found)


def _profile_pic_key(url):
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path or ""
        return path
    except Exception:
        return url.split("?", 1)[0]


class InstagramProfileSource:
    def __init__(self, cookie_provider):
        self._cookie_provider = cookie_provider
        self._lock = threading.RLock()
        self._session = None
        self._cookie_str = ""

    def _new_session(self, cookie_str):
        session = requests.Session()
        cookies = parse_cookie_string(cookie_str)
        if cookies:
            session.cookies.update(cookies)
        session.headers.update(
            {
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
                "Upgrade-Insecure-Requests": "1",
            }
        )
        return session

    def _get(self, path_url):
        cookie_str = str(self._cookie_provider() or "")
        with self._lock:
            if self._session is None or cookie_str != self._cookie_str:
                self._session = self._new_session(cookie_str)
                self._cookie_str = cookie_str
            try:
                return self._session.get(path_url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
            except TooManyRedirects:
                # Session likely expired, force new session on next call
                self._session = None
                self._cookie_str = ""
                raise

    def _fetch_embed(self, username):
        """Best-effort public embed page. Returns (verified, visibility, observed)."""
        try:
            resp = self._get(f"https://www.instagram.com/{urllib.parse.quote(username)}/embed/")
        except (requests.RequestException, TooManyRedirects):
            return None, None, False
        if resp.status_code != 200:
            return None, None, False
        page = resp.text or ""
        ctx = _extract_context_json(page)
        if not ctx:
            return None, "unknown", True
        context = ctx.get("context") if isinstance(ctx.get("context"), dict) else {}
        verified = context.get("is_verified")
        if not isinstance(verified, bool):
            verified = context.get("verified")
        if not isinstance(verified, bool):
            verified = None
        privacy_flags = []
        _find_owner_private_flag(ctx, username, privacy_flags)
        visibility = "unknown"
        if any(flag is False for flag in privacy_flags):
            visibility = "public"
        elif any(flag is True for flag in privacy_flags):
            visibility = "private"
        elif context:
            # Public embed context is only returned for publicly viewable profiles.
            visibility = "public"
        return verified, visibility, True

    def _parse_profile_page(self, username, page):
        og_type = _meta_content(page, "og:type").lower()
        og_title = _meta_content(page, "og:title")
        og_description = _meta_content(page, "og:description")
        description = _meta_content(page, "description")
        og_image = _meta_content(page, "og:image")
        canonical = _meta_content(page, "og:url")

        combined = " ".join(part for part in (og_description, description) if part)
        counts = _parse_counts(combined)
        marker_ok = (
            og_type == "profile"
            or counts is not None
            or ("@" + username).lower() in (og_title + " " + description).lower()
            or canonical.lower().rstrip("/").endswith("/" + username.lower())
        )
        if not marker_ok or counts is None:
            return None

        followers, following, posts = counts
        display_name = ""
        if description:
            match = re.search(
                r"Posts?\s*-\s*(.*?)\s*\(@" + re.escape(username) + r"\)\s+on Instagram",
                description,
                flags=re.I | re.S,
            )
            if match:
                display_name = match.group(1).strip()
            else:
                match = re.search(
                    r"-\s*(.*?)\s*\(@" + re.escape(username) + r"\)",
                    description,
                    flags=re.I | re.S,
                )
                if match:
                    display_name = match.group(1).strip()
        if not display_name and og_title:
            match = re.search(r"^(.*?)\s*\(@" + re.escape(username) + r"\)", og_title, flags=re.I)
            if match:
                display_name = match.group(1).strip()

        biography = ""
        bio_source = description or og_description or ""
        match = re.search(r"on Instagram:\s*[\"“](.*?)[\"”]\s*$", bio_source, flags=re.I | re.S)
        if match:
            biography = match.group(1).strip()
        display_name = display_name.strip()

        exposed_username = username
        for candidate in (og_title, description, og_description, canonical):
            if not candidate:
                continue
            match = re.search(r"@([A-Za-z0-9._]{1,30})", candidate)
            if match:
                exposed_username = match.group(1).lower()
                break
        profile = {
            "username": exposed_username,
            "full_name": display_name,
            "biography": biography,
            "followers": followers,
            "following": following,
            "posts": posts,
            "profile_pic_url": og_image,
            "profile_pic_key": _profile_pic_key(og_image),
            "verified": None,
            "verified_observed": False,
            "visibility": "unknown",
            "visibility_observed": False,
            "category": None,
            "external_url": None,
            "business": None,
            "available": True,
            "availability": "available",
            "availability_note": "",
            "suspension": "none",
            "source": DATA_SOURCE,
            "confidence": "high",
            "confirmed": True,
        }
        return profile

    def fetch_profile(self, username, need_embed=True):
        username = str(username or "").strip().lower()
        now = int(time.time())
        if not username:
            return {
                "ok": False,
                "rate_limited": False,
                "error": "Invalid username.",
                "fetched_at": now,
            }
        try:
            resp = self._get(f"https://www.instagram.com/{urllib.parse.quote(username)}/")
        except TooManyRedirects:
            return {
                "ok": False,
                "rate_limited": False,
                "error": "Instagram redirect loop detected — cookies may be expired or invalid.",
                "fetched_at": now,
            }
        except requests.RequestException as exc:
            return {
                "ok": False,
                "rate_limited": False,
                "error": "Could not reach Instagram: " + type(exc).__name__,
                "fetched_at": now,
            }
        if resp.status_code in (429, 403):
            return {
                "ok": False,
                "rate_limited": resp.status_code == 429,
                "error": f"Instagram returned HTTP {resp.status_code} for the profile page.",
                "fetched_at": now,
            }
        if resp.status_code >= 500:
            return {
                "ok": False,
                "rate_limited": False,
                "error": f"Instagram returned HTTP {resp.status_code}.",
                "fetched_at": now,
            }
        final_url = (resp.url or "").lower()
        if any(marker in final_url for marker in ("/accounts/login", "/challenge", "/checkpoint")):
            return {
                "ok": False,
                "rate_limited": False,
                "error": "Instagram requested a login or security challenge.",
                "fetched_at": now,
            }
        if resp.status_code != 200:
            return {
                "ok": False,
                "rate_limited": False,
                "error": f"Instagram returned HTTP {resp.status_code}.",
                "fetched_at": now,
            }
        page = resp.text or ""
        title_match = re.search(r"<title[^>]*>(.*?)</title>", page, flags=re.I | re.S)
        title = html.unescape(title_match.group(1)).strip() if title_match else ""
        if title.lower() in ("login • instagram", "instagram"):
            # Public profile pages for missing usernames still return the Instagram error page.
            return {
                "ok": True,
                "available": False,
                "kind": "unavailable",
                "profile": None,
                "suspension_confirmed": False,
                "availability_note": (
                    "Profile page did not resolve. Possible explanations include deactivation, "
                    "username change, suspension, privacy/restriction, or a temporary platform issue. "
                    "This is not a confirmed ban."
                ),
                "data_source": DATA_SOURCE,
                "confidence": "medium",
                "confirmed": False,
                "fetched_at": now,
            }
        profile = self._parse_profile_page(username, page)
        if not profile:
            # A page exists but no public profile metadata was exposed.
            explicit_suspend = bool(
                re.search(
                    r'"(?:is_suspended|suspended)"\s*:\s*true|account\s+(?:has been\s+)?suspended',
                    page,
                    flags=re.I,
                )
            )
            if title.lower() in ("login • instagram", "instagram"):
                return {
                    "ok": True,
                    "available": False,
                    "kind": "unavailable",
                    "profile": None,
                    "suspension_confirmed": explicit_suspend,
                    "availability_note": (
                        "Profile metadata is not available. The account may be deactivated, suspended, "
                        "renamed, restricted, or temporarily unavailable. Not confirmed."
                        if not explicit_suspend
                        else "Instagram exposed an explicit suspension notice."
                    ),
                    "data_source": DATA_SOURCE,
                    "confidence": "high" if explicit_suspend else "medium",
                    "confirmed": explicit_suspend,
                    "fetched_at": now,
                }
            return {
                "ok": True,
                "available": False,
                "kind": "unavailable",
                "profile": None,
                "suspension_confirmed": explicit_suspend,
                "availability_note": (
                    "Public profile information could not be read. This can happen with restricted accounts, "
                    "temporary platform responses, or profile changes. Not confirmed as banned."
                ),
                "data_source": DATA_SOURCE,
                "confidence": "low",
                "confirmed": explicit_suspend,
                "fetched_at": now,
            }

        if need_embed:
            verified, visibility, embed_ok = self._fetch_embed(username)
            if embed_ok:
                profile["verified"] = verified
                profile["verified_observed"] = verified is not None
                profile["visibility"] = visibility
                profile["visibility_observed"] = True
                profile["source"] = DATA_SOURCE + " + public embed metadata"
        return {
            "ok": True,
            "available": True,
            "kind": "available",
            "profile": profile,
            "suspension_confirmed": False,
            "availability_note": "",
            "data_source": profile["source"],
            "confidence": profile["confidence"],
            "confirmed": True,
            "fetched_at": now,
        }
