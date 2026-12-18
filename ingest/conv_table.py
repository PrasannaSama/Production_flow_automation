"""Paginated table ingest for XLSX, XLS, and CSV using one shared Pillow renderer."""
import csv
from dataclasses import dataclass
import io
import os
import re
from typing import Iterator
import zipfile

from charset_normalizer import from_bytes as cn_from_bytes
import defusedxml.ElementTree as ET
import openpyxl
from PIL import Image
import xlrd

from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
from .pages import Page, sha256_file
from .render import draw_page_header, load_font, save_png, wrap_text
from .safe_zip import check_ooxml_zip


@dataclass
class SheetData:
    """Normalized representation of a single spreadsheet/CSV sheet yielded by format adapters.

    Exists so CSV, XLSX, and XLS parsers can share one downstream pagination and rendering pipeline.
    """

    name: str
    rows: Iterator[list[str]]
    images_by_cell: dict[tuple[int, int], Image.Image]  # (0-based row, 0-based col) -> PIL Image


def _fmt_cell(v) -> str:
    """Format a raw cell value into a clean, single-line display string.

    Exists to normalize None, booleans, whole/fractional floats, and multiline whitespace uniformly.
    """
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'TRUE' if v else 'FALSE'
    if isinstance(v, float):
        # Drop trailing ".0" on integer-valued floats (common in Excel numeric cells)
        if v.is_integer():
            return str(int(v))
        return f'{v:.6g}'
    s = str(v).strip()
    # Collapse internal newlines/tabs into single spaces so table rows render cleanly
    return re.sub(r'\s+', ' ', s)


# --------------------------------------------------------------------------- CSV
def detect_csv_encoding_and_delimiter(path: str) -> tuple[str, str]:
    """Sniff a CSV file's text encoding (BOM/UTF-8/charset_normalizer) and field delimiter.

    Exists because user-exported CSVs arrive in varied encodings (UTF-16, cp1252, UTF-8 BOM)
    and regional delimiters (comma, semicolon, tab, pipe).
    """
    # Read up to 64 KiB for BOM, encoding, and delimiter heuristics
    with open(path, 'rb') as f:
        sample = f.read(65536)
    if not sample:
        raise IngestError('CSV file is empty.')

    # Check explicit Unicode BOMs before attempting raw UTF-8 decoding
    encoding = None
    for bom, enc in (
        (b'\xef\xbb\xbf', 'utf-8-sig'),
        (b'\xff\xfe\x00\x00', 'utf-32-le'),
        (b'\x00\x00\xfe\xff', 'utf-32-be'),
        (b'\xff\xfe', 'utf-16-le'),
        (b'\xfe\xff', 'utf-16-be'),
    ):
        if sample.startswith(bom):
            encoding = enc
            break

    if encoding is None:
        try:
            # Prefer strict UTF-8 if the sample decodes cleanly without errors
            sample.decode('utf-8')
            encoding = 'utf-8'
        except UnicodeDecodeError:
            # Fall back to statistical charset detection, defaulting to Windows-1252
            best = cn_from_bytes(sample).best()
            encoding = best.encoding if best else 'cp1252'

    # Take up to 20 non-empty lines to sniff the delimiter without reading the whole file
    text = sample.decode(encoding, errors='replace')
    lines = [ln for ln in text.splitlines() if ln.strip()][:20]
    sample_text = '\n'.join(lines)
    if not sample_text:
        raise IngestError('CSV file has no readable rows.')

    delim = ','
    try:
        dialect = csv.Sniffer().sniff(sample_text, delimiters=',;\t|')
        delim = dialect.delimiter
    except csv.Error:
        # Fall back to the most frequent candidate delimiter if Sniffer is inconclusive
        counts = {d: sum(ln.count(d) for ln in lines) for d in (',', ';', '\t', '|')}
        best_d = max(counts, key=counts.get)
        if counts[best_d] > 0:
            delim = best_d

    return encoding, delim


def _iter_csv_sheets(path: str, limits: Limits) -> Iterator[SheetData]:
    """Stream a CSV file as a single SheetData bounded by limits.table_max_rows.

    Exists to adapt CSV files into the shared multi-sheet table ingest interface.
    """
    enc, delim = detect_csv_encoding_and_delimiter(path)

    def _rows():
        """Lazily yield formatted rows up to the configured row cap."""
        with open(path, 'r', encoding=enc, errors='replace', newline='') as f:
            reader = csv.reader(f, delimiter=delim)
            for idx, row in enumerate(reader):
                if idx >= limits.table_max_rows:
                    break
                yield [_fmt_cell(c) for c in row[:limits.table_max_cols]]

    yield SheetData(name='CSV', rows=_rows(), images_by_cell={})


