# qw-waypoint-gen

Automatic **bot waypoint generator for KTX 1.47 QuakeWorld servers**, built from compiled
Quake BSP29 maps.

Point it at a `.bsp` and it produces a ready-to-use KTX route file, `<map>.bot`, in the
command format KTX reads at map load (`CreateMarker`, `SetZone`, `SetGoal`,
`SetMarkerPath`, `SetMarkerPathFlags`, `SetMarkerFlag`). Drop it into
`<gamedir>/ktx/bots/maps/` (or `maps/`) and `/botcommand add` works on that map.
It can also still emit Frogbot v2 `map_<name>.qc` files
([DrLex0/quake-frogbots](https://github.com/DrLex0/quake-frogbots)) with `--format frogbot`.

- **KTX-exact marker numbering**: KTX creates entity markers itself at map load (items,
  spawns, teleports, doors, buttons, triggers) and appends one marker per `CreateMarker`
  line. The generator reproduces that numbering, so all indices in the file line up.
  Verified against all 22 hand-made `.bot` files shipped with KTX that have a matching BSP.
- **KTX limits enforced**: 300 markers, 24 zones, 32 markers per zone, 8 paths per
  marker, and every path endpoint zoned (KTX route calculation indexes the target's
  zone). Large maps get wider custom-marker spacing instead of losing whole regions
  to the marker cap.
- **Real collision**: parses BSP clipnodes and ports the engine's hull tracer
  (`SV_HullPointContents` / `SV_RecursiveHullCheck`) so all queries use the true
  player collision hull, not render geometry.
- **QuakeWorld movement simulation**: step-walking with 18-unit stairs, wall sliding
  (PM_FlyMove-style), ballistic jump arcs (270 up / gravity 800 / run 320), fall-height
  limits, and water volume detection, including climbing out of pools. `func_wall`
  brushes collide like world geometry, and deep slime and lava are never crossed.
- **Custom markers** sampled from floor faces, hull-validated, spaced, and pruned.
- **Paths**: up to 8 outgoing paths per marker with directional diversity,
  `j` (`JUMP_LEDGE`) flags for committed jumps, and one-way teleporter wiring
  (`trigger_teleport` marker → `info_teleport_destination` marker). Jump pads
  (`trigger_push`, both `angle` and `angles` keys) and step-on lifts (`func_plat`, with
  the `v` flag on the way in) are wired too. KTX bots never register touching a
  `trigger_push`, so pads get a marker on top and one in the flight path instead, and
  each ride is simulated, including pads that push again higher up.
- **No dead ends**: paths into places the bot could not leave again are removed, so
  every path leads somewhere with a way onwards.
- **Test-run paths**: every running and jumping path is simulated the way a KTX bot
  follows it: straight at the target, turning at the edge of a marker instead of its
  middle, and jumping only when KTX does. Paths a bot gets stuck on are dropped, and
  paths that fail from some positions are kept only where there is no other connection.
- **Zones**: connected regions grown over the path graph within engine limits.
- **Goals**: priority numbering for quad/pent/armor/megahealth/big weapons; KTX's
  built-in default goals (G19-G24) for ammo and weak weapons are left alone.

## Install

```bash
python -m venv .venv
.venv/Scripts/activate       # Windows
pip install -e .[dev]
```

## Usage

Single map (writes `<map>.bot` in the current directory unless `--out` is given):

```bash
qw-wpgen generate /path/to/maps/ztndm3.bsp --out /path/to/ktx/bots/maps/ztndm3.bot
```

Every map in a directory, straight into the server's KTX folder. Existing `.bot` files,
such as the hand-made ones KTX ships, are kept unless you pass `--overwrite`:

```bash
qw-wpgen batch /path/to/qw/maps --out-dir /path/to/qw/ktx/bots/maps
```

Batch generation runs independent maps in worker processes to use multiple CPU cores.
Use `--workers 4` to limit concurrency, or `--workers 1` for sequential generation.
The default, `--workers 0`, uses CPU count minus one (at least one worker, up to
61 on Windows), limited to the number of maps needing generation. This leaves
some CPU capacity for other work. Each worker loads its own map,
so reduce the worker count if memory usage is too high.
Progress is printed as maps finish; the final JSON report is sorted by map name.
Invalid collision-hull references or cycles are reported as map failures, and
the remaining maps continue.

Options:

| Option            | Default | Meaning                                                                                          |
|-------------------|---------|--------------------------------------------------------------------------------------------------|
| `--format`        | `ktx`   | `ktx` (`<map>.bot`) or `frogbot` (`map_<map>.qc`)                                                |
| `--grid`          | 128     | Floor sampling grid spacing (map units)                                                          |
| `--link-distance` | 400     | Maximum straight-line path link distance                                                         |
| `--max-fall`      | ~264    | Maximum fall height allowed on paths                                                             |
| `--rocket-jumps`  | off     | Experimental, `ktx` only: add rocket jumps to unreachable items, plus shortcuts to valuable ones |
| `--workers`       | 0       | Batch only: process count; 0 = automatic, 1 = sequential                                         |

`generate` prints a JSON summary (marker/path/zone/goal counts, unreachable items,
constraint violations) and exits nonzero if any hard engine limit is violated.

## Using the output on KTX

KTX looks for `maps/<map>.bot` first, then `bots/maps/<map>.bot`, inside the game
directory. When `k_entityfile` is set, it looks for that name instead. Bots only load
routes in deathmatch (not CTF or race). Once the file is in place, change map and
`/botcommand add`.

To refine a generated route, use KTX's in-game bot editor (`set k_fb_options 2`, editor
mode) and save over the generated file.

### Demo heatmaps

`analyze-demo` analyzes one or more MVD recordings of the same map and creates a
local, self-contained HTML overview and a JSON grid. The overview draws sampled
player occupancy over the BSP's floor surfaces; use the **Min Z** and **Max Z**
controls to separate stacked floors and hover over cells for their statistics.
No demo is uploaded.

The command requires the external, MIT-licensed
[MVD Analyzer](https://github.com/galfthan/mvd_analyzer) `qw-analyze` executable.
For example, build the version this integration was tested against with Go 1.25
or newer (PowerShell):

```powershell
git clone https://github.com/galfthan/mvd_analyzer.git
git -C mvd_analyzer checkout --detach 59c8a2417928265131a6048324f7f6e3ba2116df
Push-Location mvd_analyzer
(once) winget install -e --id GoLang.Go
go build -o ..\qw-analyze.exe .\mvd-analytics\cmd\qw-analyze
Pop-Location
```

Then analyze demos using the matching BSP:

```powershell
qw-wpgen analyze-demo maps\ztndm3.bsp demos\game1.mvd demos\game2.mvd --analyzer .\qw-analyze.exe
```

Open `ztndm3.heatmap.html` in a browser. `ztndm3.heatmap.json` contains the
world-aligned 3D cells, their time-weighted mean player-origin positions, sample
counts, and player-seconds; `--cell-size`, `--out`, and `--report` customize
the grid and output paths. `.mvd.gz` files are also supported by `qw-analyze`.

The grid counts alive-player time during the match, not route traversals:
camping increases a cell's intensity, and jumps or falls are included. Gaps over
250 ms are excluded rather than interpolated. The BSP stem must match the
demo's reported map name, but matching names cannot prove the BSP is the exact
same revision. Parser warnings are printed and recorded in the JSON report.
Use the results to guide waypoint inspection or manual editing; they do **not**
change generated waypoint files or certify that bots can follow a human route.

### Rocket jumps (experimental)

`--rocket-jumps` adds rocket jumps to items that bots cannot otherwise reach, such as the
red armor on aerowalk. Each jump is simulated the way KTX performs it (run, jump and
fire in the same frame, then steer towards the target) and is only kept if it lands from
at least 75% of the positions where KTX may trigger it, running straight at the target
or up to 20 degrees off it. Items without a way back on foot are skipped. Flights that
touch lava or slime count as failed.

It also adds up to 10 **shortcuts**: rocket jumps to valuable items (quad, armor,
megahealth, RL, LG and so on) that bots can already walk to, where the jump saves at
least 1.5 seconds and the walk is at least 2.5 times the straight-line distance. A
shortcut is optional, so it is only kept if it lands from every start position, run
direction and run speed (90-100% of `sv_maxspeed`) KTX may trigger it with.

- Bots only rocket jump above skill 5 (`k_fbskill_use_rocketjumps`), during a match, with a
  rocket launcher, a rocket, and enough health and armor to survive the blast.
- The simulation lands 108 of the 110 testable jumps in the hand-made KTX files, but
  generated jumps should still be checked on a live server. They are listed under
  `rocket_jumps` in the summary.
- KTX's per-path firing delay has no effect in 1.47, so jumps that need one are not found.

## Using the output with Frogbot (`--format frogbot`)

1. Copy `map_<name>.qc` into `quake-frogbots/src/maps/`.
2. From `src/maps/`, run `python generate_maplist.py -lg` to regenerate
   `map_load_gen.qc`.
3. Rebuild with `build-qwbot.sh` / `build-quakebot.sh`.

Or inject into an `.ent` file with `waypoint/waypoint_map_inject.py`.

## What to expect

Generated waypoints give bots solid basic navigation: full-map coverage, items, spawns,
and teleporters connected. They will not match hand-tuned files for advanced play —
rocket jump shortcuts, precision jumps, wall strafes, button-operated lifts, trains,
shootable/touchable doors, and view offsets are deliberately left for manual tuning in
the bot editor.

The JSON summary lists what to hand-fix:

- `unreachable_items`: items with no paths at all (e.g. on narrow beams needing
  `NARROW_PATH` markers).
- `items_outside_main_area`: items without a round trip to and from the main area, usually
  because the way back needs a move the generator does not model. Bots will not
  be routed to them from the main area.
- `spawns_outside_main_area`: spawn points without such a round trip. A bot spawning here
  may be confined to a small area until you add a path out.

## Design

```text
parsers/     BSP29 reader (entities, planes, faces, clipnodes, models, textures)
geom/        vector math
sim/         hull tracer (engine port) + QW movement, flight, KTX bot and rocket jump
             simulation
nav/         marker placement, lifts, path graph, dead-end and stuck-path removal,
             rocket jumps, zones, goals
exporters/   KTX <map>.bot emitter and Frogbot map_<name>.qc emitter
validation/  engine limit checks and generation summary
```

A clone of the frogbots repo used for format research sits in `.reference/` (not
required at runtime).

## Tests

```bash
pytest
```

Integration tests run against real maps when they are present in the sibling
`mvdsv-ktx-docker-main/data/media/maps`. They cross-check entity-marker
numbering against the hand-made `.bot` files shipped with KTX and the Frogbot reference files.
