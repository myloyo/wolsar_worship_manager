from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PROFILE_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PROFILE_IMAGE_PIXELS = 30_000_000
PROFILE_IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")


def resize_profile_image(content: bytes, kind: str) -> bytes:
    try:
        with Image.open(BytesIO(content), formats=PROFILE_IMAGE_FORMATS) as source:
            if source.width * source.height > MAX_PROFILE_IMAGE_PIXELS:
                raise ValueError("Размер изображения превышает 30 мегапикселей")
            if getattr(source, "is_animated", False):
                raise ValueError("Выберите статичное изображение")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((480, 480) if kind == "avatar" else (1600, 900))
            colors = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
            with BytesIO() as output:
                image.convert(colors).save(output, "WEBP", quality=86)
                return output.getvalue()
    except Image.DecompressionBombError as error:
        raise ValueError("Размер изображения превышает 30 мегапикселей") from error
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError("Выберите корректное изображение JPEG, PNG или WebP") from error
