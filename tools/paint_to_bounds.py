#!/usr/bin/env python3
"""Turn the 'allowed' paint and the box limits of a case into control-point bounds.

The paint (cases/<case>/paint.json, one weight in [0, 1] per point of the
painted patch, as stored by the viewer) decides which control points of the
volumetric B-spline morphing boxes may move: those that touch the painted
surface, i.e. whose basis function is at least TOUCH_MIN at some painted
point (paint >= FIXED_BELOW). All other control points are fixed exactly
(inactive). A touching control point gets the basis-weighted mean paint w
of the painted points it moves (unpainted points do not dilute it) and may
move at most w * maxDisplacement from its initial position in each
direction. An 'allowed' channel that is zero everywhere counts as not
painted.

The result is written to system/paintBounds, which optimisationDict includes
if present: absolute bounds per design variable for the "painted"
morphing-box constraint (src/paintedConstraint), which clips OpenFOAM's own
non-overlapping bounds (these move with the control points each cycle and
keep the box from folding) to the paint bounds. Without paint, or without an
'allowed' channel, system/paintBounds is removed.

maxDisplacement comes from system/paintDict (case length units).

Usage: paint_to_bounds.py <case dir>
       paint_to_bounds.py <case dir> --check <time> --patch <patch>
           compare the parametric coordinates computed here with OpenFOAM's
           for that time directory
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from export_surface import NUM, body, read_faces, read_patch, read_points, read_text  # noqa: E402
import boxes as boxmodel  # noqa: E402
from boxes import knots  # noqa: E402,F401  (re-exported for older callers)


# ---------------------------------------------------------------- B-splines

def basis(u, n_cps, degree, kv):
    """All n_cps basis function values at u (Cox-de Boor)."""
    u = min(u, 1.0 - 1e-12)  # u = 1 belongs to the last span
    n = [1.0 if kv[i] <= u < kv[i + 1] else 0.0 for i in range(n_cps + degree)]
    for p in range(1, degree + 1):
        for i in range(n_cps + degree - p):
            a = b = 0.0
            d1 = kv[i + p] - kv[i]
            d2 = kv[i + p + 1] - kv[i + 1]
            if d1 > 0:
                a = (u - kv[i]) / d1 * n[i]
            if d2 > 0:
                b = (kv[i + p + 1] - u) / d2 * n[i + 1]
            n[i] = a + b
    return n[:n_cps]


def invert(x, cps, degree, kv):
    """Parametric coordinate u with sum N_i(u) cps_i = x (monotone axis)."""
    lo, hi = 0.0, 1.0
    f = lambda u: sum(b * c for b, c in zip(basis(u, len(cps), degree, kv), cps))  # noqa: E731
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if f(mid) < x:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


# ---------------------------------------------------------------- case input
def read_boxes(case):
    """Morphing boxes of the case (tools/boxes.py), as lattices, in order."""
    try:
        model = boxmodel.load(case)
    except (ValueError, OSError, KeyError) as e:
        sys.exit("%s: %s" % (case, e))
    return [boxmodel.lattice(b) for b in model["boxes"]]


def read_box(case):
    """The first morphing box (cases with a single box)."""
    return read_boxes(case)[0]


def read_max_displacement(case):
    txt = body(read_text(os.path.join(case, "system/paintDict")))
    return float(re.search(r"\bmaxDisplacement\s+(%s);" % NUM, txt).group(1))


def patch_points(case, patch):
    """Initial coordinates of the patch points, in the viewer's order."""
    start, n = read_patch(case, patch)
    faces = read_faces(case, start, n)
    local = {}
    for f in faces:
        for p in f:
            local.setdefault(p, len(local))
    order = sorted(local, key=local.get)
    pts = read_points(os.path.join(case, "constant/polyMesh/points"))
    return order, [pts[p] for p in order]


def parametric(box, point):
    p = boxmodel.to_local(box, point)
    return [invert(p[a], box["axes"][a], box["degree"][a], box["knots"][a]) for a in range(3)]


inside = boxmodel.inside


