"""Job orchestration, deterministic job IDs, resume checking, and multi-format routing."""
from dataclasses import dataclass
import hashlib
import os
import shutil
import tempfile
from typing import Callable

from .conv_image import ingest_image
from .conv_office import ingest_office
from .conv_pdf import ingest_pdf
from .conv_table import ingest_table
from .detect import detect_file
from .limits import DEFAULT_LIMITS, IngestError, Limits
from .pages import Job, Page, sanitize_filename, sanitize_name, sha256_file
from .safe_url import download_url
from .safe_zip import extract_zip


@dataclass
class FileInput:
    name: str
    path: str | None = None
    data: bytes | memoryview | None = None


@dataclass
class UrlInput:
    url: str


def _write_staged(inp: FileInput, stage_dir: str, index: int, limits: Limits) -> tuple[str, str]:
    clean = sanitize_filename(inp.name, fallback=f'file_{index}')
    dst = os.path.join(stage_dir, f'{index:03d}_{clean}')
    if inp.data is not None:
        raw = bytes(inp.data)
        if len(raw) > limits.max_file_bytes:
            raise IngestError(f'File "{inp.name}" exceeds {limits.max_file_bytes // (1024 * 1024)} MB limit.')
        with open(dst, 'wb') as f:
            f.write(raw)
    elif inp.path is not None:
        size = os.path.getsize(inp.path)
        if size > limits.max_file_bytes:
            raise IngestError(f'File "{inp.name}" exceeds {limits.max_file_bytes // (1024 * 1024)} MB limit.')
        shutil.copy2(inp.path, dst)
    else:
        raise IngestError(f'Input "{inp.name}" has neither path nor data.')
    return dst, inp.name


def _resume_valid(job: Job) -> bool:
    for p in job.pages:
        if p.image_path and not os.path.exists(os.path.join(job.out_dir, p.image_path)):
            return False
        if p.text_path and not os.path.exists(os.path.join(job.out_dir, p.text_path)):
            return False
        if p.pdf_path:
            pdf_abs = p.pdf_path if os.path.isabs(p.pdf_path) else os.path.join(job.out_dir, p.pdf_path)
            if not os.path.exists(pdf_abs):
                return False
    return bool(job.pages)


