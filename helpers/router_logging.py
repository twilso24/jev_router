"""Opt-in, bounded diagnostics for Jev Router.

Disabled logging does not evaluate payloads or touch the filesystem. The
legacy JEV_ROUTER_DEBUG_LOG variable redirects the destination for isolation.
No routing decision depends on this module succeeding.
"""
import os
import re
import threading
from datetime import datetime
from pathlib import Path

DEBUG_LOG = Path(os.environ.get("JEV_ROUTER_DEBUG_LOG")
                 or "/a0/tmp/jev_router_debug.log")
DEFAULT_MAX_BYTES = 256 * 1024
MAX_RETAINED_FILES = 2
_LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}
_WRITE_LOCK = threading.Lock()
_SECRET = re.compile(
    r"(?i)(authorization\s*:\s*bearer\s+|"
    r"(?:api[_-]?key|token|password|secret|credential)"
    r"(?:\s*[=:]\s*|\"\s*:\s*\")+)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)")
_BEARER = re.compile(r"(?i)(bearer\s+)([^\s,;]+)")
_API_KEY = re.compile(r"(?<![A-Za-z0-9])(sk-[A-Za-z0-9_-]{8,})")


def enabled(level="debug", environ=None):
    """Return whether this level may produce a debug record."""
    try:
        env = os.environ if environ is None else environ
        if env.get("JEV_ROUTER_DEBUG", "").strip().lower() not in {
                "1", "true", "yes", "on"}:
            return False
        configured = env.get("JEV_ROUTER_DEBUG_LEVEL", "debug").lower()
        return _LEVELS.get(str(level).lower(), 10) >= _LEVELS.get(configured, 10)
    except Exception:
        return False


def redact(value):
    """Mask common credential forms before any file or queue operation."""
    try:
        text = str(value).replace("\r", "\\r").replace("\n", "\\n")
        text = _SECRET.sub(lambda match: match.group(1) + "[redacted]", text)
        text = _BEARER.sub(lambda match: match.group(1) + "[redacted]", text)
        return _API_KEY.sub("[redacted]", text)
    except Exception:
        return "[unavailable diagnostic]"


def _max_bytes(environ):
    try:
        return min(64 * 1024 * 1024,
                   max(256, int(environ.get("JEV_ROUTER_DEBUG_MAX_BYTES",
                                            DEFAULT_MAX_BYTES))))
    except Exception:
        return DEFAULT_MAX_BYTES


def debug(component, message="", level="debug", *, environ=None, path=None):
    """Write one sanitized record; lazy callables run only when enabled."""
    env = os.environ if environ is None else environ
    if not enabled(level, env):
        return False
    try:
        text = message() if callable(message) else message
        destination = Path(path or env.get("JEV_ROUTER_DEBUG_LOG") or DEBUG_LOG)
        stamp = datetime.now().isoformat(timespec="milliseconds")
        record = "%s [%s] %s\n" % (stamp, redact(component), redact(text))
        encoded = record.encode("utf-8", "replace")
        limit = _max_bytes(env)
        if len(encoded) > limit:
            encoded = encoded[:limit - 1] + b"\n"
        if destination.exists() and not destination.is_file():
            return False
        with _WRITE_LOCK:
            # Rotation is deliberately synchronous and bounded: no background
            # writer, unbounded queue or network operation can delay routing.
            if destination.exists() and destination.stat().st_size + len(encoded) > limit:
                rotated = destination.with_name(destination.name + ".1")
                destination.replace(rotated)
            with destination.open("ab") as stream:
                stream.write(encoded)
        return True
    except Exception:
        return False
