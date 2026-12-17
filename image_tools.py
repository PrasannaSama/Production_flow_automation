"""Local image processing utilities for cropping, background removal, and path management."""

import hashlib
import os
import re

import cv2
import numpy as np
from PIL import Image


def validate_crop(img, box, min_fraction=0.01):
    """Ensure a bounding box is well-formed, clamped to image bounds, and large enough to be a product."""
    if img is None or box is None:
        return None
    try:
        # Coerce coordinates to integers and clamp them inside the image dimensions.
        x0, y0, x1, y1 = (int(v) for v in box)
        W, H = img.size
        x0, x1 = max(0, min(W, x0)), max(0, min(W, x1))
        y0, y1 = max(0, min(H, y0)), max(0, min(H, y1))
    except (TypeError, ValueError):
        return None
    # Reject degenerate boxes with zero or negative width/height.
    if x1 <= x0 or y1 <= y0:
        return None
    # Reject tiny regions that are likely noise or stray specks.
    if ((x1 - x0) * (y1 - y0)) / float(W * H) < min_fraction:
        return None
    # Enforce a minimum pixel size so thumbnails remain usable.
    if (x1 - x0) < 24 or (y1 - y0) < 24:
        return None
    return x0, y0, x1, y1


def generic_contour_crop(img):
    """Find a plausible product-sized foreground region without relying on an AI model."""
    try:
        # Convert to grayscale and blur slightly to suppress high-frequency texture noise.
        rgb = np.array(img.convert('RGB'))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        H, W = gray.shape
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        # Invert Otsu thresholding so dark/colored foreground objects on light backgrounds become white.
        _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        # Close small gaps inside the product silhouette so it forms a single contour.
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            box = validate_crop(img, (x, y, x + w, y + h), min_fraction=0.015)
            if not box:
                continue
            area = w * h
            # Exclude contours touching the outer page margin (often borders or headers).
            border_margin = 0.015 * min(W, H)
            if x < border_margin or y < border_margin or x + w > W - border_margin or y + h > H - border_margin:
                continue
            # Filter out extreme aspect ratios typical of decorative lines or dividers.
            aspect = w / float(h)
            if aspect < 0.15 or aspect > 8:
                continue
            fill = cv2.contourArea(contour) / float(area)
            # Prefer compact, substantial objects away from borders and reject long text-like lines.
            if fill < 0.12:
                continue
            candidates.append((area * fill, box))
        if not candidates:
            return None
        # Pick the candidate with the largest filled area as the primary product.
        _, box = max(candidates, key=lambda item: item[0])
        return validate_crop(img, box)
    except Exception:
        return None


