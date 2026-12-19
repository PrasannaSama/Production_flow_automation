r"""
make_images.py - FREE: builds 2 extra listing images per product from products.json

  <sku>_info.png   features + specifications image  (filled from the JSON, no invented facts)
  <sku>_room.png   panel shown on a room wall       (real panel image warped onto a room photo)

It then adds both files to the product's "images" list, so add_products.js uploads
   1) white-background main image   2) info image   3) room image

INSTALL:  pip install opencv-python-headless numpy pillow
RUN:      python make_images.py                      (uses products.json, images/, rooms/)
          python make_images.py --demo-room          (creates a demo room in rooms/ to test)

ROOMS: put room photos in  rooms/  with a matching  <name>.json  that marks the wall area, e.g.
   rooms/living1.jpg
   rooms/living1.json  ->  {"wall_quad": [[x1,y1],[x2,y2],[x3,y3],[x4,y4]],   # TL, TR, BR, BL corners of the wall
                            "wall_width_ft": 12,                               # real width of that wall
                            "mask": "living1_mask.png"}                        # optional: white = wall, black = sofa/TV etc.
   Use your OWN photos or free-licence ones (Pexels / Unsplash) - check the licence.
"""
import argparse, glob, json, os, re, textwrap
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import image_tools as imt

FONT_BOLD = ['C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf']
FONT_REG = ['C:/Windows/Fonts/arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']

def font(size, bold=False):
    """Load a TrueType font from known Windows/Linux paths, falling back to Pillow's default."""
    for p in (FONT_BOLD if bold else FONT_REG):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def trim_white(img, tol=245):
    """Crop white/transparent outer margins from a product photo; return unchanged if empty/all-white."""
    if img is None:
        return None
    if img.size[0] == 0 or img.size[1] == 0:
        return img.copy()
    has_alpha = img.mode in ('RGBA', 'LA', 'PA') or (img.mode == 'P' and 'transparency' in img.info)
    if has_alpha:
        rgba = img.convert('RGBA')
        alpha = np.array(rgba.getchannel('A'))
        rgb = np.array(rgba.convert('RGB'))
        # Only pixels that are both opaque enough and non-white count as foreground.
        mask = (alpha > 8) & (rgb < tol).any(axis=2)
    else:
        a = np.array(img.convert('RGB'))
        # Treat pixels with any channel below tol as non-white foreground content.
        mask = (a < tol).any(axis=2)
    ys, xs = np.where(mask)
    if not len(xs) or not len(ys):
        return img.copy()
    return img.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

# ---------------------------------------------------------------- placement suggestions
def placements(p):
    """Return suggested room placements, inferring sensible defaults from colour/title when omitted."""
    if p.get('placements'):
        return p['placements']
    c = (p.get('specs', {}).get('Colour', '') + ' ' + p.get('title', '')).lower()
    if any(k in c for k in ('black', 'charcoal', 'slate', 'dark', 'grey', 'gray')):
        return ['Living room TV wall', 'Home theatre / lounge', 'Office reception']
    if any(k in c for k in ('white', 'ivory', 'marble', 'beige', 'taupe', 'sage', 'green')):
        return ['Bedroom headboard wall', 'Entrance foyer', 'Dining accent wall']
    return ['Living room feature wall', 'TV unit back panel', 'Study / office wall']

def features(p):
    """Derive concise bullet-point features from explicit/AI features first, then verified product specs."""
    s = p.get('specs', {}) or {}
    f = []
    seen = set()

    def _add(item):
        text = str(item or '').strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            f.append(text)

    # Keep explicit AI-generated or user-entered features first so they are never crowded out.
    for item in p.get('features') or []:
        _add(item)

    st = s.get('Style')
    if st:
        _add(f'{st} design')
    try:
        # Convert mm dimensions to sq ft coverage and imperial width/length for buyer readability.
        w, l = float(s['Width(mm)']), float(s['Length(mm)'])
        _add(f'Covers {w * l / 92903:.0f} sq ft per panel')
        _add(f'{w / 25.4:.0f} in wide x {l / 304.8:.0f} ft long')
    except (KeyError, ValueError):
        if s.get('Size'):
            _add(f"Size: {s['Size']}")
    if s.get('Thickness(mm)'):
        _add(f"{s['Thickness(mm)']} mm thickness")
    if s.get('Material'):
        _add(f"Material: {s['Material']}")
    if s.get('Finish'):
        _add(f"{s['Finish']} finish")
    if s.get('Pattern'):
        _add(f"{s['Pattern']} pattern")
    if s.get('Colour'):
        _add(f"Colour: {s['Colour']}")
    if s.get('Pack Size'):
        _add(f"Pack size: {s['Pack Size']}")
    if len(f) < 3 and s.get('Model'):
        _add(f"Model: {s['Model']}")
    if len(f) < 3 and p.get('brand'):
        _add(f"Brand: {p['brand']}")
    return f[:7]

