import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageCms, PngImagePlugin
import requests
from urllib3.exceptions import ReadTimeoutError

from lesson_images import sanitize
from migrate_media import LIMIT, SourceError, download


def encode(image, fmt="PNG", **kwargs):
    out = io.BytesIO()
    image.save(out, fmt, **kwargs)
    return out.getvalue()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.get = self.enterContext(patch("migrate_media.requests.get"))
        self.response = self.get.return_value.__enter__.return_value
        self.response.status_code = 200
        self.response.headers = {}
        self.response.iter_content.return_value = [b"data"]

    def assert_code(self, code):
        with self.assertRaises(SourceError) as exc:
            download("https://hidden.invalid/private?token=secret")
        self.assertEqual(str(exc.exception), code)

    def test_http_statuses_and_redirect(self):
        for status in (401, 403, 404, 429):
            self.response.status_code = status
            self.assert_code(f"http-{status}")
        for status, code in [(502, "http-server-error"), (500, "http-server-error"),
                             (302, "http-redirect"), (307, "http-redirect"), (400, "http-other")]:
            self.response.status_code = status
            self.assert_code(code)
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])

    def test_network_errors(self):
        for failure, code in [(requests.Timeout("secret"), "network-timeout"),
                              (requests.ConnectionError("secret"), "network-connection"),
                              (requests.RequestException("secret"), "network-transfer")]:
            self.get.side_effect = failure
            self.assert_code(code)
        self.get.side_effect = None
        self.response.iter_content.side_effect = requests.ConnectionError(
            ReadTimeoutError(None, "secret", "hidden"))
        self.assert_code("network-timeout")

    def test_bounded_download(self):
        self.response.headers = {"Content-Length": str(LIMIT + 1)}
        self.assert_code("source-size-limit")
        self.response.iter_content.assert_not_called()
        self.response.headers = {}
        with patch("migrate_media.LIMIT", 3):
            self.assert_code("source-size-limit")


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGBA", (4, 3), (90, 80, 70, 30))
        self.image.putpixel((0, 0), (255, 0, 0, 255))

    def test_png_metadata_and_exif_orientation(self):
        tags = PngImagePlugin.PngInfo()
        for key in ("Comment", "XML:com.adobe.xmp", "Author"):
            tags.add_text(key, "secret")
        exif = Image.Exif()
        exif[274] = 6
        exif[315] = "secret"
        data = encode(self.image, pnginfo=tags, exif=exif)
        output, meta = sanitize(data, "hidden.png")
        self.assertEqual(set(meta["flags"]), {"metadata-exif", "metadata-xmp",
                                               "metadata-comment", "metadata-other"})
        self.assertNotIn(b"secret", output)
        with Image.open(io.BytesIO(output)) as clean:
            self.assertEqual(clean.size, (3, 4))
            self.assertEqual(clean.tobytes(), self.image.transpose(Image.Transpose.ROTATE_270).tobytes())
            self.assertFalse(clean.getexif())
            self.assertFalse(clean.info)
        self.assertEqual((output, meta), sanitize(data, "hidden.png"))

    def test_extension_mismatch_and_transparent_webp(self):
        data = encode(self.image, "WEBP", lossless=True, xmp=b"secret")
        output, meta = sanitize(data, "hidden.png")
        self.assertEqual(meta["format"], "WEBP")
        self.assertEqual(set(meta["flags"]), {"extension-mismatch", "metadata-xmp"})
        self.assertNotIn(b"secret", output)
        with Image.open(io.BytesIO(output)) as clean:
            self.assertEqual(clean.format, "WEBP")
            self.assertEqual(clean.tobytes(), self.image.tobytes())

    def test_jpeg_and_color_profile(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        data = encode(self.image.convert("RGB"), "JPEG", icc_profile=profile, comment=b"secret")
        output, meta = sanitize(data, "hidden.jpeg")
        self.assertEqual(set(meta["flags"]), {"metadata-comment", "metadata-other"})
        self.assertNotIn(b"secret", output)
        with Image.open(io.BytesIO(output)) as clean:
            self.assertEqual(clean.format, "JPEG")
            self.assertNotIn("icc_profile", clean.info)
            self.assertEqual(clean.size, self.image.size)

    def test_palette_transparency(self):
        image = Image.new("P", (2, 1))
        image.putpalette([255, 0, 0, 0, 255, 0])
        image.putpixel((1, 0), 1)
        output, _ = sanitize(encode(image, transparency=0), "hidden.png")
        with Image.open(io.BytesIO(output)) as clean:
            self.assertEqual(clean.getpixel((0, 0))[3], 0)
            self.assertEqual(clean.getpixel((1, 0))[3], 255)

    def test_refuse_invalid_or_animated_images(self):
        animated = encode(self.image, save_all=True, append_images=[Image.new("RGBA", (4, 3))])
        cases = [
            (b"", "empty-source"),
            (encode(self.image, "BMP"), "unsupported-format"),
            (encode(self.image)[:24], "image-decode-failed"),
            (encode(self.image.convert("RGB"), "JPEG")[:-20], "image-decode-failed"),
            (animated, "animated-or-multiframe"),
            (encode(self.image, icc_profile=b"secret"), "invalid-color-profile"),
        ]
        for data, code in cases:
            with self.subTest(code=code), self.assertRaisesRegex(SourceError, "^" + code + "$"):
                sanitize(data, "hidden.png")
        with patch("lesson_images.MAX_PIXELS", 11), self.assertRaisesRegex(SourceError, "excessive-dimensions"):
            sanitize(encode(self.image), "hidden.png")
