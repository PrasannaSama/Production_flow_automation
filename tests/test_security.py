"""Security tests: magic bytes, macros, ZIP bombs/traversal/symlinks, and SSRF URL safeguards."""
import io
import os
import stat
import zipfile

from PIL import Image
import pytest

import fixtures
import ingest
from ingest import IngestError, Limits, SecurityError
from ingest.detect import detect_file
from ingest.safe_url import download_url, is_public_ip, resolve_public_ips, validate_url_syntax
from ingest.safe_zip import extract_zip


# --------------------------------------------------------------------------- Magic bytes & file types
def test_magic_byte_and_macro_blocks(tmp_path):
    # EXE disguised as PNG
    bad_png = str(tmp_path / 'evil.png')
    with open(bad_png, 'wb') as f:
        f.write(b'MZ\x90\x00' + b'\x00' * 100)
    with pytest.raises(IngestError):
        detect_file(bad_png)

    # HTML disguised as PDF
    bad_pdf = str(tmp_path / 'login.pdf')
    with open(bad_pdf, 'wb') as f:
        f.write(b'<!DOCTYPE html><html><body>Login</body></html>')
    with pytest.raises(IngestError, match='HTML'):
        detect_file(bad_pdf)

    # PDF disguised as CSV
    bad_csv = str(tmp_path / 'fake.csv')
    with open(bad_csv, 'wb') as f:
        f.write(b'%PDF-1.7\n1 0 obj\n')
    with pytest.raises(SecurityError, match='does not match PDF'):
        detect_file(bad_csv)

    # Macro extensions blocked
    docm = str(tmp_path / 'macro.docm')
    with open(docm, 'wb') as f:
        f.write(b'PK\x03\x04dummy')
    with pytest.raises(SecurityError, match='Macro-enabled'):
        detect_file(docm)

    # DOCX containing vbaProject.bin blocked even with .docx extension
    sneaky_docx = str(tmp_path / 'sneaky.docx')
    with zipfile.ZipFile(sneaky_docx, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        zf.writestr('word/document.xml', '<w:document/>')
        zf.writestr('word/vbaProject.bin', b'\x00' * 64)
    with pytest.raises(SecurityError, match='Macro-enabled'):
        detect_file(sneaky_docx)


def test_image_decompression_bomb_blocked(tmp_path):
    # Tiny compressed PNG claiming huge dimensions or exceeding max_image_pixels
    p = str(tmp_path / 'large.png')
    Image.new('RGB', (2000, 2000), (255, 255, 255)).save(p, 'PNG')
    limits = Limits(max_image_pixels=1_000_000)  # 1 MP limit -> 4 MP image blocked
    with pytest.raises(SecurityError, match='decompression bomb|safety limit'):
        ingest.build_job([ingest.FileInput(name='large.png', path=p)], str(tmp_path / 'work'), limits=limits)


# --------------------------------------------------------------------------- ZIP safeguards
@pytest.mark.parametrize('evil_name', ['../evil.png', 'a/../../evil.png', '/etc/passwd', 'C:\\Windows\\evil.png', 'CON.png'])
def test_zip_path_traversal_blocked(tmp_path, evil_name):
    zp = str(tmp_path / 'trav.zip')
    with zipfile.ZipFile(zp, 'w') as zf:
        zf.writestr(evil_name, fixtures.png_bytes(fixtures.product_picture()))
    with pytest.raises(SecurityError):
        extract_zip(zp, str(tmp_path / 'out'))


def test_zip_symlink_blocked(tmp_path):
    zp = str(tmp_path / 'sym.zip')
    with zipfile.ZipFile(zp, 'w') as zf:
        zi = zipfile.ZipInfo('link.png')
        zi.create_system = 3  # Unix
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, '/etc/passwd')
    with pytest.raises(SecurityError, match='symbolic link'):
        extract_zip(zp, str(tmp_path / 'out'))


