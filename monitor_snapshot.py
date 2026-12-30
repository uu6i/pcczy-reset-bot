#!/usr/bin/env python3
"""Premium account snapshot image generation (dark/light themes)."""

import base64
import io
import os
import time

import requests

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    PIL_AVAILABLE = True
except Exception:  # pragma: no cover - Render installs Pillow from requirements
    Image = ImageDraw = ImageFont = ImageOps = None
    PIL_AVAILABLE = False

BRAND = "@cummingniggas monitor"
UA = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36"
)

THEMES = {
    "dark": {
        "bg": (23, 19, 16),
        "panel": (32, 27, 23),
        "rule": (58, 48, 40),
        "text": (239, 230, 216),
        "muted": (162, 147, 130),
        "accent": (214, 138, 90),
        "accent_soft": (92, 57, 39),
        "good": (143, 163, 123),
        "bad": (196, 106, 85),
        "chip": (44, 35, 29),
    },
    "light": {
        "bg": (244, 239, 229),
        "panel": (235, 228, 215),
        "rule": (216, 206, 190),
        "text": (42, 33, 27),
        "muted": (122, 107, 91),
        "accent": (180, 85, 45),
        "accent_soft": (223, 187, 164),
        "good": (95, 114, 80),
        "bad": (164, 74, 54),
        "chip": (226, 217, 203),
    },
}

_FONT_CANDIDATES = {
    False: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/system/fonts/Roboto-Regular.ttf",
    ],
    True: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/system/fonts/Roboto-Bold.ttf",
    ],
}


def _font(size, bold=False):
    if not PIL_AVAILABLE:
        return None
    for path in _FONT_CANDIDATES[bold] + _FONT_CANDIDATES[False]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()
    except Exception:
        return None


def _clean_text(value, limit=500):
    text = " ".join(str(value or "").replace("\x00", "").split())
    return text[:limit]


def _fmt_count(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "-"


def _fmt_time(ts):
    try:
        return time.strftime("%d %b %Y, %H:%M UTC", time.gmtime(int(ts)))
    except Exception:
        return "-"


def _fmt_since(ts):
    try:
        elapsed = max(0, int(time.time()) - int(ts))
    except Exception:
        return "-"
    if elapsed < 60:
        return f"{elapsed}s"
    minutes = elapsed // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h {minutes % 60}m"
    days = hours // 24
    return f"{days}d {hours % 24}h"


def _avatar_from_b64(value):
    if not value or not PIL_AVAILABLE:
        return None
    try:
        raw = base64.b64decode(value)
        img = Image.open(io.BytesIO(raw))
        return img.convert("RGB")
    except Exception:
        return None


def fetch_avatar_b64(url):
    """Download and compress a small authorized avatar snapshot for persistence."""
    if not url or not PIL_AVAILABLE:
        return ""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": UA, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"},
            timeout=20,
            stream=True,
        )
        if resp.status_code != 200:
            return ""
        chunks = []
        total = 0
        for chunk in resp.iter_content(8192):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total > 3_000_000:
                return ""
        img = Image.open(io.BytesIO(b"".join(chunks))).convert("RGB")
        img = ImageOps.fit(img, (160, 160), method=Image.LANCZOS, centering=(0.5, 0.5))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=78, optimize=True)
        return base64.b64encode(out.getvalue()).decode("ascii")
    except Exception:
        return ""


