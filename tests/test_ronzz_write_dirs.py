"""Write-directory health: probing, /health reporting, and the refusal message.

A configured write directory is never silently created: a bind mount that went stale (its
source removed and recreated under a running container) reads as an existing directory that
refuses every write, and an auto-created replacement would send the files to the server's own
filesystem while every call reported success.
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
from pathlib import Path

import pytest

from svg_mcp import fs as _fs
from svg_mcp import server
from svg_mcp.config import Settings
from svg_mcp.render.base import RenderError, WriteDirError
from svg_mcp.render.export import _write_refusal, write_render_file


def _health(monkeypatch: pytest.MonkeyPatch, write_dirs: list[str]) -> tuple[int, dict]:
    """Call the /health route against settings with the given write directories."""
    settings = Settings(write_dirs=write_dirs)
    monkeypatch.setattr(server, "_get_settings", lambda: settings)
    response = asyncio.run(server.health(None))
    return int(response.status_code), json.loads(response.body)


def test_probe_accepts_a_writable_directory_and_leaves_no_probe_behind(tmp_path: Path) -> None:
    probe = _fs.probe_write_dir(str(tmp_path))
    assert probe.ok is True
    assert probe.error is None
    assert list(tmp_path.iterdir()) == []


def test_probe_reports_a_missing_directory_and_does_not_create_it(tmp_path: Path) -> None:
    missing = tmp_path / "veramiko"
    probe = _fs.probe_write_dir(str(missing))
    assert probe.ok is False
    assert probe.error == "no such directory"
    assert not missing.exists()


def test_probe_reports_a_file_as_not_a_directory(tmp_path: Path) -> None:
    target = tmp_path / "a-file"
    target.write_text("x")
    probe = _fs.probe_write_dir(str(target))
    assert probe.ok is False
    assert probe.error == "not a directory"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_probe_reports_an_unwritable_directory(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        probe = _fs.probe_write_dir(str(locked))
    finally:
        locked.chmod(0o700)
    assert probe.ok is False
    assert probe.error is not None
    # the refusal names the cause, not the bind-mount story (that is the ENOENT signature)
    assert "stale" not in probe.error


def test_health_is_ok_with_no_write_dirs_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    status, body = _health(monkeypatch, [])
    assert status == 200
    assert body == {"status": "ok"}


def test_health_is_ok_when_every_write_dir_is_writable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    status, body = _health(monkeypatch, [str(tmp_path)])
    assert status == 200
    assert body == {"status": "ok"}


def test_health_answers_503_and_names_the_broken_write_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = tmp_path / "good"
    good.mkdir()
    missing = tmp_path / "vanished"
    status, body = _health(monkeypatch, [str(good), str(missing)])
    assert status == 503
    assert body["status"] == "degraded"
    by_path = {entry["path"]: entry for entry in body["write_dirs"]}
    assert by_path[str(good)]["ok"] is True
    assert by_path[str(missing)] == {
        "path": str(missing),
        "ok": False,
        "error": "no such directory",
    }


def test_a_write_under_a_file_is_refused_as_not_a_directory(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a dir")
    with pytest.raises(RenderError) as excinfo:  # WriteDirError subclasses RenderError
        write_render_file(blocker / "impossible.png", b"x")
    assert isinstance(excinfo.value, WriteDirError)
    assert "not a directory" in str(excinfo.value)


def test_the_missing_parent_message_points_at_health(tmp_path: Path) -> None:
    message = _write_refusal(tmp_path / "x.svg", OSError(errno.ENOENT, "No such file or directory"))
    assert "/health" in message
    assert "stale bind mount" in message


def test_write_render_file_verifies_the_written_size(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A filesystem that silently truncates would otherwise be reported as a successful write.
    target = tmp_path / "out.svg"
    real_stat = Path.stat

    class _Short:
        st_size = 1

    def fake_stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        if self == target:
            return _Short()  # type: ignore[return-value]
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)
    with pytest.raises(WriteDirError, match="holds 1 bytes instead of 4"):
        write_render_file(target, b"data")
