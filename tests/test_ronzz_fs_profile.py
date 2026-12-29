"""Filesystem confinement and the tool profiles."""

from __future__ import annotations

import os

import pytest

from svg_mcp.fs import resolve_read, resolve_write
from svg_mcp.model.errors import InvalidArgument
from svg_mcp.profile import active_profile


def test_read_inside_a_root_is_allowed(tmp_path: object) -> None:
    from pathlib import Path

    root = Path(str(tmp_path))
    target = root / "x.svg"
    target.write_text("<svg/>", encoding="utf-8")
    assert resolve_read(str(target), (str(root),)) == target


def test_read_outside_a_root_is_rejected() -> None:
    with pytest.raises(InvalidArgument):
        resolve_read("/etc/passwd", ("/tmp",))


def test_no_roots_disables_paths() -> None:
    with pytest.raises(InvalidArgument):
        resolve_write("/tmp/x.svg", ())


def test_profiles() -> None:
    assert active_profile(None) is None
    allowed = active_profile("illustrator")
    assert allowed is not None
    assert "add_math" in allowed
    assert {"delete_node", "delete_nodes", "edit_text", "restyle"} <= set(allowed)
    with pytest.raises(ValueError):
        active_profile("nope")


def test_write_render_file_applies_the_configured_write_owner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    from svg_mcp import config as _config
    from svg_mcp.render.export import write_render_file

    root = tmp_path_factory.mktemp("owned")
    settings = _config.Settings(write_uid=os.getuid(), write_gid=os.getgid())
    monkeypatch.setattr(_config, "get_settings", lambda: settings)

    target = root / "session" / "nested" / "out.svg"
    write_render_file(target, b"<svg/>")

    assert target.read_bytes() == b"<svg/>"
    for created in (target.parent.parent, target.parent, target):
        st = created.stat()
        assert (st.st_uid, st.st_gid) == (os.getuid(), os.getgid())
    assert (target.parent.stat().st_mode & 0o777) == 0o775
    assert (target.parent.parent.stat().st_mode & 0o777) == 0o775
    # a pre-existing ancestor is left as it was
    assert (root.stat().st_mode & 0o777) == 0o700


def test_write_owner_is_a_no_op_when_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from pathlib import Path

    from svg_mcp import config as _config
    from svg_mcp.render.export import write_render_file

    settings = _config.Settings()
    monkeypatch.setattr(_config, "get_settings", lambda: settings)
    target = Path(str(tmp_path)) / "session" / "out.svg"
    write_render_file(target, b"<svg/>")
    assert target.read_bytes() == b"<svg/>"
    assert (target.parent.stat().st_mode & 0o777) == 0o775
