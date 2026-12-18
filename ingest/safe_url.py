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
    """Return True only if ip_str is a globally routable public unicast IP.

    Exists to block SSRF targets across private, loopback, link-local, CGNAT,
    multicast, reserved, and IPv4-mapped IPv6 address ranges.
    """
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1) so IPv4 rules still apply
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return is_public_ip(str(ip.ipv4_mapped))
    # Explicitly block Carrier-Grade NAT (100.64.0.0/10), which is_global may allow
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
    """Normalize decimal, hex, octal, or standard IP literals into canonical IP strings.

    Exists to catch obfuscated IPv4 forms (e.g. 2130706433, 0x7f000001, 0177.0.0.1)
    before DNS resolution or connection attempts.
    """
    # Strip IPv6 brackets if present
    h = host.strip('[]')
    try:
        # Fast path for standard dotted-quad IPv4 and colon-hex IPv6 literals
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        # Fall back to BSD inet_aton, which parses decimal, hex, and octal IPv4 notations
        packed = socket.inet_aton(h)
        return socket.inet_ntoa(packed)
    except OSError:
        return None


def validate_url_syntax(url: str) -> urllib.parse.SplitResult:
    """Parse and validate a user-supplied URL against scheme, auth, host, and port rules.

    Exists to reject non-HTTP(S) schemes, embedded credentials, missing hosts, and
    non-standard ports before any DNS lookup or network I/O occurs.
    """
    url = (url or '').strip()
    if not url:
        raise IngestError('Please enter a URL.')
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    # Restrict to HTTP/HTTPS to block file://, ftp://, gopher://, etc.
    if scheme not in ('http', 'https'):
        raise SecurityError(f'Unsupported URL scheme "{parts.scheme or "none"}". Only http:// and https:// are allowed.')
    # Disallow userinfo credentials to prevent URL-parser confusion and credential leaks
    if parts.username or parts.password:
        raise SecurityError('URLs containing a username or password are not allowed.')
    if not parts.hostname:
        raise IngestError('URL is missing a hostname.')
    port = parts.port
    # Allow only default web ports (80/443) to prevent probing internal services on arbitrary ports
    if port is not None and ((scheme == 'http' and port != 80) or (scheme == 'https' and port != 443)):
        raise SecurityError(f'Port {port} is not allowed. Only standard ports 80 and 443 are permitted.')
    return parts


