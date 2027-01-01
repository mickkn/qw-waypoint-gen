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
- **Custom markers** sampled from floor faces, including long narrow ledges where
  the player hull can overhang the edge; all samples are hull-validated, spaced,
  and pruned.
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

| Option                | Default | Meaning                                                                                                 |
|-----------------------|---------|---------------------------------------------------------------------------------------------------------|
| `--format`            | `ktx`   | `ktx` (`<map>.bot`) or `frogbot` (`map_<map>.qc`)                                                       |
| `--grid`              | 128     | Floor sampling grid spacing (map units)                                                                 |
| `--link-distance`     | 400     | Maximum straight-line path link distance                                                                |
| `--max-fall`          | ~264    | Maximum fall height allowed on paths                                                                    |
| `--rocket-jumps`      | off     | Experimental: add rocket jumps to unreachable items and shortcuts to valuable ones (`ktx` or `frogbot`) |
| `--heatmap`           | none    | Generate only: experimental demo-guided custom marker placement from an `analyze-demo` JSON report      |
| `--demo-rocket-jumps` | none    | Generate only, KTX: simulate likely rocket-jump routes from an `analyze-demo` JSON report               |
| `--center-markers`    | off     | Experimental: center custom markers in constrained walkable space                                       |
| `--sparse-paths`      | off     | Experimental: remove redundant walk links while preserving directed reachability                        |
| `--remove-islands`    | off     | Remove disconnected custom-only islands while preserving map entity groups                             |
| `--route-backbone`    | off     | Experimental: simplify redundant custom markers and walk links into a smaller route graph               |
| `--corridor-centering` | off     | Experimental: move custom markers between opposing corridor walls                                       |
| `--workers`           | 0       | Batch only: process count; 0 = automatic, 1 = sequential                                                |

`generate` prints a JSON summary (marker/path/zone/goal counts, unreachable items,
constraint violations) and exits nonzero if any hard engine limit is violated.

### Experimental sparse paths

Use `--sparse-paths` with `generate` or `batch`, or check **Fewer redundant
links** in the web editor, to reduce visual clutter. An ordinary walk link is
removed only when two existing ordinary walk links offer an alternative no
more than 25% longer. Links are removed one at a time, preserving directed
reachability; special movement and forced links are retained. The option does
not reduce marker count or guarantee equivalent bot behavior: turning and
triggering intermediate markers may affect movement. Compare and test routes
in game before using them.

### Experimental route backbone

Use `--route-backbone` with `generate` or `batch`, or check **Route backbone**
in the web editor, to reduce both markers and links. This simplifies the
movement-tested graph rather than extracting true corridor centerlines.
It preserves entity markers, special movement links and reachability among
retained markers, and only removes custom markers with a nearby same-height,
bidirectionally walkable retained marker. Removal requires an ordinary walking
alternative with at most twice the length at the time of removal. Subsequent
simplifications can make the final detour longer. The backbone mode replaces
the `--sparse-paths` link pruning when both are selected; `--remove-islands`
can be used separately.

Simplification can change bot steering and reduce coverage even when graph
reachability is preserved. Compare routes and test gameplay in the target
engine, especially on lifts, jumps, narrow ledges and around items.

### Removing waypoint islands

Use `--remove-islands` with `generate` or `batch`, or check **Remove custom-only
islands** in the web editor. After jump-pad, lift, teleporter and rocket-jump
links are added, generation removes disconnected groups containing only custom
markers. It retains the largest connected group and every group containing a
map entity, even when those groups are disconnected from one another. A group
connected in either direction is retained; this does not establish that bots
can travel both ways. Unlinked entity markers remain because their indices come
from the map. The generation summary reports how many custom markers were
removed.

### Experimental marker centering

For wider corridors, try `--corridor-centering` with `generate` or `batch`, or
select **Center corridors** in the web editor. It probes for opposing collision
walls and checks the corridor continues in both directions before moving a
custom marker toward the midpoint. Open space, floor edges and short walls are
not treated as corridors. When both centering options are enabled, corridor
centering takes precedence. Combine it with **Route backbone** to reduce
redundant nodes and links.

Use `--center-markers` with `generate` or `batch` to try moving custom markers
toward the center of constrained walkable space, such as narrow corridors and
ledges. For example:

