import io
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from PIL import Image, ImageOps

from command_centre.declutter import Declutter, DeclutterError
from command_centre.declutter_studio import studio_photo
from instagram_agent.openai_client import AIError

FIELDS = {
    "title": "Blue trainers",
    "category": "Shoes",
    "brand": "Example",
    "size": "UK 6",
    "colour": "Blue",
    "condition": "Good",
    "flaws": "Scuff on left toe",
    "listing_price": "22",
    "minimum_price": "14.50",
}


def photo(*, transparent=False, colour="blue"):
    image = Image.new("RGBA" if transparent else "RGB", (48, 42), (0, 0, 0, 0) if transparent else colour)
    image.paste("red", (16, 14, 32, 28))
    exif = Image.Exif()
    exif[0x010E] = "Private original metadata"
    with io.BytesIO() as out:
        image.save(out, "PNG" if transparent else "JPEG", exif=exif)
        return out.getvalue()


class DeclutterStudioTests(unittest.TestCase):
    def test_opaque_photo_replaces_textured_background_and_preserves_garment_colours(self):
        source = Image.new("RGB", (160, 120))
        for y in range(source.height):
            for x in range(source.width):
                shade = y // 2 + (x + y) % 7
                source.putpixel((x, y), (130 + shade, 111 + shade, 92 + shade))
        source.paste((28, 62, 114), (60, 25, 100, 95))
        source.paste((36, 83, 154), (43, 35, 117, 56))
        source.paste((235, 81, 95), (72, 57, 86, 70))

        result, cutout = studio_photo(source, None)

        self.assertTrue(cutout)
        self.assertEqual(result.size, source.size)
        self.assertGreater(result.getpixel((0, 0))[0], result.getpixel((0, 119))[0])
        self.assertGreater(result.getpixel((0, 0))[0], 240)
        self.assertGreater(result.getpixel((0, 119))[0], 230)
        self.assertLess(result.getpixel((80, 97))[0], result.getpixel((12, 97))[0] - 5)
        self.assertGreater(result.getpixel((80, 97))[0], 170)
        for box in ((62, 30, 97, 91), (47, 39, 111, 51)):
            self.assertEqual(result.crop(box).tobytes(), source.crop(box).tobytes())

    def test_opaque_pair_preserves_both_shoes_and_removes_background_between_them(self):
        source = Image.new("RGB", (160, 120), "#b19980")
        source.paste("#2a437a", (24, 45, 60, 75))
        source.paste("#344f94", (100, 45, 136, 75))
        source.putpixel((4, 4), (0, 0, 0))

        result, cutout = studio_photo(source, None)

        self.assertTrue(cutout)
        self.assertEqual(result.getpixel((42, 60)), (42, 67, 122))
        self.assertEqual(result.getpixel((118, 60)), (52, 79, 148))
        self.assertEqual(result.getpixel((80, 60)), result.getpixel((12, 60)))
        self.assertEqual(result.getpixel((4, 4)), result.getpixel((12, 4)))

    def test_opaque_pair_keeps_item_touching_one_edge(self):
        trousers, shoe = (42, 67, 122), (160, 35, 64)
        source = Image.new("RGB", (160, 120), "#b19980")
        source.paste(trousers, (15, 80, 75, 120))
        source.paste(shoe, (100, 35, 130, 65))

        result, cutout = studio_photo(source, None)

        self.assertTrue(cutout)
        colours = result.get_flattened_data()
        self.assertGreater(colours.count(trousers), 2000)
        self.assertGreaterEqual(colours.count(shoe), 26 * 26)
        self.assertGreater(result.getpixel((3, 3))[0], 240)

    def test_transparent_photo_uses_source_mask_and_keeps_shadow_behind_subject(self):
        source = Image.new("RGB", (80, 64), "#c13658")
        alpha = Image.new("L", source.size)
        alpha.paste(255, (24, 16, 56, 48))
        alpha.paste(0, (33, 25, 47, 38))

        result, cutout = studio_photo(source, alpha)

        self.assertTrue(cutout)
        self.assertEqual(result.getpixel((28, 23)), source.getpixel((28, 23)))
        self.assertGreater(result.getpixel((40, 30))[0], 225)
        self.assertLess(result.getpixel((40, 49))[0], result.getpixel((8, 49))[0] - 5)
        self.assertEqual(alpha.getpixel((40, 50)), 0)

    def test_source_alpha_need_not_reach_both_endpoints(self):
        source = Image.new("RGB", (80, 64), "red")
        for low, high in ((0, 254), (1, 255)):
            with self.subTest(low=low, high=high):
                alpha = Image.new("L", source.size, low)
                alpha.paste(high, (24, 16, 56, 48))

                result, cutout = studio_photo(source, alpha)

                self.assertTrue(cutout)
                self.assertLess(result.getpixel((result.width // 2, result.height // 2))[1], 2)
                self.assertGreater(result.getpixel((3, 3))[1], 225)

    def test_unsegmentable_photo_keeps_source_with_neutral_frame(self):
        for size in ((1, 1), (80, 64)):
            with self.subTest(size=size):
                source = Image.new("RGB", size, "#385380")
                result, cutout = studio_photo(source, None)
                expected = ImageOps.expand(source, border=max(1, round(max(size) * 0.035)), fill="#f2f0ec")
                self.assertFalse(cutout)
                self.assertEqual(result.size, expected.size)
                self.assertEqual(result.tobytes(), expected.tobytes())

    def test_empty_alpha_falls_back_without_revealing_hidden_pixels(self):
        source = Image.new("RGB", (40, 40), "red")
        result, cutout = studio_photo(source, Image.new("L", source.size))
        self.assertFalse(cutout)
        self.assertEqual(result.getextrema(), ((242, 242), (240, 240), (236, 236)))


class DeclutterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Declutter(self.root / "declutter.sqlite3", self.root / "media")
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)

    def intake(self, ai=None):
        return self.store.intake("  Toe scuff  ", photo(transparent=True), [photo()], ai, self.now)

    def change(self, action, item, **data):
        return self.store.change(action, {"id": item["id"], **data}, self.now)

    def test_photos_preserve_bytes_and_vision_uses_metadata_free_previews(self):
        ai = Mock()
        ai.chat_json.return_value = {**FIELDS, "listing_price": 22}
        item = self.intake(ai)
        self.assertEqual(item["note"], "Toe scuff")
        self.assertEqual(item["vision"], "suggested")
        self.assertEqual(item["draft"], {**FIELDS, "listing_price": "22.00"})
        self.assertNotIn("packs", item)
        main, flaw = photo(transparent=True), photo()
        self.assertEqual(self.store.photo(item["id"], "raw", 0), (main, "image/png"))
        self.assertEqual(self.store.photo(item["id"], "raw", 1), (flaw, "image/jpeg"))
        cleaned, mime = self.store.photo(item["id"], "clean", 0)
        self.assertEqual(mime, "image/jpeg")
        for data in [cleaned, *ai.chat_json.call_args.kwargs["images"]]:
            with Image.open(io.BytesIO(data)) as decoded:
                self.assertFalse(decoded.getexif())
        with Image.open(io.BytesIO(cleaned)) as image:
            self.assertGreater(image.getpixel((3, 3))[0], 225)
            self.assertGreater(image.getpixel((24, 21))[0], 225)
            self.assertLess(image.getpixel((24, 21))[1], 30)
        with self.assertRaisesRegex(DeclutterError, "not_found"):
            self.store.photo(item["id"], "clean", 1)

    def test_16_bit_grayscale_png_keeps_midtones_in_cleaned_and_vision_images(self):
        image = Image.new("I;16", (48, 32), 32768)
        image.paste(Image.new("I;16", (16, 32), 8192), (0, 0))
        image.paste(Image.new("I;16", (16, 32), 65535), (32, 0))
        with io.BytesIO() as out:
            image.save(out, "PNG")
            original = out.getvalue()
        ai = Mock()
        item = self.store.intake("", original, [], ai, self.now)
        self.assertEqual(self.store.photo(item["id"], "raw", 0), (original, "image/png"))
        cleaned, _ = self.store.photo(item["id"], "clean", 0)
        for data in (cleaned, ai.chat_json.call_args.kwargs["images"][0]):
            with Image.open(io.BytesIO(data)) as preview:
                for x, expected in ((8, 32), (24, 128), (40, 255)):
                    self.assertAlmostEqual(preview.getpixel((x, 16))[0], expected, delta=3)

    def test_empty_reads_and_bad_photos_leave_no_storage(self):
        self.assertEqual(self.store.items(), [])
        self.assertFalse(self.store.db.exists())
        for data, error in (
            (b"junk", "unsupported_photo"),
            (b"\xff\xd8\xff", "unreadable_photo"),
            (b"RIFF1234WEBP", "unreadable_photo"),
            (b"1234ftypheic", "heic_unsupported"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(DeclutterError, error):
                self.store.intake("", data, [], None, self.now)
        self.assertFalse(self.store.media.exists())

    def test_webp_main_and_flaws_are_served_without_reencoding_the_originals(self):
        with io.BytesIO() as out:
            Image.new("RGB", (48, 42), "blue").save(out, "WEBP")
            original = out.getvalue()
        item = self.store.intake("", original, [original], None, self.now)
        for index in (0, 1):
            self.assertEqual(self.store.photo(item["id"], "raw", index), (original, "image/webp"))
        cleaned, mime = self.store.photo(item["id"], "clean", 0)
        self.assertEqual(mime, "image/jpeg")
        with Image.open(io.BytesIO(cleaned)) as preview:
            self.assertGreater(preview.getpixel((24, 21))[2], 225)

    def test_mpo_uses_the_primary_frame_and_keeps_the_original(self):
        with io.BytesIO() as out:
            Image.new("RGB", (48, 42), "blue").save(
                out, "MPO", save_all=True, append_images=[Image.new("RGB", (48, 42), "red")]
            )
            original = out.getvalue()
        with Image.open(io.BytesIO(original)) as source:
            self.assertEqual(source.format, "MPO")
            self.assertEqual(source.n_frames, 2)
        ai = Mock()
        item = self.store.intake("", original, [], ai, self.now)
        self.assertEqual(self.store.photo(item["id"], "raw", 0), (original, "image/jpeg"))
        cleaned, _ = self.store.photo(item["id"], "clean", 0)
        for data in (cleaned, ai.chat_json.call_args.kwargs["images"][0]):
            with Image.open(io.BytesIO(data)) as preview:
                red, _, blue = preview.getpixel((24, 21))
                self.assertGreater(blue, 225)
                self.assertLess(red, 30)

    def test_manual_fallback_and_approval_require_current_complete_draft(self):
        ai = Mock()
        ai.chat_json.side_effect = AIError("provider failure")
        item = self.intake(ai)
        self.assertEqual(item["vision"], "unavailable")
        self.assertTrue(all(value == "" for value in item["draft"].values()))
        with self.assertRaisesRegex(DeclutterError, "draft_incomplete"):
            self.change("approve", item, revision=0)
        with self.assertRaisesRegex(DeclutterError, "minimum_above_listing"):
            self.change("save", item, revision=0, draft={**FIELDS, "minimum_price": "99"})
        item = self.change("save", item, revision=0, draft=FIELDS)
        with self.assertRaisesRegex(DeclutterError, "stale_draft"):
            self.change("approve", item, revision=0)
        with self.assertRaisesRegex(DeclutterError, "invalid_transition"):
            self.change("listed", item, platform="facebook")
        item = self.change("approve", item, revision=item["revision"])
        self.assertIn("Scuff on left toe", item["packs"]["vinted"])
        self.assertIn("Collection only.", item["packs"]["facebook"])
        self.assertNotIn("14.50", item["packs"]["facebook"])

    def test_symlinked_photo_is_not_served(self):
        item = self.intake()
        path = self.store.media / "items" / item["id"] / "clean.jpg"
        target = self.root / "unrelated"
        target.write_bytes(b"not a photo")
        path.unlink()
        path.symlink_to(target)
        with self.assertRaisesRegex(DeclutterError, "not_found"):
            self.store.photo(item["id"], "clean", 0)