def remove_background(img):
    """Remove a white/off-white background locally, preserving transparency."""
    try:
        rgb = np.array(img.convert('RGB'))
        H, W = rgb.shape[:2]
        if H < 16 or W < 16:
            return None

        # Fast threshold path for clean, light backgrounds.
        minimum = rgb.min(axis=2)
        near_white = (
            (rgb[:, :, 0] >= 235)
            & (rgb[:, :, 1] >= 235)
            & (rgb[:, :, 2] >= 235)
            & (minimum >= 225)
        )
        # Sample the outer 5% border strips to check if the background is predominantly white.
        border = np.concatenate([
            near_white[:max(2, H // 20), :].ravel(),
            near_white[-max(2, H // 20):, :].ravel(),
            near_white[:, :max(2, W // 20)].ravel(),
            near_white[:, -max(2, W // 20):].ravel(),
        ])
        if len(border) and float(border.mean()) > 0.65:
            # Invert near-white mask to create an alpha channel, rejecting empty results.
            mask = (near_white == 0).astype(np.uint8) * 255
            count = cv2.countNonZero(mask)
            if count < H * W * 0.03:
                return None
            rgba = np.dstack([rgb, mask])
            return Image.fromarray(rgba, 'RGBA')

        # GrabCut is slower and more robust for uneven backgrounds.
        mask = np.zeros((H, W), np.uint8)
        bgd = np.zeros((1, 65), np.float64)
        fgd = np.zeros((1, 65), np.float64)
        # Seed GrabCut with an inset rectangle assuming the subject sits away from the edges.
        rect = (max(1, int(W * 0.03)), max(1, int(H * 0.03)),
                max(2, int(W * 0.94)), max(2, int(H * 0.94)))
        cv2.grabCut(rgb, mask, rect, bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        fg_mask = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
        # Abort if GrabCut leaves less than 3% foreground, which indicates segmentation failure.
        if cv2.countNonZero(fg_mask) < H * W * 0.03:
            return None
        rgba = np.dstack([rgb, fg_mask])
        return Image.fromarray(rgba, 'RGBA')
    except Exception:
        return None


def trim_transparency(img):
    """Crop excess transparent padding around an RGBA foreground."""
    if img.mode != 'RGBA':
        return img
    alpha = np.array(img.getchannel('A'))
    # Ignore near-zero alpha noise when locating the tight bounding box.
    ys, xs = np.where(alpha > 8)
    if not len(xs):
        return img
    return img.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))


def safe_sku(stem):
    """Sanitize a SKU or filename stem into an alphanumeric-and-hyphen identifier."""
    return re.sub(r'[^A-Za-z0-9]+', '-', str(stem)).strip('-') or 'PRODUCT'


def ensure_original(base_dir, product):
    """Create an immutable original copy and initialize active image fields."""
    images = product.get('images') or []
    if not images:
        return None
    # Normalize path separators so relative paths work across Windows and POSIX.
    root_rel = images[0].replace('\\', '/')
    root_abs = os.path.join(base_dir, *root_rel.split('/'))
    if not os.path.isfile(root_abs):
        return None
    # Preserve an untouched backup under images/originals/ before any edits occur.
    originals_dir = os.path.join(base_dir, 'images', 'originals')
    os.makedirs(originals_dir, exist_ok=True)
    filename = os.path.basename(root_rel)
    original_abs = os.path.join(originals_dir, filename)
    if not os.path.exists(original_abs):
        with Image.open(root_abs) as im:
            im.save(original_abs)
    original_rel = 'images/originals/' + filename
    # Backfill original_image if missing or pointing to a deleted file.
    product.setdefault('original_image', original_rel)
    if not product.get('original_image') or not os.path.isfile(os.path.join(base_dir, *str(product['original_image']).split('/'))):
        product['original_image'] = original_rel
    product.setdefault('active_image', root_rel)
    if not product.get('active_image'):
        product['active_image'] = root_rel
    return os.path.join(base_dir, *str(product['active_image']).split('/'))


def original_image_path(base_dir, product):
    """Return the absolute path to the preserved original image for a product."""
    ensure_original(base_dir, product)
    rel = product.get('original_image')
    return os.path.join(base_dir, *rel.split('/')) if rel else None


def active_image_path(base_dir, product):
    """Return the absolute path to the currently active image (falling back to images[0])."""
    ensure_original(base_dir, product)
    rel = product.get('active_image') or ((product.get('images') or [None])[0])
    return os.path.join(base_dir, *rel.split('/')) if rel else None


def edited_image_path(base_dir, product, suffix='edited'):
    """Build a deterministic output path under images/edited/ for a processed image."""
    os.makedirs(os.path.join(base_dir, 'images', 'edited'), exist_ok=True)
    sku = safe_sku(product.get('sku') or 'PRODUCT')
    original = os.path.basename(original_image_path(base_dir, product) or 'product.png')
    stem = os.path.splitext(original)[0]
    # Append a short hash of the SKU to prevent filename collisions across variants.
    short = hashlib.sha1(sku.encode('utf-8')).hexdigest()[:8]
    return os.path.join(base_dir, 'images', 'edited', f'{stem}_{suffix}_{short}.png')


def set_active_image(base_dir, product, path):
    """Update both active_image and images[0] to point to the newly selected image."""
    rel = os.path.relpath(path, base_dir).replace('\\', '/')
    product['active_image'] = rel
    if product.get('images'):
        product['images'][0] = rel
    else:
        product['images'] = [rel]


def restore_original(base_dir, product):
    """Revert the product's active image back to its preserved original copy."""
    original = original_image_path(base_dir, product)
    if not original or not os.path.isfile(original):
        return False
    set_active_image(base_dir, product, original)
    return True
