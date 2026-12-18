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
    """Register PDF pages as lazy Page descriptors without eagerly rasterizing them.

    Exists so multi-page PDFs can be validated, hashed, and ordered into the
    shared Page pipeline while deferring expensive PyMuPDF rendering until needed.
    """
    # Hash the whole PDF once so individual page hashes remain deterministic and fast to compute
    file_hash = sha256_file(pdf_path)
    # Store a path relative to out_dir so manifest/page references stay portable across directories
    rel_pdf = os.path.relpath(os.path.abspath(pdf_path), os.path.abspath(out_dir))
    # Open the PDF with PyMuPDF to inspect page count and validate readability
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        raise IngestError(f'Could not open PDF "{source_name}": {e}') from e
    try:
        if doc.needs_pass:
            raise IngestError('Encrypted or password-protected PDFs are not supported.')
        # Count total pages to enforce non-empty and upper-bound budget checks
        n_pages = len(doc)
        if n_pages == 0:
            # Reject empty PDFs early rather than emitting zero pages downstream
            raise IngestError(f'PDF "{source_name}" has 0 pages.')
        # Prefer an explicit per-job page budget when provided, falling back to the global PDF limit
        cap = max_pages_budget if max_pages_budget is not None else limits.max_pdf_pages
        if n_pages > cap:
            # Abort before creating page entries if the document would exceed the allowed budget
            raise IngestError(
                f'"{source_name}" has {n_pages} pages, which exceeds the limit of {cap} pages.'
            )
        pages: list[Page] = []
        # Iterate 1-based page numbers to match human-facing PDF page numbering
        for pn in range(1, n_pages + 1):
            # Map each PDF page to its sequential slot in the overall ingest page list
            idx = start_index + pn - 1
            # Derive a unique per-page SHA-256 from the file hash and page number
            page_hash = sha256_bytes(f'{file_hash}:p{pn}'.encode('utf8'))
            # Append a lazy Page record pointing to the source PDF and page number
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
        # Always release the PyMuPDF file handle even if validation raises
        doc.close()
