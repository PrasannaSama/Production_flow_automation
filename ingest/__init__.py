"""Public API surface for the ingest package so callers import from one stable namespace."""

# Re-export format detection helpers and supported extension set for pre-flight checks.
from .detect import SUPPORTED_EXTENSIONS, detect_file
# Re-export job orchestration entry point and typed input wrappers.
from .jobs import FileInput, UrlInput, build_job
# Re-export resource limits and exception hierarchy for caller configuration and error handling.
from .limits import DEFAULT_LIMITS, IngestError, Limits, SecurityError
# Re-export persisted job and page models for downstream consumers.
from .pages import Job, Page

# Explicitly define public symbols to prevent leaking internal submodules on wildcard imports.
__all__ = [
    'DEFAULT_LIMITS',
    'FileInput',
    'IngestError',
    'Job',
    'Limits',
    'Page',
    'SUPPORTED_EXTENSIONS',
    'SecurityError',
    'UrlInput',
    'build_job',
    'detect_file',
]
