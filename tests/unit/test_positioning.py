"""S3 unit tests — orb position model, persistence and resolver (ADR-007).

All tests are Qt-free: the resolver runs on ``ScreenMetrics`` fakes and the
persistence tests ride the conftest isolated-config environment (XDG and
APPDATA redirected to a per-test temp dir). The Qt adapter lives in
``tests/integration/test_positioning_adapter.py`` because a
``QGuiApplication`` must never be created in the shared pytest process
(S2 invariant).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pc_agent.config.settings import app_config_dir
from pc_agent.ui.positioning import (
    DEFAULT_MARGIN,
    OrbState,
    ResolvedPosition,
    ScreenMetrics,
    default_position,
    load_state,
    resolve_position,
    save_state,
    state_file_path,
)

PRIMARY = ScreenMetrics(name="DP-1", x=0, y=0, width=1920, height=1080, is_primary=True)
LEFT_OF_PRIMARY = ScreenMetrics(
    name="DP-2", x=-2560, y=0, width=2560, height=1440, is_primary=False
)
ORBSIZE = (96, 96)


# --------------------------------------------------------------------------- model


def test_orb_state_defaults_to_version_1() -> None:
    state = OrbState(x=1, y=2)
    assert state.version == 1
    assert state.screen == ""


def test_orb_state_rejects_unsupported_version() -> None:
    with pytest.raises(ValidationError):
        OrbState(version=2, x=0, y=0)  # type: ignore[call-arg]


def test_orb_state_accepts_negative_coordinates() -> None:
    state = OrbState(x=-2560, y=-1440, screen="DP-2")
    assert (state.x, state.y) == (-2560, -1440)


# ------------------------------------------------------- strict schema (review fix)


def test_orb_state_rejects_string_coordinates() -> None:
    with pytest.raises(ValidationError):
        OrbState.model_validate({"version": 1, "x": "10", "y": 2})


def test_orb_state_rejects_boolean_coordinates() -> None:
    with pytest.raises(ValidationError):
        OrbState.model_validate({"version": 1, "x": True, "y": 2})


def test_orb_state_rejects_unknown_fields(tmp_path: Path) -> None:
    payload = {"version": 1, "x": 1, "y": 2, "width": 96}
    with pytest.raises(ValidationError):
        OrbState.model_validate(payload)
    # ...and the persistence boundary fails soft on the same payload
    target = tmp_path / "state.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    assert load_state(target) is None


def test_orb_state_rejects_missing_required_fields() -> None:
    with pytest.raises(ValidationError):
        OrbState.model_validate({"version": 1, "x": 1})  # y missing
    with pytest.raises(ValidationError):
        OrbState.model_validate({"version": 1, "y": 2})  # x missing


def test_orb_state_accepts_valid_version_1_state() -> None:
    state = OrbState.model_validate({"version": 1, "x": -120, "y": 1320, "screen": "DP-2"})
    assert state == OrbState(x=-120, y=1320, screen="DP-2")


def test_orb_state_rejects_non_integer_version_values(tmp_path: Path) -> None:
    # Literal[1] matches by equality, so load_state's exact-int gate is
    # what stops bool/float versions at the persistence boundary.
    for bad in (True, 1.0, "1"):
        target = tmp_path / f"state-{bad!r}.json"
        target.write_text(json.dumps({"version": bad, "x": 1, "y": 2}), encoding="utf-8")
        assert load_state(target) is None


# --------------------------------------------------------------------- persistence


def test_state_roundtrip_via_default_path() -> None:
    state = OrbState(x=-120, y=1320, screen="DP-2")
    path = save_state(state)
    assert path == state_file_path()
    assert path.parent == app_config_dir()
    assert path.name == "orb_state.json"
    assert load_state() == state


def test_state_roundtrip_explicit_path_with_unicode_screen(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "state.json"
    state = OrbState(x=10, y=-20, screen="显示器-1")
    saved = save_state(state, target)
    assert saved == target
    assert target.exists()
    assert load_state(target) == state


def test_missing_file_returns_none(tmp_path: Path) -> None:
    assert load_state(tmp_path / "absent.json") is None


def test_corrupt_json_returns_none(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    target.write_text("{not json", encoding="utf-8")
    assert load_state(target) is None


def test_invalid_utf8_fails_soft(tmp_path: Path) -> None:
    # Not decodable UTF-8: read_text raises UnicodeDecodeError — a ValueError
    # that the OSError handler does not catch — so load_state must catch it
    # explicitly and fail soft (review finding 1).
    target = tmp_path / "state.json"
    target.write_bytes(b'{"version": 1, "x": \xff, "y": 2}')
    assert load_state(target) is None


@pytest.mark.parametrize("content", ["[]", '"a string"', "42"])
def test_non_object_json_returns_none(tmp_path: Path, content: str) -> None:
    target = tmp_path / "state.json"
    target.write_text(content, encoding="utf-8")
    assert load_state(target) is None


def test_missing_version_returns_none(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    target.write_text(json.dumps({"x": 1, "y": 2}), encoding="utf-8")
    assert load_state(target) is None


@pytest.mark.parametrize("version", [0, 2, "1", "beta"])
def test_unsupported_version_returns_none(tmp_path: Path, version: object) -> None:
    target = tmp_path / "state.json"
    target.write_text(json.dumps({"version": version, "x": 1, "y": 2}), encoding="utf-8")
    assert load_state(target) is None


def test_schema_invalid_returns_none(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    target.write_text(
        json.dumps({"version": 1, "x": "not-a-number", "y": 0}), encoding="utf-8"
    )
    assert load_state(target) is None


def test_unreadable_target_fails_soft(tmp_path: Path) -> None:
    # A directory in place of the file raises IsADirectoryError (an OSError):
    # exercises the orb_state_unreadable branch portably, without chmod.
    assert load_state(tmp_path) is None


def test_save_creates_parent_directories(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "orb_state.json"
    save_state(OrbState(x=1, y=2), target)
    assert target.exists()


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "orb_state.json"
    save_state(OrbState(x=1, y=2), target)
    save_state(OrbState(x=3, y=4), target)  # overwrite existing
    entries = sorted(p.name for p in tmp_path.iterdir())
    assert entries == ["orb_state.json"]
    assert load_state(target) == OrbState(x=3, y=4)


def test_save_failure_cleans_temp_and_preserves_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Injected os.replace failure: cleanup branch of save_state (finding 3).

    Contract: save failures re-raise loudly, keep any existing state file
    byte-identical, and leave no temporary file behind.
    """
    target = tmp_path / "state.json"
    save_state(OrbState(x=1, y=2), target)  # seed a known-good file
    original_bytes = target.read_bytes()

    def _boom(src: object, dst: object) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("os.replace", _boom)
    with pytest.raises(OSError, match="simulated replace failure"):
        save_state(OrbState(x=9, y=9), target)
    assert target.read_bytes() == original_bytes  # preserved byte-for-byte
    assert load_state(target) == OrbState(x=1, y=2)  # semantic check kept
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json"]  # temp cleaned


