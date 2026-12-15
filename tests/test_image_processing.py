from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from labelprinter.canvas_model import ImageElement


class ImageProcessingTests(unittest.TestCase):
    def test_source_size_crop_ratio_and_legacy_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.png"
            Image.new("RGB", (80, 40), "white").save(path)
            elem = ImageElement(path, w=20, h=10)
            self.assertEqual(elem.source_size(), (80, 40))
            self.assertEqual(elem.crop, [0.0, 0.0, 1.0, 1.0])
            self.assertAlmostEqual(elem.crop_ratio(), 2.0)
            self.assertTrue(elem.lock_aspect)
            self.assertEqual(ImageElement.from_dict(elem.to_dict()).crop, elem.crop)

    def test_crop_is_applied_before_native_processing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "split.png"
            image = Image.new("L", (20, 10), 255)
            for x in range(10):
                for y in range(10):
                    image.putpixel((x, y), 0)
            image.save(path)
            elem = ImageElement(path, x=0, y=0, w=10, h=10, crop=[0.5, 0, 1, 1], threshold=128)
            target = Image.new("L", (10, 10), 255)
            elem.render(None, target)
            self.assertEqual(set(target.getdata()), {255})

    def test_transparent_pixels_composite_to_white(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alpha.png"
            image = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
            image.putpixel((4, 4), (0, 0, 0, 255))
            image.save(path)
            elem = ImageElement(path, x=0, y=0, w=8, h=8, threshold=128)
            target = Image.new("L", (8, 8), 255)
            elem.render(None, target)
            self.assertEqual(target.getpixel((0, 0)), 255)
            self.assertEqual(target.getpixel((4, 4)), 0)

    def test_text_rotation_renders_inside_canvas(self) -> None:
        from labelprinter.canvas_model import CanvasModel, TextElement
        model = CanvasModel(width=120, height=80)
        text = TextElement("A", x=20, y=20, font_size=24)
        text.rotation = 90
        model.add_element(text)
        rendered = model.render_pil()
        self.assertLess(min(rendered.getdata()), 255)
        self.assertEqual(text.to_dict()["rotation"], 90)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corners.png"
            source = Image.new("L", (8, 4), 255)
            source.putpixel((0, 0), 0)
            source.save(path)
            elem = ImageElement(path, x=0, y=0, w=4, h=8, rotation=90)
            rotated = elem._source_image()
            self.assertEqual(rotated.size, (4, 8))
            self.assertEqual(rotated.getpixel((3, 0)), 0)
            self.assertAlmostEqual(elem.crop_ratio(), 0.5)
            self.assertEqual(ImageElement.from_dict(elem.to_dict()).rotation, 90)
            elem.crop = [0, 0, 0.5, 1]
            self.assertEqual(elem._source_image().size, (4, 4))
            self.assertAlmostEqual(elem.crop_ratio(), 1)

    def test_exif_transpose_is_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oriented.jpg"
            image = Image.new("RGB", (4, 2), "white")
            image.putpixel((0, 0), (0, 0, 0))
            exif = image.getexif()
            exif[274] = 6  # rotate 90 degrees clockwise
            image.save(path, exif=exif)
            elem = ImageElement(path)
            self.assertEqual(elem.source_size(), (2, 4))

    def test_dither_accepts_bool_and_named_algorithms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gray.png"
            Image.new("L", (16, 16), 128).save(path)
            for algorithm in (False, True, "none", "floyd", "bayer"):
                elem = ImageElement(path, x=0, y=0, w=16, h=16, dither=algorithm)
                target = Image.new("L", (16, 16), 255)
                elem.render(None, target)
                expected = {0} if algorithm in (False, "none") else {0, 255}
                self.assertEqual(set(target.getdata()), expected, algorithm)

    def test_serialization_includes_crop_dither_and_lock_aspect(self) -> None:
        elem = ImageElement("image.png", crop=[0.1, 0.2, 0.8, 0.9], dither="bayer", lock_aspect=False)
        data = elem.to_dict()
        self.assertEqual(data["crop"], [0.1, 0.2, 0.8, 0.9])
        self.assertEqual(data["dither"], "bayer")
        self.assertFalse(data["lock_aspect"])
        restored = ImageElement.from_dict(data)
        self.assertEqual(restored.crop, elem.crop)
        self.assertEqual(restored.dither, "bayer")
        self.assertFalse(restored.lock_aspect)

    def test_preview_uses_nearest_scaling_after_native_processing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edge.png"
            source = Image.new("L", (8, 8), 128)
            source.save(path)
            elem = ImageElement(path, x=0, y=0, w=8, h=8, dither="floyd")
            native = Image.new("L", (8, 8), 255)
            elem.render(None, native)
            target = Image.new("L", (32, 32), 255)
            elem.render(None, target, scale=4)
            self.assertEqual(set(native.getdata()), {0, 255})
            self.assertEqual(target.tobytes(), native.resize((32, 32), Image.Resampling.NEAREST).tobytes())


if __name__ == "__main__":
    unittest.main()
