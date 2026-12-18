"""Resource limits and exception types for the multi-format ingest pipeline."""
# Use dataclass(frozen=True) so limit configurations stay immutable across a job run.
from dataclasses import dataclass


class IngestError(Exception):
    """User-facing error raised when an input cannot be safely ingested."""


class SecurityError(IngestError):
    """Raised when an input fails a security or resource-protection check."""


@dataclass(frozen=True)
class Limits:
    """Centralized safety, timeout, and pagination thresholds to prevent resource exhaustion."""

    # Cap individual uploaded or extracted files to bound memory and disk usage.
    max_file_bytes: int = 100 * 1024 * 1024       # 100 MB per uploaded/extracted file
    # Cap total bytes across all inputs in a job to prevent aggregate disk exhaustion.
    max_job_bytes: int = 300 * 1024 * 1024        # 300 MB total input bytes per job
    # Cap remote downloads more tightly since untrusted URLs can stream unbounded payloads.
    max_url_bytes: int = 50 * 1024 * 1024         # 50 MB per downloaded URL
    # Limit rendered pages for non-PDF/mixed jobs to keep downstream processing responsive.
    max_pages: int = 500                          # max pages for non-PDF / mixed jobs
    # Allow higher page counts for pure-PDF jobs to support large product catalogs.
    max_pdf_pages: int = 2000                     # preserve compatibility for large PDF catalogs
    # Reject huge image dimensions early to guard against Pillow decompression bombs.
    max_image_pixels: int = 80_000_000            # 80 MP decompression bomb guard
    # Downscale oversized images to a bounded edge length for consistent OCR/rendering.
    max_image_side: int = 3000                    # normalized PNG max width/height
    # Limit archive entry count to prevent inode/metadata exhaustion from zip bombs.
    zip_max_entries: int = 200
    # Bound total uncompressed archive size across all entries to stop zip bomb expansion.
    zip_max_total_bytes: int = 500 * 1024 * 1024  # 500 MB unpacked across archive + nested
    # Bound each individual archive entry to match single-file processing limits.
    zip_max_entry_bytes: int = 100 * 1024 * 1024  # 100 MB per archive entry
    # Reject extreme compression ratios that signal maliciously crafted archives.
    zip_max_ratio: float = 100.0
    # Restrict nested archive recursion depth to avoid exponential unpacking.
    zip_max_depth: int = 1
    # Bound TCP/TLS connection establishment so unresponsive hosts fail fast.
    url_connect_timeout: float = 10.0
    # Bound total download duration so slow-drip servers cannot tie up workers.
    url_total_timeout: float = 60.0
    # Cap HTTP redirects to limit SSRF/redirect-loop exposure.
    url_max_redirects: int = 3
    # Bound headless/COM Office conversion time so hung Office processes are terminated.
    office_timeout: float = 120.0
    # Paginate wide/tall spreadsheets into readable chunks per rendered page image.
    table_rows_per_page: int = 40
    # Limit columns per rendered table page so text remains legible without tiny fonts.
    table_cols_per_page: int = 8
    # Cap total spreadsheet rows ingested to prevent runaway rendering of huge sheets.
    table_max_rows: int = 20_000
    # Cap columns per spreadsheet row to bound memory and rendering work on wide sheets.
    table_max_cols: int = 200


# Provide a shared default Limits instance so callers do not need to instantiate one.
DEFAULT_LIMITS = Limits()
