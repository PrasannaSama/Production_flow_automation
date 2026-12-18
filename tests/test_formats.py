"""Format conversion tests for images, Excel (XLSX/XLS), CSV, DOCX, PPTX, ZIP, and multi-file ingest."""
import io
import os
import subprocess
import zipfile

from docx import Document as DocxDocument
from docx.shared import Inches
import openpyxl
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches as PptInches
import pytest

import fixtures
import ingest
from ingest import IngestError, Limits, SecurityError
from ingest import conv_office
import smart_reader


def _draw_text_image(text: str, size=(800, 600), mode='RGB', bg=(245, 245, 245)):
    im = Image.new('RGB', size, bg)
    d = ImageDraw.Draw(im)
    d.rectangle([100, 160, 500, 480], fill=(180, 70, 50))
    d.text((60, 40), text, fill=(0, 0, 0))
    if mode != 'RGB':
        return im.convert(mode)
    return im


def test_images_png_jpg_exif_cmyk_webp_and_resize(tmp_path):
    work = str(tmp_path / 'work')

    # 1. Transparent PNG -> RGB on white
    rgba = _draw_text_image('KS2311', mode='RGBA', bg=(255, 255, 255))
    rgba_px = rgba.load()
    rgba_px[0, 0] = (0, 0, 0, 0)
    p_png = str(tmp_path / 'alpha.png')
    rgba.save(p_png, 'PNG')

    # 2. JPEG with EXIF orientation 6 (90 CW rotated stored, 300x500 -> becomes 500x300)
    im_rot = Image.new('RGB', (300, 500), (20, 120, 200))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: Rotate 90 CW
    p_jpg = str(tmp_path / 'rotated.jpg')
    im_rot.save(p_jpg, 'JPEG', exif=exif.tobytes())

    # 3. CMYK JPEG -> RGB
    cmyk = Image.new('CMYK', (400, 300), (10, 50, 80, 0))
    p_cmyk = str(tmp_path / 'cmyk.jpeg')
    cmyk.save(p_cmyk, 'JPEG')

    # 4. Animated WEBP (2 frames) -> uses frame 0 with note
    f1 = Image.new('RGB', (400, 300), (200, 30, 30))
    f2 = Image.new('RGB', (400, 300), (30, 200, 30))
    p_webp = str(tmp_path / 'anim.webp')
    f1.save(p_webp, 'WEBP', save_all=True, append_images=[f2], duration=100)

    # 5. Oversized PNG -> scaled down to <= max_image_side
    big = Image.new('RGB', (4200, 2100), (100, 100, 100))
    p_big = str(tmp_path / 'big.png')
    big.save(p_big, 'PNG')

    job = ingest.build_job([
        ingest.FileInput(name='1_alpha.png', path=p_png),
        ingest.FileInput(name='2_rotated.jpg', path=p_jpg),
        ingest.FileInput(name='3_cmyk.jpeg', path=p_cmyk),
        ingest.FileInput(name='4_anim.webp', path=p_webp),
        ingest.FileInput(name='5_big.png', path=p_big),
    ], work)

    assert len(job.pages) == 5
    assert any('animated image' in n for n in job.notes)

    with Image.open(os.path.join(job.out_dir, job.pages[0].image_path)) as i0:
        assert i0.mode == 'RGB'
        assert i0.getpixel((0, 0)) == (255, 255, 255)
    with Image.open(os.path.join(job.out_dir, job.pages[1].image_path)) as i1:
        assert i1.size == (500, 300)  # transposed from 300x500
    with Image.open(os.path.join(job.out_dir, job.pages[2].image_path)) as i2:
        assert i2.mode == 'RGB'
    with Image.open(os.path.join(job.out_dir, job.pages[3].image_path)) as i3:
        assert i3.getpixel((10, 10))[0] > 150  # red frame 0
    with Image.open(os.path.join(job.out_dir, job.pages[4].image_path)) as i4:
        assert max(i4.size) == 3000

    # Standalone single product photo without box_2d falls back to full normalized image
    def single_photo_ask(img, prompt):
        return '{"page_type":"product","products":[{"code":"KS2311","name":"Panel","box_2d":null,"price":null}]}'

    prods, _ = smart_reader.read_pages(job, provider='openai', brand='Acme', pages=[1], ask=single_photo_ask)
    assert len(prods) == 1
    assert prods[0]['images'] == ['images/KS2311.png']
    assert os.path.exists(os.path.join(job.out_dir, 'images/KS2311.png'))


