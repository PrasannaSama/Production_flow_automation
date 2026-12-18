"""Safe ZIP extraction and OOXML bomb verification."""
import os
import re
import stat
import zipfile

import defusedxml.ElementTree as ET

from .detect import SUPPORTED_EXTENSIONS, detect_file
from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
from .pages import WINDOWS_RESERVED

_NATURAL_RE = re.compile(r'(\d+)')


def _natural_key(path: str):
    """Split a path into case-folded text and integer chunks for human-natural sorting.

    Exists so archive entries like page2.png sort before page10.png deterministically.
    """
    return [int(p) if p.isdigit() else p.lower() for p in _NATURAL_RE.split(path)]


def _validate_zip_member_path(name: str, dest_dir: str) -> str | None:
    """Validate a ZIP member path against traversal, absolute paths, and reserved names.

    Exists to prevent Zip Slip attacks and OS-specific filename hazards before extraction;
    returns the resolved destination path or None for benign metadata entries to skip.
    """
    # Reject empty names or embedded NUL bytes that can truncate C-level path APIs
    if not name or '\x00' in name:
        raise SecurityError('Archive contains an invalid null-byte entry path.')
    # Normalize Windows backslashes so path checks work uniformly across platforms
    norm = name.replace('\\', '/')
    # Block Unix root-relative paths and Windows drive-letter paths
    if norm.startswith('/') or re.match(r'^[A-Za-z]:', norm):
        raise SecurityError(f'Archive contains absolute path "{name}".')
    # Split into clean path segments, stripping empty and current-dir components
    parts = [p for p in norm.split('/') if p not in ('', '.')]
    if not parts:
        return None
    # Block parent-directory traversal segments
    if any(p == '..' for p in parts):
        raise SecurityError(f'Archive contains path traversal entry "{name}".')
    # Block Windows reserved device names (e.g. CON, PRN, NUL) in any path component
    if any(p.split('.')[0].upper() in WINDOWS_RESERVED for p in parts):
        raise SecurityError(f'Archive contains reserved device filename "{name}".')
    # Ignore macOS resource-fork and Finder metadata entries rather than failing or extracting them
    if parts[0] == '__MACOSX' or parts[-1] == '.DS_Store':
        return None
    # Resolve symlinks on both destination and target to verify containment via commonpath
    real_dest = os.path.realpath(dest_dir)
    target = os.path.realpath(os.path.join(real_dest, *parts))
    if os.path.commonpath([real_dest, target]) != real_dest:
        raise SecurityError(f'Archive path escapes destination: "{name}".')
    return target


def check_ooxml_zip(path: str, limits: Limits = DEFAULT_LIMITS) -> None:
    """Verify an OOXML (.docx/.xlsx/.pptx) ZIP container is safe before passing to parsers.

    Exists to catch ZIP/XML bombs, oversized entries, and macro-enabled VBA payloads
    before third-party libraries (python-docx, openpyxl, python-pptx) parse the archive.
    """
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            infos = zf.infolist()
            # Reject archives with excessive entry counts to bound memory and CPU usage
            if len(infos) > limits.zip_max_entries:
                raise SecurityError(f'Office file has too many archive entries ({len(infos)}).')
            total_out = 0
            for info in infos:
                # Directory entries carry no compressed payload
                if info.is_dir():
                    continue
                # Block VBA macro binaries embedded in Office files
                if info.filename.lower().endswith('vbaproject.bin'):
                    raise SecurityError('Macro-enabled Office files are blocked.')
                # Fast-fail on declared uncompressed size before streaming
                if info.file_size > limits.zip_max_entry_bytes:
                    raise SecurityError('Office XML entry exceeds size limit.')
                entry_out = 0
                is_rels = info.filename.lower().endswith('.rels')
                rels_buf = bytearray() if is_rels else None
                # Stream-decompress each entry in 64 KiB chunks to detect spoofed headers / bombs
                with zf.open(info, 'r') as src:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        entry_out += len(chunk)
                        total_out += len(chunk)
                        # Enforce both per-entry and cumulative uncompressed byte caps
                        if entry_out > limits.zip_max_entry_bytes or total_out > limits.zip_max_total_bytes:
                            raise SecurityError('Office file exceeds uncompressed size limit (possible XML/ZIP bomb).')
                        # Check compression ratio only after 4 KiB so tiny XML files don't false-positive
                        if entry_out > 4096:
                            ratio = entry_out / max(info.compress_size, 1)
                            if ratio > limits.zip_max_ratio:
                                raise SecurityError('Office file compression ratio exceeds safety limit.')
                        if rels_buf is not None:
                            rels_buf.extend(chunk)
                if rels_buf is not None:
                    try:
                        root = ET.fromstring(bytes(rels_buf))
                    except ET.ParseError as e:
                        raise IngestError(f'Corrupt Office relationship XML "{info.filename}": {e}') from e
                    except Exception as e:
                        raise SecurityError(f'Unsafe Office relationship XML "{info.filename}": {e}') from e
                    for el in root.iter():
                        if el.tag.split('}')[-1] == 'Relationship':
                            if el.attrib.get('TargetMode', '').strip().lower() == 'external':
                                raise SecurityError(
                                    f'Office file contains external relationship in "{info.filename}", which is blocked.'
                                )
    except SecurityError:
        raise
    except zipfile.BadZipFile as e:
        raise IngestError(f'Corrupt Office file: {e}') from e