# ---------------------------------------------------------------- 1) features + specifications image
def infographic(p, product_img_path, out):
    """Render a 1000x1000 specification and key-features infographic image for a product."""
    S = 1000
    img = Image.new('RGB', (S, S), 'white')
    d = ImageDraw.Draw(img)
    NAVY, GOLD, GREY = (22, 30, 46), (201, 150, 28), (90, 95, 105)
    # Draw the top header banner and gold accent rule.
    d.rectangle([0, 0, S, 130], fill=NAVY)
    y = 22
    for line in textwrap.wrap(p['title'].split(' (')[0], 46)[:2]:
        d.text((40, y), line, font=font(34, True), fill='white'); y += 44
    d.rectangle([0, 130, S, 138], fill=GOLD)

    # Paste the trimmed product photo on the left side with a subtle border.
    if product_img_path and os.path.isfile(product_img_path):
        prod = trim_white(Image.open(product_img_path))
        prod.thumbnail((420, 640))
        img.paste(prod, (40, 170))
        d.rectangle([40 - 2, 170 - 2, 40 + prod.width + 1, 170 + prod.height + 1], outline=(220, 220, 220), width=2)

    # Build the right-hand specifications table from structured product specs.
    x0, y = 510, 168
    d.text((x0, y), 'SPECIFICATIONS', font=font(26, True), fill=GOLD); y += 40
    s = p.get('specs', {})
    rows = []
    if s.get('Model'): rows.append(('Model', s['Model']))
    try:
        rows.append(('Size', f"{float(s['Width(mm)'])/25.4:.0f} in x {float(s['Length(mm)'])/304.8:.0f} ft "
                             f"({s['Width(mm)']} x {s['Length(mm)']} mm)"))
    except (KeyError, ValueError):
        pass
    if s.get('Thickness(mm)'): rows.append(('Thickness', f"{s['Thickness(mm)']} mm"))
    if s.get('Colour'): rows.append(('Colour', s['Colour']))
    for k, v in s.items():
        if k not in ('Model', 'Width(mm)', 'Length(mm)', 'Thickness(mm)', 'Colour') and v:
            rows.append((k, v))
    # Render up to 7 spec rows with alternating light-grey striping.
    for i, (k, v) in enumerate(rows[:7]):
        if i % 2 == 0: d.rectangle([x0 - 10, y - 4, S - 30, y + 44], fill=(246, 247, 249))
        d.text((x0, y + 6), k, font=font(22, True), fill=NAVY)
        vv = textwrap.wrap(str(v), 24)[:2]
        for j, t in enumerate(vv):
            d.text((x0 + 150, y + 6 + j * 22 - (11 if len(vv) > 1 else 0) + (6 if len(vv) > 1 else 0)), t, font=font(21), fill=GREY)
        y += 52

    # Render bulleted key features below the specs table, wrapping long lines and staying above the footer strip.
    feats = features(p)[:5]
    if feats and y < 770:
        y += 18
        d.text((x0, y), 'KEY FEATURES', font=font(26, True), fill=GOLD); y += 40
        for f in feats:
            wrapped = textwrap.wrap(str(f), 34)[:2]
            needed = 28 * max(1, len(wrapped)) + 8
            if y + needed > 820:
                break
            d.ellipse([x0, y + 8, x0 + 12, y + 20], fill=GOLD)
            for line in wrapped:
                d.text((x0 + 26, y), line, font=font(22), fill=NAVY)
                y += 28
            y += 8

    # Draw the bottom "IDEAL FOR" strip and brand footer.
    d.rectangle([0, 830, S, 920], fill=(246, 247, 249))
    d.text((40, 842), 'IDEAL FOR', font=font(22, True), fill=GOLD)
    d.text((40, 874), '  |  '.join(placements(p)), font=font(24, True), fill=NAVY)
    d.rectangle([0, 920, S, S], fill=NAVY)
    d.text((40, 938), p.get('brand', p['title'].split()[0]), font=font(30, True), fill='white')
    d.text((40, 978), 'Image for illustration. Actual colour and grain may vary slightly.', font=font(15), fill=(190, 195, 205))
    img.save(out)