```powershell
qw-wpgen generate maps\q1q3monsoon.bsp --center-markers --out q1q3monsoon.centered.bot
```

The option probes the player collision hull and nearby floor rather than
centering on render faces. It only moves markers a short distance when the
local clearance improves and both directions are walkable. Entity markers
and airborne jump-pad markers are unchanged. The generator rebuilds the path
graph and retries fewer moves or reverts them if baseline marker reachability
would be lost; this can make generation slower. The `generate` JSON summary includes
`centered_markers` and `centering_fallback` (whether any centering moves were
reverted to preserve reachability).

Both methods are local, sampled heuristics, not continuous centerline tracing or a guarantee of ideal placement or
safer bot behavior. Narrow ledges may require an off-center player origin to
fit next to a wall. Inspect the result in the waypoint viewer and test it in
game before installing it.

## Using the output on KTX

KTX looks for `maps/<map>.bot` first, then `bots/maps/<map>.bot`, inside the game
directory. When `k_entityfile` is set, it looks for that name instead. Bots only load
routes in deathmatch (not CTF or race). Once the file is in place, change map and
`/botcommand add`.

### Entity override files

If `<map>.ent` exists beside the BSP, it replaces the BSP entities for all
commands and the web editor. With `--ctf` (or **CTF support**), `ctf/<map>.ent`
takes precedence. An `.ent` file can change marker numbering, so have the server
load the same file.

### CTF maps

Use `--ctf` with `generate` or `batch`, or check **CTF support** in the web editor.
It adds custom markers at flags (`item_flag_team1`/`2`) and team spawns
(`info_player_team1`/`2`) that graph cleanup keeps, and reports missing flags.
Also pass `--ctf` to `convert` and `visualize-bot` for CTF routes, so they pick
the same `.ent` file. This only adds navigation: it does not teach bots to play CTF, and
KTX writes and reads the same `<map>.bot` name in every mode.

To refine a generated route, use KTX's in-game bot editor (`set k_fb_options 2`, editor
mode) and save over the generated file.

### Visualizing bot waypoints

Render a KTX `.bot`, Frogbot `.qc`, or legacy FBCA-style `.qc` waypoint file against its matching BSP,
without requiring a demo:

```powershell
qw-wpgen visualize-bot maps\q1q3monsoon.bsp bots\maps\q1q3monsoon.bot
```

Open `q1q3monsoon.waypoints.html` locally. Drag to orbit, right-drag to pan,
scroll to zoom, and click a marker for its number, class, zone, goal, flags,
and outgoing paths. Cyan markers are custom and other markers are yellow. Markers from
map entities have an icon inside the dot for health, ammo, armors, weapons (except
the basic shotgun) and powerups. Untick **Entity icons** to show plain dots. Arrows show path direction, and orange paths have flags. Toggle
paths or show only those leaving the selected marker; Min Z and Max Z filter
both views. `--out` chooses another HTML path.
For a Frogbot file, the editor exports a separate `map_<map>.qc` file, preserving
Frogbot's 350-marker capacity, view offsets and per-marker rocket-jump angle
overrides. Sparse `MarkerInfo` comments are supported; missing entity positions
are reconstructed from the BSP.
Legacy QC vector-literal markers such as `N('1 2 3')` are supported. Their
entity numbering is inferred from the BSP and may differ between FBCA and
Frogbot; inspect the route before relying on it.

Entity-marker locations are reconstructed from the BSP and snapped to the
player hull where possible; some are estimates. Explicit view offsets are
shown in marker details but do not move the displayed point. Map modifications,
external entity files and runtime KTX changes can alter entity numbering or
positions, so use the same BSP and entity setup as the server. The viewer
displays the stored graph, not a guarantee that a bot can traverse it.

![3D waypoint visualization for dm4](imgs/waypoints-visualize.jpg)

#### Editing waypoints

Open **Waypoint editor** in the left sidebar of a newly generated visualization.
The sidebar scrolls independently; select its heading to collapse it. Select a marker
in either view, then add a custom marker using coordinates or **Place on 3D
floor**, move or delete a custom marker, edit its zone, goal or marker flags,
or add/remove a directed path to another marker number. Coordinate edits move a
selected custom marker when the field is committed. Choose **New marker
coordinates** before entering a new position without moving the selection.

