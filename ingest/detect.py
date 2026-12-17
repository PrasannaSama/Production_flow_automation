"""Magic-byte + extension file type detection (never trust extension alone)."""
# Use os.path for extension/basename parsing and zipfile to inspect OOXML/ZIP containers.
import os
import zipfile

# Import shared limits and error types so detection enforces consistent security policies.
from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError

# Allow-list of file extensions the ingest pipeline knows how to process.
SUPPORTED_EXTENSIONS = {
    '.pdf', '.png', '.jpg', '.jpeg', '.webp',
    '.xlsx', '.xls', '.csv',
    '.docx', '.doc', '.pptx', '.ppt',
    '.zip',
}

# Explicitly block macro-enabled Office formats to prevent embedded VBA execution.
MACRO_EXTENSIONS = {
    '.docm', '.xlsm', '.pptm', '.dotm', '.xltm', '.potm', '.xlsb',
}

# Explicitly block executable and script extensions to reject dangerous payloads early.
EXECUTABLE_EXTENSIONS = {
    '.exe', '.bat', '.cmd', '.ps1', '.vbs', '.vbe', '.js', '.jse',
    '.msi', '.scr', '.dll', '.com', '.pif', '.sh', '.hta',
}

# Magic header for legacy binary Microsoft Office (OLE2 Compound File) documents.
OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
# Magic headers for standard, empty, and spanned ZIP archives (also used by OOXML).
ZIP_MAGICS = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')


def _inspect_zip_kind(path: str, ext: str, limits: Limits) -> str:
    """Inspect a ZIP container's internal structure to distinguish plain ZIPs from OOXML documents and block macros."""
    try:
        # Open the archive read-only to inspect its central directory without extracting files.
        with zipfile.ZipFile(path, 'r') as zf:
            infos = zf.infolist()
            # Reject archives exceeding entry count limits before iterating filenames.
            if len(infos) > limits.zip_max_entries:
                raise SecurityError(f'Archive has too many entries ({len(infos)} > {limits.zip_max_entries}).')
            # Normalize Windows backslashes so path checks work consistently across platforms.
            names = [i.filename.replace('\\', '/') for i in infos]
            # Lowercase all entry names for case-insensitive OOXML and macro detection.
            lower_names = {n.lower() for n in names}
            # Block any OOXML file containing a VBA macro binary, regardless of extension.
            if any(n.endswith('vbaproject.bin') for n in lower_names):
                raise SecurityError('Macro-enabled Office files are not supported for security reasons.')
            # Presence of [Content_Types].xml indicates an Office Open XML package.
            if '[content_types].xml' in lower_names:
                # Identify the specific Office document type by its primary part path.
                if any(n.startswith('word/document') for n in lower_names):
                    kind = 'docx'
                elif any(n.startswith('xl/workbook') for n in lower_names):
                    kind = 'xlsx'
                elif any(n.startswith('ppt/presentation') for n in lower_names):
                    kind = 'pptx'
                else:
                    raise IngestError('Unsupported Office Open XML file.')
                # Ensure a declared extension matches the actual OOXML payload to prevent spoofing.
                if ext and ext != f'.{kind}':
                    raise SecurityError(f'File extension "{ext}" does not match content type ({kind}).')
                return kind
            # Non-OOXML ZIP containers must not masquerade under another extension.
            if ext and ext != '.zip':
                raise SecurityError(f'File extension "{ext}" does not match ZIP archive content.')
            return 'zip'
    except SecurityError:
        # Propagate security policy violations directly without wrapping them as generic errors.
        raise
    except zipfile.BadZipFile as e:
        # Convert malformed archive errors into user-facing IngestError messages.
        raise IngestError(f'Corrupt or invalid ZIP/Office file: {e}') from e


def _looks_like_html(head: bytes) -> bool:
    """Detect HTML payloads (such as error pages or login walls) masquerading as documents."""
    # Strip leading whitespace and lowercase so tag matching is format-insensitive.
    low = head.lstrip().lower()
    return low.startswith((b'<!doctype html', b'<html', b'<head', b'<body', b'<script'))


