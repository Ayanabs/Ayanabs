#!/usr/bin/env python3
"""Sync profile README theme, animated ASCII-wave banners, and snake palette to GitHub avatar."""
from __future__ import annotations

import argparse
import colorsys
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

# Scramble effect for the particle-formed name
FLIP_CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789#$%&*+=?@<>/{}[]~^!"
FLIP_FRAMES = 4   # glyphs each spot cycles through
FLIP_PHASES = 12  # distinct clocks so spots don't change in sync

# Six floating pill slots bound to the 3 avatar-derived tint slots.
# align="left" anchors left edge at x; align="right" anchors right edge at x so long repo names never clip.
PILL_SLOTS = [
    # (x_anchor, y, align, slot, icon_name)
    (356, 40, "left",  "primary",   "repo"),
    (864, 56, "right", "secondary", "cube"),
    (814, 148, "right", "tertiary", "globe"),
    (378, 224, "left", "tertiary",  "starburst"),
    (868, 228, "right", "primary",  "gear"),
    (514, 274, "left", "secondary", "sparkle"),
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


def build_pills(repo_names: list[str]) -> list[tuple[str, int, int, int, str, str]]:
    """Compute pill labels, dynamic widths, and edge-safe positions."""
    pills = []
    padded = (repo_names + DEFAULT_REPOS)[: len(PILL_SLOTS)]
    for raw_name, (x_anchor, y, align, slot, icon) in zip(padded, PILL_SLOTS):
        label = raw_name if len(raw_name) <= 18 else raw_name[:17] + "…"
        pw = int(round(42 + len(label) * 6.5))
        px = x_anchor if align == "left" else x_anchor - pw
        pills.append((label, px, y, pw, slot, icon))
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


def generate_name_particles(seed: int = 99) -> list[dict]:
    """Rasterize 'Ayana' / 'Sagara' and sample glowing dots & micro-glyphs along exact strokes."""
    rng = random.Random(seed)
    cw, ch = 360, 210
    canvas = Image.new("L", (cw, ch), 0)
    draw = ImageDraw.Draw(canvas)
    font = find_bold_font(size=78)

    draw.text((0, 0), "Ayana", fill=255, font=font)
    draw.text((0, 82), "Sagara", fill=255, font=font)

    pixels = canvas.load()
    particles = []
    origin_x, origin_y = 44.0, 90.0
    step = 5
    idx = 0

    for y in range(0, ch, step):
        for x in range(0, cw, step):
            if pixels[x, y] < 130:
                continue
            px = origin_x + x + rng.uniform(-0.65, 0.65)
            py = origin_y + y + rng.uniform(-0.65, 0.65)
            edge = (
                x < step or x + step >= cw or y < step or y + step >= ch
                or pixels[x - step, y] < 130 or pixels[x + step, y] < 130
                or pixels[x, y - step] < 130 or pixels[x, y + step] < 130
            )
            bright = round(rng.uniform(0.80, 1.0) if not edge else rng.uniform(0.60, 0.90), 2)
            group = min(7, max(0, int((x / cw) * 8)))
            is_dot = rng.random() < 0.56
            letter = NAME_LETTERS[idx % len(NAME_LETTERS)]
            idx += 1
            particles.append({
                "x": round(px, 1),
                "y": round(py, 1),
                "bright": bright,
                "edge": edge,
                "group": group,
                "is_dot": is_dot,
                "char": letter,
                "flip_chars": [rng.choice(FLIP_CHARSET) for _ in range(FLIP_FRAMES)],
                "phase": rng.randrange(FLIP_PHASES),
                "dot_r": round(rng.uniform(1.5, 2.05) if not edge else rng.uniform(1.15, 1.65), 2),
                "font_sz": round(rng.uniform(6.2, 7.2), 1),
            })

    return particles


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


def render_banner(theme: str, palette: dict, particles: list[dict], name_particles: list[dict], repo_names: list[str]) -> str:
    pal = palette[theme]
    halo_opacity = "0.88" if theme == "dark" else "0.92"
    accent_glow = palette["accent_dark"] if theme == "dark" else palette["accent_light"]
    glow_opacity = "0.10" if theme == "dark" else "0.08"

    kf_lines = []
    for g in range(10):
        ang = (g / 10.0) * 2 * math.pi
        dx1 = round(10 * math.cos(ang), 1)
        dy1 = round(7 * math.sin(ang), 1)
        dx2 = round(-11 * math.sin(ang + 0.6), 1)
        dy2 = round(-8 * math.cos(ang + 0.6), 1)
        dur = round(7.2 + (g % 5) * 0.9, 1)
        delay = round(-(g * 0.85), 2)
        kf_lines.append(
            f"@keyframes w{g} {{ "
            f"0%, 100% {{ transform: translate(0px, 0px); opacity: 0.92; }} "
            f"33% {{ transform: translate({dx1}px, {dy1}px); opacity: 1; }} "
            f"66% {{ transform: translate({dx2}px, {dy2}px); opacity: 0.68; }} "
            f"}}"
        )
        kf_lines.append(f".g{g} {{ animation: w{g} {dur}s ease-in-out {delay}s infinite; }}")

    # Name glyphs stay in place and scramble: each spot flips through random
    # letters, digits, and symbols on its own clock (no movement at all).
    kf_lines.append(
        f"@keyframes flip {{ 0% {{ opacity: 1; }} {round(100 / FLIP_FRAMES, 3)}% {{ opacity: 0; }} 100% {{ opacity: 0; }} }}"
    )
    phase_rng = random.Random(1234)
    for j in range(FLIP_PHASES):
        dur = round(phase_rng.uniform(1.1, 3.4), 2)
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

    groups: dict[int, list[str]] = {g: [] for g in range(10)}
    for p in particles:
        if p["is_dot"]:
            r = p["dot_r"]
            if p["bright"] > 0.65:
                groups[p["group"]].append(
                    f'<circle cx="{p["x"]}" cy="{p["y"]}" r="{round(r * 2.2, 2)}" '
                    f'fill="{accent_glow}" fill-opacity="{round(p["bright"] * 0.22, 2)}"/>'
                )
            groups[p["group"]].append(
                f'<circle cx="{p["x"]}" cy="{p["y"]}" r="{r}" '
                f'fill="{pal["dot_glow"]}" fill-opacity="{p["bright"]}"/>'
            )
        else:
            groups[p["group"]].append(
                f'<text x="{p["x"]}" y="{p["y"]}" font-size="{p["font_sz"]}" '
                f'fill-opacity="{p["bright"]}">{p["char"]}</text>'
            )

    particles_xml = "\n".join(
        f'    <g class="g{g}">\n      ' + "\n      ".join(groups[g]) + "\n    </g>"
        for g in range(10)
    )

    name_items: list[str] = []
    for p in name_particles:
        if p["is_dot"]:
            r = p["dot_r"]
            if not p["edge"] and p["bright"] > 0.88:
                name_items.append(
                    f'<circle cx="{p["x"]}" cy="{p["y"]}" r="{round(r * 1.9, 2)}" '
                    f'fill="{accent_glow}" fill-opacity="0.22"/>'
                )
            name_items.append(
                f'<circle cx="{p["x"]}" cy="{p["y"]}" r="{r}" '
                f'fill="{pal["dot_glow"]}" fill-opacity="{p["bright"]}"/>'
            )
        else:
            # One <g> per spot holding FLIP_FRAMES stacked glyphs; only one is
            # visible at a time. Frame 0 is the static fallback.
            frames = []
            for k, ch in enumerate(p["flip_chars"]):
                hidden = ' opacity="0"' if k else ""
                frames.append(
                    f'<text class="q{p["phase"]}k{k}" x="{p["x"]}" y="{p["y"]}"{hidden}>{html.escape(ch)}</text>'
                )
            name_items.append(
                f'<g font-size="{p["font_sz"]}" fill-opacity="{p["bright"]}">' + "".join(frames) + "</g>"
            )

    name_particles_xml = "    " + "\n    ".join(name_items)

    pills = build_pills(repo_names)

    pill_mask_cutouts = "\n".join(
        f'      <rect x="{px - 4}" y="{py - 4}" width="{pw + 8}" height="38" rx="19" fill="#000000" fill-opacity="0.9"/>'
        for _, px, py, pw, _, _ in pills
    )

    pill_nodes = []
    for label, px, py, pw, slot, icon in pills:
        ps = palette["pills"][slot]
        pbg = ps[f"{theme}_bg"]
        pbd = ps[f"{theme}_bd"]
        pill_nodes.append(
            f'  <g transform="translate({px}, {py})">\n'
            f'    <rect x="0" y="0" width="{pw}" height="30" rx="15" fill="{pbg}" fill-opacity="{halo_opacity}" stroke="{pbd}" stroke-width="1"/>\n'
            f'    <g transform="translate(11, 9)">{icon_svg(icon, pal["pill_icon"])}</g>\n'
            f'    <text x="29" y="19" fill="{pal["pill_text"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="10.0" font-weight="500" letter-spacing="0.45">{html.escape(label)}</text>\n'
            f'  </g>'
        )
    pills_xml = "\n".join(pill_nodes)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title desc">
  <title id="title">Ayana Sagara — Systems, AI &amp; Full-Stack Engineer</title>
  <desc id="desc">Transparent animated ASCII particle wave hero banner synced to @Ayanabs avatar palette.</desc>
  <defs>
    <radialGradient id="avatarAmbient" cx="59%" cy="48%" r="44%">
      <stop offset="0%" stop-color="{accent_glow}" stop-opacity="{glow_opacity}"/>
      <stop offset="100%" stop-color="{accent_glow}" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="maskH" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#000000"/>
      <stop offset="34%" stop-color="#000000"/>
      <stop offset="52%" stop-color="#ffffff"/>
      <stop offset="93%" stop-color="#ffffff"/>
      <stop offset="100%" stop-color="#000000"/>
    </linearGradient>
    <linearGradient id="maskV" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#000000"/>
      <stop offset="12%" stop-color="#ffffff"/>
      <stop offset="78%" stop-color="#ffffff"/>
      <stop offset="90%" stop-color="#000000"/>
      <stop offset="100%" stop-color="#000000"/>
    </linearGradient>
    <mask id="waveFadeH">
      <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#maskH)"/>
    </mask>
    <mask id="waveMask">
      <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#maskV)"/>
{pill_mask_cutouts}
    </mask>
    <style>
      .mono-wave text {{
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        fill: {pal["particle"]};
        text-anchor: middle;
        dominant-baseline: central;
      }}
      .name-wave text {{
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        fill: {pal["title"]};
        text-anchor: middle;
        dominant-baseline: central;
        font-weight: 600;
      }}
      {chr(10).join("      " + line for line in kf_lines)}
    </style>
  </defs>

  <!-- Subtle avatar-tinted ambient glow fading to full transparency -->
  <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#avatarAmbient)"/>

  <!-- True-transparent masked ASCII particle ribbon -->
  <g mask="url(#waveFadeH)">
    <g mask="url(#waveMask)" class="mono-wave">
{particles_xml}
    </g>
  </g>

{pills_xml}

  <g transform="translate(46, 64)">
    <circle class="live-dot" cx="5" cy="6" r="3.4" fill="{pal["live_dot"]}"/>
    <text x="15" y="9.5" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10.5" letter-spacing="1.2">OPEN TO WORK</text>
  </g>

  <!-- Particle-formed Ayana Sagara (dots + a,y,n,s,g,r micro-glyphs) -->
  <g class="name-wave" aria-label="Ayana Sagara">
{name_particles_xml}
  </g>

  <g transform="translate(46, 286)">
    <text x="0" y="0" fill="{pal["subtitle"]}" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Helvetica, Arial, sans-serif" font-size="14" font-weight="400">Systems, AI &amp; Full-Stack Engineer</text>
    <text x="0" y="21" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11" letter-spacing="0.4">@ayanabs  ·  colombo, lk</text>
  </g>

  <line x1="46" y1="322" x2="854" y2="322" stroke="{pal["rule"]}" stroke-width="1"/>
  <text x="46" y="344" fill="{pal["muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10" letter-spacing="1.4">GITHUB.COM/AYANABS</text>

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
SNAKE_ROWS = 3
SNAKE_LANES = 4          # one scattered-square snake grid per divider in README.md
LANE_SECONDS = 8.0       # time the snake spends winding across one lane
LANE_PAUSE = 2.0         # brief pause after lane 3 before squares refill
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


def build_lane_grid_and_path(lane: int, levels: list[int]) -> tuple[dict[tuple[int, int], int], list[tuple[int, int]]]:
    """Scatter real contribution levels randomly on a 53x3 grid and weave a snk-style path eating all of them."""
    # Stable seed derived from contribution history + lane index so squares stay organic yet deterministic
    seed = int(hashlib.sha256(f"{lane}:".encode() + bytes(levels)).hexdigest()[:8], 16)
    rng = random.Random(seed)

    # Sample active contribution colors from the user's real calendar (or balanced defaults)
    active_pool = [lv for lv in levels if lv > 0] or [1, 1, 2, 2, 3, 4]
    n_squares = rng.randint(18, 25)

    # Place colored squares randomly across cols 2..50, rows 0..2
    candidates = [(c, r) for c in range(2, SNAKE_COLS - 2) for r in range(SNAKE_ROWS)]
    rng.shuffle(candidates)
    grid: dict[tuple[int, int], int] = {}
    for pos in candidates[:n_squares]:
        grid[pos] = rng.choice(active_pool)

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


def render_snake_lane(theme: str, palette: dict, lane: int, levels: list[int]) -> str:
    """Recreate Platane/snk's exact rounded-square grid and tapering corner-turning snake as a README strip."""
    snake = palette["snake"]
    dots = snake[f"dots_{theme}"]
    snake_color = snake[f"snake_{theme}"]
    cell_border = "#1b1f230a" if theme == "dark" else "#1b1f230f"

    grid, path = build_lane_grid_and_path(lane, levels)
    n_steps = len(path)

    # Platane/snk exact geometry: 16px pitch, 12x12 rounded squares, rx=2
    pitch = 16
    w, h = 880, 64
    vb_x, vb_y = -16, -8

    cycle = SNAKE_LANES * LANE_SECONDS + LANE_PAUSE
    lane_start = lane * LANE_SECONDS
    lane_end = lane_start + LANE_SECONDS

    def pct(t: float) -> str:
        return f"{100.0 * t / cycle:.2f}%"

    def step_pct(step_idx: int) -> float:
        frac = step_idx / max(1, n_steps - 1)
        return 100.0 * (lane_start + frac * LANE_SECONDS) / cycle

    # Track the first step the snake head (s0) eats each colored square
    eaten_at: dict[tuple[int, int], float] = {}
    for step_idx, pos in enumerate(path):
        if pos in grid and pos not in eaten_at:
            eaten_at[pos] = step_pct(step_idx)

    # Direct hex colors (works identically across browsers, mobile SVG engines, and rsvg-convert)
    css = [
        f".c{{shape-rendering:geometricPrecision;fill:{dots[0]};stroke-width:1px;stroke:{cell_border};width:12px;height:12px}}",
        f".s{{shape-rendering:geometricPrecision;fill:{snake_color};opacity:0}}",
    ]

    # Cell eating keyframes: colored until the head steps on it, empty until end of cycle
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
            f"@keyframes {cls}{{0%,{p:.2f}%{{fill:{col_hex}}}{p_after:.2f}%,97.5%{{fill:{dots[0]}}}100%{{fill:{col_hex}}}}}"
        )
        css.append(f".c.{cls}{{fill:{col_hex};animation:{cls} {cycle}s linear infinite}}")

    # Build grid cell rects
    cells_xml = []
    for c in range(SNAKE_COLS):
        for r in range(SNAKE_ROWS):
            x = c * pitch + 2
            y = r * pitch + 2
            cls = cell_classes.get((c, r))
            if cls:
                cells_xml.append(f'<rect class="c {cls}" x="{x}" y="{y}" width="12" height="12" rx="2" ry="2" fill="{dots[grid[(c, r)]]}"/>')
            else:
                cells_xml.append(f'<rect class="c" x="{x}" y="{y}" width="12" height="12" rx="2" ry="2" fill="{dots[0]}"/>')

    # Exact Platane/snk tapering snake segments (s0 head -> s3 tail)
    seg_specs = [
        (0.8, 0.8, 14.4, 14.4, 4.5, 4.5),
        (1.8, 1.8, 12.3, 12.3, 4.1, 4.1),
        (2.6, 2.6, 10.8, 10.8, 3.6, 3.6),
        (3.0, 3.0,  9.9,  9.9, 3.3, 3.3),
    ]

    a = pct(lane_start)
    b = pct(lane_end)
    segs_xml = []
    for k, (ox, oy, sw, sh, rx, ry) in enumerate(seg_specs):
        # Emit compact keyframes tracing the exact grid cell coordinates (bending cleanly around turns!)
        frames = []
        # Hidden at start until lane window begins
        init_c, init_r = path[0]
        frames.append(f"0%,{max(lane_start - 0.01, 0) * 100 / cycle:.2f}%{{transform:translate({init_c * pitch}px,{init_r * pitch}px);opacity:0}}")
        prev_pos = None
        for step_idx in range(n_steps):
            hist_idx = max(0, step_idx - k)
            pc, pr = path[hist_idx]
            p = step_pct(step_idx)
            # Only emit start, end, and exact cells around direction changes
            is_edge = step_idx == 0 or step_idx == n_steps - 1
            if is_edge or (pc, pr) != prev_pos:
                frames.append(f"{p:.2f}%{{transform:translate({pc * pitch}px,{pr * pitch}px);opacity:1}}")
                prev_pos = (pc, pr)
        end_c, end_r = path[-1]
        frames.append(f"{min(lane_end + 0.01, cycle) * 100 / cycle:.2f}%,100%{{transform:translate({end_c * pitch}px,{end_r * pitch}px);opacity:0}}")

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