# ---------------------------------------------------------------- 2) product on a room wall
def wall_texture(product_img_path, wall_w_ft, wall_h_ft, px_per_ft=140):
    """The product image is ~12 in wide, so tile it side by side across the wall.
    The photo's own light gradient is removed and rows are mirrored so the repeats blend."""
    tile = trim_white(Image.open(product_img_path)).convert('RGB')
    w0, h0 = tile.size
    # use only a thin middle band: vertical strips look the same all the way up, and it avoids glare/shadow patches
    tile = tile.crop((int(w0 * 0.02), int(h0 * 0.44), int(w0 * 0.98), int(h0 * 0.56)))
    tw = px_per_ft                                   # one panel = 12 in = 1 ft wide
    th = int(tile.height * tw / tile.width)
    t = np.array(tile.resize((tw, th), Image.LANCZOS)).astype(np.float32)
    low = cv2.GaussianBlur(t, (0, 0), sigmaX=tw * 2, sigmaY=max(th * 0.35, 1))   # slow light change only
    t = np.clip(t / np.maximum(low, 1) * low.mean(axis=(0, 1)), 0, 255)
    t = t.astype(np.uint8)
    nx, ny = int(np.ceil(wall_w_ft)) + 1, int(np.ceil(wall_h_ft * px_per_ft / th)) + 1
    row = np.tile(t, (1, nx, 1))
    rows = [row if i % 2 == 0 else row[::-1] for i in range(ny)]   # mirror alternate rows
    tex = np.concatenate(rows, axis=0)
    return tex[:int(wall_h_ft * px_per_ft), :int(wall_w_ft * px_per_ft)]

def room_image(product_img_path, room_path, cfg, out):
    """Warp the tiled product texture onto a room's wall quad and blend with room lighting/occlusion."""
    room = cv2.cvtColor(cv2.imread(room_path), cv2.COLOR_BGR2RGB)
    H, W = room.shape[:2]
    quad = np.float32(cfg['wall_quad'])
    wft = cfg.get('wall_width_ft', 10)
    hft = cfg.get('wall_height_ft', wft * 0.62)
    tex = wall_texture(product_img_path, wft, hft)
    th, tw = tex.shape[:2]
    # Compute perspective transform from texture rectangle to the room's wall quad.
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [tw, 0], [tw, th], [0, th]]), quad)
    warped = cv2.warpPerspective(tex, M, (W, H), flags=cv2.INTER_AREA)
    mask = cv2.warpPerspective(np.full((th, tw), 255, np.uint8), M, (W, H))
    # Intersect with optional foreground mask so furniture (sofa, TV, plant) stays in front of the wall.
    if cfg.get('mask'):
        mp = os.path.join(os.path.dirname(room_path), cfg['mask'])
        m2 = cv2.resize(cv2.imread(mp, 0), (W, H))
        mask = cv2.bitwise_and(mask, m2)
    # keep the room's own light and shadow on the wall so it looks natural
    shade = cv2.GaussianBlur(cv2.cvtColor(room, cv2.COLOR_RGB2GRAY), (0, 0), 25).astype(np.float32)
    inside = mask > 0
    ref = np.median(shade[inside]) if inside.any() else 128
    gain = np.clip(shade / max(ref, 1), 0.75, 1.15)[..., None]
    lit = np.clip(warped.astype(np.float32) * gain, 0, 255)
    # Feather the mask edges slightly to avoid harsh cutout seams.
    a = (cv2.GaussianBlur(mask, (5, 5), 0).astype(np.float32) / 255.0)[..., None]
    comp = room.astype(np.float32) * (1 - a) + lit * a
    Image.fromarray(comp.astype(np.uint8)).save(out)

# ---------------------------------------------------------------- demo room (only for testing the pipeline)
def make_demo_room(folder='rooms'):
    """Generate a synthetic living-room image, occlusion mask, and wall-quad JSON for local testing."""
    os.makedirs(folder, exist_ok=True)
    W, H = 1600, 1000
    im = Image.new('RGB', (W, H), (232, 226, 216)); d = ImageDraw.Draw(im)
    for y in range(H):                                   # soft light gradient on the wall
        v = int(238 - 26 * (y / H)); d.line([(0, y), (W, y)], fill=(v, v - 5, v - 14))
    d.rectangle([0, 720, W, H], fill=(150, 112, 78))      # floor
    for x in range(0, W, 160): d.line([(x, 720), (x - 90, H)], fill=(128, 94, 64), width=3)
    d.rectangle([0, 712, W, 722], fill=(245, 245, 245))   # skirting
    d.rounded_rectangle([420, 560, 1180, 760], 30, fill=(70, 78, 92))     # sofa base
    d.rounded_rectangle([420, 470, 1180, 620], 40, fill=(82, 91, 108))    # sofa back
    d.rounded_rectangle([470, 600, 800, 700], 20, fill=(96, 106, 124))
    d.rounded_rectangle([800, 600, 1130, 700], 20, fill=(96, 106, 124))
    d.ellipse([1290, 650, 1370, 740], fill=(60, 120, 80)); d.rectangle([1322, 700, 1338, 770], fill=(90, 60, 40))
    d.rectangle([1285, 735, 1375, 790], fill=(220, 220, 220))             # plant pot
    im.save(os.path.join(folder, 'demo_living.png'))
    m = Image.new('L', (W, H), 0); md = ImageDraw.Draw(m)
    md.rectangle([140, 90, 1460, 712], fill=255)                          # wall area
    md.rounded_rectangle([420, 470, 1180, 760], 40, fill=0)               # sofa blocks the wall
    md.ellipse([1290, 650, 1370, 740], fill=0)
    m.save(os.path.join(folder, 'demo_living_mask.png'))
    with open(os.path.join(folder, 'demo_living.json'), 'w', encoding='utf8') as f:
        json.dump({'wall_quad': [[140, 90], [1460, 90], [1460, 712], [140, 712]], 'wall_width_ft': 11,
                   'wall_height_ft': 7.4, 'mask': 'demo_living_mask.png'}, f)


