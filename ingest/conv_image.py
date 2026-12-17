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
    """Validate, orient, and normalize a standalone image into a single RGB PNG Page.

    Exists to enforce file-size and pixel-bomb limits, apply EXIF orientation,
    flatten transparency onto white, and cap dimensions for downstream OCR/vision.
    """
    notes: list[str] = []
    # Check raw file size on disk before opening to reject oversized uploads immediately
    size = os.path.getsize(img_path)
    if size > limits.max_file_bytes:
        raise IngestError(f'Image "{source_name}" exceeds {limits.max_file_bytes // (1024 * 1024)} MB limit.')

    # Temporarily override Pillow's global pixel limit so decompression bombs are caught per-policy
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
    try:
        try:
            # Open header lazily first so we can inspect dimensions before decoding pixel buffers
            im = Image.open(img_path)
            w, h = im.size
            if w <= 0 or h <= 0:
                # Guard against malformed headers reporting zero or negative dimensions
                raise IngestError(f'Image "{source_name}" has invalid dimensions ({w}x{h}).')
            if w * h > limits.max_image_pixels:
                # Enforce pixel-count cap explicitly in case Pillow's warning/error threshold differs
                raise SecurityError(
                    f'Image "{source_name}" ({w}x{h}) exceeds {limits.max_image_pixels // 1_000_000} MP safety limit.'
                )
            # For animated images (e.g., animated WEBP), keep only frame 0 and record a user note
            if getattr(im, 'is_animated', False) and getattr(im, 'n_frames', 1) > 1:
                im.seek(0)
                notes.append(f'{source_name}: animated image — used first frame only.')
            # Force full pixel decoding inside the try block so corrupt streams/bombs fail here
            im.load()
        except Image.DecompressionBombError as e:
            raise SecurityError(f'Image "{source_name}" is a decompression bomb or too large: {e}') from e
        except SecurityError:
            # Preserve SecurityError directly instead of wrapping it as a generic IngestError
            raise
        except Exception as e:
            raise IngestError(f'Could not open image "{source_name}": {e}') from e

        # Rotate/flip pixels according to EXIF orientation tag so text appears upright
        im = ImageOps.exif_transpose(im)

        # Flatten transparency onto white background; convert CMYK / palette / grayscale to RGB
        has_alpha = (
            im.mode in ('RGBA', 'LA', 'PA')
            or (im.mode == 'P' and 'transparency' in im.info)
        )
        if has_alpha:
            # Composite alpha channel over solid white so transparent areas don't turn black
            rgba = im.convert('RGBA')
            bg = Image.new('RGB', rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        elif im.mode != 'RGB':
            # Normalize remaining modes (L, CMYK, P without alpha, etc.) to 3-channel RGB
            im = im.convert('RGB')

        # Never upscale; downscale only if larger than max_image_side
        if max(im.size) > limits.max_image_side:
            # Use Lanczos resampling to preserve sharp text and fine product details when shrinking
            im.thumbnail((limits.max_image_side, limits.max_image_side), Image.Resampling.LANCZOS)

        # Save the normalized PNG under out_dir/normalized/ using zero-padded page indexing
        rel_img = f'normalized/{page_index:04d}.png'
        abs_img = os.path.join(out_dir, rel_img)
        save_png(im, abs_img)
        # Hash the normalized output file so downstream caching/dedup reflects the exact rendered image
        img_hash = sha256_file(abs_img)
    finally:
        # Restore Pillow's global pixel limit so other callers aren't affected
        Image.MAX_IMAGE_PIXELS = old_max

    # Construct the single-page descriptor; native_is_full_image signals no extra text extraction is needed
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
