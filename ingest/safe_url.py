"""SSRF-safe URL validator and downloader with DNS pinning and strict redirect/size checks."""
from dataclasses import dataclass
import http.client
import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.parse

from .detect import detect_file
from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
from .pages import sanitize_filename

_CGNAT_NET = ipaddress.ip_network('100.64.0.0/10')


def is_public_ip(ip_str: str) -> bool:
    """True only if ip_str is a globally routable public unicast IP (blocks private, loopback, link-local, CGNAT, etc.)."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_public_ip(str(ip.ipv4_mapped))
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _normalize_ip_literal(host: str) -> str | None:
    """Catch decimal (2130706433), hex (0x7f000001), or octal (0177.0.0.1) IPv4 forms as well as standard IPv4/v6."""
    h = host.strip('[]')
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(h)
        return socket.inet_ntoa(packed)
    except OSError:
        return None


def validate_url_syntax(url: str) -> urllib.parse.SplitResult:
    url = (url or '').strip()
    if not url:
        raise IngestError('Please enter a URL.')
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ('http', 'https'):
        raise SecurityError(f'Unsupported URL scheme "{parts.scheme or "none"}". Only http:// and https:// are allowed.')
    if parts.username or parts.password:
        raise SecurityError('URLs containing a username or password are not allowed.')
    if not parts.hostname:
        raise IngestError('URL is missing a hostname.')
    port = parts.port
    if port is not None and ((scheme == 'http' and port != 80) or (scheme == 'https' and port != 443)):
        raise SecurityError(f'Port {port} is not allowed. Only standard ports 80 and 443 are permitted.')
    return parts


def resolve_public_ips(host: str, port: int, resolver=None) -> list[str]:
    lit = _normalize_ip_literal(host)
    if lit is not None:
        if not is_public_ip(lit):
            raise SecurityError(f'Access to private or non-public IP "{host}" is blocked.')
        return [lit]

    getaddr = resolver or socket.getaddrinfo
    try:
        infos = getaddr(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise IngestError(f'Could not resolve host "{host}": {e}') from e

    ips: list[str] = []
    for info in infos:
        ip_str = info[4][0].split('%')[0]
        if not is_public_ip(ip_str):
            raise SecurityError(f'Host "{host}" resolves to non-public IP "{ip_str}", which is blocked.')
        if ip_str not in ips:
            ips.append(ip_str)
    if not ips:
        raise IngestError(f'No IP addresses found for "{host}".')
    return ips


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, pinned_ip: str, original_host: str, port: int, timeout: float):
        super().__init__(original_host, port=port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, pinned_ip: str, original_host: str, port: int, timeout: float, context: ssl.SSLContext):
        super().__init__(original_host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._sni_host = original_host

    def connect(self):
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(raw, server_hostname=self._sni_host)


def _filename_from_response(url_path: str, headers) -> str:
    cd = headers.get('Content-Disposition') or headers.get('content-disposition') or ''
    m = re.search(r"filename\*=(?:UTF-8''|utf-8'')?([^\s;]+)", cd)
    if m:
        return sanitize_filename(urllib.parse.unquote(m.group(1).strip('"\'')), fallback='download')
    m = re.search(r'filename="([^"]+)"|filename=([^\s;]+)', cd)
    if m:
        return sanitize_filename(m.group(1) or m.group(2), fallback='download')
    tail = urllib.parse.unquote(os.path.basename(url_path.rstrip('/')))
    return sanitize_filename(tail or 'download', fallback='download')


def _default_transport(scheme: str, pinned_ip: str, host: str, port: int, target: str, timeout: float):
    headers = {
        'Host': host,
        'User-Agent': 'SellerProductUploadTool/1.0',
        'Accept': '*/*',
        'Accept-Encoding': 'identity',
        'Connection': 'close',
    }
    if scheme == 'https':
        ctx = ssl.create_default_context()
        conn = _PinnedHTTPSConnection(pinned_ip, host, port, timeout, ctx)
    else:
        conn = _PinnedHTTPConnection(pinned_ip, host, port, timeout)
    conn.request('GET', target, headers=headers)
    resp = conn.getresponse()
    return conn, resp


@dataclass
class DownloadedFile:
    path: str
    filename: str
    kind: str
    final_url: str


def download_url(
    url: str,
    dest_dir: str,
    limits: Limits = DEFAULT_LIMITS,
    _resolver=None,
    _transport=None,
) -> DownloadedFile:
    """Safely download a direct supported file URL into dest_dir."""
    os.makedirs(dest_dir, exist_ok=True)
    current = url
    deadline = time.monotonic() + limits.url_total_timeout
    transport = _transport or _default_transport

    for hop in range(limits.url_max_redirects + 1):
        parts = validate_url_syntax(current)
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port or (443 if scheme == 'https' else 80)
        ips = resolve_public_ips(host, port, resolver=_resolver)
        pinned_ip = ips[0]
        target = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise IngestError('Download timed out.')

        conn, resp = transport(scheme, pinned_ip, host, port, target, min(limits.url_connect_timeout, remaining))
        try:
            status = resp.status
            if status in (301, 302, 303, 307, 308):
                loc = resp.getheader('Location')
                if not loc:
                    raise IngestError(f'Redirect ({status}) missing Location header.')
                nxt = urllib.parse.urljoin(current, loc)
                nxt_parts = validate_url_syntax(nxt)
                if scheme == 'https' and nxt_parts.scheme.lower() == 'http':
                    raise SecurityError('Unsafe redirect from HTTPS to HTTP was blocked.')
                if hop >= limits.url_max_redirects:
                    raise SecurityError(f'Too many redirects (more than {limits.url_max_redirects}).')
                current = nxt
                continue

            if status != 200:
                raise IngestError(f'Server returned HTTP {status} for this URL.')

            ctype = (resp.getheader('Content-Type') or '').split(';')[0].strip().lower()
            if ctype in ('text/html', 'application/xhtml+xml'):
                raise IngestError('This link opens a web page, not a file. Use a direct download link.')

            cl_hdr = resp.getheader('Content-Length')
            if cl_hdr:
                try:
                    cl = int(cl_hdr)
                    if cl > limits.max_url_bytes:
                        raise IngestError(
                            f'File is too large ({cl // (1024 * 1024)} MB > {limits.max_url_bytes // (1024 * 1024)} MB URL limit).'
                        )
                except ValueError:
                    pass

            filename = _filename_from_response(parts.path, resp.headers)
            # Infer extension from Content-Type if URL path had none
            if not os.path.splitext(filename)[1]:
                ct_ext = {
                    'application/pdf': '.pdf',
                    'image/png': '.png',
                    'image/jpeg': '.jpg',
                    'image/webp': '.webp',
                    'text/csv': '.csv',
                    'application/zip': '.zip',
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
                    'application/vnd.ms-excel': '.xls',
                    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
                    'application/msword': '.doc',
                    'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
                    'application/vnd.ms-powerpoint': '.ppt',
                }.get(ctype, '')
                if ct_ext:
                    filename = filename + ct_ext

            out_path = os.path.join(dest_dir, filename)
            received = 0
            try:
                with open(out_path, 'wb') as f:
                    while True:
                        if time.monotonic() > deadline:
                            raise IngestError('Download timed out while receiving the file.')
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > limits.max_url_bytes:
                            raise IngestError(
                                f'Downloaded file exceeded {limits.max_url_bytes // (1024 * 1024)} MB limit.'
                            )
                        f.write(chunk)
                kind = detect_file(out_path, declared_name=filename, limits=limits)
            except Exception:
                if os.path.exists(out_path):
                    try:
                        os.remove(out_path)
                    except OSError:
                        pass
                raise

            return DownloadedFile(path=out_path, filename=filename, kind=kind, final_url=current)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    raise SecurityError('Too many redirects.')