# ---------------------------------------------------------------- main
def control_point_weights(box, points, allowed):
    """Paint weight per control point: 0 unless it touches the painted
    surface (see the module docstring)."""
    nu, nv, nw = box["n"]
    num = [0.0] * (nu * nv * nw)
    den = [0.0] * (nu * nv * nw)
    touch = [0.0] * (nu * nv * nw)
    for pt, a in zip(points, allowed):
        if a < FIXED_BELOW or not inside(box, pt):
            continue
        u = parametric(box, pt)
        bu, bv, bw = (basis(u[k], box["n"][k], box["degree"][k], box["knots"][k]) for k in range(3))
        for k in range(nw):
            if bw[k] == 0.0:
                continue
            for j in range(nv):
                if bv[j] == 0.0:
                    continue
                for i in range(nu):
                    if bu[i] == 0.0:
                        continue
                    b = bu[i] * bv[j] * bw[k]
                    cp = i + j * nu + k * nu * nv
                    num[cp] += b * a
                    den[cp] += b
                    touch[cp] = max(touch[cp], b)
    return [n / d if t >= TOUCH_MIN else 0.0 for n, d, t in zip(num, den, touch)]


# Paint below this counts as not painted (airbrush overspray); control points
# with a weight below it are fixed: zero-width bounds, which
# src/paintedConstraint turns into inactive design variables.
FIXED_BELOW = 0.05
# A control point touches the paint when its (trivariate) basis function is
# at least this at some painted point: about 1.4 control-point spacings from
# it for cubic B-splines, instead of the 2 where the basis reaches zero.
TOUCH_MIN = 0.01


def effective_weight(w):
    return 0.0 if w < FIXED_BELOW else w


# A free design variable must start strictly inside its bounds (ISQP is an
# interior-point method): a one-sided bound keeps this fraction of the
# control-point spacing on its closed side.
ONE_SIDED_MARGIN = 0.01