def _load_rooms(rooms_dir):
    """Load room photos paired with their JSON wall-quad configuration using context managers."""
    rooms = []
    for f in sorted(glob.glob(os.path.join(rooms_dir, '*.*'))):
        cfg_path = os.path.splitext(f)[0] + '.json'
        if f.lower().endswith(('.jpg', '.jpeg', '.png')) and 'mask' not in f.lower() and os.path.exists(cfg_path):
            with open(cfg_path, encoding='utf8') as cf:
                rooms.append((f, json.load(cf)))
    return rooms


def add_extra_images(products, base_dir, rooms_dir='rooms', info=True, room=True, only=None):
    """Adds <stem>_info.png and <stem>_room.png after each product's main image (used by the app)."""
    # Discover room photos that have a paired JSON config (excluding mask images).
    rooms = _load_rooms(rooms_dir) if room else []
    for n, p in enumerate(products):
        if only and p['sku'] != only or not p.get('include', True):
            continue
        # Strip previously generated _info/_room images so we always start from the real product photo.
        source_imgs = []
        for im in (p.get('images') or []):
            norm_im = str(im).replace('\\', '/')
            if not os.path.basename(norm_im).lower().endswith(('_info.png', '_room.png')):
                if os.path.isfile(os.path.join(base_dir, *norm_im.split('/'))) and norm_im not in source_imgs:
                    source_imgs.append(norm_im)
        active_rel = (p.get('active_image') or '').replace('\\', '/')
        if os.path.basename(active_rel).lower().endswith(('_info.png', '_room.png')):
            active_rel = ''
        main_img = None
        if active_rel:
            cand = os.path.join(base_dir, *active_rel.split('/'))
            if os.path.isfile(cand):
                main_img = cand
        if main_img is None and source_imgs:
            cand = os.path.join(base_dir, *source_imgs[0].split('/'))
            if os.path.isfile(cand):
                main_img = cand
        has_main = bool(main_img and os.path.isfile(main_img))
        if not has_main and not info:
            continue
        stem = os.path.splitext(os.path.basename(source_imgs[0]))[0] if (has_main and source_imgs) else imt.safe_sku(p['sku'])
        os.makedirs(os.path.join(base_dir, 'images'), exist_ok=True)
        outs = []
        if info:
            rel = f'images/{stem}_info.png'
            infographic(p, main_img if has_main else None, os.path.join(base_dir, rel)); outs.append(rel)
        if rooms and has_main:
            # Round-robin across available room templates for visual variety.
            rf, cfg = rooms[n % len(rooms)]
            rel = f'images/{stem}_room.png'
            room_image(main_img, rf, cfg, os.path.join(base_dir, rel)); outs.append(rel)
        p['images'] = list(dict.fromkeys(source_imgs + outs))
    return products

def main():
    """CLI entry point for generating infographic and room-preview images from products.json."""
    ap = argparse.ArgumentParser()
    ap.add_argument('--products', default='products.json')
    ap.add_argument('--rooms', default='rooms')
    ap.add_argument('--demo-room', action='store_true')
    ap.add_argument('--only', help='only this SKU')
    a = ap.parse_args()
    if a.demo_room: make_demo_room(a.rooms); print('demo room created in', a.rooms)

    base = os.path.dirname(os.path.abspath(a.products))
    with open(a.products, encoding='utf8') as pf:
        products = json.load(pf)
    add_extra_images(products, base, rooms_dir=a.rooms, info=True, room=True, only=a.only)
    with open(a.products, 'w', encoding='utf8') as pf:
        json.dump(products, pf, indent=2)

if __name__ == '__main__':
    main()
