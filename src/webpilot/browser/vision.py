"""Optional visual grounding from pixels, independent of DOM style attributes."""

from __future__ import annotations

import colorsys
import io
import re
from collections import Counter

from PIL import Image

from webpilot.models import Element, Observation

# Reference hues are geometric locations in HSV, not an application's swatch list.
HUES = {
    "红色": 0,
    "橙色": 29,
    "黄色": 56,
    "绿色": 126,
    "青色": 181,
    "蓝色": 222,
    "紫色": 275,
    "粉色": 327,
}
ENGLISH = dict(
    zip(("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink"), HUES, strict=True)
)
COLOR = re.compile("|".join(HUES) + r"|\b(?:" + "|".join(ENGLISH) + r")\b", re.I)
OPTION = re.compile(r"^(?:色样|色块|样式|选项|option|swatch|color)?\s*#?\d+$", re.I)


def requested_color(goal: str) -> str:
    names = {ENGLISH.get(word.lower(), word) for word in COLOR.findall(goal)}
    return next(iter(names)) if len(names) == 1 else ""


def selected_color(content: str) -> str:
    selected = re.search(r"(?:已选(?:择)?|selected)\s*[:：]?\s*([^\s，,。.]{1,14})", content, re.I)
    return requested_color(selected[1]) if selected else ""


def dominant_color(image: Image.Image, el: Element) -> str:
    """Accept only a strong pixel majority in the swatch interior.

    Ignore the upper band occupied by numbered markers and avoid central label text.
    Reject unsaturated backgrounds, clipped patches and ambiguous texture.
    """
    box = el.box
    if not box or not el.visible or not (18 <= box.width <= 200 and 16 <= box.height <= 160):
        return ""
    votes: Counter[str] = Counter()
    for dx in (0.21, 0.32, 0.68, 0.79):
        for dy in (0.42, 0.53, 0.64, 0.75, 0.81):
            x = int(box.x + dx * box.width)
            y = int(box.y + dy * box.height)
            if x < 0 or y < 0 or x >= image.width or y >= image.height:
                continue
            rgb = image.getpixel((x, y))
            if not isinstance(rgb, tuple) or len(rgb) < 3:
                continue
            r, g, b = rgb[:3]
            hue, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if saturation < 0.33 or value < 0.25:
                continue

            def distance(name: str, angle: float = 360 * hue) -> float:
                delta = abs(angle - HUES[name])
                return min(delta, 360 - delta)

            name = min(HUES, key=distance)
            if distance(name) <= 30:
                votes[name] += 1
    if not votes:
        return ""
    color, count = votes.most_common(1)[0]
    return color if count >= 13 else ""


def annotate_colors(obs: Observation, goal: str) -> None:
    """Label numbered, visible swatches only when visual input is already active."""
    if (
        not obs.image
        or "vision" not in obs.channels
        or obs.channels == ["vision"]
        or not requested_color(goal)
    ):
        return
    candidates = [
        el
        for el in obs.elements
        if el.visible
        and not el.disabled
        and not el.sensitive
        and el.role in {"button", "radio", "option"}
        and OPTION.fullmatch(el.name)
    ]
    if len(candidates) < 2:
        return
    with Image.open(io.BytesIO(obs.image)) as image:
        if image.size != (obs.width, obs.height):
            return
        rgb = image.convert("RGB")
        hits = [(el, dominant_color(rgb, el)) for el in candidates]
    if len({color for _, color in hits if color}) < 2:
        return
    for el, color in hits:
        el.visual_color = color
