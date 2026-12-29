"""Filesystem confinement for tool arguments that name paths.

The server is long-lived and may be shared, so a tool argument such as ``import_svg(path=...)``
or ``export_render(path=...)`` must not read or write outside the directories the operator
listed in ``SVG_MCP_READ_DIRS`` / ``SVG_MCP_WRITE_DIRS`` (or the config file's ``read_dirs`` /
``write_dirs``). When no directory is configured, file paths are disabled and only inline
content is accepted — the safe default for a network service.
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .model.errors import InvalidArgument

PathRoots = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WriteDirProbe:
    """The result of probing one configured write directory."""

    path: str
    ok: bool
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {"path": self.path, "ok": self.ok, "error": self.error}


def probe_write_dir(directory: str) -> WriteDirProbe:
    """Check that ``directory`` is a writable directory *right now* (create + remove a probe file).

    A configured write directory is NEVER created when it is missing: a vanished bind mount
    would otherwise be silently replaced by an empty directory in the server's own filesystem,
    every write would appear to succeed, and the files would land where nothing reads them.
    That failure mode (a container whose bind-mounted host directory was deleted and recreated)
    looks exactly like this, so it is reported, not repaired.
    """
    path = Path(directory)
    if not path.is_dir():
        return WriteDirProbe(
            directory,
            False,
            "not a directory" if path.exists() else "no such directory",
        )
    probe = path / f".svg-mcp-write-probe-{os.getpid()}-{os.urandom(4).hex()}"
    try:
        probe.write_bytes(b"")
    except OSError as exc:
        detail = exc.strerror or str(exc)
        if exc.errno == errno.ENOENT:
            # The directory is in the path table yet nothing can be created in it: the classic
            # signature of a bind mount whose source was deleted and recreated underneath.
            detail += (
                " — if this is a directory mounted from outside the server, the mount may be "
                "stale (its source was removed and recreated); restart the container"
            )
        return WriteDirProbe(directory, False, detail)
    try:
        probe.unlink()
    except OSError as exc:  # pragma: no cover - removal right after creation
        return WriteDirProbe(directory, False, f"probe file could not be removed: {exc}")
    return WriteDirProbe(directory, True)


def probe_write_dirs(dirs: Sequence[str]) -> list[WriteDirProbe]:
    """Probe every configured write directory (see :func:`probe_write_dir`)."""
    return [probe_write_dir(directory) for directory in dirs]


def apply_owner(path: Path, *, uid: int | None = None, gid: int | None = None) -> None:
    """Chown ``path`` to the configured write owner; a no-op when neither id is set."""
    if uid is None and gid is None:
        return
    os.chown(path, -1 if uid is None else uid, -1 if gid is None else gid)


def create_parent_dirs(
    target: Path, *, uid: int | None = None, gid: int | None = None
) -> list[Path]:
    """Create the missing ancestors of ``target`` (mode 0o775) and optionally chown them.

    Returns the directories this call created, shallowest first. Pre-existing ancestors are
    never touched — only the chain created here receives the configured owner, so a write root
    owned by another account cannot be re-owned by a write.
    """
    missing: list[Path] = []
    parent = target.parent
    while not parent.exists():
        missing.append(parent)
        if parent.parent == parent:
            break
        parent = parent.parent
    created: list[Path] = []
    for directory in reversed(missing):
        try:
            directory.mkdir(mode=0o775)
        except FileExistsError:  # another writer raced us; treat it as pre-existing
            continue
        with contextlib.suppress(OSError):
            os.chmod(directory, 0o775)  # the process umask would otherwise narrow the mode
        apply_owner(directory, uid=uid, gid=gid)
        created.append(directory)
    return created


def _roots(entries: PathRoots) -> tuple[Path, ...]:
    return tuple(Path(entry).expanduser().resolve() for entry in entries)


def _check(path: str, roots: PathRoots, kind: str) -> Path:
    if not roots:
        raise InvalidArgument(
            f"file {kind} paths are disabled on this server (no {kind} directories configured); "
            f"pass the content inline instead, or ask the operator to set "
            f"SVG_MCP_{kind.upper()}_DIRS"
        )
    candidate = Path(path)
    if not candidate.is_absolute():
        raise InvalidArgument(f"provide an absolute path (got {path!r})")
    resolved = candidate.resolve()
    for root in _roots(roots):
        if resolved == root or root in resolved.parents:
            return resolved
    allowed = ", ".join(str(root) for root in _roots(roots))
    raise InvalidArgument(
        f"path {str(resolved)!r} is outside the allowed {kind} directories: {allowed}"
    )


def resolve_read(path: str, roots: PathRoots) -> Path:
    """Resolve a path the caller wants to read, rejecting anything outside ``roots``."""
    return _check(path, roots, "read")


def resolve_write(path: str, roots: PathRoots) -> Path:
    """Resolve a path the caller wants to write, rejecting anything outside ``roots``."""
    return _check(path, roots, "write")


def split_dirs(value: str | None) -> list[str]:
    """Accept either a JSON-ish list (``["/a","/b"]``) or an ``os.pathsep``-separated string."""
    if value is None or value.strip() == "":
        return []
    text = value.strip()
    if text.startswith("["):
        import json

        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:  # pragma: no cover - config error path
            raise ValueError(f"expected a JSON list of paths: {exc}") from exc
        if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
            raise ValueError("expected a JSON list of path strings")
        return parsed
    return [entry for entry in text.split(os.pathsep) if entry]
