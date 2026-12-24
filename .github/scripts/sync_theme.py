#!/usr/bin/env python3
"""Sync profile README theme, animated ASCII-wave banners, and snake palette to GitHub avatar."""
from __future__ import annotations

import argparse
import collections
import colorsys
import datetime
import hashlib
import html
import io
import json
import math
import os
import random
import re
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = REPO_ROOT / "assets"
README_PATH = REPO_ROOT / "README.md"
STATE_PATH = REPO_ROOT / ".github" / "theme_state.json"

WIDTH, HEIGHT = 900, 360
NAME_LETTERS = list("ayanasagara")

# Scramble effect for the pure-character name & date blocks
FLIP_CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789#$%&*+=?@<>/{}[]~^!"
FLIP_FRAMES = 3   # glyphs each spot cycles through (no circles!)
FLIP_PHASES = 12  # distinct clocks so spots don't change in sync

SLST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
POYA_NAMES = {
    1: "DURUTHU POYA",
    2: "NAVAM POYA",
    3: "MEDIN POYA",
    4: "BAK POYA",
    5: "VESAK POYA",
    6: "POSON POYA",
    7: "ESALA POYA",
    8: "NIKINI POYA",
    9: "BINARA POYA",
    10: "VAP POYA",
    11: "IL POYA",
    12: "UNDUVAP POYA",
}
FIXED_SPECIAL_DAYS = {
    (1, 1): "NEW YEAR",
    (1, 14): "THAI PONGAL",
    (2, 4): "INDEPENDENCE DAY",
    (4, 13): "AVURUDU EVE",
    (4, 14): "NEW YEAR · AVURUDU",
    (5, 1): "MAY DAY",
    (12, 24): "XMAS EVE",
    (12, 25): "CHRISTMAS",
    (12, 31): "NEW YEAR'S EVE",
}

# Six floating pill icons & avatar tint slots — packed cleanly above & below the date block
PILL_META = [
    ("primary",   "repo"),
    ("secondary", "cube"),
    ("tertiary",  "globe"),
    ("tertiary",  "starburst"),
    ("primary",   "gear"),
    ("secondary", "sparkle"),
]

DEFAULT_REPOS = [
    "infur-releases",
    "WhatsappCB",
    "ARIA-Langchain-V3",
    "ARIA-Langchain",
    "ARIA-SpringBoot",
    "productmanagement",
]


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def hsl_to_hex(h: float, s: float, l: float) -> str:
    """Convert HSL (h in 0..1, s in 0..1, l in 0..1) to #rrggbb."""
    r, g, b = colorsys.hls_to_rgb(h % 1.0, clamp(l, 0.0, 1.0), clamp(s, 0.0, 1.0))
    return f"#{int(round(r * 255)):02x}{int(round(g * 255)):02x}{int(round(b * 255)):02x}"