def build_job(
    inputs: list[FileInput | UrlInput],
    work_root: str,
    limits: Limits = DEFAULT_LIMITS,
    progress: Callable[[str], None] | None = None,
    enable_office_com: bool = True,
    _url_resolver=None,
    _url_transport=None,
) -> Job:
    if not inputs:
        raise IngestError('No input files or URLs provided.')

    os.makedirs(work_root, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work_root, prefix='_stage_') as stage_dir:
        staged: list[tuple[str, str, str, str]] = []  # (staged_path, display_name, kind, sha256)
        total_bytes = 0

        for idx, inp in enumerate(inputs, 1):
            if isinstance(inp, UrlInput):
                if progress:
                    progress(f'Downloading {inp.url}…')
                dl = download_url(
                    inp.url,
                    os.path.join(stage_dir, f'url_{idx:03d}'),
                    limits=limits,
                    _resolver=_url_resolver,
                    _transport=_url_transport,
                )
                sz = os.path.getsize(dl.path)
                total_bytes += sz
                if total_bytes > limits.max_job_bytes:
                    raise IngestError(
                        f'Total job size exceeds {limits.max_job_bytes // (1024 * 1024)} MB limit.'
                    )
                staged.append((dl.path, dl.filename, dl.kind, sha256_file(dl.path)))
            elif isinstance(inp, FileInput):
                if progress:
                    progress(f'Checking {inp.name}…')
                sp, disp = _write_staged(inp, stage_dir, idx, limits)
                sz = os.path.getsize(sp)
                total_bytes += sz
                if total_bytes > limits.max_job_bytes:
                    raise IngestError(
                        f'Total job size exceeds {limits.max_job_bytes // (1024 * 1024)} MB limit.'
                    )
                kind = detect_file(sp, declared_name=disp, limits=limits)
                staged.append((sp, disp, kind, sha256_file(sp)))
            else:
                raise IngestError(f'Unsupported input object: {type(inp).__name__}')

        # Deterministic job ID from ordered source hashes
        h = hashlib.sha256()
        for _, disp, _, fhash in staged:
            h.update(f'{disp}:{fhash}\n'.encode('utf8'))
        hash8 = h.hexdigest()[:8]
        base_name = sanitize_name(staged[0][1], max_len=36, default='catalog')
        job_id = f'{base_name}_{hash8}'
        out_dir = os.path.join(work_root, job_id)

        # Resume check
        manifest_path = os.path.join(out_dir, 'manifest.json')
        if os.path.exists(manifest_path):
            try:
                existing = Job.load(out_dir)
                if existing.job_id == job_id and _resume_valid(existing):
                    return existing
            except Exception:
                pass

        in_dir = os.path.join(out_dir, 'input')
        ext_dir = os.path.join(out_dir, 'extracted')
        os.makedirs(in_dir, exist_ok=True)

        # Copy staged inputs into isolated job input/ directory
        work_items: list[tuple[str, str, str]] = []  # (abs_path, display_name, kind)
        source_meta: list[dict] = []
        notes: list[str] = []

        for idx, (sp, disp, kind, fhash) in enumerate(staged, 1):
            clean = sanitize_filename(disp, fallback=f'input_{idx}')
            dst = os.path.join(in_dir, f'{idx:02d}_{clean}')
            shutil.copy2(sp, dst)
            source_meta.append({'name': disp, 'kind': kind, 'sha256': fhash, 'bytes': os.path.getsize(dst)})
            if kind == 'zip':
                if progress:
                    progress(f'Extracting {disp}…')
                sub_ext_dir = os.path.join(ext_dir, f'{idx:02d}_{sanitize_name(disp)}')
                files, znotes = extract_zip(dst, sub_ext_dir, limits=limits)
                notes.extend(znotes)
                for fpath, rel_disp in files:
                    fkind = detect_file(fpath, declared_name=os.path.basename(fpath), limits=limits)
                    work_items.append((fpath, f'{disp}/{rel_disp}', fkind))
            else:
                work_items.append((dst, disp, kind))

        if not work_items:
            raise IngestError('No supported files were found to read.')

        all_pdf = all(k == 'pdf' for _, _, k in work_items)
        page_cap = limits.max_pdf_pages if all_pdf else limits.max_pages

        pages: list[Page] = []
        for fpath, disp, kind in work_items:
            remaining = page_cap - len(pages)
            if remaining <= 0:
                raise IngestError(f'Job exceeded maximum page limit ({page_cap} pages).')
            if progress:
                progress(f'Converting {disp}…')
            start_idx = len(pages) + 1
            if kind == 'pdf':
                ps, pnotes = ingest_pdf(
                    fpath, disp, out_dir, start_idx, limits=limits, max_pages_budget=remaining
                )
            elif kind in ('png', 'jpeg', 'webp'):
                ps, pnotes = ingest_image(fpath, disp, kind, out_dir, start_idx, limits=limits)
            elif kind in ('xlsx', 'xls', 'csv'):
                ps, pnotes = ingest_table(
                    fpath, disp, kind, out_dir, start_idx, limits=limits, max_pages_budget=remaining
                )
            elif kind in ('docx', 'doc', 'pptx', 'ppt'):
                ps, pnotes = ingest_office(
                    fpath, disp, kind, out_dir, start_idx,
                    limits=limits, max_pages_budget=remaining, enable_com=enable_office_com,
                )
            else:
                raise IngestError(f'Unsupported file type "{kind}" for "{disp}".')
            pages.extend(ps)
            notes.extend(pnotes)

        is_single_pdf = len(work_items) == 1 and work_items[0][2] == 'pdf'
        job = Job(
            job_id=job_id,
            out_dir=out_dir,
            pages=pages,
            notes=notes,
            sources=source_meta,
            has_pdf=any(p.kind == 'pdf' for p in pages),
            is_single_pdf=is_single_pdf,
            single_pdf_path=os.path.relpath(work_items[0][0], out_dir) if is_single_pdf else None,
        )
        job.save()
        return job
