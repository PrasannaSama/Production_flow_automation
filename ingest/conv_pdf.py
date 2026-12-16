"""PDF ingest adapter: preserves lazy PyMuPDF rendering, page order, and native pictures."""
import os
import pymupdf as fitz

from .limits import DEFAULT_LIMITS, IngestError, Limits
from .pages import Page, sha256_bytes, sha256_file


def ingest_pdf(
    pdf_path: str,
    source_name: str,
    out_dir: str,
    start_index: int,
    limits: Limits = DEFAULT_LIMITS,
    source_type: str = 'pdf',
    max_pages_budget: int | None = None,
) -> tuple[list[Page], list[str]]:
    file_hash = sha256_file(pdf_path)
    rel_pdf = os.path.relpath(os.path.abspath(pdf_path), os.path.abspath(out_dir))
    doc = fitz.open(pdf_path)
    try:
        n_pages = len(doc)
        if n_pages == 0:
            raise IngestError(f'PDF "{source_name}" has 0 pages.')
        cap = max_pages_budget if max_pages_budget is not None else limits.max_pdf_pages
        if n_pages > cap:
            raise IngestError(
                f'"{source_name}" has {n_pages} pages, which exceeds the limit of {cap} pages.'
            )
        pages: list[Page] = []
        for pn in range(1, n_pages + 1):
            idx = start_index + pn - 1
            page_hash = sha256_bytes(f'{file_hash}:p{pn}'.encode('utf8'))
            pages.append(Page(
                index=idx,
                kind='pdf',
                source_file=source_name,
                source_type=source_type,
                source_ref=f'Page {pn} of {n_pages}',
                sha256=page_hash,
                image_path=None,
                text_path=None,
                text_src='text layer',
                pdf_path=rel_pdf,
                pdf_page=pn,
            ))
        return pages, []
    finally:
        doc.close()