def _paste_avatar(canvas, b64, center, size, ring_color, fallback_letter="?", theme=None):
    draw = ImageDraw.Draw(canvas)
    x, y = center
    r = size // 2
    box = [x - r, y - r, x + r, y + r]
    draw.ellipse(box, fill=theme["chip"] if theme else (40, 34, 29))
    avatar = _avatar_from_b64(b64)
    if avatar is not None:
        avatar = ImageOps.fit(avatar, (size, size), method=Image.LANCZOS, centering=(0.5, 0.5))
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
        canvas.paste(avatar, (x - r, y - r), mask)
    else:
        font = _font(max(20, size // 3), bold=True)
        letter = (fallback_letter or "?").upper()[:1]
        draw = ImageDraw.Draw(canvas)
        bbox = draw.textbbox((0, 0), letter, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((x - tw / 2, y - th / 2 - bbox[1]), letter, font=font, fill=ring_color)
    draw = ImageDraw.Draw(canvas)
    draw.ellipse(box, outline=ring_color, width=3)


def _fit_text(draw, text, font, max_width):
    text = _clean_text(text)
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return (text + "…") if text else ""


def _wrap_text(draw, text, font, max_width, max_lines=3):
    text = _clean_text(text, 500)
    if not text:
        return []
    words = text.split(" ")
    lines = []
    current = ""
    for word in words:
        trial = (current + " " + word).strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
        if len(lines) >= max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and len(" ".join(lines)) < len(text):
        lines[-1] = _fit_text(draw, lines[-1] + "…", font, max_width)
    return [_fit_text(draw, line, font, max_width) for line in lines]


def _status_label(snapshot, account):
    status = str(account.get("status", "active")).upper()
    availability = snapshot.get("availability") or (
        "available" if snapshot.get("available", True) else "unavailable"
    )
    if availability == "available":
        return "ACTIVE" if status == "ACTIVE" else status, True
    if availability == "unavailable":
        if snapshot.get("suspension") == "confirmed":
            return "SUSPENSION CONFIRMED", False
        return "UNAVAILABLE (UNCONFIRMED)", False
    return "UNKNOWN", False


def render_snapshot(account, theme_name="dark"):
    if not PIL_AVAILABLE:
        return None
    theme = THEMES.get(theme_name, THEMES["dark"])
    snapshot = account.get("snapshot") if isinstance(account.get("snapshot"), dict) else {}
    width, height = 900, 1080
    canvas = Image.new("RGB", (width, height), theme["bg"])
    draw = ImageDraw.Draw(canvas)
    margin = 56
    accent = theme["accent"]

    # Subtle top accent rule.
    draw.rectangle([margin, 44, margin + 58, 49], fill=accent)
    small_font = _font(20, bold=True)
    muted_small = _font(18)
    draw.text((margin + 74, 34), "ACCOUNT INTELLIGENCE", font=small_font, fill=theme["muted"])

    username = snapshot.get("username") or account.get("username") or "unknown"
    full_name = snapshot.get("full_name") or ""
    bio = snapshot.get("biography") or ""
    verified = snapshot.get("verified")
    verified_observed = bool(snapshot.get("verified_observed")) or verified is not None

    # Header block with avatar.
    avatar_size = 164
    _paste_avatar(
        canvas,
        snapshot.get("avatar_b64"),
        (margin + avatar_size // 2, 172),
        avatar_size,
        accent,
        username,
        theme,
    )
    text_x = margin + avatar_size + 32
    max_text_w = width - text_x - margin
    user_font = _font(44, bold=True)
    name_font = _font(27, bold=True)
    draw.text((text_x, 96), _fit_text(draw, "@" + username, user_font, max_text_w), font=user_font, fill=theme["text"])
    display_label = full_name or "No display name"
    draw.text((text_x, 154), _fit_text(draw, display_label, name_font, max_text_w), font=name_font, fill=theme["text"] if full_name else theme["muted"])

    badge_text = "NOT EXPOSED"
    badge_color = theme["muted"]
    if verified is True:
        badge_text, badge_color = "VERIFIED", theme["good"]
    elif verified is False and verified_observed:
        badge_text, badge_color = "NOT VERIFIED", theme["muted"]
    badge_font = _font(17, bold=True)
    badge_w = int(draw.textlength(badge_text, font=badge_font)) + 24
    draw.rounded_rectangle([text_x, 205, text_x + badge_w, 237], radius=16, fill=theme["chip"])
    draw.text((text_x + 12, 210), badge_text, font=badge_font, fill=badge_color)

    # Bio.
    bio_font = _font(21)
    bio_lines = _wrap_text(draw, bio, bio_font, width - 2 * margin, max_lines=2)
    y = 286
    if bio_lines:
        for line in bio_lines:
            draw.text((margin, y), line, font=bio_font, fill=theme["text"])
            y += 29
    else:
        draw.text((margin, y), "No public biography exposed", font=bio_font, fill=theme["muted"])
        y += 29

    # Statistics block.
    stats_top = max(356, y + 24)
    draw.line([margin, stats_top - 10, width - margin, stats_top - 10], fill=theme["rule"], width=1)
    stats = [
        ("FOLLOWERS", _fmt_count(snapshot.get("followers"))),
        ("FOLLOWING", _fmt_count(snapshot.get("following"))),
        ("POSTS", _fmt_count(snapshot.get("posts"))),
    ]
    col_w = (width - 2 * margin) / 3
    num_font = _font(42, bold=True)
    label_font = _font(17, bold=True)
    for idx, (label, value) in enumerate(stats):
        cx = margin + idx * col_w
        draw.text((cx, stats_top), label, font=label_font, fill=theme["muted"])
        draw.text((cx, stats_top + 26), value, font=num_font, fill=theme["text"])
        if idx:
            draw.line([cx - 20, stats_top + 4, cx - 20, stats_top + 82], fill=theme["rule"], width=1)

    # Detail rows.
    detail_top = stats_top + 122
    draw.line([margin, detail_top - 14, width - margin, detail_top - 14], fill=theme["rule"], width=1)
    availability = snapshot.get("availability") or "unknown"
    if availability == "unavailable":
        availability_label = (
            "Suspension confirmed" if snapshot.get("suspension") == "confirmed"
            else "Unavailable (unconfirmed)"
        )
    else:
        availability_label = "Available" if availability == "available" else "Unknown"
    visibility = snapshot.get("visibility") or "unknown"
    visibility_label = {"public": "Public", "private": "Private"}.get(visibility, "Unknown")
    status_text, available_ok = _status_label(snapshot, account)
    monitoring = str(account.get("status", "active")).upper()
    last_updated = snapshot.get("captured_at") or account.get("last_success") or 0
    monitoring_since = account.get("monitoring_started_at") or account.get("added_at") or 0
    rows_left = [
        ("VISIBILITY", visibility_label, theme["text"]),
        ("ACCOUNT AVAILABILITY", availability_label, theme["good"] if available_ok else theme["bad"]),
        ("MONITORING STATUS", monitoring, theme["good"] if monitoring == "ACTIVE" else accent),
    ]
    rows_right = [
        ("VERIFICATION", "Verified" if verified is True else ("Not verified" if verified is False and verified_observed else "Not exposed"), theme["text"]),
        ("LAST UPDATED", _fmt_time(last_updated), theme["text"]),
        ("MONITORING DURATION", _fmt_since(monitoring_since), theme["text"]),
    ]
    row_label_font = _font(16, bold=True)
    row_value_font = _font(22, bold=True)
    half = (width - 2 * margin) // 2
    for idx in range(3):
        ry = detail_top + idx * 74
        lx = margin
        rx = margin + half + 18
        draw.text((lx, ry), rows_left[idx][0], font=row_label_font, fill=theme["muted"])
        draw.text((lx, ry + 23), _fit_text(draw, rows_left[idx][1], row_value_font, half - 20), font=row_value_font, fill=rows_left[idx][2])
        draw.text((rx, ry), rows_right[idx][0], font=row_label_font, fill=theme["muted"])
        draw.text((rx, ry + 23), _fit_text(draw, rows_right[idx][1], row_value_font, half - 20), font=row_value_font, fill=rows_right[idx][2])
        if idx < 2:
            line_y = ry + 64
            draw.line([margin, line_y, width - margin, line_y], fill=theme["rule"], width=1)

    # Footer branding bottom-right.
    footer_y = height - 62
    draw.line([margin, footer_y - 20, width - margin, footer_y - 20], fill=theme["rule"], width=1)
    footer_font = _font(17)
    brand_font = _font(19, bold=True)
    draw.text((margin, footer_y), "Public profile snapshot · may be delayed", font=footer_font, fill=theme["muted"])
    brand_w = draw.textlength(BRAND, font=brand_font)
    draw.text((width - margin - brand_w, footer_y - 2), BRAND, font=brand_font, fill=accent)

    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue()


def _compare_rows(snapshot):
    verified = snapshot.get("verified")
    verified_observed = bool(snapshot.get("verified_observed")) or verified is not None
    verified_label = "Verified" if verified is True else ("Not verified" if verified is False and verified_observed else "Not exposed")
    availability = snapshot.get("availability") or "unknown"
    if availability == "available":
        availability_label = "Available"
    elif availability == "unavailable":
        availability_label = (
            "Suspension confirmed" if snapshot.get("suspension") == "confirmed"
            else "Unavailable (unconfirmed)"
        )
    else:
        availability_label = "Unknown"
    visibility = snapshot.get("visibility") or "unknown"
    return [
        ("Username", "@" + str(snapshot.get("username") or "unknown")),
        ("Display name", snapshot.get("full_name") or "-"),
        ("Followers", _fmt_count(snapshot.get("followers"))),
        ("Following", _fmt_count(snapshot.get("following"))),
        ("Posts", _fmt_count(snapshot.get("posts"))),
        ("Verified", verified_label),
        ("Visibility", visibility.capitalize()),
        ("Availability", availability_label),
        ("Bio", _clean_text(snapshot.get("biography"), 120) or "-"),
    ]


def render_compare(left, right, title, theme_name="dark", left_label="PREVIOUS", right_label="CURRENT"):
    if not PIL_AVAILABLE:
        return None
    theme = THEMES.get(theme_name, THEMES["dark"])
    width, height = 1080, 1020
    canvas = Image.new("RGB", (width, height), theme["bg"])
    draw = ImageDraw.Draw(canvas)
    margin = 52
    accent = theme["accent"]
    title_font = _font(34, bold=True)
    label_font = _font(18, bold=True)
    name_font = _font(24, bold=True)
    row_label_font = _font(16, bold=True)
    row_value_font = _font(20)
    draw.rectangle([margin, 44, margin + 54, 49], fill=accent)
    draw.text((margin + 68, 32), title.upper(), font=title_font, fill=theme["text"])

    left = left or {}
    right = right or {}
    left_rows = _compare_rows(left)
    right_rows = _compare_rows(right)
    col_w = (width - 2 * margin - 26) // 2
    left_x = margin
    right_x = margin + col_w + 26
    top = 104
    for x, snapshot, label in ((left_x, left, left_label), (right_x, right, right_label)):
        draw.rounded_rectangle([x, top, x + col_w, height - 88], radius=10, fill=theme["panel"])
        draw.text((x + 22, top + 18), label, font=label_font, fill=theme["muted"])
        _paste_avatar(
            canvas,
            snapshot.get("avatar_b64"),
            (x + 22 + 46, top + 94),
            92,
            accent,
            snapshot.get("username") or "?",
            theme,
        )
        uname = "@" + str(snapshot.get("username") or "unknown")
        draw.text((x + 128, top + 63), _fit_text(draw, uname, name_font, col_w - 150), font=name_font, fill=theme["text"])
        sub = snapshot.get("full_name") or "No display name"
        draw.text((x + 128, top + 98), _fit_text(draw, sub, _font(18), col_w - 150), font=_font(18), fill=theme["muted"])
        y = top + 166
        draw.line([x + 22, y - 8, x + col_w - 22, y - 8], fill=theme["rule"], width=1)
        for idx in range(len(left_rows)):
            lval = left_rows[idx][1] if snapshot is left else right_rows[idx][1]
            other = right_rows[idx][1] if snapshot is left else left_rows[idx][1]
            changed = lval != other
            draw.text((x + 22, y), left_rows[idx][0].upper(), font=row_label_font, fill=theme["muted"])
            y += 21
            lines = _wrap_text(draw, str(lval), row_value_font, col_w - 46, max_lines=2)
            for line in lines or ["-"]:
                draw.text((x + 22, y), line, font=row_value_font, fill=accent if changed else theme["text"])
                y += 25
            y += 13
            if y > height - 130:
                break

    footer_font = _font(17)
    brand_font = _font(18, bold=True)
    fy = height - 58
    draw.line([margin, fy - 16, width - margin, fy - 16], fill=theme["rule"], width=1)
    draw.text((margin, fy), "Public snapshot comparison", font=footer_font, fill=theme["muted"])
    bw = draw.textlength(BRAND, font=brand_font)
    draw.text((width - margin - bw, fy - 2), BRAND, font=brand_font, fill=accent)
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue()


def render_pfp_change(previous, current, username, theme_name="dark"):
    if not PIL_AVAILABLE:
        return None
    theme = THEMES.get(theme_name, THEMES["dark"])
    width, height = 900, 620
    canvas = Image.new("RGB", (width, height), theme["bg"])
    draw = ImageDraw.Draw(canvas)
    margin = 56
    accent = theme["accent"]
    title_font = _font(32, bold=True)
    label_font = _font(18, bold=True)
    draw.rectangle([margin, 44, margin + 54, 49], fill=accent)
    draw.text((margin + 68, 32), "PROFILE PICTURE CHANGE", font=title_font, fill=theme["text"])
    draw.text((margin, 104), f"@{username}", font=_font(22, bold=True), fill=theme["text"])
    _paste_avatar(canvas, (previous or {}).get("avatar_b64"), (margin + 150, 332), 240, theme["muted"], username, theme)
    _paste_avatar(canvas, (current or {}).get("avatar_b64"), (width - margin - 150, 332), 240, accent, username, theme)
    draw.text((margin + 74, 492), "PREVIOUS", font=label_font, fill=theme["muted"])
    draw.text((width - margin - 230, 492), "CURRENT", font=label_font, fill=theme["text"])
    arrow_font = _font(34, bold=True)
    draw.text((width / 2 - 14, 306), "→", font=arrow_font, fill=accent)
    fy = height - 58
    draw.line([margin, fy - 16, width - margin, fy - 16], fill=theme["rule"], width=1)
    brand_font = _font(18, bold=True)
    bw = draw.textlength(BRAND, font=brand_font)
    draw.text((width - margin - bw, fy - 2), BRAND, font=brand_font, fill=accent)
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue()
