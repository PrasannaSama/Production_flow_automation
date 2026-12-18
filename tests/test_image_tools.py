import json
import os

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image

import image_tools as imt
import pdf_to_products as ptp
import smart_reader
import make_images
import uploader


def solid_image(size=(400, 300), color=(255, 255, 255)):
    return Image.fromarray(np.full((size[1], size[0], 3), color, dtype=np.uint8), 'RGB')


def test_validate_crop_rejects_invalid_and_tiny_crops():
    image = solid_image()
    assert imt.validate_crop(image, (10, 10, 10, 100)) is None
    assert imt.validate_crop(image, (0, 0, 5, 5)) is None
    assert imt.validate_crop(image, (20, 20, 200, 180)) == (20, 20, 200, 180)


def test_manual_crop_coordinates_preserve_aspect_and_content():
    image = solid_image((500, 300), (220, 20, 30))
    box = imt.validate_crop(image, (50, 30, 450, 270))
    crop = image.crop(box)
    assert crop.size == (400, 240)


def test_generic_contour_detection_and_whole_page_fallback():
    image = solid_image((600, 400), (245, 245, 245))
    arr = np.array(image)
    cv2.rectangle(arr, (170, 80), (430, 320), (35, 80, 160), -1)
    product = Image.fromarray(arr, 'RGB')
    box = imt.generic_contour_crop(product)
    assert box is not None
    assert imt.validate_crop(product, box) is not None
    assert imt.generic_contour_crop(solid_image()) is None


def test_embedded_pdf_image_extraction(tmp_path):
    pdf_path = str(tmp_path / 'embedded.pdf')
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    page.insert_text((40, 50), 'SKU-1')
    image_bytes = __import__('fixtures').png_bytes(__import__('fixtures').product_picture((30, 120, 200)))
    page.insert_image(fitz.Rect(150, 150, 420, 520), stream=image_bytes)
    doc.save(pdf_path)
    doc.close()

    doc = fitz.open(pdf_path)
    page = doc[0]
    raster = ptp._raster(page)
    extracted, method = ptp.extract_product_picture(doc, page, raster, 'SKU-1')
    assert extracted is not None
    assert method == 'embedded_pdf_image'
    doc.close()


def test_ai_bounding_box_and_whole_page_smart_reader_fallback(tmp_path):
    image = solid_image((500, 400), (240, 240, 240))
    job = type('Job', (), {})()
    job.pages = []
    job.out_dir = str(tmp_path)
    ai_box = (50, 40, 450, 360)
    pic, method = smart_reader._extract_picture(None, None, image, ai_box)
    assert pic.size == (400, 320)
    assert method == 'ai_bounding_box'
    pic, method = smart_reader._extract_picture(None, None, image, (5, 5, 6, 6))
    assert pic.size == image.size
    assert method == 'whole_page'


def test_background_removal_is_rgba_and_failed_removal_returns_none():
    image = solid_image((300, 240), (248, 248, 248))
    arr = np.array(image)
    cv2.rectangle(arr, (70, 40), (230, 200), (30, 80, 150), -1)
    result = imt.remove_background(Image.fromarray(arr, 'RGB'))
    assert result is not None
    assert result.mode == 'RGBA'
    alpha = np.array(result.getchannel('A'))
    assert alpha.min() >= 0
    assert alpha.max() == 255

    failed = imt.remove_background(Image.new('RGB', (10, 10), (255, 255, 255)))
    assert failed is None