# --------------------------------------------------------------------------- XLSX
def _extract_xlsx_images(path: str, limits: Limits) -> dict[str, dict[tuple[int, int], Image.Image]]:
    """Safely extract embedded worksheet images anchored to (row, col) using defusedxml.

    Exists because openpyxl's read_only mode does not expose drawing anchors/images,
    yet product catalogs often embed product thumbnails directly in spreadsheet cells.
    """
    out: dict[str, dict[tuple[int, int], Image.Image]] = {}
    # Skip image extraction on very large workbooks (>25 MB) to bound memory/time
    if os.path.getsize(path) > 25 * 1024 * 1024:
        return out
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            names = set(zf.namelist())
            # Fast-exit if the archive contains no media folder or workbook XML metadata
            if not any(n.startswith('xl/media/') for n in names):
                return out
            if 'xl/workbook.xml' not in names or 'xl/_rels/workbook.xml.rels' not in names:
                return out

            wb_root = ET.fromstring(zf.read('xl/workbook.xml'))
            wb_rels = ET.fromstring(zf.read('xl/_rels/workbook.xml.rels'))
            rid_to_target = {
                el.attrib['Id']: el.attrib['Target'].lstrip('/')
                for el in wb_rels if 'Id' in el.attrib and 'Target' in el.attrib
            }

            ns = {'main': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
                  'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
            for sheet_el in wb_root.findall('.//main:sheet', ns):
                sname = sheet_el.attrib.get('name', '')
                rid = sheet_el.attrib.get(f'{{{ns["r"]}}}id', '')
                target = rid_to_target.get(rid, '')
                if target and not target.startswith('xl/'):
                    target = 'xl/' + target.lstrip('/')
                srels_path = os.path.dirname(target) + '/_rels/' + os.path.basename(target) + '.rels'
                if srels_path not in names:
                    continue
                srels = ET.fromstring(zf.read(srels_path))
                for rel in srels:
                    if rel.attrib.get('Type', '').endswith('/drawing'):
                        # Resolve the drawing XML path relative to the worksheet XML
                        d_target = os.path.normpath(
                            os.path.join(os.path.dirname(target), rel.attrib['Target'])
                        ).replace('\\', '/')
                        if d_target not in names:
                            continue
                        d_rels_path = os.path.dirname(d_target) + '/_rels/' + os.path.basename(d_target) + '.rels'
                        img_map = {}
                        if d_rels_path in names:
                            drels = ET.fromstring(zf.read(d_rels_path))
                            for dr in drels:
                                m_target = os.path.normpath(
                                    os.path.join(os.path.dirname(d_target), dr.attrib['Target'])
                                ).replace('\\', '/')
                                img_map[dr.attrib['Id']] = m_target

                        d_root = ET.fromstring(zf.read(d_target))
                        xdr_ns = {
                            'xdr': 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
                            'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
                            'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
                        }
                        sheet_imgs: dict[tuple[int, int], Image.Image] = {}
                        # Inspect both two-cell and one-cell drawing anchors to locate (row, col)
                        for anchor in d_root.findall('.//xdr:twoCellAnchor', xdr_ns) + d_root.findall('.//xdr:oneCellAnchor', xdr_ns):
                            frm = anchor.find('xdr:from', xdr_ns)
                            blip = anchor.find('.//a:blip', xdr_ns)
                            if frm is None or blip is None:
                                continue
                            col_el = frm.find('xdr:col', xdr_ns)
                            row_el = frm.find('xdr:row', xdr_ns)
                            embed = blip.attrib.get(f'{{{xdr_ns["r"]}}}embed', '')
                            media_path = img_map.get(embed)
                            if col_el is None or row_el is None or not media_path or media_path not in names:
                                continue
                            try:
                                r_idx, c_idx = int(row_el.text), int(col_el.text)
                                raw = zf.read(media_path)
                                # Decode under max_image_pixels protection and shrink to thumbnail size
                                old_max = Image.MAX_IMAGE_PIXELS
                                Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
                                try:
                                    im = Image.open(io.BytesIO(raw))
                                    im.load()
                                    im = im.convert('RGB')
                                    im.thumbnail((240, 240), Image.Resampling.LANCZOS)
                                    sheet_imgs[(r_idx, c_idx)] = im
                                finally:
                                    Image.MAX_IMAGE_PIXELS = old_max
                            except Exception:
                                continue
                        if sheet_imgs:
                            out[sname] = sheet_imgs
    except Exception:
        # Treat malformed drawing metadata as best-effort and still ingest tabular cells
        return {}
    return out


def _iter_xlsx_sheets(path: str, limits: Limits) -> Iterator[SheetData]:
    """Validate and stream all worksheets from an XLSX workbook as SheetData objects.

    Exists to enforce OOXML ZIP safety, attach extracted cell images, and stream rows
    in read-only mode to keep memory bounded.
    """
    check_ooxml_zip(path, limits)
    imgs_by_sheet = _extract_xlsx_images(path, limits)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise IngestError(f'Could not open XLSX file: {e}') from e
    try:
        for sname in wb.sheetnames:
            ws = wb[sname]

            def _rows(sheet=ws):
                """Yield formatted rows for this worksheet up to limits.table_max_rows."""
                for idx, row in enumerate(sheet.iter_rows(values_only=True)):
                    if idx >= limits.table_max_rows:
                        break
                    yield [_fmt_cell(c) for c in row[:limits.table_max_cols]]

            yield SheetData(name=sname, rows=_rows(), images_by_cell=imgs_by_sheet.get(sname, {}))
    finally:
        wb.close()


# --------------------------------------------------------------------------- XLS
def _iter_xls_sheets(path: str, limits: Limits) -> Iterator[SheetData]:
    """Stream all worksheets from a legacy binary XLS workbook via xlrd.

    Exists to support older .xls files while converting xlrd date/bool/error types cleanly.
    """
    try:
        wb = xlrd.open_workbook(path, on_demand=True)
    except Exception as e:
        raise IngestError(f'Could not open XLS file: {e}') from e
    try:
        for s_idx in range(wb.nsheets):
            ws = wb.sheet_by_index(s_idx)

            def _rows(sheet=ws, datemode=wb.datemode):
                """Yield formatted rows for this XLS sheet up to limits.table_max_rows."""
                for r in range(min(sheet.nrows, limits.table_max_rows)):
                    row_vals = []
                    for c in range(min(sheet.ncols, limits.table_max_cols)):
                        cell = sheet.cell(r, c)
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            try:
                                # Convert Excel serial date numbers into ISO YYYY-MM-DD strings
                                dt = xlrd.xldate_as_datetime(cell.value, datemode)
                                row_vals.append(dt.strftime('%Y-%m-%d'))
                            except Exception:
                                row_vals.append(_fmt_cell(cell.value))
                        elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                            row_vals.append('TRUE' if cell.value else 'FALSE')
                        elif cell.ctype == xlrd.XL_CELL_ERROR:
                            row_vals.append('')
                        else:
                            row_vals.append(_fmt_cell(cell.value))
                    yield row_vals

            yield SheetData(name=ws.name, rows=_rows(), images_by_cell={})
            # Unload each sheet after yielding to free xlrd's on-demand memory buffers
            wb.unload_sheet(s_idx)
    finally:
        wb.release_resources()


# --------------------------------------------------------------------------- Shared renderer
def _col_letter(idx: int) -> str:
    """Convert a 0-based column index into Excel-style column letters (0 -> A, 26 -> AA).

    Exists so page headers and source_ref labels use familiar spreadsheet column ranges.
    """
    s = ''
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def _col_chunks(total_cols: int, per_page: int) -> list[list[int]]:
    """Split wide tables into column-index pages, repeating column 0 on continuation pages.

    Exists so wide spreadsheets remain legible when rendered and retain the row key/SKU
    column (col 0) on every horizontal page.
    """
    if total_cols <= per_page:
        return [list(range(total_cols))]
    chunks = [list(range(per_page))]
    # Reserve one slot for column 0 on subsequent horizontal chunks
    step = max(1, per_page - 1)
    for start in range(per_page, total_cols, step):
        chunks.append([0] + list(range(start, min(total_cols, start + step))))
    return chunks


def _render_table_page(
    source_name: str,
    sheet_name: str,
    header_row: list[str],
    body_rows: list[tuple[int, list[str]]],   # (original 0-based row idx, row cells)
    col_indices: list[int],
    images_by_cell: dict[tuple[int, int], Image.Image],
    subtitle_banner: str = '',
) -> tuple[Image.Image, str]:
    """Render one paginated slice of a sheet into a grid PNG and structured text summary.

    Exists to produce a visually clear table image for vision models alongside clean
    `Header: Value` text lines for text-based extraction.
    """
    from PIL import ImageDraw

    W = 2000
    margin = 28
    avail_w = W - 2 * margin
    n_cols = max(1, len(col_indices))
    col_w = max(130, avail_w // n_cols)
    # Give extra width to remaining pixels
    col_widths = [col_w] * n_cols
    col_widths[-1] += avail_w - sum(col_widths)

    f_hdr = load_font(19, bold=True)
    f_cell = load_font(18, bold=False)
    f_banner = load_font(18, bold=True)

    # Measure header height
    hdr_texts = [header_row[c] if c < len(header_row) else f'Col {c + 1}' for c in col_indices]
    hdr_wrapped = [wrap_text(t, f_hdr, col_widths[j] - 14, max_lines=3) for j, t in enumerate(hdr_texts)]
    hdr_h = max(44, max(len(ls) for ls in hdr_wrapped) * 24 + 16)

    # Measure each body row height
    row_layouts = []
    for orig_r, row in body_rows:
        cells_wrapped = []
        row_imgs = {}
        max_h = 36
        for j, c in enumerate(col_indices):
            txt = row[c] if c < len(row) else ''
            ls = wrap_text(txt, f_cell, col_widths[j] - 14, max_lines=4)
            cells_wrapped.append(ls)
            text_h = len(ls) * 23 + 14
            if (orig_r, c) in images_by_cell:
                im = images_by_cell[(orig_r, c)].copy()
                im.thumbnail((min(160, col_widths[j] - 12), 130), Image.Resampling.LANCZOS)
                row_imgs[j] = im
                text_h = max(text_h, im.height + 14)
            if text_h > max_h:
                max_h = text_h
        row_layouts.append((orig_r, cells_wrapped, row_imgs, max_h))

    banner_h = 34 if subtitle_banner else 0
    header_top = 76
    total_h = max(600, header_top + 16 + banner_h + hdr_h + sum(r[3] for r in row_layouts) + 40)
    canvas = Image.new('RGB', (W, total_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    r_start = (body_rows[0][0] + 1) if body_rows else 1
    r_end = (body_rows[-1][0] + 1) if body_rows else 1
    c_lbl = f'{_col_letter(col_indices[0])}..{_col_letter(col_indices[-1])}'
    draw_page_header(
        draw, W,
        f'{source_name}  ·  Sheet "{sheet_name}"',
        f'Rows {r_start}–{r_end}  ·  Columns {c_lbl}',
        header_h=header_top,
    )

    y = header_top + 14
    if subtitle_banner:
        draw.rectangle([margin, y, W - margin, y + banner_h], fill=(240, 244, 252), outline=(205, 214, 232))
        draw.text((margin + 10, y + 6), subtitle_banner[:140], fill=(35, 48, 78), font=f_banner)
        y += banner_h

    # Draw table header row
    x = margin
    draw.rectangle([margin, y, W - margin, y + hdr_h], fill=(48, 63, 96))
    for j, ls in enumerate(hdr_wrapped):
        cw = col_widths[j]
        draw.rectangle([x, y, x + cw, y + hdr_h], outline=(180, 192, 212))
        cy = y + 8
        for line in ls:
            draw.text((x + 7, cy), line, fill=(255, 255, 255), font=f_hdr)
            cy += 24
        x += cw
    y += hdr_h

    # Draw body rows + build clean extracted text
    text_lines = [f'Sheet: {sheet_name}']
    if subtitle_banner:
        text_lines.append(subtitle_banner)
    text_lines.append(' | '.join(hdr_texts))

    for row_i, (_, cells_wrapped, row_imgs, rh) in enumerate(row_layouts):
        bg = (250, 251, 254) if row_i % 2 else (255, 255, 255)
        draw.rectangle([margin, y, W - margin, y + rh], fill=bg)
        x = margin
        orig_row = body_rows[row_i][1]
        row_text_parts = []
        for j, ls in enumerate(cells_wrapped):
            cw = col_widths[j]
            draw.rectangle([x, y, x + cw, y + rh], outline=(218, 224, 234))
            if j in row_imgs:
                im = row_imgs[j]
                canvas.paste(im, (x + (cw - im.width) // 2, y + (rh - im.height) // 2))
            else:
                cy = y + 7
                for line in ls:
                    draw.text((x + 7, cy), line, fill=(28, 32, 42), font=f_cell)
                    cy += 23
            c = col_indices[j]
            val = orig_row[c] if c < len(orig_row) else ''
            if val:
                hdr_name = hdr_texts[j]
                row_text_parts.append(f'{hdr_name}: {val}' if hdr_name else val)
            x += cw
        if row_text_parts:
            text_lines.append(' | '.join(row_text_parts))
        y += rh

    return canvas, '\n'.join(text_lines)


def ingest_table(
    path: str,
    source_name: str,
    source_type: str,
    out_dir: str,
    start_index: int,
    limits: Limits = DEFAULT_LIMITS,
    max_pages_budget: int | None = None,
) -> tuple[list[Page], list[str]]:
    """Ingest a CSV, XLSX, or XLS file into paginated table Page objects.

    Exists to dispatch to the format-specific sheet iterator, detect optional title
    banners, chunk wide/long sheets within page budgets, and write PNG + text artifacts.
    """
    if source_type == 'csv':
        sheets = _iter_csv_sheets(path, limits)
    elif source_type == 'xlsx':
        sheets = _iter_xlsx_sheets(path, limits)
    elif source_type == 'xls':
        sheets = _iter_xls_sheets(path, limits)
    else:
        raise IngestError(f'Unsupported table type: {source_type}')

    pages: list[Page] = []
    notes: list[str] = []
    page_idx = start_index
    budget = max_pages_budget if max_pages_budget is not None else limits.max_pages

    try:
        for sheet in sheets:
            # Precompute row indices that contain anchored images for O(1) lookup per row
            rows_with_images = {r for r, _ in sheet.images_by_cell}
            # Collect non-empty rows while preserving original 0-based row indices for image anchors
            indexed_rows: list[tuple[int, list[str]]] = []
            for r_idx, row in enumerate(sheet.rows):
                # Trim trailing empty cells
                while row and not row[-1]:
                    row.pop()
                if any(row) or r_idx in rows_with_images:
                    indexed_rows.append((r_idx, row))

            if not indexed_rows:
                notes.append(f'{source_name} ({sheet.name}): empty sheet skipped.')
                continue

            # Detect a single-cell title row above a multi-column header row and promote it to a banner
            subtitle_banner = ''
            if (
                len(indexed_rows) >= 2
                and sum(1 for c in indexed_rows[0][1] if c) <= 1
                and sum(1 for c in indexed_rows[1][1] if c) >= 2
            ):
                subtitle_banner = ' '.join(c for c in indexed_rows[0][1] if c)
                header_row = indexed_rows[1][1]
                data_rows = indexed_rows[2:]
            else:
                header_row = indexed_rows[0][1]
                data_rows = indexed_rows[1:]

            # Keep single-row sheets renderable by treating the lone row as data as well
            if not data_rows:
                data_rows = [indexed_rows[0]]

            max_cols = max(
                [len(header_row)]
                + [len(r) for _, r in data_rows]
                + [min(c + 1, limits.table_max_cols) for (_, c) in sheet.images_by_cell]
            )
            max_cols = max(1, min(max_cols, limits.table_max_cols))
            chunks = _col_chunks(max_cols, limits.table_cols_per_page)
            # Use fewer rows per page when images are present so tall thumbnail rows fit cleanly
            rows_per_page = 14 if sheet.images_by_cell else limits.table_rows_per_page

            for col_indices in chunks:
                for off in range(0, len(data_rows), rows_per_page):
                    if len(pages) >= budget:
                        raise IngestError(
                            f'"{source_name}" exceeds page budget ({budget} pages). Split the file or reduce rows.'
                        )
                    batch = data_rows[off:off + rows_per_page]
                    img, txt = _render_table_page(
                        source_name=source_name,
                        sheet_name=sheet.name,
                        header_row=header_row,
                        body_rows=batch,
                        col_indices=col_indices,
                        images_by_cell=sheet.images_by_cell,
                        subtitle_banner=subtitle_banner,
                    )
                    rel_img = f'normalized/{page_idx:04d}.png'
                    rel_txt = f'text/{page_idx:04d}.txt'
                    abs_img = os.path.join(out_dir, rel_img)
                    abs_txt = os.path.join(out_dir, rel_txt)
                    save_png(img, abs_img)
                    os.makedirs(os.path.dirname(abs_txt), exist_ok=True)
                    with open(abs_txt, 'w', encoding='utf8') as tf:
                        tf.write(txt)

                    r0 = batch[0][0] + 1
                    r1 = batch[-1][0] + 1
                    c_lbl = f'{_col_letter(col_indices[0])}..{_col_letter(col_indices[-1])}'
                    pages.append(Page(
                        index=page_idx,
                        kind='table',
                        source_file=source_name,
                        source_type=source_type,
                        source_ref=f"Sheet '{sheet.name}' rows {r0}-{r1} cols {c_lbl}",
                        sha256=sha256_file(abs_img),
                        image_path=rel_img,
                        text_path=rel_txt,
                        text_src='extracted',
                    ))
                    page_idx += 1
    finally:
        sheets.close()

    return pages, notes
