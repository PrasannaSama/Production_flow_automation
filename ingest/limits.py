"""Resource limits and exception types for the multi-format ingest pipeline."""
from dataclasses import dataclass


class IngestError(Exception):
    """User-facing error raised when an input cannot be safely ingested."""


class SecurityError(IngestError):
    """Raised when an input fails a security or resource-protection check."""


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 100 * 1024 * 1024       # 100 MB per uploaded/extracted file
    max_job_bytes: int = 300 * 1024 * 1024        # 300 MB total input bytes per job
    max_url_bytes: int = 50 * 1024 * 1024         # 50 MB per downloaded URL
    max_pages: int = 500                          # max pages for non-PDF / mixed jobs
    max_pdf_pages: int = 2000                     # preserve compatibility for large PDF catalogs
    max_image_pixels: int = 80_000_000            # 80 MP decompression bomb guard
    max_image_side: int = 3000                    # normalized PNG max width/height
    zip_max_entries: int = 200
    zip_max_total_bytes: int = 500 * 1024 * 1024  # 500 MB unpacked across archive + nested
    zip_max_entry_bytes: int = 100 * 1024 * 1024  # 100 MB per archive entry
    zip_max_ratio: float = 100.0
    zip_max_depth: int = 1
    url_connect_timeout: float = 10.0
    url_total_timeout: float = 60.0
    url_max_redirects: int = 3
    office_timeout: float = 120.0
    table_rows_per_page: int = 40
    table_cols_per_page: int = 8
    table_max_rows: int = 20_000


DEFAULT_LIMITS = Limits()