def test_original_preservation_restore_and_sku_association(tmp_path):
    base = str(tmp_path)
    os.makedirs(os.path.join(base, 'images'), exist_ok=True)
    original = os.path.join(base, 'images', 'SKU-1.png')
    solid_image((200, 100), (100, 150, 200)).save(original)
    product = {
        'sku': 'SKU-1',
        'title': 'Test Product',
        'images': ['images/SKU-1.png'],
    }
    active = imt.ensure_original(base, product)
    assert active == original
    assert os.path.isfile(product['original_image'].replace('/', os.sep) if False else os.path.join(base, *product['original_image'].split('/')))

    before = open(os.path.join(base, *product['original_image'].split('/')), 'rb').read()
    edited = imt.edited_image_path(base, product)
    Image.open(original).crop((20, 10, 180, 90)).save(edited)
    imt.set_active_image(base, product, edited)
    assert product['active_image'].startswith('images/edited/')
    assert open(os.path.join(base, *product['original_image'].split('/')), 'rb').read() == before

    assert imt.restore_original(base, product)
    assert product['active_image'] == product['original_image']
    assert product['images'][0] == product['original_image']


def test_corrupt_source_image_is_not_loaded(tmp_path):
    base = str(tmp_path)
    os.makedirs(os.path.join(base, 'images'), exist_ok=True)
    corrupt = os.path.join(base, 'images', 'BAD.png')
    with open(corrupt, 'wb') as handle:
        handle.write(b'')

    product = {'sku': 'BAD', 'title': 'Bad Image', 'images': ['images/BAD.png']}
    assert imt.valid_image_path(corrupt) is False
    assert imt.ensure_original(base, product) is None
    assert imt.active_image_path(base, product) is None


def test_existing_image_generation_uses_active_image(tmp_path):
    base = str(tmp_path)
    os.makedirs(os.path.join(base, 'images'), exist_ok=True)
    original = os.path.join(base, 'images', 'SKU-2.png')
    solid_image((200, 100), (100, 150, 200)).save(original)
    product = {'sku': 'SKU-2', 'title': 'Test Product', 'images': ['images/SKU-2.png'],
               'include': True, 'specs': {}, 'features': [], 'description': 'Test'}
    imt.ensure_original(base, product)
    edited = imt.edited_image_path(base, product)
    solid_image((150, 100), (220, 20, 20)).save(edited)
    imt.set_active_image(base, product, edited)

    products = make_images.add_extra_images([product], base, rooms_dir=str(tmp_path / 'missing'), info=False, room=False)
    assert products[0]['active_image'] == 'images/edited/' + os.path.basename(edited)
    assert imt.active_image_path(base, products[0]) == edited


def test_add_extra_images_does_not_nest_info_image_on_repeat(tmp_path):
    import make_images
    p = {
        'sku': 'PLANKS-JRG30-1',
        'title': 'PLANKS Moulding07 JRG30-1',
        'specs': {'Model': 'JRG30-1'},
        'images': [],
        'active_image': None,
        'include': True,
    }
    make_images.add_extra_images([p], str(tmp_path), info=True, room=False)
    make_images.add_extra_images([p], str(tmp_path), info=True, room=False)
    assert p['images'] == ['images/PLANKS-JRG30-1_info.png']
    assert not (tmp_path / 'images' / 'PLANKS-JRG30-1_info_info.png').exists()


def test_make_images_features_prioritizes_explicit_and_falls_back_to_specs(tmp_path):
    p_explicit = {
        'sku': 'SKU-1',
        'title': 'Acme Panel',
        'brand': 'Acme',
        'specs': {'Style': 'Gold Line', 'Width(mm)': '305', 'Length(mm)': '3048', 'Thickness(mm)': '10'},
        'features': ['Water-resistant surface', 'Easy click-lock edge'],
    }
    feats = make_images.features(p_explicit)
    assert feats[:2] == ['Water-resistant surface', 'Easy click-lock edge']

    p_specs_only = {
        'sku': 'SKU-2',
        'title': 'PLANKS Moulding07 JRG30-1',
        'brand': 'PLANKS',
        'specs': {'Model': 'JRG30-1', 'Material': 'WPC', 'Colour': 'Teak'},
        'features': [],
    }
    fallback_feats = make_images.features(p_specs_only)
    assert 'Material: WPC' in fallback_feats
    assert 'Colour: Teak' in fallback_feats
    out_png = str(tmp_path / 'SKU-2_info.png')
    make_images.infographic(p_specs_only, None, out_png)
    assert os.path.isfile(out_png)