def render_stack(theme: str, palette: dict) -> str:
    """Transparent avatar-synced pill grid for Stack (zero broken table widths, zero rainbow clash)."""
    pal = palette[theme]
    w = 900
    row_h = 46
    top_pad = 10
    bottom_pad = 8
    h = top_pad + len(STACK_ROWS) * row_h + bottom_pad
    label_x = 18
    pills_start_x = 158
    pill_h = 28
    gap = 8
    fill_op = "0.86" if theme == "dark" else "0.94"

    rows_xml = []
    for idx, (category, items, slot) in enumerate(STACK_ROWS):
        cy = top_pad + idx * row_h + row_h / 2
        pill_y = cy - pill_h / 2
        ps = palette["pills"][slot]
        pbg = ps[f"{theme}_bg"]
        pbd = ps[f"{theme}_bd"]

        rows_xml.append(
            f'  <text x="{label_x}" y="{cy + 3.5}" fill="{pal["muted"]}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="10.5" font-weight="500" letter-spacing="0.8">{html.escape(category.upper())}</text>'
        )

        x = pills_start_x
        for item in items:
            pw = int(round(20 + len(item) * 6.5))
            rows_xml.append(
                f'  <g transform="translate({x}, {pill_y:.1f})">\n'
                f'    <rect x="0" y="0" width="{pw}" height="{pill_h}" rx="14" '
                f'fill="{pbg}" fill-opacity="{fill_op}" stroke="{pbd}" stroke-width="1"/>\n'
                f'    <text x="{pw / 2:.1f}" y="17.8" text-anchor="middle" fill="{pal["pill_text"]}" '
                f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
                f'font-size="10.2" font-weight="500" letter-spacing="0.25">{html.escape(item)}</text>\n'
                f'  </g>'
            )
            x += pw + gap

        if idx < len(STACK_ROWS) - 1:
            sep_y = top_pad + (idx + 1) * row_h
            rows_xml.append(
                f'  <line x1="{label_x}" y1="{sep_y}" x2="{w - 18}" y2="{sep_y}" '
                f'stroke="{pal["rule"]}" stroke-width="0.7" stroke-opacity="0.55"/>'
            )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Tech Stack">
{chr(10).join(rows_xml)}
</svg>
'''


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
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        for theme in ("dark", "light"):
            for lane in range(SNAKE_LANES):
                (ASSETS_DIR / f"snake-lane-{lane}-{theme}.svg").write_text(
                    render_snake_lane(theme, palette, lane, levels), encoding="utf-8"
                )
        state["contrib_sha256"] = hashlib.sha256(bytes(levels)).hexdigest()
        STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        print(f"Regenerated {SNAKE_LANES * 2} snk-style divider lanes.")
        return 0

    if args.avatar_file:
        img_bytes = args.avatar_file.read_bytes()
    else:
        img_bytes = fetch_avatar_bytes(args.user)

    if args.repos:
        repo_names = args.repos[: len(PILL_SLOTS)]
    else:
        repo_names = fetch_latest_repos(args.user, limit=len(PILL_SLOTS))

    avatar_sha = hashlib.sha256(img_bytes).hexdigest()
    prev_state = {}
    if STATE_PATH.exists():
        prev_state = json.loads(STATE_PATH.read_text(encoding="utf-8"))

    levels = fetch_contributions(args.user)
    contrib_sha = hashlib.sha256(bytes(levels)).hexdigest()

    avatar_changed = prev_state.get("avatar_sha256") != avatar_sha
    repos_changed = prev_state.get("repos") != repo_names
    contrib_changed = prev_state.get("contrib_sha256") != contrib_sha
    lanes_missing = not (ASSETS_DIR / f"snake-lane-{SNAKE_LANES - 1}-dark.svg").exists()

    if not args.force and not avatar_changed and not repos_changed and not contrib_changed and not lanes_missing:
        print(f"Avatar ({avatar_sha[:12]}), repos and contributions unchanged; skipping regeneration.")
        write_gh_output("changed", "false")
        write_gh_output("theme_changed", "false")
        return 0

    if not args.force and not avatar_changed and prev_state.get("palette"):
        palette = prev_state["palette"]
    else:
        palette = extract_palette(img_bytes)

    particles = generate_particles(seed=42)
    name_particles = generate_name_particles(seed=99)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for theme in ("dark", "light"):
        (ASSETS_DIR / f"banner-{theme}.svg").write_text(
            render_banner(theme, palette, particles, name_particles, repo_names), encoding="utf-8"
        )
        if args.force or avatar_changed or not (ASSETS_DIR / f"stack-{theme}.svg").exists():
            (ASSETS_DIR / f"stack-{theme}.svg").write_text(
                render_stack(theme, palette), encoding="utf-8"
            )
        if args.force or avatar_changed or contrib_changed or lanes_missing:
            for lane in range(SNAKE_LANES):
                (ASSETS_DIR / f"snake-lane-{lane}-{theme}.svg").write_text(
                    render_snake_lane(theme, palette, lane, levels), encoding="utf-8"
                )

    if args.force or avatar_changed:
        readme = README_PATH.read_text(encoding="utf-8")
        updated = update_readme_colors(readme, palette)
        README_PATH.write_text(updated, encoding="utf-8")

    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "avatar_sha256": avatar_sha,
        "repos": repo_names,
        "contrib_sha256": contrib_sha,
        "palette": palette,
    }
    STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    snake = palette["snake"]
    snake_light_arg = f'dist/snake.svg?color_snake={snake["snake_light"]}&color_dots={",".join(snake["dots_light"])}'
    snake_dark_arg = f'dist/snake-dark.svg?color_snake={snake["snake_dark"]}&color_dots={",".join(snake["dots_dark"])}'

    print(
        f"Synced (avatar_changed={avatar_changed}, repos_changed={repos_changed}, "
        f"contrib_changed={contrib_changed}) | "
        f"repos={repo_names} | primary dark={palette['accent_dark']} light={palette['accent_light']}"
    )
    write_gh_output("changed", "true")
    write_gh_output("theme_changed", "true" if (args.force or avatar_changed) else "false")
    write_gh_output("snake_light_out", snake_light_arg)
    write_gh_output("snake_dark_out", snake_dark_arg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