def test_xlsx_multisheet_pagination_wide_columns_and_embedded_image(tmp_path):
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = 'Rates'
    # 10 columns (exceeds 8 -> splits into 2 column chunks with col 0 repeated) + 45 rows (>40 -> 2 row pages per chunk)
    headers = ['Code', 'Name', 'Price', 'Size', 'Colour', 'Finish', 'Pack', 'Unit', 'Note1', 'Note2']
    ws1.append(headers)
    for r in range(1, 46):
        ws1.append([f'ROW-{r:03d}', f'Panel {r}', 100 + r, '12x10', 'Walnut', 'Matte', '10 pcs', 'Pieces', f'A{r}', f'B{r}'])

    ws2 = wb.create_sheet('Photos')
    ws2.append(['Code', 'Price', 'Photo'])
    ws2.append(['KS2311', 1250, ''])
    pic_path = str(tmp_path / 'pic.png')
    fixtures.product_picture().save(pic_path)
    from openpyxl.drawing.image import Image as XlImage
    ws2.add_image(XlImage(pic_path), 'C2')

    xlsx_path = str(tmp_path / 'catalog.xlsx')
    wb.save(xlsx_path)

    job = ingest.build_job([ingest.FileInput(name='catalog.xlsx', path=xlsx_path)], str(tmp_path / 'work'))
    # Sheet 1: 2 row batches x 2 column chunks = 4 pages; Sheet 2: 1 page -> 5 pages total
    assert len(job.pages) == 5
    assert "Sheet 'Rates' rows 2-41 cols A..H" in job.pages[0].source_ref
    assert "Sheet 'Rates' rows 42-46 cols A..H" in job.pages[1].source_ref
    assert "Sheet 'Rates' rows 2-41 cols A..J" in job.pages[2].source_ref
    assert "Sheet 'Photos'" in job.pages[4].source_ref

    # Verify extracted text keeps header and row order
    txt0 = open(os.path.join(job.out_dir, job.pages[0].text_path), encoding='utf8').read()
    assert 'ROW-001' in txt0 and 'ROW-040' in txt0 and 'ROW-041' not in txt0
    txt2 = open(os.path.join(job.out_dir, job.pages[2].text_path), encoding='utf8').read()
    assert 'Code: ROW-001' in txt2 and 'Note2: B1' in txt2

    prods, _ = smart_reader.read_pages(job, provider='openai', brand='Acme', pages=[5], ask=fixtures.fake_ask())
    assert [p['specs']['Model'] for p in prods] == ['KS2311']
    assert prods[0]['price'] == 1250.0


def test_csv_encodings_delimiters_and_pagination(tmp_path):
    # 1. cp1252 + semicolon delimiter + 50 rows
    p1 = str(tmp_path / 'semi_cp1252.csv')
    lines = ['Code;Name;Price;Notes'] + [f'ROW-{i:03d};Café Panel {i};{500 + i};Matte' for i in range(1, 51)]
    with open(p1, 'wb') as f:
        f.write('\n'.join(lines).encode('cp1252'))

    # 2. UTF-16LE with BOM + tab delimiter
    p2 = str(tmp_path / 'tab_utf16.csv')
    with open(p2, 'wb') as f:
        f.write('Code\tName\tPrice\nKS2311\tFluted Panel\t1250\n'.encode('utf-16'))

    job = ingest.build_job([
        ingest.FileInput(name='1_semi.csv', path=p1),
        ingest.FileInput(name='2_tab.csv', path=p2),
    ], str(tmp_path / 'work'))

    assert len(job.pages) == 3  # 2 pages for 50 rows + 1 page for 1 row
    t0 = open(os.path.join(job.out_dir, job.pages[0].text_path), encoding='utf8').read()
    t2 = open(os.path.join(job.out_dir, job.pages[2].text_path), encoding='utf8').read()
    assert 'Café Panel 1' in t0 and 'ROW-040' in t0
    assert 'KS2311' in t2 and '1250' in t2


