"""Image ingest adapter: PNG, JPG, JPEG, WEBP normalization with EXIF & bomb protection."""
import os
from PIL import Image, ImageOps

from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
from .pages import Page, sha256_file
from .render import save_png


def ingest_image(
    img_path: str,
    source_name: str,
    source_type: str,
    out_dir: str,
    page_index: int,
    limits: Limits = DEFAULT_LIMITS,
) -> tuple[list[Page], list[str]]:
    notes: list[str] = []
    size = os.path.getsize(img_path)
    if size > limits.max_file_bytes:
        raise IngestError(f'Image "{source_name}" exceeds {limits.max_file_bytes // (1024 * 1024)} MB limit.')

    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
    try:
        try:
            im = Image.open(img_path)
            w, h = im.size
            if w <= 0 or h <= 0:
                raise IngestError(f'Image "{source_name}" has invalid dimensions ({w}x{h}).')
            if w * h > limits.max_image_pixels:
                raise SecurityError(
                    f'Image "{source_name}" ({w}x{h}) exceeds {limits.max_image_pixels // 1_000_000} MP safety limit.'
                )
            if getattr(im, 'is_animated', False) and getattr(im, 'n_frames', 1) > 1:
                im.seek(0)
                notes.append(f'{source_name}: animated image — used first frame only.')
            im.load()
        except Image.DecompressionBombError as e:
            raise SecurityError(f'Image "{source_name}" is a decompression bomb or too large: {e}') from e
        except SecurityError:
            raise
        except Exception as e:
            raise IngestError(f'Could not open image "{source_name}": {e}') from e

        im = ImageOps.exif_transpose(im)

        # Flatten transparency onto white background; convert CMYK / palette / grayscale to RGB
        has_alpha = (
            im.mode in ('RGBA', 'LA', 'PA')
            or (im.mode == 'P' and 'transparency' in im.info)
        )
        if has_alpha:
            rgba = im.convert('RGBA')
            bg = Image.new('RGB', rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        elif im.mode != 'RGB':
            im = im.convert('RGB')

        # Never upscale; downscale only if larger than max_image_side
        if max(im.size) > limits.max_image_side:
            im.thumbnail((limits.max_image_side, limits.max_image_side), Image.Resampling.LANCZOS)

        rel_img = f'normalized/{page_index:04d}.png'
        abs_img = os.path.join(out_dir, rel_img)
        save_png(im, abs_img)
        img_hash = sha256_file(abs_img)
    finally:
        Image.MAX_IMAGE_PIXELS = old_max

    page = Page(
        index=page_index,
        kind='image',
        source_file=source_name,
        source_type=source_type,
        source_ref='Image',
        sha256=img_hash,
        image_path=rel_img,
        text_path=None,
        text_src='none',
        native_is_full_image=True,
    )
    return [page], notes
