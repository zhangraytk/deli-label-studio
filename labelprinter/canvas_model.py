"""Canvas data model, elements, and rasterization engine for Deli Q1A-SS.

Native label printable area: 224 (width) × 96 (height) pixels in landscape orientation.
When printing, the canvas is rotated 90° clockwise into the printer's 96 × 224 raster.
"""
from __future__ import annotations

import copy
import io
import math
import os
import uuid
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont, ImageOps

from labelprinter.counter_sequence import CounterSequence

CANVAS_WIDTH = 224
CANVAS_HEIGHT = 96


def _ink(target: Image.Image, value: int) -> int | tuple[int, int]:
    return (value, 255) if target.mode == "LA" else value

# Built-in font definitions for macOS with clean fallbacks
FONT_PRESETS: dict[str, list[str]] = {
    "默认黑体": [
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
    ],
    "苹方": [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
    ],
    "华文细黑": [
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ],
    "宋体": [
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
    ],
    "无衬线 (Helvetica)": [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ],
    "等宽字体 (Menlo)": [
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Courier.ttc",
    ],
    "手写卡通 (Marker)": [
        "/System/Library/Fonts/MarkerFelt.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
    ],
}

OPTIONAL_CJK_FONTS = {
    "楷体": "Kaiti.ttc",
    "圆体": "Yuanti.ttc",
    "华文仿宋": "STFANGSO.ttf",
    "娃娃体": "WawaSC-Regular.otf",
}


@lru_cache(maxsize=None)
def _system_font_paths(filename: str) -> tuple[str, ...]:
    fonts = Path("/System/Library/Fonts")
    assets = Path("/System/Library/AssetsV2")
    return tuple(map(str, (
        fonts / filename,
        fonts / "Supplemental" / filename,
        *sorted(assets.glob(f"com_apple_MobileAsset_Font*/*.asset/AssetData/{filename}")),
    )))


def text_font_choices() -> list[str]:
    return ["默认黑体", "宋体", "华文细黑", *(
        family for family, filename in OPTIONAL_CJK_FONTS.items()
        if any(Path(path).is_file() for path in _system_font_paths(filename))
    )]