In the 3D view you can also drag a custom marker with the left mouse button to
move it in X/Y. Hold **Alt** while dragging to move it up or down (Z) instead.
The marker stops where a standing player's box would hit map geometry (liquids
and doors are ignored); hold **Ctrl** to move it freely. Dragging in X/Y climbs
and descends steps of up to 18 units, like a walking player. The two keys can be
combined, and one **Undo** reverses a whole drag.

To select a path
destination visually, select the source marker, then **Shift-click** the
destination in either view, or enter its number manually; choose **Add/update
path** or **Remove path**. Shift-click loads existing path flags, or clears
them for a new connection. Check the flags yourself when entering a number
manually. Use **Undo** to reverse edits. Entity markers cannot be moved or deleted because KTX assigns
their indices from the map. Deleting a custom marker also removes incoming
paths and renumbers later custom markers and references. The keyboard **Delete**
key does the same as **Delete selected**.

**Check route** checks marker, path and zone limits and warns about paths
to markers with no exits. **Export route** downloads `<map>.bot` for KTX or
`map_<map>.qc` for Frogbot, based on the BSP name rather than the uploaded file.
The browser handles download-name conflicts, so check the destination before replacing
an existing route. QC editing preserves Frogbot marker limits and rocket-jump angle
overrides. Export is blocked if the file contains unsupported commands or unassigned
path metadata that would otherwise be lost. To install, copy the exported file to the
appropriate server directory, restoring its conventional name if the browser changed it.

Floor placement uses visible render geometry and puts the marker origin 24
units above the clicked surface. Neither placement nor edited paths are
collision-tested or bot-movement-tested. Use the same BSP/entity setup as the
server, check difficult routes in game, and keep a backup of the original file.
Regenerate older visualization HTML files to get the editor.

### Converting waypoint formats

Convert a KTX `.bot` to Frogbot `.qc`, or a Frogbot `.qc` to KTX `.bot`,
using the matching BSP to reconstruct entity-marker numbering:

```powershell
qw-wpgen convert maps\dm4.bsp dm4.bot --out map_dm4.qc
qw-wpgen convert maps\dm4.bsp map_dm4.qc --out dm4.converted.bot
qw-wpgen convert maps\dm4.bsp legacy_dm4.qc --format frogbot --out map_dm4.qc --allow-lossy
```

Without `--out`, the output is `map_<map>.qc` or `<map>.bot` in the current
directory. Existing files are protected unless `--overwrite` is supplied;
inputs are never overwritten.
Legacy vector-literal QC defaults to KTX output; use `--format frogbot` for
Frogbot QC. Conversion requires acknowledging the compatibility warning with
`--allow-lossy`: entity numbering and flag behavior can differ by engine.

The formats cannot represent every setting in each other. Conversion stops and
lists any settings it would lose, including unsupported commands, incompatible
flags, KTX view offsets and angle hints, conflicting per-path rocket aims, and
Frogbot-only bits. After reviewing those warnings, add `--allow-lossy` to
convert anyway; warnings are also printed with the output. Routes exceeding
the target's marker limit or KTX's 32-marker zone limit cannot be converted,
even with `--allow-lossy`.
Entity numbering can differ with server mods, external entity files and runtime
changes; inspect and test converted routes in the target game before using them.
Rocket-jump behavior also differs between engines; Frogbot only uses custom
rocket-jump angles at skill 5 or higher.

### Docker web editor

The browser editor can list BSPs from a mounted maps directory, generate KTX
`.bot` or Frogbot `.qc` routes, and upload an existing `.bot`/`.qc` file for
editing against its matching BSP. The map volume is mounted read-only. Generated
and edited routes are downloaded by the browser and are not written back to the
container or the maps folder.

With Docker Compose, place maps under `.\maps` and run:

```powershell
docker compose up --build
```

Follow generation stages and request logs with `docker compose logs -f`.
Health checks are omitted from the access log, and uploaded route contents are
not logged.

Open <http://localhost:8080>. To use a different maps directory, set
`MAPS_DIR` before starting Compose, for example:

```powershell
$env:MAPS_DIR = "D:\Quake\id1\maps"
docker compose up --build
```