class _ZipBudget:
    """Shared counter tracking cumulative entry count and unpacked bytes across nested ZIPs.

    Exists so recursive extraction of nested archives cannot multiply the per-archive limits.
    """

    def __init__(self, limits: Limits):
        """Initialize budget trackers against the configured Limits."""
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

    Exists to unpack user-uploaded archives while defending against Zip Slip,
    symlinks, ZIP bombs, unsupported files, and excessive nesting.
    Returns ([(abs_path, display_rel_path), ...], notes) in deterministic natural path order.
    """
    # Enforce maximum archive recursion depth to prevent nested-ZIP DoS
    if depth > limits.zip_max_depth:
        raise SecurityError(f'Nested ZIP archives deeper than {limits.zip_max_depth} level(s) are not allowed.')

    # Share a single budget across recursive calls so nested archives share total limits
    budget = _budget or _ZipBudget(limits)
    os.makedirs(dest_dir, exist_ok=True)
    extracted: list[tuple[str, str]] = []
    notes: list[str] = []

    try:
        zf = zipfile.ZipFile(zip_path, 'r')
    except zipfile.BadZipFile as e:
        raise IngestError(f'Invalid or corrupt ZIP archive: {e}') from e

    with zf:
        # Sort entries naturally so extracted documents/pages appear in predictable human order
        infos = sorted(zf.infolist(), key=lambda i: _natural_key(i.filename.replace('\\', '/')))
        for info in infos:
            # Count every entry (including skipped ones) against the entry-count budget
            budget.entries += 1
            if budget.entries > limits.zip_max_entries:
                raise SecurityError(
                    f'ZIP archive exceeds maximum entry count ({limits.zip_max_entries}).'
                )
            # Extract Unix file mode bits to detect and block symbolic links
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise SecurityError(f'ZIP archive contains a symbolic link ("{info.filename}"), which is blocked.')
            # Skip directory entries; parent directories are created on demand for files
            if info.is_dir():
                continue
            # Bit 0 of flag_bits indicates encryption; skip rather than prompting for passwords
            if info.flag_bits & 0x1:
                notes.append(f'Skipped encrypted ZIP entry: {info.filename}')
                continue

            # Validate entry path against traversal/reserved names; None means benign metadata
            target = _validate_zip_member_path(info.filename, dest_dir)
            if target is None:
                continue

            # Build a clean forward-slash display path (preserving nested archive prefixes)
            rel_display = f'{_prefix}/{info.filename.replace(chr(92), "/")}'.lstrip('/')
            ext = os.path.splitext(target)[1].lower()
            if ext and ext not in SUPPORTED_EXTENSIONS:
                # Still check if it's an explicitly blocked extension vs benign skipped file (like Thumbs.db)
                notes.append(f'Skipped unsupported file in ZIP: {rel_display}')
                continue

            # Reject entries whose declared uncompressed size already exceeds the per-entry cap
            if info.file_size > limits.zip_max_entry_bytes:
                raise SecurityError(
                    f'ZIP entry "{rel_display}" exceeds {limits.zip_max_entry_bytes // (1024 * 1024)} MB limit.'
                )

            os.makedirs(os.path.dirname(target), exist_ok=True)
            entry_out = 0
            try:
                # Stream-extract in 64 KiB chunks while enforcing byte and compression-ratio caps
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
                        # Only evaluate compression ratio after 4 KiB to avoid false alarms on tiny files
                        if entry_out > 4096:
                            ratio = entry_out / max(info.compress_size, 1)
                            if ratio > limits.zip_max_ratio:
                                raise SecurityError(
                                    f'ZIP entry "{rel_display}" compression ratio exceeded {limits.zip_max_ratio}:1 (possible ZIP bomb).'
                                )
                        dst.write(chunk)
            except Exception:
                # Remove any partially written output file if extraction or validation fails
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
                # Check depth before recursing into a nested archive
                if depth >= limits.zip_max_depth:
                    raise SecurityError(
                        f'Nested ZIP "{rel_display}" exceeds maximum nesting depth ({limits.zip_max_depth}).'
                    )
                # Isolate nested archive contents in a unique subdirectory per entry index
                sub_dir = os.path.join(dest_dir, f'_nested_{budget.entries}')
                sub_files, sub_notes = extract_zip(
                    target, sub_dir, limits=limits, depth=depth + 1, _budget=budget, _prefix=rel_display
                )
                extracted.extend(sub_files)
                notes.extend(sub_notes)
            else:
                extracted.append((target, rel_display))

    return extracted, notes
