"""CTF entity override, flag checks and marker protection."""

from __future__ import annotations

from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.nav.ctf import missing_flags
from qw_waypoint_gen.nav.islands import remove_custom_islands
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.parsers.entity_parser import find_ent_file, parse_entity_lump


class _Bsp:
    def __init__(self, text: str):
        self.text = text

    def entities(self):
        return parse_entity_lump(self.text)


def test_ctf_directory_ent_takes_precedence(tmp_path):
    bsp = tmp_path / "map.bsp"
    assert find_ent_file(bsp) is None
    (tmp_path / "map.ent").write_text("{}")
    assert find_ent_file(bsp) == tmp_path / "map.ent"
    (tmp_path / "ctf").mkdir()
    (tmp_path / "ctf" / "map.ent").write_text("{}")
    assert find_ent_file(bsp) == tmp_path / "map.ent"
    assert find_ent_file(bsp, ctf=True) == tmp_path / "ctf" / "map.ent"


def test_two_flags_of_one_team_report_the_other_missing():
    bsp = _Bsp('{\n"classname" "item_flag_team2"\n}\n{\n"classname" "item_flag_team2"\n}')
    assert missing_flags(bsp) == ["item_flag_team1"]


def test_island_removal_keeps_ctf_marker():
    markers = [
        Marker(index=1, classname="marker", info_pos=vec3(0, 0, 0), is_custom=True, paths=[2]),
        Marker(index=2, classname="marker", info_pos=vec3(64, 0, 0), is_custom=True, paths=[1]),
        Marker(index=3, classname="marker", info_pos=vec3(512, 0, 0), is_custom=True, keep=True),
    ]
    retained, removed = remove_custom_islands(markers)
    assert (len(retained), removed) == (3, 0)
