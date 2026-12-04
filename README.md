# adjoint-paint

Adjoint shape optimisation (OpenFOAM v2512, ESI line) with a browser viewer in
which the user paints, on the 3D surface, where the shape may deform and how
strongly. Changes between optimisation cycles are shown in the same viewer.

## Quick start

Needs: Linux (or WSL2), Python 3 (standard library only), a recent browser,
and OpenFOAM v2512 (ESI) — either installed and sourced in your shell, or
podman/docker, in which case the official container
(`docker.io/opencfd/openfoam-default:2512`, ~1 GB) is pulled on first run.

    git clone https://github.com/xtenone/adjoint-paint.git
    cd adjoint-paint
    ./run.sh cases/pipe-bend        # optimise, see run times below
    tools/check_results.py          # compare with the reference results
    tools/export_all.sh             # results -> viewer/data/
    python3 server/app.py           # open http://localhost:8500/

`./run.sh` uses a sourced OpenFOAM if there is one (`WM_PROJECT_DIR` set),
else podman, else docker; `ENGINE=native|podman|docker ./run.sh ...` forces
it, and `IMAGE=...` picks another container image. A native run builds the constraint library into your
`$FOAM_USER_LIBBIN`. With docker, files the container writes in `cases/`
belong to root. The viewer shows nothing until a case has been run and
exported.

### Checking a run

`tools/check_results.py [case ...]` prints the objective of every cycle next
to `tools/reference_results.json` (v2512 runs, 6 processes) and ends with
PASS or FAIL. The first cycle is a flow solution on the initial shape and
must match to 1e-4; later cycles may drift up to 0.5 %, since round-off
differences between machines are carried through the optimisation (repeat
runs on one machine already differ by about 1e-7). For the sphere, the first
cycle is also a physics check: Cd = 1.0955 at Re = 100, against about 1.09 in
the literature.

OpenFOAM v2606 gives the same results: `pipe-bend`, `sphere-drag` and
`sphere-rear` pass with differences of at most 3e-7, and the
`paintedConstraint` library builds unchanged; run times are the same within
a few per cent (`sphere-drag`: 1636 s on v2606, 1672 s on v2512). There is
no official v2606 container image; `deploy/openfoam-v2606/Containerfile`
builds one from OpenCFD's Ubuntu packages:

    podman build -t localhost/openfoam-default:2606 deploy/openfoam-v2606
    IMAGE=localhost/openfoam-default:2606 ./run.sh cases/sphere-drag

Run times on an 8-core laptop-class CPU (Ryzen 7 4800U, 6 processes):

| case | cells | cycles | time |
|---|---|---|---|
| `pipe-bend` | 30 k | 5 | ~1 min |
| `sbend-tutorial` | 48 k (2D) | 5 | ~3 min |
| `sphere-drag`, `sphere-rear` | 173 k | 8 | ~30 min |

To try painting: open a case in the viewer, pick *Toegestaan*, spray where
the shape may change (saved to `cases/<case>/paint.json`), then run that
case again and export.

## Layout

- `cases/` — OpenFOAM cases
  - `sbend-tutorial/` — unmodified ESI tutorial (2D S-bend duct, total
    pressure losses, BFGS, 5 cycles); used to verify the toolchain
  - `pipe-bend/` — 3D round pipe (D = 10 mm) with a 90° bend (R = 15 mm),
    laminar air at 1 m/s (Re ≈ 670), total pressure losses, volumetric
    B-spline morphing box around the bend
  - `sphere-drag/` — sphere (D = 1) in a uniform flow, Re = 100, laminar;
    minimises the drag coefficient while the enclosed volume may not drop
    below that of the sphere (ISQP with a `partialVolume` constraint)
  - `sphere-rear/` — the same with paint: only the rear half is allowed to
    deform (test case with a predictable outcome)
- `run.sh` — runs a case with a sourced OpenFOAM or in the
  `opencfd/openfoam-default` container
- `tools/make_pipe_mesh.py` — writes the O-grid `blockMeshDict` for `pipe-bend`
- `tools/make_sphere_mesh.py` — writes the six-block spherical-shell
  `blockMeshDict` for `sphere-drag` (body and far field projected onto spheres)
- `tools/export_surface.py` — exports one patch per optimisation cycle
  (positions, logged objective values, enclosed volume, morphing-box
  parametric coordinates) to JSON
