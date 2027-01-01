# Changelog

All notable changes to this project are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/).

## [1.2.0] - 2027-01-01

### Fixed

- Deleting a marker in the web editor did nothing because the viewer frame
  blocked the confirmation dialog.

### Changed

- Opening or converting a route in the web editor selects the map with the same
  name.
- The **Delete** key removes the selected custom marker, and clicking away from
  markers clears the selection.
- Collapsing view controls now hides the entire viewer header section; the
  workshop header shows the map currently open.
- Refined the web workshop and viewer controls with compact grouped menus,
  a Quake-inspired iron and bronze palette, and expandable editor guidance.
- Web generation options start checked; route exports use the matching BSP's
  conventional `.bot` or Frogbot `.qc` name instead of the uploaded file name.

### Added

- **Entity icons**: health, ammo, armors, weapons and powerups have an icon inside
  their marker, with a checkbox to turn icons off.
- **Marker dragging**: move custom markers with the mouse in the 3D view; Alt
  moves in Z, dragging stops at map collisions (stepping over stairs) and Ctrl
  moves freely.
- **Map filtering**: type in the web editor's map dropdown to filter it.
- **Entity override files**: `<map>.ent` beside the BSP replaces its entities.
- **CTF support**: `--ctf` and a web editor checkbox mark flags and team spawns,
  prefer `ctf/<map>.ent`, and report missing flags.
- Added descriptive hover tooltips to workshop, viewer and waypoint editor buttons and checkboxes.
- **Web generation progress**: show live phases and per-step marker and link
  progress while the waypoint graph and viewer are being prepared.
- **FBCA-style QC import**: open legacy vector-literal waypoints and convert
  them to KTX or Frogbot, with compatibility warnings.
- **Experimental sparse paths**: `--sparse-paths` or the web editor option
  removes redundant walking links while preserving directed reachability.
- **Custom island removal**: `--remove-islands` or the web editor option
  removes disconnected custom-only groups after special paths are generated,
  while retaining the main group and entity-containing groups.
- **Container progress logs**: report generation stages, path progress and
  request outcomes without logging uploaded route contents.
- **Experimental route backbone**: simplify redundant custom markers and walking
  links while preserving entity markers, special links and directed reachability.
- **Experimental corridor centering**: probe for opposing collision walls and
  move eligible custom markers toward corridor centers with reachability safeguards.

## [1.1.0] - 2026-12-21

### Fixed

- Load Frogbot routes with sparse `MarkerInfo` comments, including the
  Aerowalk route, while preserving `view_ofs_z` when exporting edited QC.

### Added

- **Waypoint conversion**: convert between KTX `.bot` and Frogbot `.qc` using
  `qw-wpgen convert` or the web editor. The matching BSP is required; settings
  that cannot be represented are reported and require explicit approval before
  a lossy conversion. Target marker limits are enforced.
- **Docker web editor**: browse BSP maps from a mounted directory, generate KTX
  `.bot` or Frogbot `.qc` waypoint routes, and upload existing routes for
  visualization and editing in the browser. The maps volume is read-only;
  generated and edited routes download through the browser. Rocket jumps are
  enabled by default and can be disabled. Added a Dockerfile,
  Compose configuration, and `python -m qw_waypoint_gen.web` entry point.
- **Collapsible controls**: hide the web editor's map tools and the viewer's
  view controls independently to give the editor and map more room.
- **Waypoint viewer**: `qw-wpgen visualize-bot` displays KTX `.bot` markers and
  directed paths on a matching BSP in a self-contained, offline 3D view, with a
  top-down fallback, marker details, path and height filters, and selection.
- **Waypoint editor**: add, move and delete custom markers; edit marker settings
  and directed paths; undo changes; check route structure; and export a separate
  `.edited.bot` file. The collapsible sidebar includes editing guidance, a path
  flag guide and Shift-click destination selection. Edited positions and paths
  are not collision- or bot-movement-tested.
- **Demo analysis**: `qw-wpgen analyze-demo` uses the external `qw-analyze`
  executable to create offline occupancy heatmaps and JSON reports from MVD
  recordings. The viewer shows player routes, direction and elevation, inferred
  rocket jumps and available self-damage data, with optional waypoint overlays.
- **Experimental demo-guided generation**: `generate --heatmap` adjusts custom
  marker candidates using recorded occupancy, with movement checks and
  reachability safeguards. `generate --demo-rocket-jumps` tests inferred
  rocket jumps using KTX movement simulation before adding paths.
- **Experimental marker centering**: `--center-markers` for `generate` and
  `batch` moves eligible custom markers toward the center of constrained
  walkable space, with collision, movement and graph-reachability checks.

### Changed

- Sample long, narrow ledges where the player hull can overhang the edge,
  improving waypoint coverage for locations such as the mega health on
  `q1q3monsoon`.
- Package the offline viewer's JavaScript and license assets with the Python
  distribution.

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
- **Rocket jumps (experimental)**: `--rocket-jumps` adds:
  - Rocket jumps to items that cannot be reached on foot, kept only if they land from at
    least 75% of the run-ups KTX may start them from, including runs up to 20 degrees off
    the target.
  - Up to 10 shortcuts per map to valuable items, where the jump saves at least 1.5 seconds
    over walking. Shortcuts must land every time, at 90-100% run speed and up to
    35 degrees off the target.
  - Any jump whose flight touches lava or slime is rejected. Frogbot output includes
    rocket-jump path flags and compatible per-marker launch angles.
- **CLI**: `qw-wpgen generate` for one map and `qw-wpgen batch` for a folder, with
  parallel worker processes (`--workers`) and existing `.bot` files kept unless
  `--overwrite` is given. Both print a JSON summary, and `generate` exits nonzero when an
  engine limit is violated.

[1.1.0]: https://github.com/mickkn/qw-waypoint-gen/releases/tag/v1.1.0
[1.0.0]: https://github.com/mickkn/qw-waypoint-gen/releases/tag/v1.0.0
