"""Tests for removing disconnected custom-only waypoint islands."""

from __future__ import annotations

from pathlib import Path

import pytest

from qw_waypoint_gen import generator
from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.nav.islands import remove_custom_islands
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.sim.rocket_jump import RocketAim


def _marker(index: int, *, custom: bool = True, paths: list[int] | None = None) -> Marker:
    position = vec3(index * 10, 0, 0)
    return Marker(
        index=index, classname="marker" if custom else "info_player_deathmatch",
        info_pos=position, nav_pos=position, is_custom=custom, paths=paths or [],
    )


def test_removes_custom_islands_and_preserves_entity_components_and_slots() -> None:
    markers = [
        _marker(1, custom=False, paths=[4]),
        _marker(2, custom=False),
        _marker(3, custom=False, paths=[9]),
        _marker(4, paths=[1]),
        _marker(5, paths=[6]),
        _marker(6, paths=[5]),
        _marker(7),
        _marker(8, paths=[4]),
        _marker(9, paths=[3]),
    ]
    markers[3].path_flags[0] = 512
    markers[3].rocket_aims[0] = RocketAim(65, 90)
    retained, removed = remove_custom_islands(markers)
    assert removed == 3
    assert retained == [markers[index] for index in (0, 1, 2, 3, 7, 8)]
    assert [marker.index for marker in retained] == [1, 2, 3, 4, 5, 6]
    assert [marker.paths for marker in retained] == [[4], [], [6], [1], [4], [3]]
    assert retained[3].path_flags == {0: 512}
    assert retained[3].rocket_aims == {0: RocketAim(65, 90)}


def test_largest_custom_component_survives_without_entity_links() -> None:
    markers = [
        _marker(1, custom=False),
        _marker(2, paths=[3]),
        _marker(3, paths=[2, 4]),
        _marker(4, paths=[3]),
        _marker(5, paths=[6]),
        _marker(6, paths=[5]),
    ]
    retained, removed = remove_custom_islands(markers)
    assert removed == 2
    assert retained == markers[:4]


def test_unlinked_customs_are_removed_when_no_graph_exists() -> None:
    markers = [_marker(1, custom=False), _marker(2), _marker(3)]
    retained, removed = remove_custom_islands(markers)
    assert retained == [markers[0]]
    assert removed == 2
    assert remove_custom_islands([]) == ([], 0)


def test_generation_prunes_after_rocket_connections(
    tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    bsp = tmp_path / "test.bsp"
    bsp.write_bytes(collision_bsp)
    monkeypatch.setattr(generator, "build_jump_pads", lambda *_: [])
    monkeypatch.setattr(generator, "build_lifts", lambda *_: [])

    def custom(_bsp, _sim, fixed, **_kwargs):
        return [_marker(index) for index in range(len(fixed) + 1, len(fixed) + 6)]

    def paths(markers, *_args, **_kwargs):
        markers[0].paths = [3]
        markers[2].paths = [1]
        markers[3].paths = [5]
        markers[4].paths = [4]
        markers[5].paths = [7]
        markers[6].paths = [6]
        return markers

    def rockets(markers, *_args):
        markers[2].paths.append(4)
        markers[2].path_flags[1] = 512
        markers[2].rocket_aims[1] = RocketAim(65, 90)

    monkeypatch.setattr(generator, "build_custom_markers", custom)
    monkeypatch.setattr(generator, "build_paths", paths)
    monkeypatch.setattr(generator, "add_rocket_jumps", rockets)
    monkeypatch.setattr(generator, "add_rocket_shortcuts", lambda *_: None)
    result = generator.generate_waypoints(bsp, generator.GenerationSettings(rocket_jumps=True, remove_islands=True))
    assert result.island_markers_removed == 2
    assert len(result.markers) == 5
    assert result.markers[2].paths == [1, 4]
    assert result.markers[2].rocket_aims[1] == RocketAim(65, 90)