def _make_minimal_biff8_xls(path: str):
    """Build a valid minimal BIFF8 .xls (OLE2 compound file) using PowerShell/Excel or a clean minimal writer?"""
    pass


def test_xls_via_xlrd(tmp_path, monkeypatch):
    # Verify XLS routing and xlrd integration by mocking xlrd.open_workbook with a realistic Sheet/Cell stub
    import xlrd
    from ingest import conv_table

    class FakeCell:
        def __init__(self, ctype, value):
            self.ctype = ctype
            self.value = value

    class FakeSheet:
        name = 'Sheet1'
        nrows = 2
        ncols = 3
        _data = [
            [FakeCell(xlrd.XL_CELL_TEXT, 'Code'), FakeCell(xlrd.XL_CELL_TEXT, 'Date'), FakeCell(xlrd.XL_CELL_TEXT, 'Price')],
            [FakeCell(xlrd.XL_CELL_TEXT, 'KS2311'), FakeCell(xlrd.XL_CELL_DATE, 45658.0), FakeCell(xlrd.XL_CELL_NUMBER, 1250.0)],
        ]

        def cell(self, r, c):
            return self._data[r][c]

    class FakeBook:
        nsheets = 1
        datemode = 0

        def sheet_by_index(self, i):
            return FakeSheet()

        def unload_sheet(self, i):
            pass

        def release_resources(self):
            pass

    monkeypatch.setattr(xlrd, 'open_workbook', lambda *a, **kw: FakeBook())
    xls_path = str(tmp_path / 'legacy.xls')
    with open(xls_path, 'wb') as f:
        f.write(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 512)

    job = ingest.build_job([ingest.FileInput(name='legacy.xls', path=xls_path)], str(tmp_path / 'work'))
    assert len(job.pages) == 1
    txt = open(os.path.join(job.out_dir, job.pages[0].text_path), encoding='utf8').read()
    assert 'KS2311' in txt and '1250' in txt and '2025-01-01' in txt


def test_docx_and_pptx_fallback_and_legacy_doc_error(tmp_path, monkeypatch):
    monkeypatch.setattr(conv_office, 'find_soffice', lambda: None)

    # DOCX with heading, paragraph, image, table
    doc = DocxDocument()
    doc.add_heading('Acme Panel Catalogue', level=1)
    doc.add_paragraph('Model KS2311 MRP 1250')
    pic_p = str(tmp_path / 'p.png')
    fixtures.product_picture().save(pic_p)
    doc.add_picture(pic_p, width=Inches(2.0))
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = 'Code'
    tbl.cell(0, 1).text = 'Price'
    tbl.cell(1, 0).text = 'GL-3007'
    tbl.cell(1, 1).text = '950'
    docx_path = str(tmp_path / 'cat.docx')
    doc.save(docx_path)

    # PPTX with 2 slides (picture + table + text)
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    tb = s1.shapes.add_textbox(PptInches(1), PptInches(0.5), PptInches(6), PptInches(1))
    tb.text_frame.text = 'SKU-101 Wall Panel'
    s1.shapes.add_picture(pic_p, PptInches(1), PptInches(2), width=PptInches(3))
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    tshape = s2.shapes.add_table(2, 2, PptInches(1), PptInches(1), PptInches(5), PptInches(1.5)).table
    tshape.cell(0, 0).text = 'Code'; tshape.cell(0, 1).text = 'Price'
    tshape.cell(1, 0).text = 'SKU-102'; tshape.cell(1, 1).text = '780'
    pptx_path = str(tmp_path / 'slides.pptx')
    prs.save(pptx_path)

    job = ingest.build_job(
        [ingest.FileInput(name='cat.docx', path=docx_path), ingest.FileInput(name='slides.pptx', path=pptx_path)],
        str(tmp_path / 'work'),
        enable_office_com=False,
    )
    assert len(job.pages) == 3  # 1 docx page + 2 slides
    assert job.pages[0].source_type == 'docx'
    assert job.pages[1].source_type == 'pptx'
    assert job.pages[2].source_ref == 'Slide 2 of 2'

    prods, _ = smart_reader.read_pages(job, provider='openai', brand='Acme', ask=fixtures.fake_ask())
    codes = [p['specs']['Model'] for p in prods]
    assert 'KS2311' in codes and 'GL-3007' in codes and 'SKU-101' in codes and 'SKU-102' in codes

    # Legacy .doc without LibreOffice or MS Office COM -> clear error
    doc_legacy = str(tmp_path / 'old.doc')
    with open(doc_legacy, 'wb') as f:
        f.write(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 128)
    with pytest.raises(IngestError, match='LibreOffice or Microsoft Office'):
        ingest.build_job([ingest.FileInput(name='old.doc', path=doc_legacy)], str(tmp_path / 'work2'), enable_office_com=False)