def hue_dist(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 1.0
    return min(d, 1.0 - d)


def fetch_avatar_bytes(username: str) -> bytes:
    headers = {"User-Agent": "Ayanabs-Theme-Sync/1.0"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(f"https://api.github.com/users/{username}", headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    avatar_url = data["avatar_url"]

    img_req = urllib.request.Request(avatar_url, headers={"User-Agent": "Ayanabs-Theme-Sync/1.0"})
    with urllib.request.urlopen(img_req, timeout=20) as resp:
        return resp.read()


def extract_palette(img_bytes: bytes) -> dict:
    """Extract a restrained, contrast-safe 3-hue palette from an avatar image."""
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img.thumbnail((160, 160))

    # Quantize with Pillow median-cut to find representative clusters
    quant = img.quantize(colors=16, method=Image.Quantize.MEDIANCUT)
    raw_pal = quant.getpalette() or []
    color_counts = quant.getcolors() or []
    total_px = sum(c for c, _ in color_counts) or 1

    clusters = []
    for count, idx in sorted(color_counts, reverse=True):
        r, g, b = raw_pal[idx * 3 : idx * 3 + 3]
        h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        frac = count / total_px
        # Filter out near-black, near-white, and ultra-flat grays
        if l < 0.14 or l > 0.88 or s < 0.08:
            continue
        # Weight vibrant, well-represented mid-tone colors higher
        midtone_bonus = 1.0 - abs(l - 0.50) * 1.15
        score = frac * (0.35 + s * 1.65) * max(0.25, midtone_bonus)
        clusters.append({"h": h, "s": s, "l": l, "frac": frac, "score": score, "rgb": (r, g, b)})

    clusters.sort(key=lambda c: c["score"], reverse=True)

    # Fallback if the avatar is pure B&W / grayscale
    if not clusters:
        primary_h, primary_s = 0.41, 0.36
        secondary_h, secondary_s = 0.55, 0.25
        tertiary_h, tertiary_s = 0.04, 0.28
    else:
        primary = clusters[0]
        primary_h = primary["h"]
        primary_s = clamp(primary["s"], 0.22, 0.62)

        secondary = next(
            (c for c in clusters[1:] if hue_dist(c["h"], primary_h) >= 0.10),
            None,
        )
        if secondary:
            secondary_h = secondary["h"]
            secondary_s = clamp(secondary["s"], 0.18, 0.52)
        else:
            secondary_h = (primary_h + 0.13) % 1.0
            secondary_s = clamp(primary_s * 0.78, 0.18, 0.46)

        tertiary = next(
            (
                c
                for c in clusters[1:]
                if hue_dist(c["h"], primary_h) >= 0.10 and hue_dist(c["h"], secondary_h) >= 0.09
            ),
            None,
        )
        if tertiary:
            tertiary_h = tertiary["h"]
            tertiary_s = clamp(tertiary["s"], 0.18, 0.48)
        else:
            tertiary_h = (primary_h + 0.52) % 1.0
            tertiary_s = clamp(primary_s * 0.68, 0.16, 0.40)

    def pill_pair(h: float, s: float) -> dict:
        return {
            "dark_bg": hsl_to_hex(h, clamp(s * 0.55, 0.14, 0.32), 0.135),
            "dark_bd": hsl_to_hex(h, clamp(s * 0.72, 0.18, 0.40), 0.255),
            "light_bg": hsl_to_hex(h, clamp(s * 0.72, 0.18, 0.42), 0.94),
            "light_bd": hsl_to_hex(h, clamp(s * 0.65, 0.16, 0.38), 0.80),
        }

    # Dark/light primary accents for stats cards, live dot, and snake
    accent_dark = hsl_to_hex(primary_h, clamp(primary_s * 0.95, 0.28, 0.62), 0.64)
    accent_light = hsl_to_hex(primary_h, clamp(primary_s * 1.05, 0.30, 0.68), 0.36)

    # Borders & surfaces harmonized with GitHub's native canvas (#0d1117 dark / #ffffff light)
    dark_bg = "#0d1117"
    dark_bg2 = hsl_to_hex(secondary_h, 0.10, 0.085)
    dark_border = hsl_to_hex(primary_h, 0.14, 0.185)
    dark_rule = hsl_to_hex(primary_h, 0.10, 0.16)

    light_bg = "#ffffff"
    light_bg2 = hsl_to_hex(secondary_h, 0.14, 0.955)
    light_border = hsl_to_hex(primary_h, 0.14, 0.86)
    light_rule = hsl_to_hex(primary_h, 0.12, 0.89)

    # Custom contribution snake ramps (exactly 5 dots: level 0..4)
    snake_dark = hsl_to_hex(primary_h, clamp(primary_s * 1.08, 0.34, 0.70), 0.72)
    dots_dark = [
        "#161b22",
        hsl_to_hex(primary_h, clamp(primary_s * 0.65, 0.20, 0.45), 0.22),
        hsl_to_hex(primary_h, clamp(primary_s * 0.78, 0.24, 0.52), 0.34),
        hsl_to_hex(primary_h, clamp(primary_s * 0.90, 0.28, 0.58), 0.48),
        hsl_to_hex(primary_h, clamp(primary_s * 1.00, 0.32, 0.65), 0.62),
    ]

    snake_light = hsl_to_hex(primary_h, clamp(primary_s * 1.05, 0.32, 0.68), 0.33)
    dots_light = [
        "#ebedf0",
        hsl_to_hex(primary_h, clamp(primary_s * 0.75, 0.22, 0.50), 0.80),
        hsl_to_hex(primary_h, clamp(primary_s * 0.85, 0.26, 0.56), 0.66),
        hsl_to_hex(primary_h, clamp(primary_s * 0.95, 0.30, 0.62), 0.50),
        hsl_to_hex(primary_h, clamp(primary_s * 1.05, 0.34, 0.68), 0.36),
    ]

    return {
        "primary_hue_deg": round(primary_h * 360, 1),
        "accent_dark": accent_dark,
        "accent_light": accent_light,
        "secondary_dark": hsl_to_hex(secondary_h, clamp(secondary_s * 0.9, 0.24, 0.56), 0.62),
        "secondary_light": hsl_to_hex(secondary_h, clamp(secondary_s * 0.95, 0.26, 0.60), 0.38),
        "dark": {
            "bg": dark_bg,
            "bg2": dark_bg2,
            "border": dark_border,
            "rule": dark_rule,
            "particle": hsl_to_hex(secondary_h, 0.12, 0.90),
            "dot_glow": hsl_to_hex(primary_h, 0.24, 0.94),
            "title": "#f2f4f7",
            "subtitle": "#9aa1aa",
            "muted": "#6c737e",
            "live_dot": accent_dark,
            "pill_text": "#c9cfd6",
            "pill_icon": "#d7dce2",
            "logo": "#dde1e6",
            "badge_left": hsl_to_hex(primary_h, 0.08, 0.075),
            "badge_right": hsl_to_hex(primary_h, 0.10, 0.135),
        },
        "light": {
            "bg": light_bg,
            "bg2": light_bg2,
            "border": light_border,
            "rule": light_rule,
            "particle": hsl_to_hex(secondary_h, 0.12, 0.15),
            "dot_glow": hsl_to_hex(primary_h, 0.20, 0.12),
            "title": "#14171c",
            "subtitle": "#525a64",
            "muted": "#6d7580",
            "live_dot": accent_light,
            "pill_text": "#2c323a",
            "pill_icon": "#2c323a",
            "logo": "#323840",
        },
        "pills": {
            "primary": pill_pair(primary_h, primary_s),
            "secondary": pill_pair(secondary_h, secondary_s),
            "tertiary": pill_pair(tertiary_h, tertiary_s),
        },
        "snake": {
            "snake_dark": snake_dark,
            "dots_dark": dots_dark,
            "snake_light": snake_light,
            "dots_light": dots_light,
        },
    }


def fetch_latest_repos(username: str, limit: int = 6) -> list[str]:
    """Fetch the most recently pushed/created public non-fork repositories."""
    headers = {"User-Agent": "Ayanabs-Theme-Sync/1.0"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    url = f"https://api.github.com/users/{username}/repos?type=owner&sort=pushed&per_page=40"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        repos = json.loads(resp.read().decode("utf-8"))

    names: list[str] = []
    for repo in repos:
        if repo.get("fork") or repo.get("private") or repo.get("archived"):
            continue
        name = repo.get("name", "")
        if not name or name.lower() == username.lower():
            continue
        if name.lower().startswith("test-") or name.lower() == "test":
            continue
        names.append(name)
        if len(names) >= limit:
            break
    return names


def _full_moon_slst(k_full: float) -> datetime.date:
    """Approximate true full moon date in Sri Lanka time (Meeus Ch.49 simplified)."""
    T = k_full / 1236.85
    JDE = 2451550.09766 + 29.530588861 * k_full + 0.00015437 * T * T - 0.000000150 * T ** 3
    M = math.radians(2.5534 + 29.10535670 * k_full - 0.0000014 * T * T)
    Mp = math.radians(201.5643 + 385.81693528 * k_full + 0.0107582 * T * T)
    F = math.radians(160.7108 + 390.67050284 * k_full - 0.0016118 * T * T)
    corr = (
        -0.40614 * math.sin(Mp) + 0.17302 * math.sin(M)
        + 0.01614 * math.sin(2 * Mp) + 0.01043 * math.sin(2 * F)
        - 0.00739 * math.sin(Mp - M) - 0.00514 * math.sin(Mp + M)
        + 0.00208 * math.sin(2 * M)
    )
    utc = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(
        days=(JDE + corr) - 2440587.5
    )
    return utc.astimezone(SLST).date()


def is_poya_day(date_obj: datetime.date) -> str | None:
    """Return Sri Lankan Poya name if date_obj is a full-moon Poya day."""
    approx_k = round((date_obj.year - 2000 + (date_obj.timetuple().tm_yday / 365.25)) * 12.3685)
    for k_int in range(approx_k - 2, approx_k + 3):
        if _full_moon_slst(k_int + 0.5) == date_obj:
            return POYA_NAMES.get(date_obj.month, "POYA DAY")
    return None


def get_today_info(date_override: str | None = None) -> dict:
    """Get current Sri Lanka date and any matching Poya / holiday label."""
    if date_override:
        today = datetime.date.fromisoformat(date_override)
    else:
        today = datetime.datetime.now(SLST).date()

    specials: list[str] = []
    poya = is_poya_day(today)
    if poya:
        specials.append(poya)
    fixed = FIXED_SPECIAL_DAYS.get((today.month, today.day))
    if fixed:
        specials.append(fixed)

    line1 = today.strftime("%b %d").upper()
    line2 = today.strftime("%Y")
    caption = " · ".join(specials) if specials else today.strftime("%A").upper()
    return {
        "iso": today.isoformat(),
        "line1": line1,
        "line2": line2,
        "caption": caption,
        "is_special": bool(specials),
        "key": f"{today.isoformat()}|{caption}",
    }


def build_pills(repo_names: list[str]) -> list[tuple[str, int, int, int, str, str]]:
    """Pack 3 repo pills on the top row and 3 on the bottom row, right-aligned above/below the date."""
    padded = (repo_names + DEFAULT_REPOS)[:6]
    gap = 10
    right_edge = 860
    pills: list[tuple[str, int, int, int, str, str]] = []

    for row_idx, y in ((0, 26), (1, 274)):
        row_items = padded[row_idx * 3 : row_idx * 3 + 3]
        row_meta = PILL_META[row_idx * 3 : row_idx * 3 + 3]
        widths = []
        labels = []
        for raw_name in row_items:
            label = raw_name if len(raw_name) <= 17 else raw_name[:16] + "…"
            pw = int(round(39 + len(label) * 6.0))
            labels.append(label)
            widths.append(pw)
        x = right_edge
        for label, pw, (slot, icon) in reversed(list(zip(labels, widths, row_meta))):
            x -= pw
            pills.append((label, x, y, pw, slot, icon))
            x -= gap
    return pills


def icon_svg(name: str, color: str) -> str:
    if name == "repo":
        return (
            f'<path d="M2.2 1.8h6.4a1 1 0 0 1 1 1v7.4H3.4a1.2 1.2 0 0 0-1.2 1.2V1.8z" '
            f'fill="none" stroke="{color}" stroke-width="1.15" stroke-linejoin="round"/>'
            f'<path d="M2.2 9.4h7.4" stroke="{color}" stroke-width="1.05"/>'
        )
    if name == "cube":
        return (
            f'<path d="M6 1.2L10.4 3.7v4.9L6 11.1 1.6 8.6V3.7L6 1.2z" '
            f'fill="none" stroke="{color}" stroke-width="1.2" stroke-linejoin="round"/>'
            f'<path d="M1.6 3.7L6 6.2l4.4-2.5M6 6.2v4.9" fill="none" stroke="{color}" stroke-width="1.1"/>'
        )
    if name == "starburst":
        return (
            f'<g stroke="{color}" stroke-width="1.25" stroke-linecap="round">'
            f'<line x1="6" y1="1.2" x2="6" y2="10.8"/>'
            f'<line x1="1.2" y1="6" x2="10.8" y2="6"/>'
            f'<line x1="2.6" y1="2.6" x2="9.4" y2="9.4"/>'
            f'<line x1="9.4" y1="2.6" x2="2.6" y2="9.4"/>'
            f'</g>'
        )
    if name == "sparkle":
        return (
            f'<path d="M6 1.1c.55 3.1 1.8 4.35 4.9 4.9-3.1.55-4.35 1.8-4.9 4.9'
            f'-.55-3.1-1.8-4.35-4.9-4.9 3.1-.55 4.35-1.8 4.9-4.9z" fill="{color}"/>'
        )
    if name == "gear":
        return (
            f'<circle cx="6" cy="6" r="2.2" fill="none" stroke="{color}" stroke-width="1.2"/>'
            f'<circle cx="6" cy="6" r="4.5" fill="none" stroke="{color}" stroke-width="1.1" '
            f'stroke-dasharray="1.8 1.9"/>'
        )
    if name == "node":
        return (
            f'<circle cx="6" cy="6" r="4.1" fill="{color}" fill-opacity="0.22" stroke="{color}" stroke-width="1.2"/>'
            f'<circle cx="6" cy="6" r="1.9" fill="{color}"/>'
        )
    if name == "globe":
        return (
            f'<circle cx="6" cy="6" r="4.5" fill="none" stroke="{color}" stroke-width="1.15"/>'
            f'<ellipse cx="6" cy="6" rx="2" ry="4.5" fill="none" stroke="{color}" stroke-width="1"/>'
            f'<line x1="1.6" y1="6" x2="10.4" y2="6" stroke="{color}" stroke-width="1"/>'
        )
    return ""


def find_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
        "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def sample_text_chars(
    lines: list[tuple[str, int, int]],
    origin_x: float,
    origin_y: float,
    canvas_size: tuple[int, int],
    step: int,
    font_range: tuple[float, float],
    seed: int,
    align_right: bool = False,
) -> list[dict]:
    """Rasterize bold text and sample 100% pure scrambling character positions (zero circles)."""
    rng = random.Random(seed)
    cw, ch = canvas_size
    canvas = Image.new("L", (cw, ch), 0)
    draw = ImageDraw.Draw(canvas)

    for text, size, y_off in lines:
        font = find_bold_font(size=size)
        x_off = 0
        if align_right:
            bbox = draw.textbbox((0, 0), text, font=font)
            x_off = max(0, cw - (bbox[2] - bbox[0]) - 2)
        draw.text((x_off, y_off), text, fill=255, font=font)

    pixels = canvas.load()
    particles = []
    for y in range(0, ch, step):
        for x in range(0, cw, step):
            if pixels[x, y] < 130:
                continue
            px = origin_x + x + rng.uniform(-0.45, 0.45)
            py = origin_y + y + rng.uniform(-0.45, 0.45)
            edge = (
                x < step or x + step >= cw or y < step or y + step >= ch
                or pixels[x - step, y] < 130 or pixels[x + step, y] < 130
                or pixels[x, y - step] < 130 or pixels[x, y + step] < 130
            )
            bright = round(rng.uniform(0.84, 1.0) if not edge else rng.uniform(0.56, 0.86), 2)
            particles.append({
                "x": round(px, 1),
                "y": round(py, 1),
                "bright": bright,
                "edge": edge,
                "flip_chars": [rng.choice(FLIP_CHARSET) for _ in range(FLIP_FRAMES)],
                "phase": rng.randrange(FLIP_PHASES),
                "font_sz": round(rng.uniform(*font_range), 1),
            })
    return particles


def generate_name_particles(seed: int = 99) -> list[dict]:
    """Build 'Ayana' / 'Sagara' exclusively out of scrambling characters."""
    return sample_text_chars(
        lines=[("Ayana", 80, 0), ("Sagara", 80, 84)],
        origin_x=44.0,
        origin_y=90.0,
        canvas_size=(340, 195),
        step=6,
        font_range=(6.3, 7.2),
        seed=seed,
        align_right=False,
    )


def generate_date_particles(today_info: dict, seed: int = 2026) -> list[dict]:
    """Build current date (e.g. DEC 24 / 2026) exclusively out of scrambling characters."""
    date_seed = seed + int(today_info["iso"].replace("-", ""))
    return sample_text_chars(
        lines=[(today_info["line1"], 66, 0), (today_info["line2"], 52, 72)],
        origin_x=500.0,
        origin_y=84.0,
        canvas_size=(360, 145),
        step=6,
        font_range=(6.2, 7.0),
        seed=date_seed,
        align_right=True,
    )


def generate_particles(seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    particles = []
    n_rows = 34
    char_idx = 0
    for r in range(n_rows):
        t = r / (n_rows - 1)
        spine_x = (
            555
            - 95 * math.sin(t * math.pi * 1.9 + 0.35)
            + 55 * math.cos(t * math.pi * 2.6)
        )
        spine_y = -6 + t * (HEIGHT + 12)
        ribbon_half_w = 58 + 78 * abs(math.sin(t * math.pi * 1.7 + 0.5))
        twist_angle = t * math.pi * 2.35 + 0.4
        n_cols = 9 if 0.12 < t < 0.9 else 7
        for c in range(n_cols):
            u = (c / (n_cols - 1)) * 2 - 1
            local_x = u * ribbon_half_w * math.cos(twist_angle * 0.65)
            z = u * math.sin(twist_angle * 0.9)
            depth = (z + 1.0) / 2.0
            px = spine_x + local_x + rng.uniform(-11, 11)
            py = spine_y + z * 16 + rng.uniform(-7, 7)
            edge_boost = 0.25 if abs(abs(u) - 0.85) < 0.22 else 0.0
            bright = min(1.0, max(0.14, 0.22 + depth * 0.62 + edge_boost + rng.uniform(-0.08, 0.08)))
            if px < 325:
                fade = max(0.0, (px - 220) / 105)
                bright *= fade * 0.55
            if px < 225 or px > WIDTH - 14 or py < 6 or py > HEIGHT - 48:
                continue
            if py > HEIGHT - 70:
                bright *= 0.45
            group = int((t * 7.5 + (u + 1) * 1.5)) % 10
            is_dot = rng.random() < (0.22 if bright > 0.62 else 0.12)
            ch = NAME_LETTERS[char_idx % len(NAME_LETTERS)]
            char_idx += 1
            particles.append({
                "x": round(px, 1),
                "y": round(py, 1),
                "bright": round(bright, 2),
                "group": group,
                "is_dot": is_dot,
                "char": ch,
                "dot_r": round(rng.uniform(1.15, 2.35) if bright > 0.6 else rng.uniform(0.9, 1.5), 2),
                "font_sz": round(8.2 + depth * 3.0, 1),
            })

    for _ in range(38):
        px = rng.uniform(290, WIDTH - 24)
        py = rng.uniform(18, HEIGHT - 42)
        if px < 340 and 95 < py < 260:
            continue
        ch = NAME_LETTERS[char_idx % len(NAME_LETTERS)]
        char_idx += 1
        particles.append({
            "x": round(px, 1),
            "y": round(py, 1),
            "bright": round(rng.uniform(0.12, 0.28), 2),
            "group": rng.randint(0, 9),
            "is_dot": rng.random() < 0.30,
            "char": ch,
            "dot_r": round(rng.uniform(0.85, 1.35), 2),
            "font_sz": round(rng.uniform(8.0, 9.8), 1),
        })
    return particles


def _render_char_block(items: list[dict]) -> str:
    out: list[str] = []
    for p in items:
        frames = []
        for k, ch in enumerate(p["flip_chars"]):
            hidden = ' opacity="0"' if k else ""
            frames.append(
                f'<text class="q{p["phase"]}k{k}" x="{p["x"]}" y="{p["y"]}"{hidden}>{html.escape(ch)}</text>'
            )
        out.append(
            f'<g font-size="{p["font_sz"]}" fill-opacity="{p["bright"]}">' + "".join(frames) + "</g>"
        )
    return "    " + "\n    ".join(out)


def render_banner(
    theme: str,
    palette: dict,
    name_particles: list[dict],
    date_particles: list[dict],
    today_info: dict,
    repo_names: list[str],
) -> str:
    pal = palette[theme]
    halo_opacity = "0.88" if theme == "dark" else "0.92"
    accent_glow = palette["accent_dark"] if theme == "dark" else palette["accent_light"]
    glow_opacity = "0.10" if theme == "dark" else "0.08"

    kf_lines = []
    # Pure-character scrambling clocks (shared by both Ayana Sagara and the Date block)
    kf_lines.append(
        f"@keyframes flip {{ 0% {{ opacity: 1; }} {round(100 / FLIP_FRAMES, 3)}% {{ opacity: 0; }} 100% {{ opacity: 0; }} }}"
    )
    phase_rng = random.Random(1234)
    for j in range(FLIP_PHASES):
        dur = round(phase_rng.uniform(1.1, 3.2), 2)
        offset = round(phase_rng.uniform(0, dur), 2)
        for k in range(FLIP_FRAMES):
            delay = round(-(k * dur / FLIP_FRAMES) - offset, 2)
            kf_lines.append(
                f".q{j}k{k} {{ animation: flip {dur}s step-end {delay}s infinite; }}"
            )

    kf_lines.append("""
@keyframes pulseDot {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.45; transform: scale(0.88); }
}
.live-dot {
  transform-box: fill-box;
  transform-origin: center;
  animation: pulseDot 2.8s ease-in-out infinite;
}
@keyframes cycle1 {
  0%, 20% { opacity: 0.85; transform: translateY(0px); }
  24% { opacity: 0; transform: translateY(-5px); }
  95% { opacity: 0; transform: translateY(5px); }
  100% { opacity: 0.85; transform: translateY(0px); }
}
.c1 { animation: cycle1 12s ease-in-out infinite; }
.c2 { animation: cycle1 12s ease-in-out -9s infinite; }
.c3 { animation: cycle1 12s ease-in-out -6s infinite; }
.c4 { animation: cycle1 12s ease-in-out -3s infinite; }
.d1 { animation: cycle1 12s ease-in-out -1.5s infinite; }
.d2 { animation: cycle1 12s ease-in-out -10.5s infinite; }
.d3 { animation: cycle1 12s ease-in-out -7.5s infinite; }
.d4 { animation: cycle1 12s ease-in-out -4.5s infinite; }
""")

    name_particles_xml = _render_char_block(name_particles)
    date_particles_xml = _render_char_block(date_particles)

    pills = build_pills(repo_names)
    pill_nodes = []
    for label, px, py, pw, slot, icon in pills:
        ps = palette["pills"][slot]
        pbg = ps[f"{theme}_bg"]
        pbd = ps[f"{theme}_bd"]
        pill_nodes.append(
            f'  <g transform="translate({px}, {py})">\n'
            f'    <rect x="0" y="0" width="{pw}" height="28" rx="14" fill="{pbg}" fill-opacity="{halo_opacity}" stroke="{pbd}" stroke-width="1"/>\n'
            f'    <g transform="translate(10, 8)">{icon_svg(icon, pal["pill_icon"])}</g>\n'
            f'    <text x="27" y="18" fill="{pal["pill_text"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="9.8" font-weight="500" letter-spacing="0.3">{html.escape(label)}</text>\n'
            f'  </g>'
        )
    pills_xml = "\n".join(pill_nodes)

    caption_color = accent_glow if today_info["is_special"] else pal["muted"]
    special_dot = (
        f'<circle class="live-dot" cx="{860 - len(today_info["caption"]) * 7.75 - 14:.1f}" cy="240" r="3.0" fill="{accent_glow}"/>'
        if today_info["is_special"] else ""
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title desc">
  <title id="title">Ayana Sagara — {html.escape(today_info["line1"])} {html.escape(today_info["line2"])}</title>
  <desc id="desc">Pure-character scrambling hero banner with live Sri Lanka date and special days synced to @Ayanabs avatar palette.</desc>
  <defs>
    <radialGradient id="avatarAmbient" cx="72%" cy="46%" r="42%">
      <stop offset="0%" stop-color="{accent_glow}" stop-opacity="{glow_opacity}"/>
      <stop offset="100%" stop-color="{accent_glow}" stop-opacity="0"/>
    </radialGradient>
    <style>
      .name-chars text {{
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        fill: {pal["title"]};
        text-anchor: middle;
        dominant-baseline: central;
        font-weight: 600;
      }}
      .date-chars text {{
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        fill: {accent_glow};
        text-anchor: middle;
        dominant-baseline: central;
        font-weight: 600;
      }}
      {chr(10).join("      " + line for line in kf_lines)}
    </style>
  </defs>

  <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#avatarAmbient)"/>

  <g transform="translate(46, 64)">
    <circle class="live-dot" cx="5" cy="6" r="3.4" fill="{pal["live_dot"]}"/>
    <text x="15" y="9.5" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10.5" letter-spacing="1.2">OPEN TO WORK</text>
  </g>

  <!-- 100% character-formed Ayana Sagara (no circles) -->
  <g class="name-chars" aria-label="Ayana Sagara">
{name_particles_xml}
  </g>

  <g transform="translate(46, 286)">
    <text x="0" y="0" fill="{pal["subtitle"]}" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Helvetica, Arial, sans-serif" font-size="14" font-weight="400">Systems, AI &amp; Full-Stack Engineer</text>
    <text x="0" y="21" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11" letter-spacing="0.4">@ayanabs  ·  colombo, lk</text>
  </g>

  <!-- Subtle vertical hairline separating name and live date -->
  <line x1="432" y1="86" x2="432" y2="250" stroke="{pal["rule"]}" stroke-width="0.8" stroke-opacity="0.45"/>

  <!-- 100% character-formed live Sri Lanka date -->
  <g class="date-chars" aria-label="{html.escape(today_info["line1"])} {html.escape(today_info["line2"])}">
{date_particles_xml}
  </g>

  {special_dot}
  <text x="860" y="244" text-anchor="end" fill="{caption_color}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10.8" font-weight="600" letter-spacing="1.1">{html.escape(today_info["caption"])}</text>

{pills_xml}

  <line x1="46" y1="322" x2="860" y2="322" stroke="{pal["rule"]}" stroke-width="1"/>

  <g font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Helvetica, Arial, sans-serif" font-size="12.5" font-weight="700" letter-spacing="1.2" fill="{pal["logo"]}">
    <text x="618" y="344" text-anchor="middle" class="c1">RUST</text>
    <text x="618" y="344" text-anchor="middle" class="c2" opacity="0">PYTHON</text>
    <text x="618" y="344" text-anchor="middle" class="c3" opacity="0">TYPESCRIPT</text>
    <text x="618" y="344" text-anchor="middle" class="c4" opacity="0">GO</text>
    <text x="708" y="343.5" text-anchor="middle" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10">/</text>
    <text x="794" y="344" text-anchor="middle" class="d1">CUDA</text>
    <text x="794" y="344" text-anchor="middle" class="d2" opacity="0">LANGCHAIN</text>
    <text x="794" y="344" text-anchor="middle" class="d3" opacity="0">TAURI</text>
    <text x="794" y="344" text-anchor="middle" class="d4" opacity="0">THREE.JS</text>
  </g>
</svg>
'''


def strip_hash(hex_color: str) -> str:
    return hex_color.lstrip("#")


STACK_ROWS = [
    ("Languages",        ["Rust", "Python", "TypeScript", "JavaScript", "Java", "Go", "C++", "C#", "C", "Dart"], "primary"),
    ("Backend & Data",   ["Node.js", "FastAPI", "Flask", "Spring Boot", "PostgreSQL", "MySQL", "Firebase", "Docker"], "secondary"),
    ("Web, 3D & Mobile", ["React", "Three.js", "Tailwind CSS", "Vite", "Flutter", "HTML", "CSS"], "tertiary"),
    ("Tools & Desktop",  ["Linux", "Git", "GitHub", "Tauri", "VS Code", "Android Studio", "Arduino"], "primary"),
]


def render_divider(theme: str, palette: dict) -> str:
    """Thin transparent flowing SVG divider matching the hero wave & avatar palette."""
    pal = palette[theme]
    accent = palette["accent_dark"] if theme == "dark" else palette["accent_light"]
    rng = random.Random(7)
    w, h = 900, 38
    mid = h / 2

    dots = []
    # Delicate sinusoidal ribbon of glowing dots + hairline curve
    path_pts = []
    for i in range(46):
        t = i / 45.0
        x = round(46 + t * (w - 92), 1)
        y = round(mid + math.sin(t * math.pi * 2.5 + 0.4) * 6.5, 1)
        path_pts.append(f"{x},{y}")
        if i % 3 == 0:
            edge_fade = math.sin(t * math.pi)
            op = round(0.18 + 0.58 * edge_fade, 2)
            r = round(rng.uniform(0.95, 1.85), 2)
            if r > 1.45:
                dots.append(f'<circle cx="{x}" cy="{y}" r="{round(r * 2.2, 2)}" fill="{accent}" fill-opacity="{round(op * 0.22, 2)}"/>')
            dots.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{accent}" fill-opacity="{op}"/>')

    # Subtle drifting ambient letters spelling full ayanasagara
    for i in range(len(NAME_LETTERS)):
        t = (i + 0.5) / len(NAME_LETTERS)
        x = round(84 + t * (w - 168) + rng.uniform(-14, 14), 1)
        y = round(mid + rng.uniform(-11, 11), 1)
        op = round(0.16 + 0.22 * math.sin(t * math.pi), 2)
        ch = NAME_LETTERS[i]
        dots.append(
            f'<text x="{x}" y="{y}" font-size="8.5" fill="{pal["particle"]}" fill-opacity="{op}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'text-anchor="middle" dominant-baseline="central">{ch}</text>'
        )

    line_d = "M " + " L ".join(path_pts)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="presentation">
  <defs>
    <linearGradient id="divLine" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{pal["rule"]}" stop-opacity="0"/>
      <stop offset="18%" stop-color="{pal["rule"]}" stop-opacity="0.9"/>
      <stop offset="50%" stop-color="{accent}" stop-opacity="0.45"/>
      <stop offset="82%" stop-color="{pal["rule"]}" stop-opacity="0.9"/>
      <stop offset="100%" stop-color="{pal["rule"]}" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="divWave" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0"/>
      <stop offset="25%" stop-color="{accent}" stop-opacity="0.22"/>
      <stop offset="50%" stop-color="{accent}" stop-opacity="0.38"/>
      <stop offset="75%" stop-color="{accent}" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <line x1="20" y1="{mid}" x2="{w - 20}" y2="{mid}" stroke="url(#divLine)" stroke-width="1"/>
  <path d="{line_d}" fill="none" stroke="url(#divWave)" stroke-width="1"/>
  {"".join(dots)}
</svg>
'''


SNAKE_COLS = 53
SNAKE_ROWS = 4
ACTIVE_LANES = (1, 2, 3)  # divider lanes used in README.md (lane 0 removed after About became a maze)
# ONE single snake tours the entire README on one shared clock:
# about -> divider lane 1 -> divider lane 2 -> divider lane 3 -> recent work -> refill pause
TOUR_WINDOWS = {
    "about":  (0.0,  10.0),
    "lane-1": (10.0, 15.5),
    "lane-2": (15.5, 21.0),
    "stack":  (21.0, 32.5),
    "lane-3": (32.5, 38.0),
    "work":   (38.0, 56.0),
}
TOUR_CYCLE = 58.0
LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


def fetch_contributions(username: str) -> list[int]:
    """Return contribution levels (0-4) for the last 364 days, oldest first."""
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        query = (
            "query($l:String!){user(login:$l){contributionsCollection{contributionCalendar"
            "{weeks{contributionDays{date contributionLevel}}}}}}"
        )
        body = json.dumps({"query": query, "variables": {"l": username}}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.github.com/graphql",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "Ayanabs-Theme-Sync/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            weeks = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
            days = [LEVELS.get(d["contributionLevel"], 0) for w in weeks for d in w["contributionDays"]]
            return days[-364:]
        except Exception as exc:  # noqa: BLE001 - fall back to a placeholder calendar
            print(f"Could not fetch contributions ({exc}); using placeholder calendar.")
    rng = random.Random(2026)
    return [rng.choice([0, 0, 1, 1, 2, 3, 4]) for _ in range(364)]


def build_lane_grid_and_path(lane: int, levels: list[int], layout_seed: int) -> tuple[dict[tuple[int, int], int], list[tuple[int, int]]]:
    """Scatter real contribution levels randomly on a 53x4 invisible grid and weave a snk-style path eating all of them."""
    rng = random.Random(f"{layout_seed}:lane-{lane}")

    # Sample active contribution colors from the user's real calendar (or balanced defaults)
    active_pool = [lv for lv in levels if lv > 0] or [1, 1, 2, 2, 3, 4]
    n_squares = rng.randint(10, 16)

    # Pure random scatter across cols 2..50, rows 0..3
    candidates = [(c, r) for c in range(2, SNAKE_COLS - 2) for r in range(SNAKE_ROWS)]
    rng.shuffle(candidates)
    grid: dict[tuple[int, int], int] = {}
    for pos in candidates[:n_squares]:
        lvl = rng.choice(active_pool)
        grid[pos] = max(2, lvl) if rng.random() < 0.45 else lvl

    forward = lane % 2 == 0
    # Order targets along travel axis so the snake weaves forward eating every square cleanly
    targets = sorted(
        grid.keys(),
        key=lambda p: (p[0] if forward else -p[0], rng.random()),
    )

    start_col = -1 if forward else SNAKE_COLS
    end_col = SNAKE_COLS + 4 if forward else -5
    cur_c, cur_r = start_col, rng.randrange(SNAKE_ROWS)
    path: list[tuple[int, int]] = [(cur_c, cur_r)]

    def move_to(tc: int, tr: int) -> None:
        nonlocal cur_c, cur_r
        # Vary whether we step vertically or horizontally first for natural snk-like turns
        horiz_first = rng.random() < 0.65
        order = ("h", "v") if horiz_first else ("v", "h")
        for axis in order:
            if axis == "h":
                while cur_c != tc:
                    cur_c += 1 if tc > cur_c else -1
                    path.append((cur_c, cur_r))
            else:
                while cur_r != tr:
                    cur_r += 1 if tr > cur_r else -1
                    path.append((cur_c, cur_r))

    for tc, tr in targets:
        move_to(tc, tr)

    # Exit cleanly off the far edge
    move_to(end_col, cur_r)
    return grid, path


def render_snake_lane(theme: str, palette: dict, lane: int, levels: list[int], layout_seed: int) -> str:
    """One leg of the SINGLE README-wide snake tour across a transparent 53x4 divider strip."""
    snake = palette["snake"]
    dots = snake[f"dots_{theme}"]
    snake_color = snake[f"snake_{theme}"]

    grid, path = build_lane_grid_and_path(lane, levels, layout_seed)
    n_steps = len(path)

    # Exact Platane/snk cell pitch (16px) on a transparent 53x4 canvas
    pitch = 16
    w, h = 880, 80
    vb_x, vb_y = -16, -8

    win_start, win_end = TOUR_WINDOWS[f"lane-{lane}"]
    win_dur = win_end - win_start
    cycle = TOUR_CYCLE

    def step_pct(step_idx: int) -> float:
        frac = step_idx / max(1, n_steps - 1)
        return 100.0 * (win_start + frac * win_dur) / cycle

    # Track the first step the snake head (s0) eats each colored square
    eaten_at: dict[tuple[int, int], float] = {}
    for step_idx, pos in enumerate(path):
        if pos in grid and pos not in eaten_at:
            eaten_at[pos] = step_pct(step_idx)

    # Direct hex colors with TRANSPARENT empty background (only commit squares float!)
    css = [
        f".c{{shape-rendering:geometricPrecision;width:12px;height:12px}}",
        f".s{{shape-rendering:geometricPrecision;fill:{snake_color};opacity:0}}",
    ]

    # Cell eating keyframes: colored square floats until eaten, then vanishes to transparent
    cell_classes: dict[tuple[int, int], str] = {}
    for idx, (pos, lvl) in enumerate(grid.items()):
        p = eaten_at.get(pos)
        if p is None:
            continue
        cls = f"k{idx}"
        cell_classes[pos] = cls
        p_after = min(p + 0.04, 96.5)
        col_hex = dots[lvl]
        css.append(
            f"@keyframes {cls}{{0%,{p:.2f}%{{opacity:1}}{p_after:.2f}%,97.5%{{opacity:0}}100%{{opacity:1}}}}"
        )
        css.append(f".c.{cls}{{fill:{col_hex};animation:{cls} {cycle}s linear infinite}}")

    # Draw ONLY the colored commit squares — empty grid cells stay 100% transparent
    cells_xml = []
    for (c, r), lvl in sorted(grid.items()):
        cls = cell_classes.get((c, r))
        if not cls:
            continue
        x = c * pitch + 2
        y = r * pitch + 2
        cells_xml.append(
            f'<rect class="c {cls}" x="{x}" y="{y}" width="12" height="12" rx="2.5" ry="2.5" fill="{dots[lvl]}"/>'
        )

    # Exact Platane/snk tapering snake segments (s0 head -> s3 tail)
    seg_specs = [
        (0.8, 0.8, 14.4, 14.4, 4.5, 4.5),
        (1.8, 1.8, 12.3, 12.3, 4.1, 4.1),
        (2.6, 2.6, 10.8, 10.8, 3.6, 3.6),
        (3.0, 3.0,  9.9,  9.9, 3.3, 3.3),
    ]

    segs_xml = []
    for k, (ox, oy, sw, sh, rx, ry) in enumerate(seg_specs):
        frames = []
        init_c, init_r = path[0]
        frames.append(f"0%,{max(win_start - 0.02, 0) * 100 / cycle:.2f}%{{transform:translate({init_c * pitch}px,{init_r * pitch}px);opacity:0}}")
        prev_pos = None
        for step_idx in range(n_steps):
            hist_idx = max(0, step_idx - k)
            pc, pr = path[hist_idx]
            p = step_pct(step_idx)
            is_edge = step_idx == 0 or step_idx == n_steps - 1
            if is_edge or (pc, pr) != prev_pos:
                frames.append(f"{p:.2f}%{{transform:translate({pc * pitch}px,{pr * pitch}px);opacity:1}}")
                prev_pos = (pc, pr)
        end_c, end_r = path[-1]
        frames.append(f"{min(win_end + 0.02, cycle) * 100 / cycle:.2f}%,100%{{transform:translate({end_c * pitch}px,{end_r * pitch}px);opacity:0}}")

        css.append(f"@keyframes s{k}m{{{''.join(frames)}}}")
        css.append(f".s.s{k}{{animation:s{k}m {cycle}s linear infinite}}")
        segs_xml.append(f'<rect class="s s{k}" x="{ox}" y="{oy}" width="{sw}" height="{sh}" rx="{rx}" ry="{ry}" fill="{snake_color}"/>')

    return (
        f'<svg viewBox="{vb_x} {vb_y} {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg" '
        f'role="img" aria-label="Contribution snake lane {lane + 1}">'
        f'<style>{"".join(css)}</style>'
        f'{"".join(cells_xml)}'
        f'{"".join(reversed(segs_xml))}'
        f'</svg>\n'
    )


def find_regular_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf",
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return find_bold_font(size)


def _bfs_path(
    start: tuple[int, int],
    goal: tuple[int, int],
    walkable: set[tuple[int, int]],
) -> list[tuple[int, int]] | None:
    if start == goal:
        return [start]
    q: collections.deque[tuple[int, int]] = collections.deque([start])
    prev: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    while q:
        c, r = q.popleft()
        for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (c + dc, r + dr)
            if nxt in walkable and nxt not in prev:
                prev[nxt] = (c, r)
                if nxt == goal:
                    out = [goal]
                    cur: tuple[int, int] | None = (c, r)
                    while cur is not None:
                        out.append(cur)
                        cur = prev[cur]
                    out.reverse()
                    return out
                q.append(nxt)
    return None


def _build_maze_svg(
    palette: dict,
    theme: str,
    levels: list[int],
    cols: int,
    rows: int,
    blocked: set[tuple[int, int]],
    content_xml: str,
    prefix: str,
    aria_label: str,
    window: tuple[float, float],
    layout_seed: int,
    max_targets: int = 16,
    min_dist: int = 2,
) -> str:
    """Shared single-snake maze builder: scatters real commit levels randomly on
    open walkable cells (never overlapping text/pills) and routes the snake via BFS
    during its exclusive window on the global README clock."""
    snake = palette["snake"]
    dots = snake[f"dots_{theme}"]
    snake_color = snake[f"snake_{theme}"]
    pitch = 16
    w, h = cols * pitch, rows * pitch

    walkable_all = {(c, r) for c in range(cols) for r in range(rows) if (c, r) not in blocked}
    start = next(((c, 1) for c in range(cols - 1, 2, -1) if (c, 1) in walkable_all), None)
    if start is None:
        start = next(iter(walkable_all))
    reachable: set[tuple[int, int]] = {start}
    q: collections.deque[tuple[int, int]] = collections.deque([start])
    while q:
        c, r = q.popleft()
        for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (c + dc, r + dr)
            if nxt in walkable_all and nxt not in reachable:
                reachable.add(nxt)
                q.append(nxt)

    rng = random.Random(f"{layout_seed}:{prefix}-maze")
    active_pool = [lv for lv in levels if lv > 0] or [2, 3, 4]
    total_active = len(active_pool)
    scaled_max = max(8, min(max_targets, int(round(max_targets * min(1.0, total_active / 120.0)))))

    interior = [p for p in reachable if 0 <= p[0] <= cols - 1 and 0 <= p[1] <= rows - 1]
    rng.shuffle(interior)
    chosen: list[tuple[int, int]] = []
    for p in interior:
        if all(abs(p[0] - o[0]) + abs(p[1] - o[1]) >= min_dist for o in chosen):
            chosen.append(p)
        if len(chosen) >= scaled_max:
            break
    grid: dict[tuple[int, int], int] = {
        pos: max(1, rng.choice(active_pool)) for pos in chosen
    }

    cur = start
    path: list[tuple[int, int]] = [cur]
    remaining = set(chosen)
    while remaining:
        nxt_target = min(remaining, key=lambda p: abs(p[0] - cur[0]) + abs(p[1] - cur[1]))
        seg = _bfs_path(cur, nxt_target, reachable)
        if seg:
            path.extend(seg[1:])
        cur = nxt_target
        remaining.remove(nxt_target)
    exit_cell = max(reachable, key=lambda p: (p[1], p[0]))
    out_seg = _bfs_path(cur, exit_cell, reachable)
    if out_seg:
        path.extend(out_seg[1:])

    n_steps = len(path)
    win_start, win_end = window
    win_dur = win_end - win_start
    duration = TOUR_CYCLE

    def step_pct(i: int) -> float:
        frac = i / max(1, n_steps - 1)
        return 100.0 * (win_start + frac * win_dur) / duration

    eaten_at: dict[tuple[int, int], float] = {}
    for i, pos in enumerate(path):
        if pos in grid and pos not in eaten_at:
            eaten_at[pos] = step_pct(i)

    cc = f"{prefix}c"
    sc = f"{prefix}s"
    css = [
        f".{cc}{{shape-rendering:geometricPrecision;width:12px;height:12px}}",
        f".{sc}{{shape-rendering:geometricPrecision;fill:{snake_color};opacity:0}}",
    ]
    cells_xml: list[str] = []
    for idx, (pos, lvl) in enumerate(sorted(grid.items())):
        p = eaten_at.get(pos)
        if p is None:
            continue
        cls = f"{prefix}k{idx}"
        p_after = min(p + 0.08, 97.0)
        css.append(
            f"@keyframes {cls}{{0%,{p:.2f}%{{opacity:1}}{p_after:.2f}%,97.5%{{opacity:0}}100%{{opacity:1}}}}"
        )
        css.append(f".{cc}.{cls}{{fill:{dots[lvl]};animation:{cls} {duration}s linear infinite}}")
        c, r = pos
        cells_xml.append(
            f'<rect class="{cc} {cls}" x="{c * pitch + 2}" y="{r * pitch + 2}" width="12" height="12" rx="2.5" ry="2.5" fill="{dots[lvl]}"/>'
        )

    seg_specs = [
        (0.8, 0.8, 14.4, 14.4, 4.5, 4.5),
        (1.8, 1.8, 12.3, 12.3, 4.1, 4.1),
        (2.6, 2.6, 10.8, 10.8, 3.6, 3.6),
        (3.0, 3.0,  9.9,  9.9, 3.3, 3.3),
    ]
    segs_xml: list[str] = []
    for k, (ox, oy, sw, sh, rx, ry) in enumerate(seg_specs):
        frames = []
        init_c, init_r = path[0]
        if win_start > 0.01:
            frames.append(
                f"0%,{max(win_start - 0.02, 0) * 100 / duration:.2f}%{{transform:translate({init_c * pitch}px,{init_r * pitch}px);opacity:0}}"
            )
        prev_pos = None
        for i in range(n_steps):
            pc, pr = path[max(0, i - k)]
            p = step_pct(i)
            is_edge = i == 0 or i == n_steps - 1
            if is_edge or (pc, pr) != prev_pos:
                frames.append(f"{p:.2f}%{{transform:translate({pc * pitch}px,{pr * pitch}px);opacity:1}}")
                prev_pos = (pc, pr)
        end_c, end_r = path[-1]
        frames.append(
            f"{min(win_end + 0.02, duration) * 100 / duration:.2f}%,100%{{transform:translate({end_c * pitch}px,{end_r * pitch}px);opacity:0}}"
        )
        css.append(f"@keyframes {sc}{k}m{{{''.join(frames)}}}")
        css.append(f".{sc}.{sc}{k}{{animation:{sc}{k}m {duration}s linear infinite}}")
        segs_xml.append(
            f'<rect class="{sc} {sc}{k}" x="{ox}" y="{oy}" width="{sw}" height="{sh}" rx="{rx}" ry="{ry}" fill="{snake_color}"/>'
        )

    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg" '
        f'role="img" aria-label="{html.escape(aria_label)}">'
        f'<style>{"".join(css)}</style>'
        f'{"".join(cells_xml)}'
        f'{content_xml}'
        f'{"".join(reversed(segs_xml))}'
        f'</svg>\n'
    )


def render_text_snake_maze(
    theme: str,
    palette: dict,
    levels: list[int],
    lines_spec: list[tuple[int, float, list[tuple[str, bool, str]]]],
    rows: int,
    prefix: str,
    aria_label: str,
    window: tuple[float, float],
    layout_seed: int,
    max_targets: int = 16,
    min_dist: int = 2,
) -> str:
    """Measure per-word bounding boxes so squares & snake can fit right BETWEEN words & lines."""
    pal = palette[theme]
    pitch = 16
    cols = 55
    w, h = cols * pitch, rows * pitch

    scratch = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(scratch)
    font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def get_font(sz: float, bold: bool):
        key = (int(round(sz)), bold)
        if key not in font_cache:
            font_cache[key] = find_bold_font(key[0]) if bold else find_regular_font(key[0])
        return font_cache[key]

    x_start = 18.0
    blocked: set[tuple[int, int]] = set()
    text_xml: list[str] = []
    color_map = {
        "title": pal["title"],
        "body": pal["subtitle"],
        "muted": pal["muted"],
        "accent": palette["accent_dark"] if theme == "dark" else palette["accent_light"],
    }

    for y_base, fsize, spans in lines_spec:
        x = x_start
        tspans = []
        for text, bold, ckey in spans:
            f = get_font(fsize, bold)
            # Block each individual word token (leaving spaces & '·' separators open for squares!)
            for tok in re.finditer(r"\S+|\s+", text):
                part = tok.group(0)
                bbox = draw.textbbox((x, y_base), part, font=f, anchor="ls")
                tw = bbox[2] - bbox[0]
                if part.strip() and part.strip() != "·":
                    pad_x, pad_y = 2, 2
                    bx0, bx1 = bbox[0] - pad_x, bbox[2] + pad_x
                    by0, by1 = bbox[1] - pad_y, bbox[3] + pad_y
                    for c in range(cols):
                        if (c + 1) * pitch <= bx0 or c * pitch >= bx1:
                            continue
                        for r in range(rows):
                            if (r + 1) * pitch > by0 and r * pitch < by1:
                                blocked.add((c, r))
                x += tw
            weight = "600" if bold else "400"
            tspans.append(
                f'<tspan xml:space="preserve" fill="{color_map[ckey]}" font-weight="{weight}">{html.escape(text)}</tspan>'
            )
        text_xml.append(
            f'  <text xml:space="preserve" x="{x_start}" y="{y_base}" font-size="{fsize}" '
            f'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Inter, Helvetica, Arial, sans-serif">'
            + "".join(tspans) + "</text>"
        )

    return _build_maze_svg(
        palette, theme, levels, cols, rows, blocked, "".join(text_xml),
        prefix, aria_label, window, layout_seed, max_targets=max_targets, min_dist=min_dist,
    )


def render_about_snake(theme: str, palette: dict, levels: list[int], layout_seed: int) -> str:
    """Transparent About section with snake weaving between lines & words."""
    lines_spec = [
        (30,  21, [("About", True, "title")]),
        (70,  14.2, [
            ("I'm ", False, "body"), ("Ayana Sagara", True, "title"),
            (", a Software Engineer based in ", False, "body"), ("Colombo, Sri Lanka", True, "title"),
            (", working across low-level", False, "body"),
        ]),
        (90,  14.2, [
            ("inference systems, applied AI, 3D vision, and full-stack/mobile engineering.", False, "body"),
        ]),
        (140, 14.2, [
            ("• ", False, "accent"), ("Building: ", True, "title"),
            ("local LLM & speech pipelines, live 3D reconstruction tools, cross-platform desktop", False, "body"),
        ]),
        (160, 14.2, [
            ("   apps, and enterprise AI assistants.", False, "body"),
        ]),
        (196, 14.2, [
            ("• ", False, "accent"), ("Core stack: ", True, "title"),
            ("Rust & CUDA for performance, Python for AI/ML, TypeScript/React/Three.js on the", False, "body"),
        ]),
        (216, 14.2, [
            ("   web, Java/Spring Boot & Go for backend services and CLIs.", False, "body"),
        ]),
        (252, 14.2, [
            ("• ", False, "accent"), ("Open to: ", True, "title"),
            ("software engineering opportunities, collaborations, and hard systems problems.", False, "body"),
        ]),
    ]
    return render_text_snake_maze(
        theme, palette, levels, lines_spec, rows=18, prefix="a", aria_label="About Ayana Sagara",
        window=TOUR_WINDOWS["about"], layout_seed=layout_seed, max_targets=15, min_dist=2,
    )


def render_work_snake(theme: str, palette: dict, levels: list[int], layout_seed: int) -> str:
    """Transparent Recent & Selected Work section with snake weaving between project entries."""
    projects = [
        ("Infur", "releases",
         "Hybrid RAM + GPU MoE LLM inference engine in Rust & CUDA with multi-GPU and CPU support.",
         "Rust  ·  CUDA  ·  MoE  ·  Shell"),
        ("ARIA Platform", "v3 / api",
         "Manifest-driven organizational AI data assistant with JWT auth and row-level security.",
         "Python  ·  LangChain  ·  Java  ·  Spring Boot  ·  PostgreSQL"),
        ("Sinhala Speech & Voice Stack", "R&D",
         "End-to-end Sinhala voice pipeline: TTS front-end, ASR, and Colab-trained LLM workflows.",
         "Python  ·  TTS  ·  ASR  ·  ML"),
        ("Live3DRender & VideoTo3DWorld", "R&D",
         "Live video-to-3D meshing with 2K UV baking and video-to-3D Gaussian Splatting pipelines.",
         "Python  ·  TypeScript  ·  Three.js  ·  3DGS"),
        ("HNZY & Netechlike", "desktop / cli",
         "Zero-dependency sing-box tunnel CLI and a Tauri v2 + React proxy and game accelerator.",
         "Rust  ·  Tauri v2  ·  Python  ·  React"),
        ("Trilingual Formatter & autodd", "tools",
         "FastAPI EN/SI/TA report formatter with Word export, plus a Go Docker port-clash resolver.",
         "Python  ·  FastAPI  ·  Go  ·  Docker"),
        ("Spendless", "ExpenseTrackerOG",
         "AI mobile expense tracker with receipt OCR, real-time bank SMS parsing, and Firebase sync.",
         "TypeScript  ·  React Native  ·  Python  ·  Firebase"),
        ("WhatsappCB & LuxeLane", "web / bot",
         "Node.js WhatsApp automation bot with QR onboarding and a responsive boutique storefront.",
         "JavaScript  ·  Node.js  ·  HTML  ·  CSS"),
    ]

    lines_spec: list[tuple[int, float, list[tuple[str, bool, str]]]] = [
        (30, 21, [("Recent & Selected Work", True, "title")]),
    ]
    y = 76
    for title, tag, desc, stack in projects:
        lines_spec.append((y, 14.5, [(title, True, "title"), ("  ·  ", False, "muted"), (tag, False, "accent")]))
        lines_spec.append((y + 20, 12.8, [(desc, False, "body")]))
        lines_spec.append((y + 37, 11.0, [(stack, False, "muted")]))
        y += 72

    rows = (y + 16) // 16
    return render_text_snake_maze(
        theme, palette, levels, lines_spec, rows=rows, prefix="w", aria_label="Recent and Selected Work",
        window=TOUR_WINDOWS["work"], layout_seed=layout_seed, max_targets=24, min_dist=3,
    )


def render_stack(theme: str, palette: dict, levels: list[int], layout_seed: int) -> str:
    """Transparent avatar-synced Stack pill grid with the SINGLE snake weaving between rows & pills."""
    pal = palette[theme]
    pitch = 16
    cols, rows = 55, 21
    w, h = cols * pitch, rows * pitch
    label_x = 18
    pills_start_x = 158
    pill_h = 28
    gap = 12
    fill_op = "0.86" if theme == "dark" else "0.94"
    row_ys = [92, 156, 220, 284]

    blocked: set[tuple[int, int]] = set()
    rows_xml: list[str] = [
        f'  <text x="{label_x}" y="30" fill="{pal["title"]}" font-size="21" font-weight="600" '
        f'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Inter, Helvetica, Arial, sans-serif">Stack</text>'
    ]
    for c in range(5):
        for r in range(3):
            blocked.add((c, r))

    def block_rect(bx0: float, by0: float, bx1: float, by1: float) -> None:
        for c in range(cols):
            if (c + 1) * pitch <= bx0 or c * pitch >= bx1:
                continue
            for r in range(rows):
                if (r + 1) * pitch > by0 and r * pitch < by1:
                    blocked.add((c, r))

    for idx, (category, items, slot) in enumerate(STACK_ROWS):
        cy = row_ys[idx]
        pill_y = cy - pill_h / 2
        ps = palette["pills"][slot]
        pbg = ps[f"{theme}_bg"]
        pbd = ps[f"{theme}_bd"]

        rows_xml.append(
            f'  <text x="{label_x}" y="{cy + 3.5}" fill="{pal["muted"]}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="10.2" font-weight="500" letter-spacing="0.8">{html.escape(category.upper())}</text>'
        )
        block_rect(label_x - 2, cy - 8, label_x + len(category) * 7.4 + 4, cy + 8)

        x = pills_start_x
        for item in items:
            pw = int(round(18 + len(item) * 6.3))
            rows_xml.append(
                f'  <g transform="translate({x}, {pill_y:.1f})">\n'
                f'    <rect x="0" y="0" width="{pw}" height="{pill_h}" rx="14" '
                f'fill="{pbg}" fill-opacity="{fill_op}" stroke="{pbd}" stroke-width="1"/>\n'
                f'    <text x="{pw / 2:.1f}" y="17.8" text-anchor="middle" fill="{pal["pill_text"]}" '
                f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
                f'font-size="10.0" font-weight="500" letter-spacing="0.2">{html.escape(item)}</text>\n'
                f'  </g>'
            )
            block_rect(x - 1, pill_y - 1, x + pw + 1, pill_y + pill_h + 1)
            x += pw + gap

        if idx < len(STACK_ROWS) - 1:
            sep_y = (row_ys[idx] + row_ys[idx + 1]) / 2
            rows_xml.append(
                f'  <line x1="{label_x}" y1="{sep_y}" x2="{w - 18}" y2="{sep_y}" '
                f'stroke="{pal["rule"]}" stroke-width="0.6" stroke-opacity="0.38"/>'
            )

    return _build_maze_svg(
        palette, theme, levels, cols, rows, blocked, "\n".join(rows_xml),
        "k", "Tech Stack", TOUR_WINDOWS["stack"], layout_seed, max_targets=18, min_dist=2,
    )


def update_readme_colors(readme_text: str, palette: dict) -> str:
    """Update only theme-coupled badge and borderless transparent stats card colors in README.md."""
    d_acc = strip_hash(palette["accent_dark"])
    l_acc = strip_hash(palette["accent_light"])

    b_left = "0d1117"
    b_right = strip_hash(palette["dark"]["badge_right"])

    # Social shields.io pills
    readme_text = re.sub(
        r"(https://img\.shields\.io/badge/[^\"?\s]+?)-[0-9a-fA-F]{6}(\?style=flat&logo=[^\"&\s]+&logoColor=)[0-9a-fA-F]{6}(&labelColor=)[0-9a-fA-F]{6}",
        rf"\g<1>-{b_right}\g<2>c9cfd6\g<3>{b_left}",
        readme_text,
    )

    # Visitor badge (preserving page_id & existing view counter!)
    readme_text = re.sub(
        r"(https://visitor-badge\.laobi\.icu/badge\?page_id=Ayanabs\.Ayanabs&left_color=%23)[0-9a-fA-F]{6}(&right_color=%23)[0-9a-fA-F]{6}",
        rf"\g<1>{b_left}\g<2>{b_right}",
        readme_text,
    )

    # github-readme-stats (dark & light — transparent & borderless!)
    readme_text = re.sub(
        r'(media="\(prefers-color-scheme: dark\)" srcset="https://github-readme-stats\.vercel\.app/api\?username=Ayanabs&show_icons=true&count_private=true&hide_border=true&bg_color=)[0-9a-fA-F]{6,8}(&title_color=f2f4f7&icon_color=)[0-9a-fA-F]{6}(&text_color=8b949e&ring_color=)[0-9a-fA-F]{6}',
        rf"\g<1>00000000\g<2>{d_acc}\g<3>{d_acc}",
        readme_text,
    )
    readme_text = re.sub(
        r'(<img height="168" src="https://github-readme-stats\.vercel\.app/api\?username=Ayanabs&show_icons=true&count_private=true&hide_border=true&bg_color=)[0-9a-fA-F]{6,8}(&title_color=f2f4f7&icon_color=)[0-9a-fA-F]{6}(&text_color=8b949e&ring_color=)[0-9a-fA-F]{6}',
        rf"\g<1>00000000\g<2>{d_acc}\g<3>{d_acc}",
        readme_text,
    )
    readme_text = re.sub(
        r'(media="\(prefers-color-scheme: light\)" srcset="https://github-readme-stats\.vercel\.app/api\?username=Ayanabs&show_icons=true&count_private=true&hide_border=true&bg_color=)[0-9a-fA-F]{6,8}(&title_color=14171c&icon_color=)[0-9a-fA-F]{6}(&text_color=525b66&ring_color=)[0-9a-fA-F]{6}',
        rf"\g<1>00000000\g<2>{l_acc}\g<3>{l_acc}",
        readme_text,
    )
    return readme_text


def write_gh_output(key: str, value: str) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default=os.environ.get("GITHUB_REPOSITORY_OWNER", "Ayanabs"))
    parser.add_argument("--avatar-file", type=Path, help="Use a local image instead of fetching from GitHub")
    parser.add_argument("--repos", nargs="*", help="Override repository names instead of fetching from GitHub")
    parser.add_argument("--date", help="Override ISO date (YYYY-MM-DD) for testing special days")
    parser.add_argument("--force", action="store_true", help="Regenerate even if avatar and repos are unchanged")
    parser.add_argument("--lanes-only", action="store_true", help="Regenerate only the snk-style divider lane SVGs")
    args = parser.parse_args()

    if args.lanes_only:
        if not STATE_PATH.exists():
            print("Missing theme_state.json; run without --lanes-only first.")
            return 1
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        palette = state["palette"]
        levels = fetch_contributions(args.user)
        layout_seed = int.from_bytes(os.urandom(8), "big")
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        for theme in ("dark", "light"):
            (ASSETS_DIR / f"about-{theme}.svg").write_text(
                render_about_snake(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            (ASSETS_DIR / f"work-{theme}.svg").write_text(
                render_work_snake(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            (ASSETS_DIR / f"stack-{theme}.svg").write_text(
                render_stack(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            for lane in ACTIVE_LANES:
                (ASSETS_DIR / f"snake-lane-{lane}-{theme}.svg").write_text(
                    render_snake_lane(theme, palette, lane, levels, layout_seed), encoding="utf-8"
                )
        state["contrib_sha256"] = hashlib.sha256(bytes(levels)).hexdigest()
        STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        print(f"Regenerated single-snake tour (seed={layout_seed}) across about, lanes {ACTIVE_LANES}, stack, and work.")
        return 0

    if args.avatar_file:
        img_bytes = args.avatar_file.read_bytes()
    else:
        img_bytes = fetch_avatar_bytes(args.user)

    if args.repos:
        repo_names = args.repos[:6]
    else:
        repo_names = fetch_latest_repos(args.user, limit=6)

    today_info = get_today_info(args.date)
    avatar_sha = hashlib.sha256(img_bytes).hexdigest()
    prev_state = {}
    if STATE_PATH.exists():
        prev_state = json.loads(STATE_PATH.read_text(encoding="utf-8"))

    levels = fetch_contributions(args.user)
    contrib_sha = hashlib.sha256(bytes(levels)).hexdigest()

    avatar_changed = prev_state.get("avatar_sha256") != avatar_sha
    repos_changed = prev_state.get("repos") != repo_names
    date_changed = prev_state.get("date_key") != today_info["key"]
    contrib_changed = prev_state.get("contrib_sha256") != contrib_sha
    lanes_missing = any(
        not (ASSETS_DIR / f"snake-lane-{ln}-dark.svg").exists() for ln in ACTIVE_LANES
    )

    if not args.force and not avatar_changed and not repos_changed and not date_changed and not contrib_changed and not lanes_missing:
        print(f"Everything unchanged ({avatar_sha[:12]}, {today_info['key']}); skipping regeneration.")
        write_gh_output("changed", "false")
        write_gh_output("theme_changed", "false")
        return 0

    if not args.force and not avatar_changed and prev_state.get("palette"):
        palette = prev_state["palette"]
    else:
        palette = extract_palette(img_bytes)

    name_particles = generate_name_particles(seed=99)
    date_particles = generate_date_particles(today_info, seed=2026)

    layout_seed = int.from_bytes(os.urandom(8), "big")
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for theme in ("dark", "light"):
        (ASSETS_DIR / f"banner-{theme}.svg").write_text(
            render_banner(theme, palette, name_particles, date_particles, today_info, repo_names), encoding="utf-8"
        )
        if args.force or avatar_changed or contrib_changed or lanes_missing or not (ASSETS_DIR / f"about-{theme}.svg").exists() or not (ASSETS_DIR / f"work-{theme}.svg").exists() or not (ASSETS_DIR / f"stack-{theme}.svg").exists():
            (ASSETS_DIR / f"about-{theme}.svg").write_text(
                render_about_snake(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            (ASSETS_DIR / f"stack-{theme}.svg").write_text(
                render_stack(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            (ASSETS_DIR / f"work-{theme}.svg").write_text(
                render_work_snake(theme, palette, levels, layout_seed), encoding="utf-8"
            )
            for lane in ACTIVE_LANES:
                (ASSETS_DIR / f"snake-lane-{lane}-{theme}.svg").write_text(
                    render_snake_lane(theme, palette, lane, levels, layout_seed), encoding="utf-8"
                )

    if args.force or avatar_changed:
        readme = README_PATH.read_text(encoding="utf-8")
        updated = update_readme_colors(readme, palette)
        README_PATH.write_text(updated, encoding="utf-8")

    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "avatar_sha256": avatar_sha,
        "repos": repo_names,
        "date_key": today_info["key"],
        "contrib_sha256": contrib_sha,
        "palette": palette,
    }
    STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    snake = palette["snake"]
    snake_light_arg = f'dist/snake.svg?color_snake={snake["snake_light"]}&color_dots={",".join(snake["dots_light"])}'
    snake_dark_arg = f'dist/snake-dark.svg?color_snake={snake["snake_dark"]}&color_dots={",".join(snake["dots_dark"])}'

    print(
        f"Synced (avatar={avatar_changed}, repos={repos_changed}, date={date_changed}, contrib={contrib_changed}) | "
        f"date='{today_info['key']}' | primary dark={palette['accent_dark']} light={palette['accent_light']}"
    )
    write_gh_output("changed", "true")
    write_gh_output("theme_changed", "true" if (args.force or avatar_changed) else "false")
    write_gh_output("snake_light_out", snake_light_arg)
    write_gh_output("snake_dark_out", snake_dark_arg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