def resolve_public_ips(host: str, port: int, resolver=None) -> list[str]:
    """Resolve a hostname (or validate an IP literal) and verify every returned IP is public.

    Exists to prevent DNS rebinding / split-horizon SSRF by validating all resolved
    addresses up front so the caller can pin the socket connection to a verified IP.
    """
    # Handle IP literals directly without triggering a DNS lookup
    lit = _normalize_ip_literal(host)
    if lit is not None:
        if not is_public_ip(lit):
            raise SecurityError(f'Access to private or non-public IP "{host}" is blocked.')
        return [lit]

    # Allow an injectable resolver for deterministic unit testing
    getaddr = resolver or socket.getaddrinfo
    try:
        infos = getaddr(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise IngestError(f'Could not resolve host "{host}": {e}') from e

    ips: list[str] = []
    for info in infos:
        # Strip IPv6 zone IDs (e.g. %eth0) before checking IP classification
        ip_str = info[4][0].split('%')[0]
        # Fail closed if any DNS answer points to a non-public IP
        if not is_public_ip(ip_str):
            raise SecurityError(f'Host "{host}" resolves to non-public IP "{ip_str}", which is blocked.')
        if ip_str not in ips:
            ips.append(ip_str)
    if not ips:
        raise IngestError(f'No IP addresses found for "{host}".')
    return ips


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection subclass that connects to a pre-validated IP instead of re-resolving DNS.

    Exists to eliminate TOCTOU DNS-rebinding windows between validation and connect().
    """

    def __init__(self, pinned_ip: str, original_host: str, port: int, timeout: float):
        """Store the pinned IP while keeping original_host for HTTP Host/SNI semantics."""
        super().__init__(original_host, port=port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        """Open the TCP socket directly to the pre-resolved pinned IP."""
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection subclass that connects to a pinned IP while preserving TLS SNI/cert checks.

    Exists to prevent DNS rebinding on HTTPS requests without breaking hostname verification.
    """

    def __init__(self, pinned_ip: str, original_host: str, port: int, timeout: float, context: ssl.SSLContext):
        """Store both the pinned IP for TCP connect and original_host for TLS SNI."""
        super().__init__(original_host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._sni_host = original_host

    def connect(self):
        """Connect to the pinned IP and wrap the socket using original_host for SNI verification."""
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(raw, server_hostname=self._sni_host)


def _filename_from_response(url_path: str, headers) -> str:
    """Derive a sanitized local filename from Content-Disposition headers or the URL path.

    Exists so downloaded files keep meaningful, safe names for extension/type detection.
    """
    cd = headers.get('Content-Disposition') or headers.get('content-disposition') or ''
    # Prefer RFC 5987 UTF-8 encoded filename* parameter when present
    m = re.search(r"filename\*=(?:UTF-8''|utf-8'')?([^\s;]+)", cd)
    if m:
        return sanitize_filename(urllib.parse.unquote(m.group(1).strip('"\'')), fallback='download')
    # Fall back to standard Content-Disposition filename="..." or unquoted filename=...
    m = re.search(r'filename="([^"]+)"|filename=([^\s;]+)', cd)
    if m:
        return sanitize_filename(m.group(1) or m.group(2), fallback='download')
    # Otherwise extract and sanitize the final path segment from the URL
    tail = urllib.parse.unquote(os.path.basename(url_path.rstrip('/')))
    return sanitize_filename(tail or 'download', fallback='download')


def _default_transport(scheme: str, pinned_ip: str, host: str, port: int, target: str, timeout: float):
    """Execute a single pinned HTTP(S) GET request and return (connection, response).

    Exists to encapsulate header setup, TLS context creation, and connection pinning.
    """
    headers = {
        'Host': host,
        'User-Agent': 'SellerProductUploadTool/1.0',
        'Accept': '*/*',
        # Request uncompressed identity encoding so Content-Length and byte limits match raw bytes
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
    """Metadata describing a file successfully downloaded and verified by download_url.

    Exists to bundle local path, sanitized filename, detected file kind, and final redirect URL.
    """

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
    """Safely download a direct supported file URL into dest_dir.

    Exists to fetch remote documents with SSRF protection (DNS pinning, redirect
    validation, HTTPS downgrade blocking), timeout/size caps, and magic-byte verification.
    """
    os.makedirs(dest_dir, exist_ok=True)
    current = url
    # Track a single total deadline across redirects and body streaming
    deadline = time.monotonic() + limits.url_total_timeout
    transport = _transport or _default_transport

    # Iterate at most url_max_redirects hops plus the final request
    for hop in range(limits.url_max_redirects + 1):
        # Re-validate syntax and re-resolve/pin public IPs on every hop (including redirects)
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

        try:
            conn, resp = transport(scheme, pinned_ip, host, port, target, min(limits.url_connect_timeout, remaining))
        except (OSError, ssl.SSLError, http.client.HTTPException, UnicodeError) as e:
            raise IngestError(f'Failed to download URL: {e}') from e
        try:
            status = resp.status
            if status in (301, 302, 303, 307, 308):
                loc = resp.getheader('Location')
                if not loc:
                    raise IngestError(f'Redirect ({status}) missing Location header.')
                # Resolve relative redirect targets against the current URL
                nxt = urllib.parse.urljoin(current, loc)
                nxt_parts = validate_url_syntax(nxt)
                # Prevent downgrade attacks from HTTPS to plaintext HTTP
                if scheme == 'https' and nxt_parts.scheme.lower() == 'http':
                    raise SecurityError('Unsafe redirect from HTTPS to HTTP was blocked.')
                if hop >= limits.url_max_redirects:
                    raise SecurityError(f'Too many redirects (more than {limits.url_max_redirects}).')
                current = nxt
                continue

            if status != 200:
                raise IngestError(f'Server returned HTTP {status} for this URL.')

            # Reject HTML web pages so users provide direct file links instead of landing pages
            ctype = (resp.getheader('Content-Type') or '').split(';')[0].strip().lower()
            if ctype in ('text/html', 'application/xhtml+xml'):
                raise IngestError('This link opens a web page, not a file. Use a direct download link.')

            # Fast-fail if Content-Length advertises a payload larger than the URL byte limit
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
                # Stream response body in 64 KiB chunks while enforcing deadline and byte cap
                with open(out_path, 'wb') as f:
                    while True:
                        if time.monotonic() > deadline:
                            raise IngestError('Download timed out while receiving the file.')
                        try:
                            chunk = resp.read(65536)
                        except (OSError, ssl.SSLError, http.client.HTTPException, UnicodeError) as e:
                            raise IngestError(f'Failed while reading URL response: {e}') from e
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > limits.max_url_bytes:
                            raise IngestError(
                                f'Downloaded file exceeded {limits.max_url_bytes // (1024 * 1024)} MB limit.'
                            )
                        f.write(chunk)
                # Verify magic bytes and supported file type on the downloaded file
                kind = detect_file(out_path, declared_name=filename, limits=limits)
            except Exception:
                # Clean up partial or rejected downloads so dest_dir stays clean
                if os.path.exists(out_path):
                    try:
                        os.remove(out_path)
                    except OSError:
                        pass
                raise

            return DownloadedFile(path=out_path, filename=filename, kind=kind, final_url=current)
        finally:
            # Always close the HTTP(S) connection after each hop
            try:
                conn.close()
            except Exception:
                pass

    raise SecurityError('Too many redirects.')
