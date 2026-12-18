"""Office ingest adapter: DOC/DOCX/PPT/PPTX via LibreOffice -> MS Office COM -> pure-Python fallback."""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from .conv_pdf import ingest_pdf
from .limits import DEFAULT_LIMITS, IngestError, Limits
from .pages import Page, sha256_file
from .render import draw_page_header, load_font, save_png, wrap_text
from .safe_zip import check_ooxml_zip

_OFFICE_LOCK = threading.Lock()


def find_soffice() -> str | None:
    """Locate a LibreOffice (`soffice`) executable on PATH or standard Windows install paths.

    Exists so Office ingestion can prefer LibreOffice headless conversion when available.
    """
    # Check system PATH first (covers Linux, macOS, and custom Windows PATH setups)
    found = shutil.which('soffice') or shutil.which('libreoffice')
    if found:
        return found
    # Fall back to default Windows installation directories when PATH isn't configured
    for cand in (
        r'C:\Program Files\LibreOffice\program\soffice.exe',
        r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
    ):
        if os.path.exists(cand):
            return cand
    return None


def _convert_libreoffice(src_path: str, pdf_out_dir: str, limits: Limits) -> str:
    """Convert an Office document to PDF using LibreOffice in isolated headless mode.

    Exists to produce faithful page/slide layouts via LibreOffice without colliding
    with concurrent Office conversions or user desktop profiles.
    """
    soffice = find_soffice()
    if not soffice:
        raise RuntimeError('LibreOffice not installed')
    os.makedirs(pdf_out_dir, exist_ok=True)
    # Use a temporary user profile and process lock so parallel LibreOffice runs don't conflict
    with tempfile.TemporaryDirectory() as prof_dir, _OFFICE_LOCK:
        # Format the temp profile path as a file:// URI required by -env:UserInstallation
        prof_uri = 'file:///' + prof_dir.replace('\\', '/').lstrip('/')
        cmd = [
            soffice,
            f'-env:UserInstallation={prof_uri}',
            '--headless', '--norestore', '--nolockcheck', '--nofirststartwizard',
            '--convert-to', 'pdf',
            '--outdir', pdf_out_dir,
            os.path.abspath(src_path),
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            _, stderr = proc.communicate(timeout=limits.office_timeout)
        except subprocess.TimeoutExpired:
            # Kill stalled LibreOffice processes and drain pipes before raising
            proc.kill()
            proc.communicate()
            raise IngestError(f'LibreOffice timed out after {limits.office_timeout:.0f}s converting "{os.path.basename(src_path)}".')
        if proc.returncode != 0:
            raise RuntimeError(f'LibreOffice exit {proc.returncode}: {stderr.decode("utf-8", "ignore")[:200]}')

    # Look up the expected <stem>.pdf output, or fall back to any PDF created in pdf_out_dir
    stem = os.path.splitext(os.path.basename(src_path))[0]
    pdf_path = os.path.join(pdf_out_dir, f'{stem}.pdf')
    if not os.path.exists(pdf_path):
        pdfs = [f for f in os.listdir(pdf_out_dir) if f.lower().endswith('.pdf')]
        if not pdfs:
            raise RuntimeError('LibreOffice did not produce a PDF.')
        pdf_path = os.path.join(pdf_out_dir, pdfs[0])
    return pdf_path


_COM_WORKER_SCRIPT = r"""
import ctypes
import sys
import pythoncom
import win32com.client

src_path, kind, pdf_out, pid_file = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

def _write_pid(app):
    try:
        hwnd = getattr(app, 'Hwnd', None)
        if hwnd is None:
            hwnd = getattr(app, 'HWND', None)
        if hwnd:
            pid = ctypes.c_ulong(0)
            ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
            if pid.value:
                with open(pid_file, 'w', encoding='ascii') as f:
                    f.write(str(pid.value))
    except Exception:
        pass

pythoncom.CoInitialize()
app = None
doc = None
try:
    if kind in ('doc', 'docx'):
        app = win32com.client.DispatchEx('Word.Application')
        app.Visible = False
        app.DisplayAlerts = 0
        try:
            app.AutomationSecurity = 3
        except Exception:
            pass
        _write_pid(app)
        doc = app.Documents.Open(
            src_path,
            ConfirmConversions=False,
            ReadOnly=True,
            AddToRecentFiles=False,
            NoEncodingDialog=True,
            OpenAndRepair=False,
        )
        doc.ExportAsFixedFormat(pdf_out, 17)
    elif kind in ('ppt', 'pptx'):
        app = win32com.client.DispatchEx('PowerPoint.Application')
        try:
            app.AutomationSecurity = 3
        except Exception:
            pass
        _write_pid(app)
        doc = app.Presentations.Open(src_path, ReadOnly=True, Untitled=True, WithWindow=False)
        doc.SaveAs(pdf_out, 32)
    else:
        raise RuntimeError(f'Unsupported COM kind: {kind}')
finally:
    try:
        if doc is not None:
            doc.Close(SaveChanges=False) if kind in ('doc', 'docx') else doc.Close()
    except Exception:
        pass
    try:
        if app is not None:
            app.Quit()
    except Exception:
        pass
    pythoncom.CoUninitialize()
"""


def _terminate_pid(pid: int) -> None:
    """Force-terminate a hung Windows Office process by PID."""
    if sys.platform != 'win32' or pid <= 0:
        return
    try:
        import ctypes
        PROCESS_TERMINATE = 0x0001
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
        if handle:
            try:
                ctypes.windll.kernel32.TerminateProcess(handle, 1)
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def _convert_ms_office_com(src_path: str, kind: str, pdf_out_path: str, limits: Limits) -> str:
    """Convert an Office document to PDF via Windows Microsoft Office COM automation.

    Exists as a high-fidelity Windows fallback when LibreOffice is unavailable.
    """
    if sys.platform != 'win32':
        raise RuntimeError('MS Office COM only available on Windows')
    try:
        # Import pywin32 lazily so non-Windows or headless environments don't fail at import time
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401
    except ImportError as e:
        raise RuntimeError(f'pywin32 not installed: {e}') from e

    os.makedirs(os.path.dirname(os.path.abspath(pdf_out_path)), exist_ok=True)
    abs_src = os.path.abspath(src_path)
    abs_pdf = os.path.abspath(pdf_out_path)

    # Run COM automation in a killable subprocess under _OFFICE_LOCK so hung Office calls can be terminated
    with tempfile.TemporaryDirectory() as tmp_dir, _OFFICE_LOCK:
        pid_file = os.path.join(tmp_dir, 'office.pid')
        proc = subprocess.Popen(
            [sys.executable, '-c', _COM_WORKER_SCRIPT, abs_src, kind, abs_pdf, pid_file],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _, stderr = proc.communicate(timeout=limits.office_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            if os.path.exists(pid_file):
                try:
                    with open(pid_file, 'r', encoding='ascii') as f:
                        _terminate_pid(int(f.read().strip()))
                except Exception:
                    pass
            raise IngestError(
                f'MS Office COM timed out after {limits.office_timeout:.0f}s converting "{os.path.basename(src_path)}".'
            )
        if proc.returncode != 0:
            raise RuntimeError(
                f'MS Office COM failed (exit {proc.returncode}): {stderr.decode("utf-8", "ignore")[:200]}'
            )

    if not os.path.exists(abs_pdf):
        raise RuntimeError('Microsoft Office did not produce a PDF.')
    return abs_pdf


# --------------------------------------------------------------------------- Pure-Python DOCX fallback
def _extract_docx_images_from_xml(el, part, limits: Limits) -> list[Image.Image]:
    """Extract and RGB-normalize embedded DrawingML images referenced within an XML element.

    Exists so the pure-Python DOCX fallback can render inline pictures alongside text/tables.
    """
    imgs: list[Image.Image] = []
    r_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    a_ns = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    # Walk all DrawingML blip nodes to find embedded relationship IDs
    for blip in el.iter(f'{{{a_ns}}}blip'):
        rid = blip.attrib.get(f'{{{r_ns}}}embed')
        if not rid or rid not in part.related_parts:
            continue
        try:
            blob = part.related_parts[rid].blob
            # Guard Pillow against decompression bombs while decoding embedded media
            old_max = Image.MAX_IMAGE_PIXELS
            Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
            try:
                im = Image.open(io.BytesIO(blob))
                im.load()
                # Composite alpha onto white or convert non-RGB modes for consistent pasting
                if im.mode in ('RGBA', 'LA', 'PA'):
                    rgba = im.convert('RGBA')
                    bg = Image.new('RGB', rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                elif im.mode != 'RGB':
                    im = im.convert('RGB')
                imgs.append(im)
            finally:
                Image.MAX_IMAGE_PIXELS = old_max
        except Exception:
            # Skip individual corrupt/unsupported embedded images without failing the whole doc
            continue
    return imgs


def _render_docx_fallback(
    src_path: str,
    source_name: str,
    out_dir: str,
    start_index: int,
    limits: Limits,
    max_pages_budget: int | None = None,
) -> tuple[list[Page], list[str]]:
    """Render a DOCX file to paginated PNGs and extracted text using pure Python.

    Exists as a zero-dependency fallback when neither LibreOffice nor MS Office is available.
    """
    try:
        doc = DocxDocument(src_path)
    except Exception as e:
        raise IngestError(f'Could not open Word document "{source_name}": {e}') from e
    W, H = 1654, 2339  # A4 @ 200 DPI
    margin = 72
    avail_w = W - 2 * margin
    header_h = 76
    bottom_limit = H - 64

    f_h1 = load_font(34, bold=True)
    f_p = load_font(22, bold=False)
    f_tbl = load_font(19, bold=False)
    f_tbl_b = load_font(19, bold=True)

    pages: list[Page] = []
    budget = max_pages_budget if max_pages_budget is not None else limits.max_pages

    def new_canvas(pn: int):
        """Allocate a blank A4 RGB page canvas with its top banner header."""
        c = Image.new('RGB', (W, H), (255, 255, 255))
        d = ImageDraw.Draw(c)
        draw_page_header(d, W, source_name, f'Word document  ·  Page {pn}', header_h=header_h)
        return c, d, header_h + 28, []

    pn = 1
    canvas, draw, y, txt_lines = new_canvas(pn)

    def flush_page():
        """Persist the current rendered page PNG + text file and reset state for the next page."""
        nonlocal pn, canvas, draw, y, txt_lines
        if len(pages) >= budget:
            raise IngestError(f'"{source_name}" exceeds page budget ({budget} pages).')
        idx = start_index + len(pages)
        rel_img = f'normalized/{idx:04d}.png'
        rel_txt = f'text/{idx:04d}.txt'
        abs_img = os.path.join(out_dir, rel_img)
        abs_txt = os.path.join(out_dir, rel_txt)
        save_png(canvas, abs_img)
        os.makedirs(os.path.dirname(abs_txt), exist_ok=True)
        with open(abs_txt, 'w', encoding='utf8') as tf:
            tf.write('\n'.join(txt_lines))
        pages.append(Page(
            index=idx,
            kind='office',
            source_file=source_name,
            source_type='docx',
            source_ref=f'Page {pn}',
            sha256=sha256_file(abs_img),
            image_path=rel_img,
            text_path=rel_txt,
            text_src='extracted',
        ))
        pn += 1
        canvas, draw, y, txt_lines = new_canvas(pn)

    has_content = False
    # Walk body children in XML order to preserve interleaved paragraph and table sequence
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = DocxParagraph(child, doc)
            text = para.text.strip()
            imgs = _extract_docx_images_from_xml(child, doc.part, limits)
            style_name = (para.style.name if para.style else '') or ''
            is_heading = style_name.lower().startswith('heading')
            font = f_h1 if is_heading else f_p
            line_h = 42 if is_heading else 30

            if text:
                has_content = True
                for line in wrap_text(text, font, avail_w, max_lines=40):
                    # Paginate before drawing if the next line would cross the bottom margin
                    if y + line_h > bottom_limit:
                        flush_page()
                    draw.text((margin, y), line, fill=(20, 24, 34), font=font)
                    y += line_h
                txt_lines.append(text)
                y += 10

            for im in imgs:
                has_content = True
                pic = im.copy()
                pic.thumbnail((avail_w, 720), Image.Resampling.LANCZOS)
                # Move tall images to a fresh page unless we are already near the top
                if y + pic.height + 16 > bottom_limit and y > header_h + 40:
                    flush_page()
                canvas.paste(pic, (margin + (avail_w - pic.width) // 2, y))
                y += pic.height + 16

        elif isinstance(child, CT_Tbl):
            tbl = DocxTable(child, doc)
            if not tbl.rows:
                continue
            has_content = True
            # Compute uniform column widths across the widest row
            n_cols = max(1, max(len(r.cells) for r in tbl.rows))
            col_w = max(90, avail_w // n_cols)
            for r_i, row in enumerate(tbl.rows):
                row_texts = [c.text.strip() for c in row.cells]
                row_imgs = [_extract_docx_images_from_xml(c._tc, doc.part, limits) for c in row.cells]
                font = f_tbl_b if r_i == 0 else f_tbl
                wrapped = [wrap_text(t, font, col_w - 12, max_lines=6) for t in row_texts]
                # Size row height to fit whichever is taller: wrapped text or embedded cell thumbnails
                rh = max(34, max((len(ls) for ls in wrapped), default=1) * 25 + 12)
                for ims in row_imgs:
                    if ims:
                        rh = max(rh, min(180, ims[0].height) + 14)
                if y + rh > bottom_limit and y > header_h + 40:
                    flush_page()
                # Shade header and alternating rows for readability
                bg = (236, 241, 250) if r_i == 0 else ((250, 251, 254) if r_i % 2 else (255, 255, 255))
                draw.rectangle([margin, y, margin + col_w * n_cols, y + rh], fill=bg)
                for c_i in range(len(row.cells)):
                    cx = margin + c_i * col_w
                    draw.rectangle([cx, y, cx + col_w, y + rh], outline=(195, 202, 216))
                    cy = y + 6
                    for ln in wrapped[c_i]:
                        draw.text((cx + 6, cy), ln, fill=(24, 28, 38), font=font)
                        cy += 25
                    if row_imgs[c_i]:
                        thumb = row_imgs[c_i][0].copy()
                        thumb.thumbnail((col_w - 12, rh - 12), Image.Resampling.LANCZOS)
                        canvas.paste(thumb, (cx + col_w - thumb.width - 6, y + 6))
                line_txt = ' | '.join(t for t in row_texts if t)
                if line_txt:
                    txt_lines.append(line_txt)
                y += rh
            y += 14

    # Flush the final page if any content was drawn or if the document was completely blank
    if has_content or not pages:
        flush_page()
    return pages, [f'{source_name}: rendered with built-in DOCX fallback (install LibreOffice for exact Word formatting).']


# --------------------------------------------------------------------------- Pure-Python PPTX fallback
def _render_pptx_shape(shape, canvas: Image.Image, draw: ImageDraw.ImageDraw, sx: float, sy: float,
                       ox: int, oy: int, limits: Limits, txt_lines: list[str]) -> None:
    """Recursively draw a PowerPoint shape (group, picture, table, or text box) onto a slide canvas.

    Exists so the pure-Python PPTX fallback preserves spatial layout and extracts text.
    """
    # Recurse into grouped shapes while keeping slide-level EMU-to-pixel coordinates
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for sub in shape.shapes:
            _render_pptx_shape(sub, canvas, draw, sx, sy, ox, oy, limits, txt_lines)
        return

    # Convert PowerPoint EMU coordinates into scaled canvas pixel coordinates
    x = ox + int((shape.left or 0) * sx)
    y = oy + int((shape.top or 0) * sy)
    w = max(20, int((shape.width or 0) * sx))
    h = max(20, int((shape.height or 0) * sy))

    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        try:
            # Decode embedded slide image under pixel-bomb limits and paste at scaled bounds
            old_max = Image.MAX_IMAGE_PIXELS
            Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
            try:
                im = Image.open(io.BytesIO(shape.image.blob))
                im.load()
                if im.mode in ('RGBA', 'LA', 'PA'):
                    rgba = im.convert('RGBA')
                    bg = Image.new('RGB', rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                elif im.mode != 'RGB':
                    im = im.convert('RGB')
            finally:
                Image.MAX_IMAGE_PIXELS = old_max
            rw = max(1, min(w, canvas.width, limits.max_image_side))
            rh = max(1, min(h, canvas.height, limits.max_image_side))
            im = im.resize((rw, rh), Image.Resampling.LANCZOS)
            canvas.paste(im, (x, y))
        except Exception:
            pass
        return

    if getattr(shape, 'has_table', False):
        # Render slide tables as a grid and append pipe-separated row text
        tbl = shape.table
        n_rows = len(tbl.rows)
        n_cols = max(1, len(tbl.columns))
        cw = max(40, w // n_cols)
        rh = max(28, h // max(1, n_rows))
        f_tbl = load_font(18, bold=False)
        f_hdr = load_font(18, bold=True)
        for r_i, row in enumerate(tbl.rows):
            row_vals = []
            for c_i, cell in enumerate(row.cells):
                cx = x + c_i * cw
                cy = y + r_i * rh
                bg = (234, 240, 250) if r_i == 0 else (255, 255, 255)
                draw.rectangle([cx, cy, cx + cw, cy + rh], fill=bg, outline=(190, 198, 214))
                t = cell.text.strip()
                row_vals.append(t)
                font = f_hdr if r_i == 0 else f_tbl
                ly = cy + 6
                for ln in wrap_text(t, font, cw - 10, max_lines=3):
                    draw.text((cx + 5, ly), ln, fill=(25, 30, 40), font=font)
                    ly += 22
            if any(row_vals):
                txt_lines.append(' | '.join(v for v in row_vals if v))
        return

    if getattr(shape, 'has_text_frame', False):
        # Render text boxes and placeholders within their scaled bounding box
        t = shape.text_frame.text.strip()
        if t:
            txt_lines.append(t)
            font = load_font(24 if h < 120 else 20, bold=(y < 220))
            ly = y + 4
            for ln in wrap_text(t, font, max(60, w - 8), max_lines=max(2, h // 26)):
                if ly + 24 > y + h + 20:
                    break
                draw.text((x + 4, ly), ln, fill=(24, 28, 38), font=font)
                ly += 26


def _render_pptx_fallback(
    src_path: str,
    source_name: str,
    out_dir: str,
    start_index: int,
    limits: Limits,
    max_pages_budget: int | None = None,
) -> tuple[list[Page], list[str]]:
    """Render a PPTX deck to per-slide PNGs and extracted text using pure Python.

    Exists as a fallback when neither LibreOffice nor PowerPoint COM is available.
    """
    try:
        prs = Presentation(src_path)
    except Exception as e:
        raise IngestError(f'Could not open PowerPoint presentation "{source_name}": {e}') from e
    n_slides = len(prs.slides)
    if n_slides == 0:
        raise IngestError(f'Presentation "{source_name}" has 0 slides.')
    budget = max_pages_budget if max_pages_budget is not None else limits.max_pages
    if n_slides > budget:
        raise IngestError(f'"{source_name}" has {n_slides} slides, exceeding limit of {budget}.')

    # Scale slide dimensions to a 1920px-wide canvas while preserving aspect ratio
    W = 1920
    header_h = 76
    slide_w = float(prs.slide_width or 9144000)
    slide_h = float(prs.slide_height or 6858000)
    render_h = max(720, min(2000, int(W * (slide_h / slide_w))))
    sx = W / slide_w
    sy = render_h / slide_h

    pages: list[Page] = []
    for s_idx, slide in enumerate(prs.slides, 1):
        canvas = Image.new('RGB', (W, header_h + render_h), (255, 255, 255))
        draw = ImageDraw.Draw(canvas)
        draw_page_header(draw, W, source_name, f'Slide {s_idx} of {n_slides}', header_h=header_h)
        txt_lines: list[str] = []
        # Sort shapes top-to-bottom, left-to-right so extracted text reads in natural order
        shapes = sorted(slide.shapes, key=lambda sh: (int(sh.top or 0), int(sh.left or 0)))
        for sh in shapes:
            _render_pptx_shape(sh, canvas, draw, sx, sy, 0, header_h, limits, txt_lines)

        idx = start_index + s_idx - 1
        rel_img = f'normalized/{idx:04d}.png'
        rel_txt = f'text/{idx:04d}.txt'
        abs_img = os.path.join(out_dir, rel_img)
        abs_txt = os.path.join(out_dir, rel_txt)
        save_png(canvas, abs_img)
        os.makedirs(os.path.dirname(abs_txt), exist_ok=True)
        with open(abs_txt, 'w', encoding='utf8') as tf:
            tf.write('\n'.join(txt_lines))
        pages.append(Page(
            index=idx,
            kind='office',
            source_file=source_name,
            source_type='pptx',
            source_ref=f'Slide {s_idx} of {n_slides}',
            sha256=sha256_file(abs_img),
            image_path=rel_img,
            text_path=rel_txt,
            text_src='extracted',
        ))

    return pages, [f'{source_name}: rendered with built-in PPTX fallback (install LibreOffice for exact PowerPoint formatting).']


def ingest_office(
    src_path: str,
    source_name: str,
    source_type: str,
    out_dir: str,
    start_index: int,
    limits: Limits = DEFAULT_LIMITS,
    max_pages_budget: int | None = None,
    enable_com: bool = True,
) -> tuple[list[Page], list[str]]:
    """Ingest DOC/DOCX/PPT/PPTX files using LibreOffice, MS Office COM, or pure-Python fallback.

    Exists to provide a unified, security-checked Office adapter that prefers exact
    PDF conversion engines and degrades gracefully to pure-Python rendering for OOXML.
    """
    # Validate OOXML ZIP containers before passing them to any Office engine or parser
    if source_type in ('docx', 'pptx'):
        check_ooxml_zip(src_path, limits)

    conv_dir = os.path.join(out_dir, 'converted')
    os.makedirs(conv_dir, exist_ok=True)
    notes: list[str] = []

    # Engine (a): LibreOffice headless
    if find_soffice():
        try:
            pdf_path = _convert_libreoffice(src_path, conv_dir, limits)
            pages, pnotes = ingest_pdf(
                pdf_path, source_name, out_dir, start_index,
                limits=limits, source_type=source_type, max_pages_budget=max_pages_budget,
            )
            # Relabel generic PDF page refs as Slide/Page to match the original Office format
            label = 'Slide' if source_type in ('ppt', 'pptx') else 'Page'
            for p in pages:
                p.source_ref = f'{label} {p.pdf_page} of {len(pages)}'
            return pages, pnotes
        except IngestError:
            # Propagate hard ingest/budget errors rather than masking them with a fallback
            raise
        except Exception as e:
            notes.append(f'{source_name}: LibreOffice conversion failed ({e}), trying fallback.')

    # Engine (b): MS Office COM (Windows)
    if enable_com and sys.platform == 'win32':
        try:
            pdf_out = os.path.join(conv_dir, f'office_{start_index:04d}.pdf')
            pdf_path = _convert_ms_office_com(src_path, source_type, pdf_out, limits)
            pages, pnotes = ingest_pdf(
                pdf_path, source_name, out_dir, start_index,
                limits=limits, source_type=source_type, max_pages_budget=max_pages_budget,
            )
            label = 'Slide' if source_type in ('ppt', 'pptx') else 'Page'
            for p in pages:
                p.source_ref = f'{label} {p.pdf_page} of {len(pages)}'
            return pages, notes + pnotes
        except IngestError:
            raise
        except Exception:
            pass  # Fall through to pure-Python fallback or clear error for .doc/.ppt

    # Engine (c): Pure-Python fallback (DOCX / PPTX only)
    if source_type == 'docx':
        pages, fnotes = _render_docx_fallback(
            src_path, source_name, out_dir, start_index, limits, max_pages_budget=max_pages_budget
        )
        return pages, notes + fnotes
    if source_type == 'pptx':
        pages, fnotes = _render_pptx_fallback(
            src_path, source_name, out_dir, start_index, limits, max_pages_budget=max_pages_budget
        )
        return pages, notes + fnotes

    # Legacy binary .doc/.ppt formats cannot be rendered without LibreOffice or MS Office
    raise IngestError(
        f'Legacy .{source_type} file "{source_name}" requires LibreOffice or Microsoft Office installed. '
        f'Please save it as .{source_type}x or .pdf and upload again.'
    )