def design_bounds(box, weights, paint_max_disp):
    """Lower/upper displacement per design variable of one box.

    Starts unbounded, then narrows with the box's maxDisplacement, the paint
    (weight * paint_max_disp, when weights is not None) and the regions; the
    strictest limit wins. All of these are lengths; for a cylindrical box's
    theta they are arc lengths at the control point's radius. Returns
    (lower, upper, counts) as absolute design-variable values: x y z per
    control point (cylindrical: R theta z).
    """
    b = box["model"]
    nu, nv, nw = box["n"]
    spacing = boxmodel.design_spacing(box)
    unbounded = 1e3 * max(spacing) * max(box["n"])
    eps = [ONE_SIDED_MARGIN * spacing[a] for a in range(3)]
    lower, upper = [], []
    counts = {"fixed": 0, "one-sided": 0, "bounded": 0, "free": 0}
    for cp in range(nu * nv * nw):
        i, j, k = cp % nu, (cp // nu) % nv, cp // (nu * nv)
        lo, hi = [-unbounded] * 3, [unbounded] * 3
        if b["maxDisplacement"] is not None:
            lo, hi = [-b["maxDisplacement"]] * 3, [b["maxDisplacement"]] * 3
        if weights is not None:
            lim = effective_weight(weights[cp]) * paint_max_disp
            lo, hi = [max(x, -lim) for x in lo], [min(x, lim) for x in hi]
        for r in b["regions"]:
            if not (r["i"][0] <= i <= r["i"][1] and r["j"][0] <= j <= r["j"][1] and r["k"][0] <= k <= r["k"][1]):
                continue
            if r["mode"] == "fixed":
                lo, hi = [0.0] * 3, [0.0] * 3
                continue
            lo = [x if r["lower"][a] is None else max(x, r["lower"][a]) for a, x in enumerate(lo)]
            hi = [x if r["upper"][a] is None else min(x, r["upper"][a]) for a, x in enumerate(hi)]
        x0, factor = boxmodel.design_frame(box, i, j, k)
        lo = [x * f for x, f in zip(lo, factor)]
        hi = [x * f for x, f in zip(hi, factor)]
        for a in range(3):
            if hi[a] - lo[a] <= 1e-12 * unbounded:
                lo[a] = hi[a] = 0.0          # fixed: inactive in paintedConstraint
                counts["fixed"] += 1
            else:
                one_sided = lo[a] >= 0 or hi[a] <= 0
                lo[a], hi[a] = min(lo[a], -eps[a]), max(hi[a], eps[a])
                if one_sided:
                    counts["one-sided"] += 1
                elif hi[a] < unbounded:
                    counts["bounded"] += 1
                else:
                    counts["free"] += 1
            lower.append(x0[a] + lo[a])
            upper.append(x0[a] + hi[a])
    return lower, upper, counts


def compute(boxes, points, allowed, paint_max_disp):
    """Bounds for all boxes: (lower, upper, counts), or None when neither
    paint (allowed, per point of points) nor box limits restrict anything."""
    box_limits = any(b["model"]["maxDisplacement"] is not None or b["model"]["regions"] for b in boxes)
    if allowed is None and not box_limits:
        return None
    lower, upper = [], []
    total = {"fixed": 0, "one-sided": 0, "bounded": 0, "free": 0}
    for box in boxes:
        weights = control_point_weights(box, points, allowed) if allowed is not None else None
        lo, hi, counts = design_bounds(box, weights, paint_max_disp)
        lower += lo
        upper += hi
        for key in total:
            total[key] += counts[key]
    return lower, upper, total


def summary(n_boxes, painted, total):
    return "%d box(es)%s; design variables: %d fixed, %d one-sided, %d bounded, %d free" % (
        n_boxes, ", paint" if painted else "",
        total["fixed"], total["one-sided"], total["bounded"], total["free"])


def bounds_text(lower, upper):
    """Contents of system/paintBounds."""
    fmt = lambda vals: "%d\n(\n%s\n)" % (len(vals), "\n".join("%.9g" % v for v in vals))  # noqa: E731
    return ("// Generated by tools/paint_to_bounds.py from the boxes (maxDisplacement,\n"
           "// regions) and paint.json - do not edit.\n"
           "// Absolute bounds per design variable (x y z per control point, box\n"
           "// by box), fixed for the whole run; src/paintedConstraint clips the\n"
           "// moving non-overlapping bounds to these and leaves zero-width ones out.\n"
           "constraintType   painted;\n"
           "paintLowerBounds %s;\n"
           "paintUpperBounds %s;\n") % (fmt(lower), fmt(upper))


def write_bounds(case, lower, upper):
    with open(os.path.join(case, "system/paintBounds"), "w") as fh:
        fh.write(bounds_text(lower, upper))


def check(case, box, patch, time):
    """Max difference between our and OpenFOAM's parametric coordinates."""
    order, points = patch_points(case, patch)
    path = os.path.join(case, time, "parametricCoordinates" + box["name"])
    txt = body(read_text(path))
    vals = re.findall(r"\((%s) (%s) (%s)\)" % (NUM, NUM, NUM), txt)
    worst = 0.0
    for p, pt in zip(order, points):
        if not inside(box, pt):
            continue
        ref = [float(v) for v in vals[p]]
        worst = max(worst, max(abs(a - b) for a, b in zip(parametric(box, pt), ref)))
    print("max |u - u_OpenFOAM| over %d patch points: %.2e" % (len(points), worst))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("case")
    ap.add_argument("--check", metavar="TIME")
    ap.add_argument("--patch", help="patch for --check")
    args = ap.parse_args()
    case = args.case
    boxes = read_boxes(case)
    if args.check:
        for box in boxes:
            check(case, box, args.patch, args.check)
        return
    target = os.path.join(case, "system/paintBounds")

    allowed, points = None, None
    paint_file = os.path.join(case, "paint.json")
    if os.path.exists(paint_file):
        paint = json.load(open(paint_file))
        a = paint["channels"].get("allowed")
        # Nothing painted as allowed means: paint does not restrict
        if a is not None and max(a) > 0:
            allowed = a
            order, points = patch_points(case, paint["patch"])
            if len(points) != paint["nPoints"]:
                sys.exit("paint.json has %d points, patch %s has %d: paint belongs to another mesh"
                         % (paint["nPoints"], paint["patch"], len(points)))
    paint_max_disp = read_max_displacement(case) if allowed is not None else None
    result = compute(boxes, points, allowed, paint_max_disp)
    if result is None:
        if os.path.exists(target):
            os.remove(target)
        print("%s: no paint and no box limits, optimisation unrestricted" % case)
        return
    lower, upper, total = result
    write_bounds(case, lower, upper)
    print("%s: %s" % (case, summary(len(boxes), allowed is not None, total)))

if __name__ == "__main__":
    main()