def _looks_like_text(head: bytes) -> bool:
    """Verify that a file header looks like plain text rather than binary or executable data."""
    if not head:
        return False
    # UTF-16 / UTF-32 BOMs legitimately contain null bytes
    if head.startswith((b'\xff\xfe', b'\xfe\xff', b'\x00\x00\xfe\xff', b'\xff\xfe\x00\x00')):
        return True
    # Reject arbitrary binary blobs containing null bytes when no UTF-16/32 BOM is present.
    if b'\x00' in head:
        return False
    # Reject Windows/ELF executables
    if head.startswith((b'MZ', b'\x7fELF')):
        return False
    return True


def detect_file(path: str, declared_name: str | None = None, limits: Limits = DEFAULT_LIMITS) -> str:
    """Verify file type using extension allow-lists and magic bytes, returning a normalized kind."""
    # Prefer the caller-supplied original filename when staged files have sanitized names.
    name = declared_name or os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()

    # Reject macro-enabled, executable, or unsupported extensions before reading file contents.
    if ext in MACRO_EXTENSIONS:
        raise SecurityError(f'Macro-enabled files ({ext}) are blocked. Save as .docx, .xlsx, or .pptx without macros.')
    if ext in EXECUTABLE_EXTENSIONS:
        raise SecurityError(f'Executable or script files ({ext}) are not allowed.')
    if ext and ext not in SUPPORTED_EXTENSIONS:
        raise IngestError(f'Unsupported file type "{ext}".')

    # Read only the leading 4 KB to inspect magic bytes without loading large files into memory.
    with open(path, 'rb') as f:
        head = f.read(4096)
    if not head:
        raise IngestError(f'File "{name}" is empty.')

    # Reject HTML responses early (common when a URL download hits a web page instead of a file).
    if _looks_like_html(head):
        raise IngestError(f'"{name}" is an HTML web page, not a supported catalogue file.')

    # Match PDF signature within the first 64 bytes (allows minor leading junk bytes some generators emit).
    if head[:5] == b'%PDF-' or b'%PDF-' in head[:64]:
        if ext and ext != '.pdf':
            raise SecurityError(f'File extension "{ext}" does not match PDF content.')
        return 'pdf'

    # Match PNG magic signature.
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        if ext and ext != '.png':
            raise SecurityError(f'File extension "{ext}" does not match PNG content.')
        return 'png'

    # Match JPEG SOI + marker prefix.
    if head.startswith(b'\xff\xd8\xff'):
        if ext and ext not in ('.jpg', '.jpeg'):
            raise SecurityError(f'File extension "{ext}" does not match JPEG content.')
        return 'jpeg'

    # Match RIFF/WEBP container header.
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        if ext and ext != '.webp':
            raise SecurityError(f'File extension "{ext}" does not match WEBP content.')
        return 'webp'

    # Match legacy OLE2 binary Office header; require explicit legacy extension since OLE2 wraps multiple formats.
    if head.startswith(OLE2_MAGIC):
        if ext in ('.xls', '.doc', '.ppt'):
            return ext[1:]
        raise IngestError(
            f'Legacy binary Office file "{name}" must have a .xls, .doc, or .ppt extension.'
        )

    # Inspect ZIP-based containers to separate plain ZIPs from docx/xlsx/pptx.
    if any(head.startswith(m) for m in ZIP_MAGICS):
        return _inspect_zip_kind(path, ext, limits)

    # Allow CSV when declared as .csv or extensionless plain text, while blocking binary masquerades.
    if ext == '.csv' or (not ext and _looks_like_text(head)):
        if not _looks_like_text(head):
            raise SecurityError(f'File "{name}" contains binary data and is not a valid CSV.')
        return 'csv'

    # Fail closed if no supported magic-byte signature matched.
    raise IngestError(f'Could not verify "{name}" as a supported format (magic bytes mismatch).')
