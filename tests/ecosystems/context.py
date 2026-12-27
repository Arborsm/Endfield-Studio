"""Temporary server context for ecosystem lifecycle tests."""
import io
from pathlib import Path

from studio.server.context import ServerContext

REPO = Path(__file__).resolve().parents[2]


def make_context(tmp: Path, settings_override: dict | None = None) -> ServerContext:
    ctx = ServerContext(REPO, tmp, io.BytesIO())
    data = dict(settings_override or {})
    ctx.settings = lambda: dict(data)  # type: ignore[method-assign]
    return ctx