The service lists `.bsp` files recursively. All generation options are enabled by default
in the web editor; uncheck any option to disable it. When both centering options
are enabled, corridor centering takes precedence; when both link-simplification
options are enabled, route backbone takes precedence. CLI defaults are unchanged.
During generation, the progress bar shows the current step, not overall progress.
Path classification and reliability testing show completed markers or links;
steps without a known total show an indeterminate bar.
When you open or convert a route, the map with the same name is selected
automatically (`dm4.bot` or `map_dm4.qc` uses `dm4.bsp`). If there is none, the
map you selected is used and you are told to check it; with no selection you are
asked to choose one. Select a map before generating. `.qc` routes
need their corresponding BSP to resolve entity marker numbering. The web
service has no authentication, so expose it only on a trusted network.
Collapse **Map and waypoint tools** and **View controls** to give the editor
and map more room; reopen either section to change its settings. The workshop
header shows the map currently open in the viewer.
The editor's marker and path sections include expandable guidance for each task.
To convert a saved route, choose the file under
**Convert a route**, and select **Convert and download**. If settings cannot be
represented, the browser lists them and asks for confirmation before producing
a lossy conversion. This converts the uploaded file, not unsaved editor changes;
export those changes first. Select **Frogbot (.qc)** under **Conversion target**
to convert legacy vector-literal QC directly to Frogbot QC.

To run without Docker, install the package and set the maps directory:

```powershell
$env:WAYPOINT_MAPS_DIR = "D:\Quake\id1\maps"
python -m qw_waypoint_gen.web
```

### Demo heatmaps

`analyze-demo` analyzes one or more MVD recordings of the same map and creates a
local, self-contained HTML viewer and a JSON grid. The viewer opens in 3D with
translucent BSP geometry and colored player-occupancy points: drag to orbit,
right-drag to pan, scroll to zoom, and click a point for its statistics. Switch
to **Top-down view** for the floor overview and hover over its cells. Use
**Min Z** and **Max Z** to separate stacked floors. The bundled Three.js viewer
works offline; if WebGL is unavailable, the top-down view is used instead.
No demo is uploaded.

Analysis enables the analyzer's projectile and beam streams so its existing
damage reconstruction can run on demos without a recorded KTX damage log.
Each JSON demo entry retains `self_damage` with availability status, damage
`source` and the original self-damage events (match milliseconds). Expand
**Self-damage** in the viewer to inspect them. Wire-measured damage takes
precedence; reconstructed attribution remains an inference and may be
incomplete or unavailable for unsupported modes or missing inputs.

**Player routes** overlays recorded movement as player-colored lines in both the
Three.js 3D map and the top-down view. Use **Demo**, **Player**, **From (s)** and
**To (s)** to isolate a recording, player or match-time window; **Min Z** and
**Max Z** also clip the routes. Turn off **Occupancy** for a clearer route view.
The JSON includes `player_routes`: each continuous segment retains its demo,
demo index, player name, unique player-stream ID, start/end milliseconds and
`trajectory` samples in `[milliseconds, x, y, z]` order. This preserves movement
for future route-frequency analysis or waypoint-link suggestions without
automatically changing bot paths. Existing reports need to be regenerated.

**Direction arrows** point forward along each moving edge in both views,
including vertically in 3D. **Route colors: Up / down** uses green for ascent,
red for descent and blue for level movement; the top-down view labels pure
vertical movement `UP`/`DOWN`. Stationary edges have no arrow.
Each route's `movement` array parallels its trajectory edges and records
`start_ms`, `end_ms`, a normalized XYZ `direction` (zero when stationary),
XYZ `velocity` in map units/second, and `vertical` (`up`, `down`, `level`).
`rocket_jump_candidates` contains indices into the report's inferred jump
list for the same player's overlapping flight in that demo. Empty indices
mean no matching inference, not proof that no rocket jump occurred.
Ascent alone cannot distinguish stairs, lifts, normal jumps or rocket jumps;
keep **Inferred jumps** enabled to compare against shot/self-damage evidence.

Routes use only samples from the same alive interval. They break at missing
updates over 250 ms, duplicate timestamps and speeds above 2,000 map units per
second (a heuristic for teleport/discontinuity detection, not a guarantee).
They retain jumps and falls; collision and bot-movement validation would still
be required before using them as waypoint links.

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

Add `--bot bots\maps\ztndm3.bot` to overlay KTX waypoints and paths on the
demo heatmap. The overlay is also stored in the JSON report.