def get_font(
    family: str = "默认黑体", size: int = 18, *, scale: float = 1.0
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load the best matching TrueType font for the given family and size."""
    candidates = FONT_PRESETS.get(family, []) + [
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]
    if filename := OPTIONAL_CJK_FONTS.get(family):
        candidates = [*_system_font_paths(filename), *candidates]
    # Limit the document size in label pixels, before scaling the preview raster.
    raster_size = max(1, int(max(6, min(72, int(size))) * scale))
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=raster_size)
            except Exception:
                continue
    return ImageFont.load_default(size=raster_size)


class Element:
    """Base class for all canvas elements."""

    def __init__(
        self,
        elem_id: str | None = None,
        x: float = 10,
        y: float = 10,
        w: float = 40,
        h: float = 20,
    ) -> None:
        self.id = elem_id or str(uuid.uuid4())[:8]
        self.x = float(x)
        self.y = float(y)
        self.w = float(w)
        self.h = float(h)
        self.rotation = 0
        self.type = "base"

    def bbox(self) -> tuple[float, float, float, float]:
        angle = math.radians(float(self.rotation) % 360)
        cx, cy = self.x + self.w / 2, self.y + self.h / 2
        half_w = (abs(self.w * math.cos(angle)) + abs(self.h * math.sin(angle))) / 2
        half_h = (abs(self.w * math.sin(angle)) + abs(self.h * math.cos(angle))) / 2
        return (cx - half_w, cy - half_h, cx + half_w, cy + half_h)

    def hit_test(self, cx: float, cy: float) -> bool:
        angle = math.radians(float(self.rotation) % 360)
        center_x, center_y = self.x + self.w / 2, self.y + self.h / 2
        dx, dy = cx - center_x, cy - center_y
        local_x = center_x + math.cos(angle) * dx + math.sin(angle) * dy
        local_y = center_y - math.sin(angle) * dx + math.cos(angle) * dy
        # allow 3px padding for easier grabbing
        return self.x - 3 <= local_x <= self.x + self.w + 3 and self.y - 3 <= local_y <= self.y + self.h + 3

    def render(self, draw: ImageDraw.ImageDraw, target: Image.Image, scale: float = 1.0) -> None:
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "x": self.x, "y": self.y, "w": self.w, "h": self.h, "rotation": self.rotation}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> Element:
        kind = d.get("type", "text")
        if kind == "text":
            return TextElement.from_dict(d)
        if kind == "counter":
            return CounterElement.from_dict(d)
        if kind == "sticker":
            return StickerElement.from_dict(d)
        if kind == "shape":
            return ShapeElement.from_dict(d)
        if kind == "image":
            return ImageElement.from_dict(d)
        return Element(d.get("id"), d.get("x", 0), d.get("y", 0), d.get("w", 20), d.get("h", 20))


class TextElement(Element):
    """Rich text element supporting typography styles, alignment, orientation, and inversion."""

    def __init__(
        self,
        text: str = "标签文字",
        x: float = 12,
        y: float = 24,
        font_size: int = 20,
        font_family: str = "默认黑体",
        bold: bool = False,
        italic: bool = False,
        underline: bool = False,
        align: str = "left",  # left, center, right
        vertical: bool = False,
        invert: bool = False,  # white text on black background box
        elem_id: str | None = None,
    ) -> None:
        super().__init__(elem_id=elem_id, x=x, y=y)
        self.type = "text"
        self.text = text
        self.font_size = font_size
        self.font_family = font_family
        self.bold = bold
        self.italic = italic
        self.underline = underline
        self.align = align
        self.vertical = vertical
        self.invert = invert
        self._update_size()

    def _update_size(self) -> None:
        font = get_font(self.font_family, self.font_size)
        lines = self.text.splitlines() or [" "]
        if self.vertical:
            # Vertical text layout: stacked characters
            chars = list(self.text.replace("\n", "")) or [" "]
            line_w = 0
            total_h = 0
            for c in chars:
                bbox = font.getbbox(c)
                w = bbox[2] - bbox[0]
                h = bbox[3] - bbox[1]
                line_w = max(line_w, w)
                total_h += max(h, self.font_size) + 2
            self.w = max(16.0, float(line_w + (10 if self.invert else 4)))
            self.h = max(16.0, float(total_h + (8 if self.invert else 2)))
        else:
            max_w = 0
            total_h = 0
            for line in lines:
                bbox = font.getbbox(line or " ")
                w = bbox[2] - bbox[0]
                h = bbox[3] - bbox[1]
                max_w = max(max_w, w)
                total_h += max(h, self.font_size) + 3
            self.w = max(20.0, float(max_w + (10 if self.invert else 4)))
            self.h = max(16.0, float(total_h + (6 if self.invert else 2)))

    def render(self, draw: ImageDraw.ImageDraw, target: Image.Image, scale: float = 1.0) -> None:
        self._update_size()
        sx = self.x * scale
        sy = self.y * scale
        sw = self.w * scale
        sh = self.h * scale
        font = get_font(self.font_family, self.font_size, scale=scale)

        pad_x = 4 * scale if self.invert else 1 * scale
        pad_y = 3 * scale if self.invert else 0

        # Draw invert background box if enabled
        if self.invert:
            draw.rounded_rectangle((sx, sy, sx + sw, sy + sh), radius=int(4 * scale), fill=_ink(target, 0))
            text_fill = _ink(target, 255)
        else:
            text_fill = _ink(target, 0)

        lines = self.text.splitlines() or [" "]
        if self.vertical:
            chars = list(self.text.replace("\n", "")) or [" "]
            cur_y = sy + pad_y
            for c in chars:
                c_bbox = font.getbbox(c)
                cw = c_bbox[2] - c_bbox[0]
                ch = c_bbox[3] - c_bbox[1]
                cur_x = sx + (sw - cw) / 2
                draw.text((cur_x, cur_y), c, font=font, fill=text_fill)
                if self.bold:
                    draw.text((cur_x + 1 * scale, cur_y), c, font=font, fill=text_fill)
                cur_y += max(ch, self.font_size * scale) + 2 * scale
        else:
            cur_y = sy + pad_y
            for line in lines:
                l_bbox = font.getbbox(line or " ")
                lw = l_bbox[2] - l_bbox[0]
                lh = l_bbox[3] - l_bbox[1]
                if self.align == "center":
                    cur_x = sx + (sw - lw) / 2
                elif self.align == "right":
                    cur_x = sx + sw - lw - pad_x
                else:
                    cur_x = sx + pad_x

                draw.text((cur_x, cur_y), line, font=font, fill=text_fill)
                if self.bold:
                    draw.text((cur_x + 1 * scale, cur_y), line, font=font, fill=text_fill)

                if self.underline:
                    line_y = cur_y + max(lh, self.font_size * scale) + 1 * scale
                    draw.line((cur_x, line_y, cur_x + lw, line_y), fill=text_fill, width=max(1, int(1 * scale)))

                cur_y += max(lh, self.font_size * scale) + 3 * scale

    def to_dict(self) -> dict[str, Any]:
        d = super().to_dict()
        d.update({
            "text": self.text,
            "font_size": self.font_size,
            "font_family": self.font_family,
            "bold": self.bold,
            "italic": self.italic,
            "underline": self.underline,
            "align": self.align,
            "vertical": self.vertical,
            "invert": self.invert,
        })
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TextElement:
        elem = cls(
            text=d.get("text", "标签文字"),
            x=d.get("x", 10),
            y=d.get("y", 10),
            font_size=d.get("font_size", 20),
            font_family=d.get("font_family", "默认黑体"),
            bold=d.get("bold", False),
            italic=d.get("italic", False),
            underline=d.get("underline", False),
            align=d.get("align", "left"),
            vertical=d.get("vertical", False),
            invert=d.get("invert", False),
            elem_id=d.get("id"),
        )
        if "w" in d and "h" in d:
            elem.w = d["w"]
            elem.h = d["h"]
        elem.rotation = int(d.get("rotation", 0)) % 360
        return elem


class CounterElement(TextElement):
    """Text with one generated value per copy of the document."""

    def __init__(self, text: str = "", **style: Any) -> None:
        self.counter = CounterSequence()
        super().__init__(text=self.counter.value_at(0), **style)
        self.type = "counter"

    def set_copy_index(self, index: int) -> None:
        self.text = self.counter.value_at(index)
        self._update_size()

    def to_dict(self) -> dict[str, Any]:
        return dict(super().to_dict(), counter=self.counter.to_dict())

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CounterElement:
        element = super().from_dict(d)
        element.counter = CounterSequence.from_dict(d.get("counter", {}))
        element.set_copy_index(0)
        return element


class StickerElement(Element):
    """Cute sticker or icon element with adjustable scale, threshold, and inversion."""

    def __init__(
        self,
        name: str = "emoji_1",
        file_path: str | Path | None = None,
        symbol: str | None = None,
        x: float = 10,
        y: float = 16,
        size: float = 48,
        threshold: int = 180,
        invert: bool = False,
        elem_id: str | None = None,
    ) -> None:
        super().__init__(elem_id=elem_id, x=x, y=y, w=size, h=size)
        self.type = "sticker"
        self.name = name
        self.file_path = str(file_path) if file_path else None
        self.symbol = symbol
        self.threshold = threshold
        self.invert = invert

    def render(self, draw: ImageDraw.ImageDraw, target: Image.Image, scale: float = 1.0) -> None:
        sx = int(round(self.x * scale))
        sy = int(round(self.y * scale))
        sw = max(8, int(round(self.w * scale)))
        sh = max(8, int(round(self.h * scale)))

        # 1. Render from file if provided
        if self.file_path and Path(self.file_path).exists():
            try:
                with Image.open(self.file_path) as source:
                    img = source.convert("RGBA")
                    img = img.resize((sw, sh), Image.Resampling.LANCZOS)
                    # Extract alpha channel
                    r, g, b, a = img.split()
                    gray = ImageOps.grayscale(img)
                    # Binarize with threshold
                    bw = gray.point(lambda p: 0 if p < self.threshold else 255)
                    if self.invert:
                        bw = ImageOps.invert(bw)
                    # Mask transparent pixels so they stay white on target
                    mask = a.point(lambda p: 255 if p > 60 else 0)
                    target.paste(bw, (sx, sy), mask=mask)
                    return
            except Exception:
                pass

        # 2. Render from symbol text (e.g. ⭐, ❤️, ☕) using system font
        if self.symbol:
            font = get_font("默认黑体", int(min(sw, sh) * 0.85))
            bbox = font.getbbox(self.symbol)
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            tx = sx + (sw - bw) / 2
            ty = sy + (sh - bh) / 2
            draw.text((tx, ty), self.symbol, font=font, fill=_ink(target, 255 if self.invert else 0))
            return

        # 3. Fallback placeholder
        draw.rectangle((sx, sy, sx + sw, sy + sh), outline=_ink(target, 0), width=max(1, int(1 * scale)))
        draw.text((sx + 4, sy + 4), self.name[:4], font=get_font("默认黑体", int(10 * scale)), fill=_ink(target, 0))

    def to_dict(self) -> dict[str, Any]:
        d = super().to_dict()
        d.update({
            "name": self.name,
            "file_path": self.file_path,
            "symbol": self.symbol,
            "threshold": self.threshold,
            "invert": self.invert,
        })
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> StickerElement:
        elem = StickerElement(
            name=d.get("name", "sticker"),
            file_path=d.get("file_path"),
            symbol=d.get("symbol"),
            x=d.get("x", 10),
            y=d.get("y", 10),
            size=d.get("w", 48),
            threshold=d.get("threshold", 180),
            invert=d.get("invert", False),
            elem_id=d.get("id"),
        )
        elem.w = d.get("w", 48)
        elem.h = d.get("h", 48)
        elem.rotation = int(d.get("rotation", 0)) % 360
        return elem


class ShapeElement(Element):
    """Frames, borders, and divider lines for label layout."""

    def __init__(
        self,
        shape_type: str = "rounded_rect",  # border_rect, rounded_rect, dashed_rect, divider_h, divider_v, filled_rect
        x: float = 2,
        y: float = 2,
        w: float = 220,
        h: float = 92,
        line_width: int = 2,
        radius: int = 6,
        elem_id: str | None = None,
    ) -> None:
        super().__init__(elem_id=elem_id, x=x, y=y, w=w, h=h)
        self.type = "shape"
        self.shape_type = shape_type
        self.line_width = line_width
        self.radius = radius

    def hit_test(self, cx: float, cy: float) -> bool:
        if self.shape_type in ("border_rect", "rounded_rect", "dashed_rect"):
            # Only hit if within 4px of the perimeter; clicks inside pass through to inner elements
            if not ((self.x - 4 <= cx <= self.x + self.w + 4) and (self.y - 4 <= cy <= self.y + self.h + 4)):
                return False
            inset = max(4.0, float(self.line_width) + 3.0)
            in_inner = (self.x + inset < cx < self.x + self.w - inset) and (self.y + inset < cy < self.y + self.h - inset)
            return not in_inner
        elif self.shape_type == "divider_h":
            return (self.x - 3 <= cx <= self.x + self.w + 3) and (self.y - 4 <= cy <= self.y + self.h + 4)
        elif self.shape_type == "divider_v":
            return (self.x - 4 <= cx <= self.x + self.w + 4) and (self.y - 3 <= cy <= self.y + self.h + 3)
        return super().hit_test(cx, cy)

    def render(self, draw: ImageDraw.ImageDraw, target: Image.Image, scale: float = 1.0) -> None:
        sx = int(round(self.x * scale))
        sy = int(round(self.y * scale))
        ex = int(round((self.x + self.w) * scale))
        ey = int(round((self.y + self.h) * scale))
        lw = max(1, int(round(self.line_width * scale)))
        rad = max(1, int(round(self.radius * scale)))
        ink = _ink(target, 0)

        if self.shape_type == "border_rect":
            draw.rectangle((sx, sy, ex, ey), outline=ink, width=lw)
        elif self.shape_type == "rounded_rect":
            draw.rounded_rectangle((sx, sy, ex, ey), radius=rad, outline=ink, width=lw)
        elif self.shape_type == "dashed_rect":
            self._draw_dashed_rect(draw, sx, sy, ex, ey, lw, max(1, int(6 * scale)), int(4 * scale), ink)
        elif self.shape_type == "filled_rect":
            draw.rectangle((sx, sy, ex, ey), fill=ink)
        elif self.shape_type == "divider_h":
            mid_y = int(sy + (ey - sy) / 2)
            draw.line((sx, mid_y, ex, mid_y), fill=ink, width=lw)
        elif self.shape_type == "divider_v":
            mid_x = int(sx + (ex - sx) / 2)
            draw.line((mid_x, sy, mid_x, ey), fill=ink, width=lw)

    @staticmethod
    def _draw_dashed_rect(
        draw: ImageDraw.ImageDraw, x1: int, y1: int, x2: int, y2: int, width: int, dash: int, gap: int, ink: int | tuple[int, int]
    ) -> None:
        def draw_dashed_line(start_x: int, start_y: int, end_x: int, end_y: int) -> None:
            length = math.hypot(end_x - start_x, end_y - start_y)
            if length == 0:
                return
            dx = (end_x - start_x) / length
            dy = (end_y - start_y) / length
            cur = 0.0
            while cur < length:
                seg_end = min(cur + dash, length)
                draw.line(
                    (start_x + dx * cur, start_y + dy * cur, start_x + dx * seg_end, start_y + dy * seg_end),
                    fill=ink,
                    width=width,
                )
                cur += dash + gap

        draw_dashed_line(x1, y1, x2, y1)
        draw_dashed_line(x2, y1, x2, y2)
        draw_dashed_line(x2, y2, x1, y2)
        draw_dashed_line(x1, y2, x1, y1)

    def to_dict(self) -> dict[str, Any]:
        d = super().to_dict()
        d.update({
            "shape_type": self.shape_type,
            "line_width": self.line_width,
            "radius": self.radius,
        })
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> ShapeElement:
        elem = ShapeElement(
            shape_type=d.get("shape_type", "rounded_rect"),
            x=d.get("x", 2),
            y=d.get("y", 2),
            w=d.get("w", 220),
            h=d.get("h", 92),
            line_width=d.get("line_width", 2),
            radius=d.get("radius", 6),
            elem_id=d.get("id"),
        )
        elem.rotation = int(d.get("rotation", 0)) % 360
        return elem


class ImageElement(Element):
    """Custom image with normalized crop and deterministic thermal rasterization."""

    _BAYER4 = (
        (0, 8, 2, 10),
        (12, 4, 14, 6),
        (3, 11, 1, 9),
        (15, 7, 13, 5),
    )

    def __init__(
        self,
        image_path: str | Path,
        x: float = 10,
        y: float = 10,
        w: float = 70,
        h: float = 70,
        threshold: int = 160,
        dither: bool | str = False,
        invert: bool = False,
        elem_id: str | None = None,
        crop: list[float] | tuple[float, float, float, float] | None = None,
        lock_aspect: bool = True,
        rotation: int = 0,
    ) -> None:
        super().__init__(elem_id=elem_id, x=x, y=y, w=w, h=h)
        self.type = "image"
        self.image_path = str(image_path)
        self.threshold = int(threshold)
        self.dither = dither
        self.invert = bool(invert)
        self.crop = self._normalize_crop(crop)
        self.lock_aspect = bool(lock_aspect)
        self.rotation = (int(rotation) // 90 * 90) % 360

    @staticmethod
    def _normalize_crop(crop: list[float] | tuple[float, ...] | None) -> list[float]:
        values = [0.0, 0.0, 1.0, 1.0] if crop is None else [float(v) for v in crop]
        if len(values) != 4:
            return [0.0, 0.0, 1.0, 1.0]
        left, top, right, bottom = (max(0.0, min(1.0, v)) for v in values)
        if right <= left or bottom <= top:
            return [0.0, 0.0, 1.0, 1.0]
        return [left, top, right, bottom]

    def source_size(self) -> tuple[int, int]:
        try:
            with Image.open(self.image_path) as source:
                return tuple(ImageOps.exif_transpose(source).size)
        except Exception:
            return (0, 0)

    def bbox(self) -> tuple[float, float, float, float]:
        # Image content is rotated before being fitted into this display box.
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    def hit_test(self, cx: float, cy: float) -> bool:
        return self.x - 3 <= cx <= self.x + self.w + 3 and self.y - 3 <= cy <= self.y + self.h + 3

    def crop_ratio(self) -> float:
        left, top, right, bottom = self.crop
        source_w, source_h = self.source_size()
        ratio = (right - left) / (bottom - top)
        if source_w > 0 and source_h > 0:
            ratio *= source_w / source_h
        return 1 / ratio if self.rotation % 180 else ratio

    def _source_image(self) -> Image.Image:
        with Image.open(self.image_path) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
        # Alpha is composited over white before grayscale conversion.
        background = Image.new("RGBA", image.size, "white")
        background.alpha_composite(image)
        left, top, right, bottom = self.crop
        width, height = image.size
        box = (
            int(round(left * width)), int(round(top * height)),
            int(round(right * width)), int(round(bottom * height)),
        )
        box = (box[0], box[1], max(box[0] + 1, box[2]), max(box[1] + 1, box[3]))
        return background.crop(box).convert("L").rotate(-self.rotation, expand=True)

    def _binarize(self, gray: Image.Image) -> Image.Image:
        mode = "floyd" if self.dither is True else "none" if self.dither is False else str(self.dither).lower()
        if mode not in {"none", "floyd", "bayer"}:
            mode = "none"
        if mode == "floyd":
            return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG).convert("L")
        threshold = max(0, min(255, self.threshold))
        if mode == "bayer":
            pixels = gray.load()
            out = Image.new("L", gray.size, 255)
            dest = out.load()
            for y in range(gray.height):
                for x in range(gray.width):
                    cutoff = threshold + (self._BAYER4[y % 4][x % 4] - 7.5) * 16.0
                    dest[x, y] = 0 if pixels[x, y] < cutoff else 255
            return out
        return gray.point(lambda p: 0 if p < threshold else 255)

    def render(self, draw: ImageDraw.ImageDraw, target: Image.Image, scale: float = 1.0) -> None:
        if not Path(self.image_path).exists():
            return
        sx = int(round(self.x * scale))
        sy = int(round(self.y * scale))
        sw = max(4, int(round(self.w * scale)))
        sh = max(4, int(round(self.h * scale)))
        try:
            gray = self._source_image()
            # Process at the element's native pixel dimensions, then nearest-scale preview.
            native_w = max(1, int(round(self.w)))
            native_h = max(1, int(round(self.h)))
            native = gray.resize((native_w, native_h), Image.Resampling.LANCZOS)
            bw = self._binarize(native)
            if self.invert:
                bw = ImageOps.invert(bw)
            if (native_w, native_h) != (sw, sh):
                bw = bw.resize((sw, sh), Image.Resampling.NEAREST)
            target.paste(bw, (sx, sy))
        except Exception:
            pass

    def to_dict(self) -> dict[str, Any]:
        d = super().to_dict()
        d.update({
            "image_path": self.image_path,
            "threshold": self.threshold,
            "dither": self.dither,
            "invert": self.invert,
            "crop": list(self.crop),
            "lock_aspect": self.lock_aspect,
            "rotation": self.rotation,
        })
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> ImageElement:
        return ImageElement(
            image_path=d.get("image_path", ""),
            x=d.get("x", 10),
            y=d.get("y", 10),
            w=d.get("w", 70),
            h=d.get("h", 70),
            threshold=d.get("threshold", 160),
            dither=d.get("dither", False),
            invert=d.get("invert", False),
            elem_id=d.get("id"),
            crop=d.get("crop"),
            lock_aspect=d.get("lock_aspect", True),
            rotation=d.get("rotation", 0),
        )


class CanvasModel:
    """Manages the elements, selection, undo/redo history, templates, and rendering."""

    def __init__(
        self,
        width: int = CANVAS_WIDTH,
        height: int = CANVAS_HEIGHT,
        paper_name: str = "15 × 30 mm",
        paper_type: str = "gap",
        width_mm: float = 30.0,
        height_mm: float = 15.0,
    ) -> None:
        self.width = width
        self.height = height
        self.paper_name = paper_name
        self.paper_type = paper_type
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.elements: list[Element] = []
        self.selected_id: str | None = None
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self.on_changed: list[Callable[[], None]] = []

    def set_paper_spec(
        self,
        name: str = "",
        width_px: int = CANVAS_WIDTH,
        height_px: int = CANVAS_HEIGHT,
        width_mm: float = 30.0,
        height_mm: float = 15.0,
        paper_type: str = "gap",
        *,
        paper_name: str | None = None,
    ) -> None:
        self.save_state()
        self.width = width_px
        self.height = height_px
        self.paper_name = paper_name or name or f"{int(height_mm)} × {int(width_mm)} mm"
        self.paper_type = paper_type
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.notify_changed()

    def notify_changed(self) -> None:
        for cb in self.on_changed:
            try:
                cb()
            except Exception:
                pass

    def _capture_state(self) -> dict[str, Any]:
        return {
            "width": self.width, "height": self.height, "paper_name": self.paper_name,
            "paper_type": self.paper_type, "width_mm": self.width_mm, "height_mm": self.height_mm,
            "elements": [e.to_dict() for e in self.elements], "selected_id": self.selected_id,
        }

    def _restore_state(self, state: dict[str, Any]) -> None:
        self.width, self.height = state["width"], state["height"]
        self.paper_name, self.paper_type = state["paper_name"], state["paper_type"]
        self.width_mm, self.height_mm = state["width_mm"], state["height_mm"]
        self.elements = [Element.from_dict(d) for d in state["elements"]]
        self.selected_id = state["selected_id"]

    def save_state(self) -> None:
        self._undo_stack.append(self._capture_state())
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._capture_state())
        self._restore_state(self._undo_stack.pop())
        self.notify_changed()
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._capture_state())
        self._restore_state(self._redo_stack.pop())
        self.notify_changed()
        return True

    def get_selected(self) -> Element | None:
        if not self.selected_id:
            return None
        for e in self.elements:
            if e.id == self.selected_id:
                return e
        return None

    @property
    def selected_element(self) -> Element | None:
        return self.get_selected()

    def add_element(self, elem: Element) -> None:
        self.save_state()
        self.elements.append(elem)
        self.selected_id = elem.id
        self.notify_changed()

    def remove_selected(self) -> bool:
        elem = self.get_selected()
        if not elem:
            return False
        self.save_state()
        self.elements.remove(elem)
        self.selected_id = self.elements[-1].id if self.elements else None
        self.notify_changed()
        return True

    def duplicate_selected(self, *, allow_overflow: bool = False) -> Element | None:
        elem = self.get_selected()
        if not elem:
            return None
        self.save_state()
        d = elem.to_dict()
        d["id"] = str(uuid.uuid4())[:8]
        d["x"] += 10
        d["y"] += 10
        if not allow_overflow:
            d["x"] = min(self.width - 20, d["x"])
            d["y"] = min(self.height - 20, d["y"])
        new_elem = Element.from_dict(d)
        self.elements.append(new_elem)
        self.selected_id = new_elem.id
        self.notify_changed()
        return new_elem

    def center_selected(self, *, horizontal: bool, vertical: bool) -> bool:
        elem = self.get_selected()
        if not elem:
            return False
        bx1, by1, bx2, by2 = elem.bbox()
        dx = (self.width - bx1 - bx2) / 2 if horizontal else 0
        dy = (self.height - by1 - by2) / 2 if vertical else 0
        if math.isclose(dx, 0, abs_tol=1e-9) and math.isclose(dy, 0, abs_tol=1e-9):
            return True
        self.save_state()
        elem.x += dx
        elem.y += dy
        self.notify_changed()
        return True

    def center_selected_horizontal(self) -> bool:
        return self.center_selected(horizontal=True, vertical=False)

    def center_selected_vertical(self) -> bool:
        return self.center_selected(horizontal=False, vertical=True)

    def bring_selected_forward(self) -> bool:
        elem = self.get_selected()
        if not elem:
            return False
        idx = self.elements.index(elem)
        if idx < len(self.elements) - 1:
            self.save_state()
            self.elements.remove(elem)
            self.elements.append(elem)
            self.notify_changed()
            return True
        return False

    def send_selected_backward(self) -> bool:
        elem = self.get_selected()
        if not elem:
            return False
        idx = self.elements.index(elem)
        if idx > 0:
            self.save_state()
            self.elements.remove(elem)
            self.elements.insert(0, elem)
            self.notify_changed()
            return True
        return False

    def clear(self) -> None:
        self.save_state()
        self.elements.clear()
        self.selected_id = None
        self.notify_changed()

    def hit_test(self, cx: float, cy: float) -> Element | None:
        for elem in reversed(self.elements):
            if elem.hit_test(cx, cy):
                return elem
        return None

    def render_pil(
        self, scale: float = 1.0, thermal_preview: bool = False, *, offset: tuple[int, int] = (0, 0)
    ) -> Image.Image:
        """Render elements with rotation around each component center."""
        w = int(round(self.width * scale))
        h = int(round(self.height * scale))
        image = Image.new("L", (w, h), 255)
        for elem in self.elements:
            if offset != (0, 0):
                elem = copy.copy(elem)
                elem.x += offset[0]
                elem.y += offset[1]
            left, top, right, bottom = elem.bbox()
            if right < -4 or bottom < -4 or left > self.width + 4 or top > self.height + 4:
                continue
            if elem.rotation % 360 == 0 or isinstance(elem, ImageElement):
                elem.render(ImageDraw.Draw(image), image, scale=scale)
                continue
            layer, origin = self.render_element_layer(elem, scale)
            image.paste(layer.getchannel("L"), origin, layer.getchannel("A"))
        if thermal_preview:
            return image.point(lambda p: 0 if p < 180 else 255)
        return image

    @staticmethod
    def render_element_layer(elem: Element, scale: float) -> tuple[Image.Image, tuple[int, int]]:
        """Render a component independently of the paper, then rotate it about its center."""
        local = copy.copy(elem)
        padding = max(8, math.ceil(4 * scale))
        left = math.floor(elem.x * scale) - padding
        top = math.floor(elem.y * scale) - padding
        local.x = (elem.x * scale - left) / scale
        local.y = (elem.y * scale - top) / scale
        width = math.ceil((local.x + elem.w) * scale) + padding
        height = math.ceil((local.y + elem.h) * scale) + padding
        layer = Image.new("LA", (width, height))
        local.render(ImageDraw.Draw(layer), layer, scale=scale)
        if not elem.rotation or isinstance(elem, ImageElement):
            return layer, (left, top)

        rotated = layer.rotate(-elem.rotation, resample=Image.Resampling.NEAREST, expand=True)
        dx = (local.x + elem.w / 2) * scale - width / 2
        dy = (local.y + elem.h / 2) * scale - height / 2
        angle = math.radians(elem.rotation)
        left = round((elem.x + elem.w / 2) * scale - rotated.width / 2 - (dx * math.cos(angle) - dy * math.sin(angle)))
        top = round((elem.y + elem.h / 2) * scale - rotated.height / 2 - (dx * math.sin(angle) + dy * math.cos(angle)))
        return rotated, (left, top)

    def render_native_raster(self, *, offset: tuple[int, int] = (0, 0)) -> Image.Image:
        """Render at native (224 × 96) and rotate 90° to produce the (96 × 224) 1-bit printer raster."""
        # 1. Render exactly 224 × 96 in 8-bit grayscale
        native = self.render_pil(scale=1.0, thermal_preview=False, offset=offset)
        # 2. Strict 1-bit binarization (black=0, white=255)
        b1 = native.point(lambda p: 0 if p < 180 else 255)
        # 3. Rotate 90° clockwise into printer head coordinate orientation
        return b1.rotate(90, expand=True)

    TEMPLATE_KEYS = {
        "姓名贴": "name_tag", "食品保质期": "food_exp", "厨房收纳": "kitchen",
        "收纳整理": "storage", "警示提示": "warning", "极简文字": "minimal",
    }

    @classmethod
    def default_templates(cls) -> list[tuple[str, str]]:
        return [(key, name) for name, key in cls.TEMPLATE_KEYS.items()]

    def apply_template(self, name: str, sticker_dir: Path | None = None) -> None:
        """Apply a well-crafted label template inspired by the official Deli FunLabel app."""
        aliases = {
            "food_exp": "食品保质期",
            "food": "食品保质期",
            "name_tag": "姓名贴",
            "name": "姓名贴",
            "kitchen": "厨房收纳",
            "storage": "收纳整理",
            "warning": "警示提示",
            "minimal": "极简文字",
        }
        name = aliases.get(name, name)
        self.save_state()
        self.elements.clear()
        today = date.today()
        emoji1 = str(sticker_dir / "emoji_1.png") if sticker_dir and (sticker_dir / "emoji_1.png").exists() else None
        emoji2 = str(sticker_dir / "emoji_2.png") if sticker_dir and (sticker_dir / "emoji_2.png").exists() else None
        emoji10 = str(sticker_dir / "emoji_10.png") if sticker_dir and (sticker_dir / "emoji_10.png").exists() else None

        if name == "姓名贴":
            # Border frame
            self.elements.append(ShapeElement("rounded_rect", x=3, y=3, w=218, h=90, line_width=2, radius=8))
            # Cute emoji sticker on left
            if emoji1:
                self.elements.append(StickerElement(name="emoji_1", file_path=emoji1, x=12, y=24, size=48))
            else:
                self.elements.append(StickerElement(symbol="😊", x=12, y=24, size=48))
            # Main Name
            self.elements.append(TextElement("张小明", x=72, y=18, font_size=26, bold=True))
            # Class / Subtitle
            self.elements.append(TextElement("一年级二班 · 语文书", x=72, y=56, font_size=13, font_family="华文细黑"))

        elif name == "食品保质期":
            self.elements.append(ShapeElement("rounded_rect", x=3, y=3, w=218, h=90, line_width=2, radius=6))
            # Title badge
            self.elements.append(TextElement("自制点心", x=10, y=12, font_size=18, bold=True, invert=True))
            # Dates
            exp = today + timedelta(days=7)
            self.elements.append(TextElement(f"生产日期: {today.strftime('%Y-%m-%d')}", x=10, y=44, font_size=13))
            self.elements.append(TextElement(f"保质期至: {exp.strftime('%Y-%m-%d')}", x=10, y=66, font_size=13, bold=True))

        elif name == "厨房收纳":
            self.elements.append(ShapeElement("border_rect", x=3, y=3, w=218, h=90, line_width=2))
            if emoji10:
                self.elements.append(StickerElement(name="emoji_10", file_path=emoji10, x=12, y=22, size=52))
            else:
                self.elements.append(StickerElement(symbol="☕", x=12, y=22, size=50))
            self.elements.append(TextElement("意式浓缩咖啡豆", x=70, y=18, font_size=20, bold=True))
            self.elements.append(ShapeElement("divider_h", x=70, y=50, w=140, h=2, line_width=1))
            self.elements.append(TextElement("中深烘焙 / 密封阴凉保存", x=70, y=58, font_size=12, font_family="华文细黑"))

        elif name == "收纳整理":
            # Header dark band
            self.elements.append(ShapeElement("filled_rect", x=0, y=0, w=224, h=28))
            self.elements.append(TextElement("数码配件 · 常用线材", x=10, y=4, font_size=15, bold=True, invert=True))
            # Sub lines
            self.elements.append(TextElement("• Type-C 100W 快充线", x=12, y=34, font_size=13))
            self.elements.append(TextElement("• 闪电音频转接头 & 读卡器", x=12, y=58, font_size=13))
            self.elements.append(ShapeElement("border_rect", x=2, y=2, w=220, h=92, line_width=1))

        elif name == "警示提示":
            self.elements.append(ShapeElement("rounded_rect", x=2, y=2, w=220, h=92, line_width=3, radius=10))
            self.elements.append(StickerElement(symbol="⚠️", x=14, y=24, size=48))
            self.elements.append(TextElement("注意高温", x=72, y=16, font_size=26, bold=True))
            self.elements.append(TextElement("小心烫手 · 请勿触碰", x=72, y=54, font_size=15, font_family="华文细黑"))

        elif name == "极简文字":
            self.elements.append(TextElement("DELI Q1A", x=24, y=16, font_size=26, bold=True))
            self.elements.append(ShapeElement("divider_h", x=24, y=54, w=176, h=2, line_width=2))
            self.elements.append(TextElement("热敏标签打印机", x=24, y=62, font_size=14, font_family="华文细黑"))

        # Select the primary text element by default so user can immediately edit it
        primary_text = next((e for e in self.elements if isinstance(e, TextElement)), None)
        if primary_text:
            self.selected_id = primary_text.id
        elif self.elements:
            self.selected_id = self.elements[0].id
        else:
            self.selected_id = None
        self.notify_changed()
