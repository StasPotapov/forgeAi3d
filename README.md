# forgeAi3d

**English** · [Русский](README.ru.md)

A workspace for designing 3D-printable parts **together with an AI agent**.

I did not write a CAD engine. forgeAi3d is an assembly of other people's
projects — a CAD kernel, a fastener library, a printability analyser, a renderer, mesh
tooling — wired into a single loop and wrapped in CLIs so the agent can call them itself,
read the output and take the next step from it: measure the part, look at the preview,
change one constant. What to call and when lives in the skill; the full list is in the
table below.

The idea is simple: a part is a Python file, not a project inside a GUI. The agent sees
it whole, edits one line, and keeps the history. You describe what you need and get an
STL, a preview and a printability report. You print it, say what is wrong, and one
constant changes.

```
what you need → models/part/model.py → models/part/part.stl → print
                      ↑                                 │
                      └── "the hole is half a mm small" ┘
```

## What it is made of

Little of this is my own code: a printer profile and a filament reference (`forge/`),
five CLI wrappers (`tools/`) and the skill. The heavy lifting is done by the projects
below.

| Tool | What it does here |
|---|---|
| [build123d](https://github.com/gumyr/build123d) | The CAD kernel. A part is described in Python and the geometry is B-Rep on OpenCascade: real fillets, chamfers and STEP export |
| [OCP](https://github.com/CadQuery/OCP) | Python bindings for [OpenCascade](https://github.com/Open-Cascade-SAS/OCCT), the kernel under build123d. `measure.py` talks to it directly — it reads surface types and tells a hole from a boss or a fillet by them |
| [bd_warehouse](https://github.com/gumyr/bd_warehouse) | Off-the-shelf fasteners for build123d: screws, nuts, bearings and threads to standard, so M3 dimensions are never recalled from memory |
| [augura](https://github.com/pzfreo/augura) | Printability checks off the STEP — overhangs, bridges, wall thickness, tipping, orientation search. From the exact faces of the solid rather than from triangles |
| [trimesh](https://github.com/mikedh/trimesh) | Everything mesh-side: loading STL, watertightness, normals, ray queries (thickness, internal voids), repairing other people's models |
| [manifold3d](https://github.com/elalish/manifold) | The boolean backend for trimesh — without it mesh differences and unions fall apart |
| [rtree](https://github.com/Toblerity/rtree) | The spatial index trimesh's ray queries rely on |
| [numpy](https://github.com/numpy/numpy) | Vertex and normal arrays, all the geometric arithmetic in the checks and in the overhang highlighting |
| [networkx](https://github.com/networkx/networkx) | The face-adjacency graph in `solidify.py`: this is how inner shells and the rims to be capped are found |
| [Pillow](https://github.com/python-pillow/Pillow) | Trimming the margins of renders and stitching the views into one contact sheet |
| [OpenSCAD](https://github.com/openscad/openscad) | Headless PNG rendering and the boolean section cut. The only external program — everything else is a Python package |
| [uv](https://github.com/astral-sh/uv) | Dependencies and running: `uv run` instead of hand-managed venvs |
| [Claude Code](https://github.com/anthropics/claude-code) | The agent the skill in `skill/` is written for — what to call, how to read the output and what to edit next. The format is its own, but the contents are plain markdown: any other agent can be taught it with one request |

## Why not a GUI editor with MCP

A GUI editor behind MCP makes the agent click around someone else's interface: it cannot
hand you a file, and it cannot take your STL as anything but an array of coordinates.
Here it is the other way round — a file goes in, a file comes out, and in between there
is text the agent reads and edits.

A side benefit: the part's parameters become named constants. "Make the wall thicker" is
a one-line edit, not a redraw.

## Install

You need [uv](https://docs.astral.sh/uv/) and OpenSCAD.

```bash
git clone git@github.com:StasPotapov/forgeAi3d.git ~/dev/forgeAi3d
cd ~/dev/forgeAi3d
uv sync
```

On macOS install the **snapshot cask** — the stable `openscad` is a 2021.01 Intel build
that macOS complains about:

```bash
brew install --cask openscad@snapshot
```

On Linux use `apt install openscad` or your distribution's package. The tools look for
an `openscad` binary on `PATH`, and additionally in `/Applications` on macOS.

The repository can live anywhere: paths are resolved from the package itself and can be
overridden with `FORGEAI3D_HOME`.

## Quick start

```bash
mkdir -p models/fit_test_pla
cp examples/fit_test.py models/fit_test_pla/model.py
uv run python models/fit_test_pla/model.py                                  # -> models/fit_test_pla/
uv run tools/measure.py models/fit_test_pla/fit_test_pla.stl         # dimensions and holes as numbers
uv run tools/preview.py models/fit_test_pla/fit_test_pla.stl         # contact sheet
uv run tools/check.py models/fit_test_pla/fit_test_pla.stl --material PLA   # print it or not
```

The path to the STL is enough for every tool: they find the STEP for exact analysis
themselves.

`examples/fit_test.py` is a clearance comb: ten M3 holes with per-side clearances from 0.00
to 0.45 mm. Printing it is optional — it is there for when the typical clearances do not
work out (see "Clearance calibration" below).

## Describing your printer

Shipped defaults live in **`forge/spec.py`**: Bambu Lab A1 mini with PLA and PETG.
The following code illustrates these defaults; do not edit an installed runtime.

```python
A1_MINI = Printer(
    name="Bambu Lab A1 mini",
    bed=(180.0, 180.0, 180.0),
    nozzle=0.4,
    extrusion_width=0.42,   # perimeter line width
    layer_height=0.2,
    enclosed=False,         # no chamber -> ABS/ASA will not run
    hardened_nozzle=False,  # not hardened -> no abrasives
    ams=False,
    bed_slinger=True,       # bed moves in Y -> tall parts wobble
)

AVAILABLE = ("PLA", "PETG")   # what is actually on the shelf
```

Set your printer in `[printer]` and stocked materials in `available` in the private
`forge-profile.toml`; see [setup](skills/setup/SKILL.md). Only changed values are needed.
An explicit `FORGEAI3D_PROFILE` wins. Otherwise the file is read under
`FORGEAI3D_HOME`, or `FORGEAI3D_MODEL_DIR` when HOME is unset, or the current directory.
Keep the workspace HOME unchanged while switching model folders; a missing implicit
profile uses the shipped defaults.

## How models use it

Instead of magic numbers, calls into `forge`:

```python
from forge import clearance, wall, compensate_shrink, export_all

MAT = "PETG"
shaft_hole = 8 + 2 * clearance(MAT, "slip")   # 8.6 mm; PLA would give 8.4
case_wall  = wall(3)                          # 1.26 mm = 3 perimeters, not "about 1.5"
length     = compensate_shrink(150, MAT)      # 150.9 mm allowing for shrinkage

export_all(part.part, "part", material=MAT)   # stl + step + 3mf, writes verified
```

Fit types: `press`, `snug` (hand pressure), `slip` (moves freely), `free` (deliberately
loose). Clearance is **per side**; a hole gets twice that.

Besides PLA and PETG the reference carries `PLA-CF`, `ASA` and `TPU` — so that
`supported()` can name the reason a material will not run on this printer (ASA without
a chamber, PLA-CF without a hardened nozzle) instead of silently inventing a clearance.

Dimensions of other people's hardware, the ones you cannot measure yourself, are looked
up in a datasheet and cached together with the source — a number without a link is not
accepted:

```python
from forge import get_spec, save_spec
save_spec("raspberry pi 5", {"length": 85.0, "width": 56.0},
          source="https://datasheets.raspberrypi.com/rpi5/raspberry-pi-5-mechanical-drawing.pdf")
```

## What comes out

Everything for a model stays in the private folder described in [Private model folders](#private-model-folders). `export_all`
writes the STL beside `model.py`, with STEP and geometric 3MF in `extras/`.
A configured slicer 3MF and selected reference stay beside the STL.
You can pass a selected assembly branch to `export_all`. STEP keeps the selected
hierarchy. The geometric 3MF lists the individual meshes with their part names,
colours and placements relative to the exported coordinate system.

## tools/measure.py

Answers "is this what was asked for" with numbers rather than a picture.

```bash
uv run tools/measure.py models/part/part.stl
uv run tools/measure.py models/part/part.stl --json
```

Reports the bounding box, volume, solid count, holes, posts, external rounds and
internal fillets. Only faces belonging to solids contribute to the feature list.
Length and centre come from the axial span of each cylindrical face.
For tilted holes and posts the text report shows the direction and XYZ centre.
In JSON, `axis` keeps the dominant coordinate (X, Y or Z) and `axis_direction`
gives the full unit vector. Only parallel features can share a group such as `4 × Ø3.40`.

The `through` flag samples material just beyond both ends of the bore. Check
complex cavities separately, since a sample can miss a partial obstruction.

## tools/preview.py

Renders an STL to PNG with headless OpenSCAD and tiles the views into one contact sheet,
so the agent can look at the result before handing over the file.

```bash
uv run tools/preview.py models/part/part.stl                        # iso, top, front, right
uv run tools/preview.py models/part/part.stl --overhangs --material PETG
uv run tools/preview.py models/part/part.stl --section y            # or y:12.5
uv run tools/preview.py models/part/part.stl -o /tmp/p.png --size 800
```

Without `-o` the image lands in that part's `extras/`, its name tagged with the mode.
`--size` is the render resolution: the frame is then cropped to the part, so a tile
comes out smaller than requested.

Views: `iso`, `iso2`, `iso3`, `iso4` (isometric from four sides), `top`, `front`,
`right`, `back`, `iso_low`, `bottom`.

`--overhangs` paints everything that needs support red, and switches to the lower views
by itself — overhangs are invisible from above.

`--section` cuts the part open. There is no other way to check a wall thickness without
printing the part. The cut plane is painted orange and the views are taken from the side
of the removed half — otherwise the frame just shows the intact part.

## tools/check.py

Checks a part before printing.

```bash
uv run tools/check.py models/part/part.stl --material PETG
uv run tools/check.py models/part/part.stl --nozzle 0.6 --bed 256x256x256
uv run tools/check.py models/part/part.stl --no-orientation    # skip the orientation search
```

Geometry is analysed by [augura](https://github.com/pzfreo/augura), from the exact faces
of the solid rather than from triangles: overhangs, bridges, wall thickness, tip-over,
brim, bed fit, and the smallest vertical step (which is also your maximum layer height).
It also ranks poses and suggests the one with the least unsupported overhang.

For thickness augura reports the minimum, but a part is failed on the **share of the
surface** below two perimeters: at a chamfer, a draft or the edge of embossed text the
thickness tends to zero by construction, so judging by the minimum alone would fail every
part with a label on it. The minimum stays in the report for reference.

Given an STL, a STEP of the same name next to it is picked up and used instead. Without
a STEP the analysis is approximate: **wall thickness and small features are not computed
from a mesh**, and the report says so.

Mesh quality itself — watertightness, winding, degenerate triangles, body count — is
checked from the STL, since a STEP cannot have those problems by construction.

**Exit code 1** means do not print: a leaky mesh, a wall that is too thin, a part that
will topple, one that fits the bed in no orientation, or a material the printer cannot
run. A part that fits after a 90° turn in the bed plane is a warning rather than a
failure: augura measures the bounding box along the axes as given, while on the bed you
place the part whichever way is convenient.

**Warnings do not affect the exit code** — they depend on how the part is placed, and
that is decided in the slicer: overhangs, brim, the suggestion to rotate.

## tools/solidify.py

Fills the internal cavity of someone else's mesh. A hollow model (a tube, a vase-mode
print, a scanned shell) prints empty: the slicer honestly sees the void and puts no
infill inside.

```bash
uv run tools/solidify.py incoming.stl               # show what is inside
uv run tools/solidify.py incoming.stl --fill 1     # -> models/incoming_solid/
```

First the tool lists the voids it found — triangle count, area, bounding box, and how
many open edges the void has (zero means a sealed cavity):

```
katana_orig.stl: 5161 mm³, internal voids found: 1
  [1]  1496 triangles, area   4013.6 mm², size 11.2×9.7×168.8 mm, open edges 42
```

**You choose what to fill.** Telling a cavity from a through hole automatically is not
possible: to a ray the wall of a hole looks just as internal, and a tube's cavity is
itself open at the end. So without `--fill` nothing is written at all — the tool will not
silently close your screw holes.

The chosen shell is removed and the resulting rim is capped with a fan from its centroid.
The outer geometry is never touched — the original outer triangles are kept, so the
profile and sharp edges survive 1:1.

## tools/compare.py

Measures how far one mesh is from another: a part before and after an edit, a remodel
against the STL it was rebuilt from, the output of `solidify.py` against its input.

```bash
uv run tools/compare.py reference.stl candidate.stl              # numbers
uv run tools/compare.py reference.stl candidate.stl --heatmap    # + picture in extras/
uv run tools/compare.py reference.stl candidate.stl --tol 0.1 --json
```

The distance is taken both ways, because the directions answer different questions:
*reference → candidate* shows surface the candidate has lost, *candidate → reference*
shows surface it has gained. For each there is the mean, the 95th percentile, the maximum
with its coordinates and the share of the area within `--tol` (0.05 mm by default); then
the Hausdorff distance (the worst of the two maxima) and the symmetric Chamfer mean.

```
reference: part.stl  6.00×6.00×12.25 mm, 181 mm³
candidate: part_revised.stl  6.00×6.00×12.25 mm, 188 mm³ (+3.4%)
  reference → candidate: mean 0.013, p95 0.079, max 0.200 mm at (-1.99, 2.11, 9.83); 89.8% within 0.05 mm
  candidate → reference: mean 0.018, p95 0.165, max 0.200 mm at (-2.35, 2.03, 1.16); 86.6% within 0.05 mm
hausdorff 0.200 mm, chamfer 0.015 mm
```

`--heatmap` paints the candidate: grey within tolerance, red where material was added,
blue where it was removed, three shades each (`tol`–4·`tol`, up to 16·`tol`, beyond). The
sign needs a closed reference; for an open one only the distance is painted.

Nothing is aligned: both meshes are compared in their own coordinates. If the bounding
boxes barely overlap, the tool warns that it is measuring an offset rather than a shape.

## The skill for your agent

The skill teaches the agent this loop: verify dimensions as numbers, always look at the
preview, run the check before handing anything over, take clearances from `forge` instead
of inventing them, look up hardware dimensions in a datasheet instead of making them up,
and edit a constant rather than rebuild the model. Inside are a build123d and bd_warehouse
cheat sheet (every example executed, not written from memory) and design rules for FDM.

**As a Claude Code plugin** — the English skill and a setup skill in one install:

```
/plugin marketplace add StasPotapov/sp-tools
/plugin install forgeAi3d@sp-tools
```

Then say "set up forgeAi3d" (or run `/forgeAi3d:setup`). It checks uv and OpenSCAD and installs them
after you agree, reuses the installed runtime, prepares a separate `FORGEAI3D_HOME` model project
and an external uv environment, writes printer/filament overrides to `forge-profile.toml`,
and runs a test part through all four tools.
Your models, prints and clearances stay in the workspace when the plugin updates. The skill is then
`/forgeAi3d:forgeAi3d`.

**From a clone.** The skill comes in two versions with the same contents: `skill/en/forgeAi3d`
(English) and `skill/ru/forgeAi3d` (Russian). Install one — whichever language you would rather read:

```bash
ln -s ~/dev/forgeAi3d/skill/en/forgeAi3d ~/.claude/skills/forgeAi3d
```

It then triggers from context, or is invoked as `/forgeAi3d <what you need>`.

**The format is Claude Code's, but nothing here is tied to it.** Inside it is ordinary
markdown: instructions, tables and reference sheets. If you work with a different agent,
ask it to rewrite `SKILL.md` and `references/` into the format it understands — the rules
and the numbers carry over as they are, only the wrapper changes. The install and
invocation examples in this file are the Claude Code ones.

The skill is generic: the specific hardware comes from `forge/spec.py`, not from its own
text.

## Clearance calibration — optional

The clearances in `forge/spec.py` are typical values that work for most people. There is
no need to start with calibration: print a part, and if the fits come out right, the
subject is closed.

Calibration is for when the same thing keeps happening: screws go in tight on every part,
or everything rattles. That is not the model — it is your particular combination of
printer, spool and profile printing holes differently from what the reference assumes.

<details>
<summary><b>Why, what it buys you and how it is done</b> — expand</summary>

<br>

**Why any of these numbers exist.** A hole prints smaller than nominal: the layer is laid
along the chord and the cooling plastic pulls the edges inwards. That is why nobody draws
3.00 mm for an M3 screw — they draw 3.00 plus a clearance. How much larger depends on
temperature, speed, cooling, the humidity of the spool and even the batch of filament, so
there is no one universal number.

**There is no ready-made library of these numbers.** There are reference ranges in
articles and online calculators, but they all give the same 0.1–0.3 mm spread that is
already in `forge/spec.py`. The only way to get your own figure is to print and measure.

**What it buys you.** The four fits (`press`, `snug`, `slip`, `free`) start meaning
exactly what they say: a press fit holds, and "slides freely" stops rattling. Calibrate
once, edit one file, and every future part computes its clearances from your numbers.

**How it is done.** The comb in `examples/fit_test.py` is a plate with ten holes for an M3
screw whose clearance grows in 0.05 mm steps per side: hole N has a clearance of
`0.05 * N`, and the 0.00–0.45 range covers all four fits.

1. copy `examples/fit_test.py` into a separate private folder for the selected filament
   (reuse `models/fit_test_pla/model.py` for PLA), then change `MAT` in that private `model.py` (the material is embossed
   on the part itself and goes into the file name, so combs of different filaments do not
   get mixed up);
2. run that private `model.py` (for PLA: `uv run python models/fit_test_pla/model.py`) and print the result;
3. push an M3 screw into each hole in turn and find two numbers: where the screw goes in
   with hand force — that is `snug` — and where it moves freely but without play — that is
   `slip`;
4. write the `0.05 * N` of those holes into `[materials.PLA.clearances]` (or the
   relevant material) in the model project's `forge-profile.toml`. `press` is usually 0.05–0.10 below `snug`, and `free` 0.15 above
   `slip`.

Print the comb with the same profile you print parts with: a different layer height or
speed means different numbers.

**The same test ships with the slicer.** In OrcaSlicer it is a built-in model:
Prepare → right-click the plate → Add Handy Model → Tolerance Test, a hexagon and holes
with 0.0–0.4 mm clearances —
[described in the wiki](https://www.orcaslicer.com/wiki/calibration/tolerance_calib).
It answers the same question; the comb here is handier in that it measures against an
actual M3 screw and hands you the numbers in the shape they take in `forge/spec.py`.

If you do decide to calibrate properly, the sensible order is flow and pressure advance
first ([OrcaSlicer's calibration guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)),
and clearances only after that: over-extrusion changes the size of a hole more than any
fit does.

</details>

## How this differs from CAD MCP servers

Nearby live [build123d-mcp](https://github.com/pzfreo/build123d-mcp),
[agentcad](https://github.com/jdilla1277/agentcad) and
[cad-agent](https://github.com/Svetlana-DAO-LLC/cad-agent) — they give the agent a CAD
session and a toolbox inside it.

forgeAi3d is built differently:

- **a part is a self-contained private folder**, not session state. It stays local
  and you can reopen it later to change one constant;
- **the printer profile is executable code**, not a paragraph in a prompt. `wall(3)`
  knows the line width, `clearance()` knows the plastic, and `supported()` knows that ASA
  will not run here;
- **the loop does not end at export**. The most common job is "printed it, the hole is
  too small", and the skill covers that case explicitly.

Nothing stops you from using both: an MCP server for sculpting geometry in conversation,
forgeAi3d when a part has to be stored, reproduced and refined after each print.

## Layout

```
examples/  public starter templates; copy one into a private model folder
models/    private per-model folders: source, assets, reference and print files (gitignored)
forge/     printer profile, filament reference, export, cache of looked-up dimensions
tools/     preview.py — render, check.py — printability, measure.py — dimensions, solidify.py — fill cavities,
           compare.py — distance between two meshes
skill/     the agent skill: en/ and ru/, same contents
```

## Private model folders

Personal models are local working data, not tool source. Before creating any model,
ensure `/models/` is Git-ignored in its containing workspace. Never git-add, commit,
push or package personal model code, references, slicer profiles or generated files.
General commit rules apply to development of this tool, not to these private models.
The tool's public templates live in `examples/`; never put user work there or in `docs/`.

Each model is one self-contained directory:

```
models/part/
    model.py                 # editable source; assets use paths relative to this file
    README.md                # dimensions, rebuild command, settings and known limits
    design.png               # one selected reference, when supplied
    part.stl                 # printing geometry
    part.3mf                 # configured slicer project, when prepared
    assets/                  # SVGs, source meshes, print profiles and other inputs
    extras/                  # STEP, geometric 3MF, previews, reports and old revisions
```

Start work from the selected model folder; read its README and source and inspect its
reference. Keep all model-specific data there. Use `export_all(..., out=Path(__file__).resolve().parent)`
so a relocated model rebuilds in its own folder. `out` is a model directory: STEP and
geometric 3MF go to its `extras/`; a configured root 3MF is not overwritten by CAD export.
`FORGEAI3D_HOME` can name the model folder or the parent workspace; `FORGEAI3D_MODEL_DIR`
explicitly selects a model folder. Without either, the working directory is used;
when it contains `model.py`, exports stay there. From a parent workspace they default
to `models/<stem>/`. Runtime and virtual environment remain separate from personal data.
Do not use runtime package directories as a workspace. Keep model-local hardware
measurements in `extras/specs_cache.json`; copy required profiles into the folder.

For migration, back up first, move all inputs and outputs together, resolve relative
paths, verify file hashes and a rebuild, then remove superseded loose locations.
Do not fabricate missing CAD source for a supplied STL: label it as mesh-only.
Do not overwrite a configured project with a geometry-only 3MF. Re-slice explicitly
when geometry changes, verify one instance unless requested otherwise, and keep the
user's printer, material, plate and process settings.


## License

MIT — see [LICENSE](LICENSE).

## Portable runtime packages

When installed through AI Workspace, keep the pinned runtime separate from model
projects. Set `FORGEAI3D_HOME` to the model project and use its `forge-profile.toml`
(or `FORGEAI3D_PROFILE`) for printer and material overrides. Keep the uv environment
outside the package via `UV_PROJECT_ENVIRONMENT`. Follow `skills/setup/SKILL.md`;
update packages through the workspace instead of editing or git-pulling a snapshot.
