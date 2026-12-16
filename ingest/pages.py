"""Page and Job data models + manifest/job JSON persistence."""
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
import re
from typing import Any


WINDOWS_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def sanitize_name(name: str, max_len: int = 40, default: str = 'job') -> str:
    base = os.path.basename(name or '')
    stem = os.path.splitext(base)[0] if '.' in base else base
    clean = re.sub(r'[^A-Za-z0-9_-]+', '_', stem).strip('_')[:max_len]
    if not clean or clean.upper() in WINDOWS_RESERVED:
        clean = default
    return clean


def sanitize_filename(name: str, fallback: str = 'file') -> str:
    base = os.path.basename((name or '').replace('\\', '/'))
    stem, ext = os.path.splitext(base)
    clean_stem = sanitize_name(stem, max_len=60, default=fallback)
    clean_ext = re.sub(r'[^A-Za-z0-9.]+', '', ext.lower())[:10]
    return f'{clean_stem}{clean_ext}'


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


@dataclass
class Page:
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
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> 'Page':
        return cls(**d)


@dataclass
class Job:
    job_id: str
    out_dir: str
    pages: list[Page] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    has_pdf: bool = False
    is_single_pdf: bool = False
    single_pdf_path: str | None = None

    def save(self) -> None:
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
        atomic_write_json(os.path.join(self.out_dir, 'job.json'), {
            'version': 1,
            'job_id': self.job_id,
            'stage': 'ingested',
            'page_count': len(self.pages),
            'sources': self.sources,
        })

    @classmethod
    def load(cls, out_dir: str) -> 'Job':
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
