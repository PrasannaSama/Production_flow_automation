"""Safe ZIP extraction and OOXML bomb verification."""
import os
import re
import stat
import zipfile

from .detect import SUPPORTED_EXTENSIONS, detect_file
from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
from .pages import WINDOWS_RESERVED

_NATURAL_RE = re.compile(r'(\d+)')


def _natural_key(path: str):
    return [int(p) if p.isdigit() else p.lower() for p in _NATURAL_RE.split(path)]


def _validate_zip_member_path(name: str, dest_dir: str) -> str | None:
    if not name or '\x00' in name:
        raise SecurityError('Archive contains an invalid null-byte entry path.')
    norm = name.replace('\\', '/')
    if norm.startswith('/') or re.match(r'^[A-Za-z]:', norm):
        raise SecurityError(f'Archive contains absolute path "{name}".')
    parts = [p for p in norm.split('/') if p not in ('', '.')]
    if not parts:
        return None
    if any(p == '..' for p in parts):
        raise SecurityError(f'Archive contains path traversal entry "{name}".')
    if any(p.split('.')[0].upper() in WINDOWS_RESERVED for p in parts):
        raise SecurityError(f'Archive contains reserved device filename "{name}".')
    if parts[0] == '__MACOSX' or parts[-1] == '.DS_Store':
        return None
    real_dest = os.path.realpath(dest_dir)
    target = os.path.realpath(os.path.join(real_dest, *parts))
    if os.path.commonpath([real_dest, target]) != real_dest:
        raise SecurityError(f'Archive path escapes destination: "{name}".')
    return target


def check_ooxml_zip(path: str, limits: Limits = DEFAULT_LIMITS) -> None:
    """Verify an OOXML (.docx/.xlsx/.pptx) ZIP container is safe before passing to parsers."""
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            infos = zf.infolist()
            if len(infos) > limits.zip_max_entries:
                raise SecurityError(f'Office file has too many archive entries ({len(infos)}).')
            total_out = 0
            for info in infos:
                if info.is_dir():
                    continue
                if info.filename.lower().endswith('vbaproject.bin'):
                    raise SecurityError('Macro-enabled Office files are blocked.')
                if info.file_size > limits.zip_max_entry_bytes:
                    raise SecurityError('Office XML entry exceeds size limit.')
                entry_out = 0
                with zf.open(info, 'r') as src:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        entry_out += len(chunk)
                        total_out += len(chunk)
                        if entry_out > limits.zip_max_entry_bytes or total_out > limits.zip_max_total_bytes:
                            raise SecurityError('Office file exceeds uncompressed size limit (possible XML/ZIP bomb).')
                        if entry_out > 4096:
                            ratio = entry_out / max(info.compress_size, 1)
                            if ratio > limits.zip_max_ratio:
                                raise SecurityError('Office file compression ratio exceeds safety limit.')
    except SecurityError:
        raise
    except zipfile.BadZipFile as e:
        raise IngestError(f'Corrupt Office file: {e}') from e


class _ZipBudget:
    def __init__(self, limits: Limits):
        self.limits = limits
        self.entries = 0
        self.total_bytes = 0


def extract_zip(
    zip_path: str,
    dest_dir: str,
    limits: Limits = DEFAULT_LIMITS,
    depth: int = 0,
    _budget: _ZipBudget | None = None,
    _prefix: str = '',
) -> tuple[list[tuple[str, str]], list[str]]:
    """Safely extract supported files from a ZIP archive.

    Returns ([(abs_path, display_rel_path), ...], notes) in deterministic natural path order.
    """
    if depth > limits.zip_max_depth:
        raise SecurityError(f'Nested ZIP archives deeper than {limits.zip_max_depth} level(s) are not allowed.')

    budget = _budget or _ZipBudget(limits)
    os.makedirs(dest_dir, exist_ok=True)
    extracted: list[tuple[str, str]] = []
    notes: list[str] = []

    try:
        zf = zipfile.ZipFile(zip_path, 'r')
    except zipfile.BadZipFile as e:
        raise IngestError(f'Invalid or corrupt ZIP archive: {e}') from e

    with zf:
        infos = sorted(zf.infolist(), key=lambda i: _natural_key(i.filename.replace('\\', '/')))
        for info in infos:
            budget.entries += 1
            if budget.entries > limits.zip_max_entries:
                raise SecurityError(
                    f'ZIP archive exceeds maximum entry count ({limits.zip_max_entries}).'
                )
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise SecurityError(f'ZIP archive contains a symbolic link ("{info.filename}"), which is blocked.')
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                notes.append(f'Skipped encrypted ZIP entry: {info.filename}')
                continue

            target = _validate_zip_member_path(info.filename, dest_dir)
            if target is None:
                continue

            rel_display = f'{_prefix}/{info.filename.replace(chr(92), "/")}'.lstrip('/')
            ext = os.path.splitext(target)[1].lower()
            if ext and ext not in SUPPORTED_EXTENSIONS:
                # Still check if it's an explicitly blocked extension vs benign skipped file (like Thumbs.db)
                notes.append(f'Skipped unsupported file in ZIP: {rel_display}')
                continue

            if info.file_size > limits.zip_max_entry_bytes:
                raise SecurityError(
                    f'ZIP entry "{rel_display}" exceeds {limits.zip_max_entry_bytes // (1024 * 1024)} MB limit.'
                )

            os.makedirs(os.path.dirname(target), exist_ok=True)
            entry_out = 0
            try:
                with zf.open(info, 'r') as src, open(target, 'wb') as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        entry_out += len(chunk)
                        budget.total_bytes += len(chunk)
                        if entry_out > limits.zip_max_entry_bytes:
                            raise SecurityError(f'ZIP entry "{rel_display}" exceeded size limit during extraction.')
                        if budget.total_bytes > limits.zip_max_total_bytes:
                            raise SecurityError(
                                f'ZIP archive total unpacked size exceeded {limits.zip_max_total_bytes // (1024 * 1024)} MB.'
                            )
                        if entry_out > 4096:
                            ratio = entry_out / max(info.compress_size, 1)
                            if ratio > limits.zip_max_ratio:
                                raise SecurityError(
                                    f'ZIP entry "{rel_display}" compression ratio exceeded {limits.zip_max_ratio}:1 (possible ZIP bomb).'
                                )
                        dst.write(chunk)
            except Exception:
                if os.path.exists(target):
                    try:
                        os.remove(target)
                    except OSError:
                        pass
                raise

            # Verify magic bytes of extracted file
            try:
                kind = detect_file(target, declared_name=os.path.basename(target), limits=limits)
            except SecurityError:
                raise
            except IngestError as e:
                notes.append(f'Skipped "{rel_display}": {e}')
                continue

            if kind == 'zip':
                if depth >= limits.zip_max_depth:
                    raise SecurityError(
                        f'Nested ZIP "{rel_display}" exceeds maximum nesting depth ({limits.zip_max_depth}).'
                    )
                sub_dir = os.path.join(dest_dir, f'_nested_{budget.entries}')
                sub_files, sub_notes = extract_zip(
                    target, sub_dir, limits=limits, depth=depth + 1, _budget=budget, _prefix=rel_display
                )
                extracted.extend(sub_files)
                notes.extend(sub_notes)
            else:
                extracted.append((target, rel_display))

    return extracted, notes