- `tools/boxes.py`, `tools/foamdict.py` — morphing-box model
  (`boxes.json` <-> `dynamicMeshDict`) and an OpenFOAM dictionary reader
- `tools/paint_to_bounds.py` — turns a case's *allowed* paint into
  control-point bounds (`system/paintBounds`), see below
- `src/paintedConstraint/` — OpenFOAM library with the `painted`
  morphing-box constraint that applies those bounds
- `tools/export_all.sh` — exports every finished case to `viewer/data/`
- `tools/check_results.py`, `tools/reference_results.json` — compare a run
  with the reference results
- `tools/publish.sh` — copies a view-only viewer plus data to any static
  web directory
- `viewer/` — browser viewer (three.js): steps through the cycles, colours
  the surface by normal displacement (vs. the start or the previous cycle, on
  a fixed scale over all cycles), shows the initial shape as a ghost, plots
  objective and volume per cycle, and has two airbrush channels to paint on
  the surface:
  - *allowed* — how far the shape may move here (0 = fixed, 1 = free)
  - *priority* — where the optimisation should take larger steps
- `server/app.py` — serves the viewer and stores paint per case in
  `cases/<case>/paint.json` (standard library only)
- `tools/project.py`, `tools/stl.py` — STL projects and their export for
  another OpenFOAM case
- `deploy/` — podman Quadlet unit for the server and its installer

## Running

    ./run.sh cases/sbend-tutorial
    ./run.sh cases/pipe-bend
    ./run.sh cases/sphere-drag

Results land in the case directory (`processor*/`, `optimisation/`, logs).
To view them, reconstruct and export:

    podman run --rm -v $PWD/cases:/cases:Z docker.io/opencfd/openfoam-default:2512 \
        bash -lc 'cd /cases/sphere-drag && reconstructPar'
    tools/export_all.sh

## Viewer server

    python3 server/app.py              # http://localhost:8500/

or as a podman user service that starts at boot:

    deploy/install.sh [port]

Painting: pick *Toegestaan* or *Voorkeur*, then hold the left mouse button
(or one finger) to spray; rotate with the right button (or two fingers).
Shift or the *Gum* toggle erases. Paint is saved automatically.

## Morphing boxes

The shape is moved by one or more volumetric B-spline boxes. The viewer's
*Vervormingsboxen* panel shows them with their control-point lattice (blue:
may move, orange: some directions confined, grey: fixed, all including the
paint; hover for (i, j, k) and the bounds) and edits, per box: corners,
number of control points and B-spline degree per direction, confined
directions, the fixed outer layer and the number of fixed slices from each
face. *Box verplaatsen in 3D* puts arrows on the selected box to drag it
(a cylinder by its axis). It warns when boxes overlap (OpenFOAM adds their
displacements) and when surface points lie in no box.

Per box there are also limits on how far control points may move: a
maximum displacement for the whole box, and regions of the lattice (ranges
of i, j and k) that are either fixed or bounded per axis relative to the
initial position. A bound of 0 on one side makes it one-sided, e.g. x min 0:
only in +x. Box limits, paint and regions stack; the strictest wins. Bounds
act per direction of the design variables (x, y, z; R, θ, z for a
cylindrical box, see below), not along the surface normal.

*Box uit verf* makes a box from the *allowed* paint: the bounding box of
the painted points (≥ 5 %), widened on each side by the paint's
`maxDisplacement` (room to deform; without a `paintDict` a quarter of the
painted size) plus two lattice spacings, so the fixed outer layer stays
clear of the painted part. The lattice is uniform, with *Afstanden over
verf* spacings (default 4) across the largest painted extent. By default it
replaces the existing boxes. Unpainted surface inside the box stays fixed
through the paint, as before.

The boxes are stored in `cases/<case>/boxes.json`; `tools/boxes.py` turns
them into `constant/dynamicMeshDict` (also done by `./run.sh`). Without
`boxes.json` they are read from the existing `dynamicMeshDict`. *Download*
gives the `dynamicMeshDict` for use in another case.

Box types (*Soort*, *Ligging*):

- `cartesian` + `axisAligned` — corners given directly.
- `cartesian` + `transformBox` — the lattice from the corners is scaled,
  rotated (R = Rz·Rx·Ry, degrees) and translated, as OpenFOAM does.
  Displacements, bounds and *Richting vast* stay in global x, y, z.