def test_save_payload_shape_is_versioned_json_object(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    save_state(OrbState(x=-5, y=10, screen="HDMI-1"), target)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload == {"version": 1, "x": -5, "y": 10, "screen": "HDMI-1"}


def test_state_is_independent_of_config_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Position state must not be reachable through PC_AGENT_* precedence."""
    monkeypatch.setenv("PC_AGENT_ORB__X", "999")
    monkeypatch.setenv("PC_AGENT_ORB__Y", "999")
    state = OrbState(x=17, y=23, screen="DP-1")
    save_state(state)
    assert load_state() == state


# ------------------------------------------------------------------- default position


def test_default_position_is_bottom_right_of_primary() -> None:
    result = default_position([PRIMARY], ORBSIZE)
    assert DEFAULT_MARGIN == 24
    assert result == ResolvedPosition(
        x=1920 - 96 - DEFAULT_MARGIN, y=1080 - 96 - DEFAULT_MARGIN, screen="DP-1",
        clamped=False,
    )
    # fully inside the work area, inset by the margin on both axes
    assert result.x + 96 + DEFAULT_MARGIN == 1920
    assert result.y + 96 + DEFAULT_MARGIN == 1080


def test_default_position_on_negative_origin_primary() -> None:
    left_primary = ScreenMetrics(
        name="DP-L", x=-2560, y=0, width=2560, height=1440, is_primary=True
    )
    result = default_position([left_primary], ORBSIZE)
    assert result.x == -2560 + 2560 - 96 - DEFAULT_MARGIN  # right edge at x=0
    assert result.y == 1440 - 96 - DEFAULT_MARGIN
    assert result.screen == "DP-L"


def test_default_position_pins_oversized_orb_to_origin() -> None:
    tiny = ScreenMetrics(name="T", x=100, y=50, width=80, height=60, is_primary=True)
    result = default_position([tiny], ORBSIZE)
    assert (result.x, result.y) == (100, 50)


def test_default_position_uses_first_screen_when_none_is_primary() -> None:
    no_primary = ScreenMetrics(name="A", x=0, y=0, width=800, height=600)
    other = ScreenMetrics(name="B", x=800, y=0, width=800, height=600)
    result = default_position([no_primary, other], ORBSIZE)
    assert result.screen == "A"
    assert result.x == 800 - 96 - DEFAULT_MARGIN


def test_default_position_with_empty_screens_is_origin() -> None:
    assert default_position([], ORBSIZE) == ResolvedPosition(x=0, y=0, screen="", clamped=False)


# ------------------------------------------------------------------------ resolver


def test_resolve_without_state_defaults() -> None:
    assert resolve_position(None, [PRIMARY], ORBSIZE) == default_position([PRIMARY], ORBSIZE)


def test_resolve_without_screens_defaults_even_with_state() -> None:
    saved = OrbState(x=10, y=20, screen="DP-1")
    assert resolve_position(saved, [], ORBSIZE) == ResolvedPosition(
        x=0, y=0, screen="", clamped=False
    )


def test_resolve_passes_through_point_inside_saved_screen() -> None:
    saved = OrbState(x=500, y=400, screen="DP-1")
    assert resolve_position(saved, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE) == ResolvedPosition(
        x=500, y=400, screen="DP-1", clamped=False
    )


def test_resolve_passes_through_point_on_negative_coordinate_monitor() -> None:
    saved = OrbState(x=-1000, y=500, screen="DP-2")
    assert resolve_position(saved, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE) == ResolvedPosition(
        x=-1000, y=500, screen="DP-2", clamped=False
    )


@pytest.mark.parametrize(
    ("saved_xy", "expected_xy"),
    [
        ((1900, 500), (1824, 500)),  # beyond right edge
        ((500, 1000), (500, 984)),  # beyond bottom edge
        ((-10, 500), (0, 500)),  # beyond left edge
        ((500, -10), (500, 0)),  # beyond top edge
        ((5000, 5000), (1824, 984)),  # beyond both far edges
    ],
)
def test_resolve_clamps_into_work_area(
    saved_xy: tuple[int, int], expected_xy: tuple[int, int]
) -> None:
    saved = OrbState(x=saved_xy[0], y=saved_xy[1], screen="DP-1")
    result = resolve_position(saved, [PRIMARY], ORBSIZE)
    assert (result.x, result.y) == expected_xy
    assert result.clamped is True
    # the repaired point is fully visible inside the work area
    assert PRIMARY.x <= result.x <= PRIMARY.right - ORBSIZE[0]
    assert PRIMARY.y <= result.y <= PRIMARY.bottom - ORBSIZE[1]


def test_resolve_missing_screen_falls_back_to_primary() -> None:
    # Monitor unplugged / renamed: point that still fits stays put...
    saved_fit = OrbState(x=100, y=100, screen="HDMI-1")
    result_fit = resolve_position(saved_fit, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE)
    assert result_fit == ResolvedPosition(x=100, y=100, screen="DP-1", clamped=False)
    # ...and a point from the lost monitor's geometry is repaired into primary.
    saved_far = OrbState(x=5000, y=5000, screen="HDMI-1")
    result_far = resolve_position(saved_far, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE)
    assert result_far == ResolvedPosition(x=1824, y=984, screen="DP-1", clamped=True)


def test_resolve_trusts_screen_name_over_coordinates() -> None:
    # Point sits on DP-2 but was saved against DP-1: pulled back to DP-1.
    saved = OrbState(x=-1000, y=500, screen="DP-1")
    result = resolve_position(saved, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE)
    assert result == ResolvedPosition(x=0, y=500, screen="DP-1", clamped=True)


def test_resolve_empty_screen_name_falls_back_to_primary() -> None:
    saved = OrbState(x=10, y=10, screen="")
    result = resolve_position(saved, [PRIMARY, LEFT_OF_PRIMARY], ORBSIZE)
    assert result.screen == "DP-1"
    assert result.clamped is False


def test_resolve_repaired_for_shrunk_resolution() -> None:
    shrunk = ScreenMetrics(name="DP-1", x=0, y=0, width=1280, height=720, is_primary=True)
    saved = OrbState(x=1800, y=960, screen="DP-1")
    result = resolve_position(saved, [shrunk], ORBSIZE)
    assert (result.x, result.y) == (1280 - 96, 720 - 96)
    assert result.clamped is True


def test_resolve_oversized_orb_pins_to_screen_origin() -> None:
    tiny = ScreenMetrics(name="T", x=0, y=0, width=80, height=60, is_primary=True)
    saved = OrbState(x=500, y=500, screen="T")
    result = resolve_position(saved, [tiny], ORBSIZE)
    assert (result.x, result.y) == (0, 0)
    assert result.clamped is True


def test_resolve_default_margin_is_configurable() -> None:
    result = resolve_position(None, [PRIMARY], ORBSIZE, margin=40)
    assert result.x == 1920 - 96 - 40
    assert result.y == 1080 - 96 - 40


def test_resolve_is_total_over_mixed_topology() -> None:
    """Every input class resolves to a visible point — no exceptions."""
    states: list[OrbState | None] = [
        None,
        OrbState(x=0, y=0, screen="DP-1"),
        OrbState(x=-99999, y=99999, screen="gone"),
        OrbState(x=12, y=34, screen=""),
    ]
    topologies: list[list[ScreenMetrics]] = [
        [],
        [PRIMARY],
        [PRIMARY, LEFT_OF_PRIMARY],
        [ScreenMetrics(name="tiny", x=0, y=0, width=64, height=48, is_primary=True)],
    ]
    for state in states:
        for screens in topologies:
            result = resolve_position(state, screens, ORBSIZE)
            if screens:
                assert result.screen in {s.name for s in screens} or result.screen == ""
                target = next((s for s in screens if s.name == result.screen), None)
                if target is not None and ORBSIZE[0] <= target.width:
                    assert target.x <= result.x <= target.right - ORBSIZE[0]
                if target is not None and ORBSIZE[1] <= target.height:
                    assert target.y <= result.y <= target.bottom - ORBSIZE[1]
            else:
                assert (result.x, result.y, result.screen) == (0, 0, "")