def test_zip_natural_order_skips_unsupported_and_nested_depth1(tmp_path):
    # Inner zip (depth 1) containing page10.png and page2.png
    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, 'w') as zf:
        zf.writestr('page10.png', fixtures.png_bytes(_draw_text_image('ROW-010')))
        zf.writestr('page2.png', fixtures.png_bytes(_draw_text_image('ROW-002')))

    outer_zip = str(tmp_path / 'bundle.zip')
    with zipfile.ZipFile(outer_zip, 'w') as zf:
        zf.writestr('01_list.csv', 'Code,Price\nKS2311,1250\n')
        zf.writestr('02_inner.zip', inner_buf.getvalue())
        zf.writestr('readme.txt', 'ignore me')

    job = ingest.build_job([ingest.FileInput(name='bundle.zip', path=outer_zip)], str(tmp_path / 'work'))
    assert len(job.pages) == 3
    # Natural sort inside inner.zip puts page2.png before page10.png
    assert job.pages[0].source_file.endswith('01_list.csv')
    assert job.pages[1].source_file.endswith('page2.png')
    assert job.pages[2].source_file.endswith('page10.png')
    assert any('readme.txt' in n for n in job.notes)


def test_page_budget_limit(tmp_path):
    p = str(tmp_path / 'many.csv')
    with open(p, 'w', encoding='utf8') as f:
        f.write('Code,Price\n')
        for i in range(120):
            f.write(f'ROW-{i:03d},{i}\n')
    limits = Limits(max_pages=2, table_rows_per_page=40)
    with pytest.raises(IngestError, match='page budget'):
        ingest.build_job([ingest.FileInput(name='many.csv', path=p)], str(tmp_path / 'work'), limits=limits)


def test_corrupt_and_encrypted_pdf_raise_ingest_error(tmp_path):
    import pymupdf as fitz
    corrupt = str(tmp_path / 'corrupt.pdf')
    with open(corrupt, 'wb') as f:
        f.write(b'%PDF-1.4\nnot-a-valid-pdf-body')
    with pytest.raises(IngestError):
        ingest.build_job([ingest.FileInput(name='corrupt.pdf', path=corrupt)], str(tmp_path / 'w1'))

    enc_pdf = str(tmp_path / 'encrypted.pdf')
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), 'Secret')
    doc.save(enc_pdf, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw='pw', owner_pw='owner')
    doc.close()
    with pytest.raises(IngestError, match='Encrypted'):
        ingest.build_job([ingest.FileInput(name='encrypted.pdf', path=enc_pdf)], str(tmp_path / 'w2'))
