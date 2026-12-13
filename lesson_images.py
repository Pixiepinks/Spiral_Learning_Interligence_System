"""Validate and rebuild legacy lesson images from decoded pixels only."""
import hashlib
import io
import warnings

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from migrate_media import LIMIT, SourceError

EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MAX_PIXELS = 16_000_000
PIPELINE = "pixels-v1"


def metadata_flags(image):
    # Never return arbitrary tag names or values. Container defaults such as
    # JPEG JFIF and WebP duration are not evidence of embedded personal data.
    flags = set()
    for name in image.info:
        key = name.lower()
        if "exif" in key:
            flags.add("metadata-exif")
        elif "xmp" in key:
            flags.add("metadata-xmp")
        elif key in ("comment", "comments", "description"):
            flags.add("metadata-comment")
        elif key not in {"jfif", "jfif_version", "jfif_unit", "jfif_density", "transparency",
                         "duration", "timestamp", "loop", "background", "progressive", "progression"}:
            flags.add("metadata-other")
    for tag, payload in getattr(image, "applist", ()):
        if tag == "APP1" and payload.startswith(b"http://ns.adobe.com/x"):
            flags.add("metadata-xmp")
        elif tag == "COM":
            flags.add("metadata-comment")
        elif tag not in {"APP0", "APP1", "COM"}:
            flags.add("metadata-other")
    return flags


def pixels(image):
    oriented = ImageOps.exif_transpose(image)
    alpha = "A" in oriented.getbands() or "transparency" in oriented.info
    if oriented.mode.startswith("I;16"):
        # Pillow's default I;16 -> RGB clips all samples above 255 to white.
        oriented = oriented.convert("I").point(lambda x: x / 257).convert("L")
    result = oriented.convert("RGBA" if alpha else "RGB")
    profile = image.info.get("icc_profile")
    if profile:
        try:
            src = oriented if oriented.mode in ("CMYK", "L") else result.convert("RGB")
            rgb = ImageCms.profileToProfile(src, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                            ImageCms.createProfile("sRGB"), outputMode="RGB")
            if alpha:
                rgb.putalpha(result.getchannel("A"))
            result = rgb
        except (ImageCms.PyCMSError, OSError, ValueError) as exc:
            raise SourceError("invalid-color-profile") from exc
    result.info.clear()
    return result


def sanitize(data, path):
    if len(data) > LIMIT:
        raise SourceError("source-size-limit")
    if not data:
        raise SourceError("empty-source")
    # Limit decoder selection. Detect animated GIFs without accepting GIF as output.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            return _sanitize(data, path)
    except SourceError:
        raise
    except Image.DecompressionBombError as exc:
        raise SourceError("excessive-dimensions") from exc
    except UnidentifiedImageError as exc:
        if data.startswith((b"\x89PNG", b"\xff\xd8", b"GIF")) or data[8:12] == b"WEBP":
            raise SourceError("image-decode-failed") from exc
        raise SourceError("unsupported-format") from exc
    except (OSError, SyntaxError, ValueError, OverflowError, EOFError) as exc:
        raise SourceError("image-decode-failed") from exc


def _sanitize(data, path):
    with Image.open(io.BytesIO(data), formats=(*EXTENSIONS, "GIF")) as image:
        fmt = image.format
        if image.width * image.height > MAX_PIXELS:
            raise SourceError("excessive-dimensions")
        if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
            raise SourceError("animated-or-multiframe")
        if fmt not in EXTENSIONS:
            raise SourceError("unsupported-format")
        if fmt == "PNG":
            # load() alone may accept damaged PNG chunks.
            with Image.open(io.BytesIO(data), formats=("PNG",)) as check:
                check.verify()
        image.load()
        flags = metadata_flags(image)
        suffix = path.rsplit(".", 1)[-1].lower()
        if suffix != EXTENSIONS[fmt] and not (fmt == "JPEG" and suffix == "jpeg"):
            flags.add("extension-mismatch")
        clean = pixels(image)

    options = {"JPEG": {"quality": 98, "subsampling": 0},
               "WEBP": {"lossless": True, "exact": True}, "PNG": {}}
    buffer = io.BytesIO()
    try:
        clean.save(buffer, format=fmt, **options[fmt])
        output = buffer.getvalue()
        with Image.open(io.BytesIO(output), formats=(fmt,)) as check:
            check.load()
            if check.size != clean.size or metadata_flags(check):
                raise SourceError("sanitization-failed")
    except (OSError, ValueError) as exc:
        raise SourceError("sanitization-failed") from exc
    return output, dict(pipeline=PIPELINE, format=fmt, width=clean.width, height=clean.height,
                        size=len(output), source_size=len(data), flags=sorted(flags),
                        source_sha256=hashlib.sha256(data).hexdigest(),
                        destination_sha256=hashlib.sha256(output).hexdigest())