Open `ztndm3.heatmap.html` in a browser. `ztndm3.heatmap.json` contains the
world-aligned 3D cells, their time-weighted mean player-origin positions, sample
counts, and player-seconds; `--cell-size`, `--out`, and `--report` customize
the grid and output paths. `.mvd.gz` files are also supported by `qw-analyze`.

The analysis also searches for **possible rocket jumps**: a player's rocket
fire and self-damage must coincide with a continuous, alive, grounded-to-grounded
flight that rises at least 64 units. It rejects large sample gaps, implausible
speeds, obstructed segments and nearby damage from another player. Orange lines
in both views show the recorded trajectories, with green starts and red landings.
Expand the jump list for player, demo and timing details. The JSON includes player, demo,
shot and impact times, landing and sample positions. Detection status appears
for each demo, including when shot or damage streams are unavailable. Damage
may itself be reconstructed by the external analyzer; its source is reported.
These are inferences, not proof: lifts, teleporters, incomplete damage data,
different physics or other effects may cause misses or false positives.

The grid counts alive-player time during the match, not route traversals:
camping increases a cell's intensity, and jumps or falls are included. Gaps over
250 ms are excluded rather than interpolated. The BSP stem must match the
demo's reported map name, but matching names cannot prove the BSP is the exact
same revision. Parser warnings are printed and recorded in the JSON report.
Use the results to guide waypoint inspection or manual editing; they do **not**
change generated waypoint files unless explicitly enabled as described below,
and they do not certify that bots can follow a human route.

#### Experimental demo-guided waypoints

Pass the JSON report to `generate` to try placing custom markers closer to
observed player positions:

```powershell
qw-wpgen generate maps\ztndm3.bsp --heatmap ztndm3.heatmap.json --out ztndm3.bot
```

This only adjusts existing custom-marker candidates by up to 32 horizontal
units; entity markers and bot combat behavior are unchanged. Candidates are
ground-snapped, checked for hazards and spacing, and must be walkable in both
directions with a clear player-hull line from their original positions. Generation compares the resulting
path graph with an ordinary generation run. If it loses baseline reachability,
it tries fewer adjustments; if none preserve reachability, it uses the normal
graph. This can make generation slower.

The summary reports `heatmap_adjusted_markers` and `heatmap_fallback`.
Occupancy measures time, not routes, and may be influenced by camping or
airborne play; this is an experiment, not a guarantee of more human-like
behavior. Use several representative demos and check the result in-game.
The map name must match, although the tool cannot verify BSP revisions.
Heatmap input is currently available for `generate`, not `batch`.

### Rocket jumps (experimental)

To try only demo-inferred jumps, without enabling the general rocket-jump
heuristics, pass the analysis report explicitly:

```powershell
qw-wpgen generate maps\ztndm3.bsp --demo-rocket-jumps ztndm3.heatmap.json --out ztndm3.bot
```

Each recorded start and landing must be near suitable markers, the landing must
have a non-rocket route back to the start, and the KTX simulation must succeed
from every tested start position, direction and speed. At most ten paths are
added; `demo_rocket_jumps_added` reports how many. A candidate may therefore
produce no path even when it appears in the viewer. This flag does not enable
heatmap placement or `--rocket-jumps`, though they can be combined. Matching map
names cannot confirm matching BSP revisions, and the generated routes should be
checked in-game. Rocket jumps consume health and can change bot difficulty.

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

With `--format frogbot`, generated rocket-jump paths are marked for Frogbot and
their launch angles are included when all rocket jumps leaving a marker use the
same aim. Frogbot stores custom angles per source marker; if those paths need
different angles, the generated angles are omitted for that marker and Frogbot
uses its default aim. Frogbot only attempts custom-angle rocket jumps at skill
5 or higher. The `.ent` injection workflow preserves rocket-jump path flags but
does not preserve these angle overrides; use the generated QC source to retain
them.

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
heatmap/     MVD occupancy analysis and offline 2D/3D viewer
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

The offline map viewer's route rendering and controls can also be checked with
Node.js (no npm dependencies):

```powershell
node --test tests\heatmap-viewer.test.cjs
```

Integration tests run against real maps when they are present in the sibling
`mvdsv-ktx-docker-main/data/media/maps`. They cross-check entity-marker
numbering against the hand-made `.bot` files shipped with KTX and the Frogbot reference files.