def test_zip_bomb_ratio_and_entry_count_and_nesting(tmp_path):
    # 1. Ratio bomb: 500 KB of zeros compresses to ~500 bytes (> 100:1 ratio)
    zp_bomb = str(tmp_path / 'bomb.zip')
    with zipfile.ZipFile(zp_bomb, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('zeros.csv', b'0' * (512 * 1024))
    with pytest.raises(SecurityError, match='ratio'):
        extract_zip(zp_bomb, str(tmp_path / 'out1'), limits=Limits(zip_max_ratio=50.0))

    # 2. Entry count cap
    zp_many = str(tmp_path / 'many.zip')
    with zipfile.ZipFile(zp_many, 'w') as zf:
        for i in range(6):
            zf.writestr(f'f{i}.csv', 'a,b\n1,2\n')
    with pytest.raises(SecurityError, match='entry count'):
        extract_zip(zp_many, str(tmp_path / 'out2'), limits=Limits(zip_max_entries=5))

    # 3. Depth 2 nested archive blocked
    d2 = io.BytesIO()
    with zipfile.ZipFile(d2, 'w') as zf:
        zf.writestr('leaf.csv', 'Code,Price\nKS2311,100\n')
    d1 = io.BytesIO()
    with zipfile.ZipFile(d1, 'w') as zf:
        zf.writestr('d2.zip', d2.getvalue())
    zp_deep = str(tmp_path / 'deep.zip')
    with zipfile.ZipFile(zp_deep, 'w') as zf:
        zf.writestr('d1.zip', d1.getvalue())
    with pytest.raises(SecurityError, match='depth'):
        extract_zip(zp_deep, str(tmp_path / 'out3'), limits=Limits(zip_max_depth=1))


def test_zip_encrypted_entry_skipped_with_note(tmp_path, monkeypatch):
    zp = str(tmp_path / 'enc.zip')
    with zipfile.ZipFile(zp, 'w') as zf:
        zf.writestr('secret.csv', b'encrypted')
        zf.writestr('ok.csv', 'Code,Price\nKS2311,100\n')
    # Simulate an encrypted central-directory entry (flag_bits & 0x1)
    orig_infolist = zipfile.ZipFile.infolist

    def patched_infolist(self):
        infos = orig_infolist(self)
        for info in infos:
            if info.filename == 'secret.csv':
                info.flag_bits |= 0x1
        return infos

    monkeypatch.setattr(zipfile.ZipFile, 'infolist', patched_infolist)
    files, notes = extract_zip(zp, str(tmp_path / 'out'))
    assert len(files) == 1
    assert any('encrypted' in n.lower() for n in notes)


# --------------------------------------------------------------------------- URL / SSRF safeguards
@pytest.mark.parametrize('bad_url', [
    'file:///etc/passwd',
    'ftp://example.com/a.pdf',
    'javascript:alert(1)',
    'https://user:pass@example.com/a.pdf',
    'https://example.com:8443/a.pdf',
    'http://example.com:8080/a.pdf',
])
def test_url_syntax_blocks(bad_url):
    with pytest.raises(SecurityError):
        validate_url_syntax(bad_url)


@pytest.mark.parametrize('bad_ip', [
    '127.0.0.1', '10.0.0.1', '172.16.5.4', '192.168.1.10',
    '169.254.169.254', '100.64.0.1', '0.0.0.0', '224.0.0.1',
    '::1', 'fc00::1', 'fe80::1', '::ffff:127.0.0.1', '::ffff:169.254.169.254',
])
def test_private_ips_blocked(bad_ip):
    assert is_public_ip(bad_ip) is False


@pytest.mark.parametrize('obfuscated', ['2130706433', '0177.0.0.1', '0x7f000001', '127.0.0.1'])
def test_obfuscated_loopback_ips_blocked(obfuscated):
    with pytest.raises(SecurityError):
        resolve_public_ips(obfuscated, 443)


def test_dns_rebinding_private_ip_blocked():
    def fake_dns(host, port, type=None):
        return [(2, 1, 6, '', ('192.168.0.5', port))]
    with pytest.raises(SecurityError, match='non-public IP'):
        resolve_public_ips('evil.example.com', 443, resolver=fake_dns)


class _FakeHeaders:
    def __init__(self, d):
        self._d = {k.lower(): v for k, v in d.items()}

    def get(self, k, default=None):
        return self._d.get(k.lower(), default)


class _FakeResponse:
    def __init__(self, status, headers, body=b''):
        self.status = status
        self.headers = _FakeHeaders(headers)
        self._buf = io.BytesIO(body)

    def getheader(self, k, default=None):
        return self.headers.get(k, default)

    def read(self, n=-1):
        return self._buf.read(n)


class _FakeConn:
    def close(self):
        pass


def _public_dns(host, port, type=None):
    return [(2, 1, 6, '', ('93.184.216.34', port))]


def test_url_redirects_html_size_and_valid_download(tmp_path):
    # 1. Redirect to private IP blocked
    def tr_redir_priv(scheme, ip, host, port, target, timeout):
        return _FakeConn(), _FakeResponse(302, {'Location': 'http://127.0.0.1/secret.pdf'})

    with pytest.raises(SecurityError):
        download_url('https://example.com/cat.pdf', str(tmp_path / 'd1'), _resolver=_public_dns, _transport=tr_redir_priv)

    # 2. HTTPS -> HTTP downgrade redirect blocked
    def tr_downgrade(scheme, ip, host, port, target, timeout):
        return _FakeConn(), _FakeResponse(302, {'Location': 'http://example.com/cat.pdf'})

    with pytest.raises(SecurityError, match='HTTPS to HTTP'):
        download_url('https://example.com/cat.pdf', str(tmp_path / 'd2'), _resolver=_public_dns, _transport=tr_downgrade)

    # 3. HTML page rejected clearly
    def tr_html(scheme, ip, host, port, target, timeout):
        return _FakeConn(), _FakeResponse(200, {'Content-Type': 'text/html; charset=utf-8'}, b'<html>hi</html>')

    with pytest.raises(IngestError, match='web page'):
        download_url('https://example.com/view', str(tmp_path / 'd3'), _resolver=_public_dns, _transport=tr_html)

    # 4. Streaming cap enforced even without Content-Length
    def tr_big(scheme, ip, host, port, target, timeout):
        return _FakeConn(), _FakeResponse(200, {'Content-Type': 'image/png'}, b'\x89PNG\r\n\x1a\n' + b'A' * 2048)

    with pytest.raises(IngestError, match='limit'):
        download_url(
            'https://example.com/a.png', str(tmp_path / 'd4'),
            limits=Limits(max_url_bytes=1024), _resolver=_public_dns, _transport=tr_big,
        )

    # 5. Valid PNG download succeeds
    png_data = fixtures.png_bytes(fixtures.product_picture())

    def tr_ok(scheme, ip, host, port, target, timeout):
        return _FakeConn(), _FakeResponse(200, {'Content-Type': 'image/png', 'Content-Disposition': 'attachment; filename="prod.png"'}, png_data)

    dl = download_url('https://example.com/download', str(tmp_path / 'd5'), _resolver=_public_dns, _transport=tr_ok)
    assert dl.filename == 'prod.png'
    assert dl.kind == 'png'
    assert os.path.exists(dl.path)


def test_ooxml_external_relationship_rejected(tmp_path):
    from ingest.safe_zip import check_ooxml_zip
    docx = str(tmp_path / 'ext.docx')
    with zipfile.ZipFile(docx, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        zf.writestr(
            'word/_rels/document.xml.rels',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            'Target="http://evil.example/leak.png" TargetMode="External"/>'
            '</Relationships>',
        )
    with pytest.raises(SecurityError, match='external relationship'):
        check_ooxml_zip(docx)
