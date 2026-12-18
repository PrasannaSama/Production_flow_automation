import hashlib
import os
import re

import cv2
import numpy as np
from PIL import Image


def validate_crop(img, box, min_fraction=0.01):
    if img is None or box is None:
        return None
    try:
        x0, y0, x1, y1 = (int(v) for v in box)
        W, H = img.size
        x0, x1 = max(0, min(W, x0)), max(0, min(W, x1))
        y0, y1 = max(0, min(H, y0)), max(0, min(H, y1))
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    if ((x1 - x0) * (y1 - y0)) / float(W * H) < min_fraction:
        return None
    if (x1 - x0) < 24 or (y1 - y0) < 24:
        return None
    return x0, y0, x1, y1


def generic_contour_crop(img):
    """Find a plausible product-sized foreground region without relying on an AI model."""
    try:
        rgb = np.array(img.convert('RGB'))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        H, W = gray.shape
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            box = validate_crop(img, (x, y, x + w, y + h), min_fraction=0.015)
            if not box:
                continue
            area = w * h
            border_margin = 0.015 * min(W, H)
            if x < border_margin or y < border_margin or x + w > W - border_margin or y + h > H - border_margin:
                continue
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
        border = np.concatenate([
            near_white[:max(2, H // 20), :].ravel(),
            near_white[-max(2, H // 20):, :].ravel(),
            near_white[:, :max(2, W // 20)].ravel(),
            near_white[:, -max(2, W // 20):].ravel(),
        ])
        if len(border) and float(border.mean()) > 0.65:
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
        rect = (max(1, int(W * 0.03)), max(1, int(H * 0.03)),
                max(2, int(W * 0.94)), max(2, int(H * 0.94)))
        cv2.grabCut(rgb, mask, rect, bgd, fgd, 3, cv2.GC_INIT_WITH_RECT)
        fg_mask = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
        if cv2.countNonZero(fg_mask) < H * W * 0.03:
            return None
        rgba = np.dstack([rgb, fg_mask])
        return Image.fromarray(rgba, 'RGBA')
    except Exception:
        return None


def trim_transparency(img):
    if img.mode != 'RGBA':
        return img
    alpha = np.array(img.getchannel('A'))
    ys, xs = np.where(alpha > 8)
    if not len(xs):
        return img
    return img.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))


def safe_sku(stem):
    return re.sub(r'[^A-Za-z0-9]+', '-', str(stem)).strip('-') or 'PRODUCT'


def valid_image_path(path):
    if not path or not os.path.isfile(path):
        return False
    try:
        with Image.open(path) as im:
            im.load()
        return True
    except (OSError, SyntaxError, ValueError):
        return False


def ensure_original(base_dir, product):
    """Create an immutable original copy and initialize active image fields."""
    images = product.get('images') or []
    if not images:
        return None
    root_rel = images[0].replace('\\', '/')
    root_abs = os.path.join(base_dir, *root_rel.split('/'))
    originals_dir = os.path.join(base_dir, 'images', 'originals')
    os.makedirs(originals_dir, exist_ok=True)
    filename = os.path.basename(root_rel)
    original_abs = os.path.join(originals_dir, filename)
    original_rel = 'images/originals/' + filename

    source_abs = root_abs if valid_image_path(root_abs) else None
    existing_original = os.path.join(base_dir, *str(product.get('original_image') or original_rel).split('/'))
    if not source_abs and valid_image_path(existing_original):
        source_abs = existing_original

    if not source_abs:
        product.pop('active_image', None)
        return None

    if not valid_image_path(original_abs):
        try:
            with Image.open(source_abs) as im:
                im.convert('RGBA').save(original_abs)
        except (OSError, SyntaxError, ValueError):
            return None

    product['original_image'] = original_rel

    active_rel = product.get('active_image')
    active_abs = os.path.join(base_dir, *str(active_rel).split('/')) if active_rel else None
    if not active_rel or not valid_image_path(active_abs):
        product['active_image'] = root_rel if valid_image_path(root_abs) else original_rel
        active_abs = os.path.join(base_dir, *str(product['active_image']).split('/'))

    return active_abs if valid_image_path(active_abs) else None


def original_image_path(base_dir, product):
    ensure_original(base_dir, product)
    rel = product.get('original_image')
    return os.path.join(base_dir, *rel.split('/')) if rel else None


def active_image_path(base_dir, product):
    ensure_original(base_dir, product)
    rel = product.get('active_image') or ((product.get('images') or [None])[0])
    path = os.path.join(base_dir, *rel.split('/')) if rel else None
    return path if valid_image_path(path) else None


def edited_image_path(base_dir, product, suffix='edited'):
    os.makedirs(os.path.join(base_dir, 'images', 'edited'), exist_ok=True)
    sku = safe_sku(product.get('sku') or 'PRODUCT')
    original = os.path.basename(original_image_path(base_dir, product) or 'product.png')
    stem = os.path.splitext(original)[0]
    short = hashlib.sha1(sku.encode('utf-8')).hexdigest()[:8]
    return os.path.join(base_dir, 'images', 'edited', f'{stem}_{suffix}_{short}.png')


def set_active_image(base_dir, product, path):
    rel = os.path.relpath(path, base_dir).replace('\\', '/')
    product['active_image'] = rel
    if product.get('images'):
        product['images'][0] = rel
    else:
        product['images'] = [rel]


def restore_original(base_dir, product):
    original = original_image_path(base_dir, product)
    if not original or not os.path.isfile(original):
        return False
    set_active_image(base_dir, product, original)
    return True


def delete_product_image(base_dir, product, image_path, all_products=None):
    """Remove an image from a product's image list and update active/original references."""
    if not image_path:
        return False
    if os.path.isabs(image_path):
        rel = os.path.relpath(image_path, base_dir).replace('\\', '/')
    else:
        rel = image_path.replace('\\', '/')

    images = [im.replace('\\', '/') for im in (product.get('images') or [])]
    if rel not in images and product.get('active_image', '').replace('\\', '/') != rel:
        return False

    new_images = [im for im in images if im != rel]
    product['images'] = new_images

    if product.get('active_image', '').replace('\\', '/') == rel:
        if new_images:
            product['active_image'] = new_images[0]
        else:
            product.pop('active_image', None)

    if not new_images or product.get('original_image', '').replace('\\', '/') == rel:
        product.pop('original_image', None)
        if new_images:
            ensure_original(base_dir, product)

    # Remove unreferenced file inside base_dir safely
    if base_dir:
        abs_base = os.path.abspath(base_dir)
        abs_target = os.path.abspath(os.path.join(base_dir, *rel.split('/')))
        if abs_target.startswith(abs_base + os.sep) and os.path.isfile(abs_target):
            still_used = False
            for p in (all_products or []):
                p_imgs = [im.replace('\\', '/') for im in (p.get('images') or [])]
                if rel in p_imgs or p.get('active_image', '').replace('\\', '/') == rel:
                    still_used = True
                    break
            if not still_used:
                try:
                    os.remove(abs_target)
                except OSError:
                    pass
    return True
