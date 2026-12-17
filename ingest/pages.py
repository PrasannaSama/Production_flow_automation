"""Page and Job data models + manifest/job JSON persistence."""
# Use dataclasses for lightweight serialization and hashlib/json/os/re for safe naming and atomic persistence.
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
import re
from typing import Any


# Windows forbids these device names as file or directory stems regardless of extension.
WINDOWS_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def sanitize_name(name: str, max_len: int = 40, default: str = 'job') -> str:
    """Produce a filesystem-safe identifier stem for job IDs and directory names."""
    # Strip any directory components so untrusted names cannot traverse paths.
    base = os.path.basename(name or '')
    # Drop the extension to isolate the human-readable stem.
    stem = os.path.splitext(base)[0] if '.' in base else base
    # Replace unsafe characters with underscores and bound length for path-length safety.
    clean = re.sub(r'[^A-Za-z0-9_-]+', '_', stem).strip('_')[:max_len]
    # Fall back if the stem becomes empty or collides with a Windows reserved device name.
    if not clean or clean.upper() in WINDOWS_RESERVED:
        clean = default
    return clean


def sanitize_filename(name: str, fallback: str = 'file') -> str:
    """Produce a safe filename with sanitized stem and extension for staging/input storage."""
    # Normalize backslashes before basename extraction so Windows-style paths from archives are stripped on POSIX too.
    base = os.path.basename((name or '').replace('\\', '/'))
    stem, ext = os.path.splitext(base)
    clean_stem = sanitize_name(stem, max_len=60, default=fallback)
    # Strip unexpected characters from the extension and cap its length.
    clean_ext = re.sub(r'[^A-Za-z0-9.]+', '', ext.lower())[:10]
    return f'{clean_stem}{clean_ext}'


def sha256_file(path: str) -> str:
    """Stream a file in fixed chunks to compute its SHA-256 digest without loading it all into RAM."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            # Read 64 KB chunks to balance syscall overhead and memory footprint.
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Compute a SHA-256 hex digest for in-memory bytes (e.g., generated page payloads)."""
    return hashlib.sha256(data).hexdigest()


def atomic_write_json(path: str, data: Any) -> None:
    """Write JSON via a temp file and os.replace so interrupted writes never corrupt manifests."""
    # Ensure the parent directory exists before creating the temporary sibling file.
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    # Atomically swap the completed temp file into place.
    os.replace(tmp, path)


@dataclass
class Page:
    """Normalized representation of a single ingestible page across all supported document formats."""

    index: int
    kind: str                  # 'pdf' | 'image' | 'table' | 'office'
    source_file: str           # original filename or archive inner path
    source_type: str           # 'pdf' | 'png' | 'xlsx' | 'csv' | 'docx' | ...
    source_ref: str            # e.g. "Page 1", "Sheet 'Rates' rows 1-40", "Slide 2"
    sha256: str
    image_path: str | None = None    # relative to out_dir (normalized PNG), None if lazy PDF
    text_path: str | None = None     # relative to out_dir (extracted text), None if lazy PDF/OCR
    text_src: str = 'none'           # 'text layer' | 'extracted' | 'OCR' | 'none'
    pdf_path: str | None = None      # relative to out_dir (or absolute) when kind == 'pdf'
    pdf_page: int | None = None      # 1-based page inside pdf_path
    native_is_full_image: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize the page dataclass into a JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> 'Page':
        """Reconstruct a Page instance from a persisted manifest dictionary."""
        return cls(**d)


@dataclass
class Job:
    """Container for an ingested job's pages, source metadata, and disk persistence."""

    job_id: str
    out_dir: str
    pages: list[Page] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    has_pdf: bool = False
    is_single_pdf: bool = False
    single_pdf_path: str | None = None

    def save(self) -> None:
        """Persist full page manifest and lightweight job status metadata atomically."""
        # Write manifest.json with full page list for resume checks and downstream extraction.
        atomic_write_json(os.path.join(self.out_dir, 'manifest.json'), {
            'version': 1,
            'job_id': self.job_id,
            'has_pdf': self.has_pdf,
            'is_single_pdf': self.is_single_pdf,
            'single_pdf_path': self.single_pdf_path,
            'sources': self.sources,
            'notes': self.notes,
            'pages': [p.to_dict() for p in self.pages],
        })
        # Write job.json as a compact summary for UI/status polling.
        atomic_write_json(os.path.join(self.out_dir, 'job.json'), {
            'version': 1,
            'job_id': self.job_id,
            'stage': 'ingested',
            'page_count': len(self.pages),
            'sources': self.sources,
        })

    @classmethod
    def load(cls, out_dir: str) -> 'Job':
        """Load a previously saved Job from manifest.json in the job output directory."""
        m = json.load(open(os.path.join(out_dir, 'manifest.json'), encoding='utf8'))
        return cls(
            job_id=m['job_id'],
            out_dir=out_dir,
            pages=[Page.from_dict(p) for p in m.get('pages', [])],
            notes=m.get('notes', []),
            sources=m.get('sources', []),
            has_pdf=m.get('has_pdf', False),
            is_single_pdf=m.get('is_single_pdf', False),
            single_pdf_path=m.get('single_pdf_path'),
        )
