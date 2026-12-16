"""Magic-byte + extension file type detection (never trust extension alone)."""
import os
import zipfile

from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError

SUPPORTED_EXTENSIONS = {
    '.pdf', '.png', '.jpg', '.jpeg', '.webp',
    '.xlsx', '.xls', '.csv',
    '.docx', '.doc', '.pptx', '.ppt',
    '.zip',
}

MACRO_EXTENSIONS = {
    '.docm', '.xlsm', '.pptm', '.dotm', '.xltm', '.potm', '.xlsb',
}

EXECUTABLE_EXTENSIONS = {
    '.exe', '.bat', '.cmd', '.ps1', '.vbs', '.vbe', '.js', '.jse',
    '.msi', '.scr', '.dll', '.com', '.pif', '.sh', '.hta',
}

OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
ZIP_MAGICS = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')


def _inspect_zip_kind(path: str, ext: str, limits: Limits) -> str:
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            infos = zf.infolist()
            if len(infos) > limits.zip_max_entries:
                raise SecurityError(f'Archive has too many entries ({len(infos)} > {limits.zip_max_entries}).')
            names = [i.filename.replace('\\', '/') for i in infos]
            lower_names = {n.lower() for n in names}
            if any(n.endswith('vbaproject.bin') for n in lower_names):
                raise SecurityError('Macro-enabled Office files are not supported for security reasons.')
            if '[content_types].xml' in lower_names:
                if any(n.startswith('word/document') for n in lower_names):
                    kind = 'docx'
                elif any(n.startswith('xl/workbook') for n in lower_names):
                    kind = 'xlsx'
                elif any(n.startswith('ppt/presentation') for n in lower_names):
                    kind = 'pptx'
                else:
                    raise IngestError('Unsupported Office Open XML file.')
                if ext and ext != f'.{kind}':
                    raise SecurityError(f'File extension "{ext}" does not match content type ({kind}).')
                return kind
            if ext and ext != '.zip':
                raise SecurityError(f'File extension "{ext}" does not match ZIP archive content.')
            return 'zip'
    except SecurityError:
        raise
    except zipfile.BadZipFile as e:
        raise IngestError(f'Corrupt or invalid ZIP/Office file: {e}') from e


def _looks_like_html(head: bytes) -> bool:
    low = head.lstrip().lower()
    return low.startswith((b'<!doctype html', b'<html', b'<head', b'<body', b'<script'))


def _looks_like_text(head: bytes) -> bool:
    if not head:
        return False
    # UTF-16 / UTF-32 BOMs legitimately contain null bytes
    if head.startswith((b'\xff\xfe', b'\xfe\xff', b'\x00\x00\xfe\xff', b'\xff\xfe\x00\x00')):
        return True
    if b'\x00' in head:
        return False
    # Reject Windows/ELF executables
    if head.startswith((b'MZ', b'\x7fELF')):
        return False
    return True


def detect_file(path: str, declared_name: str | None = None, limits: Limits = DEFAULT_LIMITS) -> str:
    """Return normalized kind: pdf, png, jpeg, webp, xlsx, xls, csv, docx, doc, pptx, ppt, zip."""
    name = declared_name or os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()

    if ext in MACRO_EXTENSIONS:
        raise SecurityError(f'Macro-enabled files ({ext}) are blocked. Save as .docx, .xlsx, or .pptx without macros.')
    if ext in EXECUTABLE_EXTENSIONS:
        raise SecurityError(f'Executable or script files ({ext}) are not allowed.')
    if ext and ext not in SUPPORTED_EXTENSIONS:
        raise IngestError(f'Unsupported file type "{ext}".')

    with open(path, 'rb') as f:
        head = f.read(4096)
    if not head:
        raise IngestError(f'File "{name}" is empty.')

    if _looks_like_html(head):
        raise IngestError(f'"{name}" is an HTML web page, not a supported catalogue file.')

    if head[:5] == b'%PDF-' or b'%PDF-' in head[:64]:
        if ext and ext != '.pdf':
            raise SecurityError(f'File extension "{ext}" does not match PDF content.')
        return 'pdf'

    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        if ext and ext != '.png':
            raise SecurityError(f'File extension "{ext}" does not match PNG content.')
        return 'png'

    if head.startswith(b'\xff\xd8\xff'):
        if ext and ext not in ('.jpg', '.jpeg'):
            raise SecurityError(f'File extension "{ext}" does not match JPEG content.')
        return 'jpeg'

    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        if ext and ext != '.webp':
            raise SecurityError(f'File extension "{ext}" does not match WEBP content.')
        return 'webp'

    if head.startswith(OLE2_MAGIC):
        if ext in ('.xls', '.doc', '.ppt'):
            return ext[1:]
        raise IngestError(
            f'Legacy binary Office file "{name}" must have a .xls, .doc, or .ppt extension.'
        )

    if any(head.startswith(m) for m in ZIP_MAGICS):
        return _inspect_zip_kind(path, ext, limits)

    if ext == '.csv' or (not ext and _looks_like_text(head)):
        if not _looks_like_text(head):
            raise SecurityError(f'File "{name}" contains binary data and is not a valid CSV.')
        return 'csv'

    raise IngestError(f'Could not verify "{name}" as a supported format (magic bytes mismatch).')
