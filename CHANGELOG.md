# Changelog

All notable changes to this project are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-18

First release: generates KTX 1.47 bot route files (`<map>.bot`) from compiled Quake
BSP29 maps.

### Added

- **KTX route output**: `CreateMarker`, `SetZone`, `SetGoal`, `SetMarkerPath`,
  `SetMarkerPathFlags`, `SetMarkerFlag` and `SetRocketJumpPathFields`, ready for
  `<gamedir>/ktx/bots/maps/` or `maps/`.
- **Frogbot output**: `--format frogbot` writes Frogbot v2 `map_<name>.qc` files.
- **KTX-exact marker numbering**: entity markers are numbered the way KTX creates them at
  map load, verified against the 22 hand-made KTX `.bot` files that have a matching BSP.
- **KTX limits enforced**: 300 markers, 24 zones, 32 markers per zone, 8 paths per marker,
  and every path endpoint zoned. Large maps get wider marker spacing instead of losing
  whole regions to the marker cap.
- **Real collision**: BSP clipnode parsing and a port of the engine hull tracer
  (`SV_HullPointContents` / `SV_RecursiveHullCheck`), with `func_wall` brushes treated as
  world geometry.
- **QuakeWorld movement simulation**: stairs, wall sliding, jump arcs, fall-height limits,
  swimming and climbing out of water. Deep slime and lava are never crossed.
- **Custom markers** sampled from floor faces, checked against the player hull, spaced and
  pruned.
- **Paths**: up to 8 per marker with directional spread, `j` flags for committed jumps,
  one-way teleporters, jump pads (`trigger_push`, simulated ride by ride, including pads
  that push again higher up) and step-on lifts (`func_plat`, `v` flag on the way in).
- **Test-run paths**: running and jumping paths are simulated the way a KTX bot follows
  them, including edge jumps. Paths a bot gets stuck on are dropped, and paths that only
  work from some positions are kept only when there is no other connection.
- **No dead ends**: paths into places a bot cannot leave again are removed.
- **Zones and goals**: zones grown over the path graph within engine limits, and goal
  numbers for quad, pent, armors, megahealth and the big weapons. KTX's built-in default
  goals (G19-G24) are left alone.
- **Rocket jumps (experimental)**: `--rocket-jumps` (KTX format only) adds:
  - Rocket jumps to items that cannot be reached on foot, kept only if they land from at
    least 75% of the run-ups KTX may start them from, including runs up to 20 degrees off
    the target.
  - Up to 10 shortcuts per map to valuable items, where the jump saves at least 1.5 seconds
    over walking. Shortcuts must land every time, at 90-100% run speed and up to
    35 degrees off the target.
  - Any jump whose flight touches lava or slime is rejected.
- **CLI**: `qw-wpgen generate` for one map and `qw-wpgen batch` for a folder, with
  parallel worker processes (`--workers`) and existing `.bot` files kept unless
  `--overwrite` is given. Both print a JSON summary, and `generate` exits nonzero when an
  engine limit is violated.

[1.0.0]: https://github.com/mickkn/qw-waypoint-gen/releases/tag/v1.0.0