- `cylindrical` — R, θ, z around the z axis through *As door* (θ in degrees
  in the viewer, radians in `dynamicMeshDict`). Displacements are in R, θ,
  z, so *R min 0* means: only away from the axis. θ bounds are arc lengths
  at the control point's radius. OpenFOAM keeps z absolute in the box but
  adds the origin's z when mapping back, so the origin's z must be 0, and θ
  runs from −180° to 180°, which puts the seam on the −x side of the axis.

## STL projects: boxes and paint for your own case

For a case that has its own mesh and setup, the viewer works from an STL
of the surface to optimise (*STL-project*, needs the viewer server):

1. *Nieuw uit STL*: upload the STL. It must lie in the case's coordinates
   and length unit. The project is stored in `projects/<name>/` (not in
   git) with one box around the surface.
2. Paint, and make or edit boxes as for the cases above (*Box uit verf*
   included). *Max. verplaatsing bij 100 % verf* is how far a control
   point painted fully *allowed* may move.
3. Save the boxes, then *Exporteer* (into `projects/<name>/export/` and,
   when filled in, into a case directory under the server's export root)
   or *Download zip*.

The export holds `constant/dynamicMeshDict`, `system/paintBounds` (when
paint or box limits restrict something) and `adjoint-paint/` with a
README, the `optimisationDict` entries and the source of the
`paintedConstraint` library. Writing into a case keeps a file that was not
made by adjoint-paint as `<name>.orig` first, and removes an older
generated `paintBounds` when nothing is restricted any more. Paint acts
through the control points, so the STL has to describe the same surface as
the case's patch, not the same mesh: tested on the sphere, bounds from the
STL match those from the OpenFOAM patch to 1e-6 (STL stores 32-bit
floats).

The export root is a directory given to the server; exports can only go
into OpenFOAM cases (directories with `system/controlDict`) below it:

    python3 server/app.py --export-root ~/OpenFOAM/cases
    deploy/install.sh 8500 ~/OpenFOAM/cases

From the command line: `tools/project.py projects/<name> --export <case>`
or `--zip <file>`.

## How paint reaches the optimisation

The shape is parametrised by a volumetric B-spline morphing box, so paint
cannot act per surface point; it acts per control point:

1. `paint_to_bounds.py` (also applying the box limits above) activates the
   control points that touch the painted surface: their basis function is
   at least 1 % at some point painted 5 % or more (cubic B-splines: up to
   about 1.4 control-point spacings away). All other control points are
   fixed. A touching control point gets the basis-weighted mean paint `w`
   (0..1) of the painted points it moves, so unpainted surface next to the
   paint does not weaken it, and may move at most `w * maxDisplacement`
   (`system/paintDict`) per direction from its initial position. Nothing
   painted means unrestricted.
2. `src/paintedConstraint` keeps OpenFOAM's own non-overlapping bounds
   (between the midpoints to the neighbouring control points, moving each
   cycle, so the box cannot fold) and clips them to those fixed paint bounds.
3. `run.sh` runs `Allrun.pre` (mesh), then `paint_to_bounds.py` on the host,
   then `Allrun`, which builds the library and passes it to the solver
   (`-lib`).

Fixed control points are fixed exactly: the constraint removes them from
the active design variables, so the optimiser does not carry them
(near-zero-width bounds instead made ISQP's interior-point solve crawl).

Because each control point moves a region several control-point spacings
wide, the active control points at the edge of the paint also move some
unpainted surface next to it; the viewer's colour mode *Toegestaan,
effectief* shows what the optimisation actually gets. A denser grid would
sharpen it, but on the spheres a 27x15x15 grid folded the mesh behind the
growing tail (with and without paint) and made each cycle ~4.5x slower, so
the cases use 14x8x8. *Priority* paint is stored but not used yet.

## Licence

GPL-3.0 (see `LICENSE`). The files under `cases/sbend-tutorial/` are taken
from the OpenFOAM (ESI, v2506) tutorials, which are also GPL-3.0; the
cases run on v2512.
`viewer/vendor/` contains three.js r170 with its OrbitControls and
TransformControls (MIT, see `viewer/vendor/three-LICENSE`).
