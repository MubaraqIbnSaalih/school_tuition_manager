import io
import warnings

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError


def portrait_bytes(file):
    if not file or not 0 < file.size <= 6 * 1024 * 1024:
        raise ValidationError("Choose a JPEG, PNG or WebP image up to 6 MB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(file, formats=("JPEG", "PNG", "WEBP")) as source:
                width, height = source.size
                if width * height > 16_000_000 or min(width, height) < 100:
                    raise ValidationError("Choose an image at least 100 pixels on each side and up to 16 megapixels.")
                if getattr(source, "is_animated", False):
                    raise ValidationError("Use a single still photograph.")
                source.draft("RGB", (720, 960))
                image = ImageOps.exif_transpose(source)
                image = ImageOps.fit(image, (360, 480), Image.Resampling.LANCZOS)
                # Re-encode a fresh canvas without the filename, location or EXIF.
                canvas = Image.new("RGB", image.size, "white")
                rgba = image.convert("RGBA")
                canvas.paste(rgba, mask=rgba.getchannel("A"))
                buf = io.BytesIO()
                canvas.save(buf, "JPEG", quality=84, optimize=True)
                return buf.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValidationError("This file could not be read. Use a still JPEG, PNG or WebP photo.") from exc
