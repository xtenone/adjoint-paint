#!/usr/bin/env python3
"""Morphing boxes (volumetric B-splines) of a case: model, I/O, generator.

The boxes of a case live in cases/<case>/boxes.json (written by the viewer's
box editor). Without that file they are read from the case's
constant/dynamicMeshDict, so existing cases need no extra file.

Box model (one entry of "boxes"):

    name                   word, the box dictionary name in dynamicMeshDict
    type                   "cartesian"
    definition             "axisAligned"
    lower, upper           [x, y, z] of the corner control points
    nCPs                   [nU, nV, nW] control points per direction
    degree                 [pU, pV, pW] B-spline degree per direction
    confineMovement        [u, v, w]: true fixes that direction for all points
    confineBoundaryControlPoints   true fixes the outer layer on every face
    confineSlices          {"uMin": n, "uMax": n, "vMin": ..., "wMax": n}:
                           n control-point slices from that face fixed in
                           all directions
    maxDisplacement        null, or how far (case length units) any control
                           point of the box may move per direction
    regions                list of {"i": [a, b], "j": [a, b], "k": [a, b],
                           "mode": "fixed" | "bounded",
                           "lower": [dx, dy, dz], "upper": [dx, dy, dz]}:
                           control points with a <= index <= b; "bounded"
                           limits the displacement from the initial position
                           per direction (lower <= 0 <= upper, null = no
                           limit), so lower 0 means: only in + direction

The OpenFOAM settings above (confine*) make control points inactive; box
maxDisplacement, paint and regions become bounds (tools/paint_to_bounds.py),
where the strictest limit wins.

Design variables (and so bounds) are ordered box by box, in this order,
x y z per control point, control points i fastest, then j, then k.

Usage: boxes.py <case dir> [--write]
       prints the boxes; --write regenerates constant/dynamicMeshDict
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import foamdict  # noqa: E402

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
FACES = ("uMin", "uMax", "vMin", "vMax", "wMin", "wMax")
SLICE_KEYS = {f: "confine%s%sCPs" % (f[0].upper(), f[1:]) for f in FACES}  # uMin -> confineUMinCPs


def default_box(name, lower, upper, n=(8, 8, 8)):
    return {
        "name": name, "type": "cartesian", "definition": "axisAligned",
        "lower": list(lower), "upper": list(upper),
        "nCPs": list(n), "degree": [3, 3, 3],
        "confineMovement": [False, False, False],
        "confineBoundaryControlPoints": True,
        "confineSlices": {f: 0 for f in FACES},
        "maxDisplacement": None, "regions": [],
    }


def _validate_region(name, r, n):
    if not isinstance(r, dict):
        raise ValueError("%s: a region must be an object" % name)
    out = {}
    for a, key in enumerate("ijk"):
        rng = r.get(key)
        if not (isinstance(rng, list) and len(rng) == 2 and all(isinstance(x, int) for x in rng)
                and 0 <= rng[0] <= rng[1] <= n[a] - 1):
            raise ValueError("%s: region %s range must be [first, last] within 0..%d" % (name, key, n[a] - 1))
        out[key] = list(rng)
    mode = r.get("mode")
    if mode not in ("fixed", "bounded"):
        raise ValueError("%s: region mode must be fixed or bounded" % name)
    out["mode"] = mode
    for key, sign in (("lower", -1), ("upper", 1)):
        v = r.get(key, [None] * 3) if mode == "bounded" else [None] * 3
        if not (isinstance(v, list) and len(v) == 3):
            raise ValueError("%s: region %s must have three entries" % (name, key))
        for x in v:
            if x is not None and not (_num(x) and sign * x >= 0):
                raise ValueError("%s: region %s must be %s 0 or empty" % (name, key, "<=" if sign < 0 else ">="))
        out[key] = [None if x is None else float(x) for x in v]
    return out


def validate(model):
    """Return a clean model or raise ValueError with a readable message."""
    if not isinstance(model, dict) or not isinstance(model.get("boxes"), list):
        raise ValueError("expected {\"boxes\": [...]}")
    boxes, names = [], set()
    if not 1 <= len(model["boxes"]) <= 20:
        raise ValueError("between 1 and 20 boxes")
    for b in model["boxes"]:
        name = b.get("name")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise ValueError("box name must be a word (letters, digits, _)")
        if name in names:
            raise ValueError("box name %s used twice" % name)
        names.add(name)
        if b.get("type", "cartesian") != "cartesian" or b.get("definition", "axisAligned") != "axisAligned":
            raise ValueError("%s: only cartesian axisAligned boxes for now" % name)
        lo, hi = b.get("lower"), b.get("upper")
        for v in (lo, hi):
            if not (isinstance(v, list) and len(v) == 3 and all(_num(x) for x in v)):
                raise ValueError("%s: lower/upper must be three numbers" % name)
        if not all(hi[a] > lo[a] for a in range(3)):
            raise ValueError("%s: upper must be above lower in x, y and z" % name)
        n, deg = b.get("nCPs"), b.get("degree", [3, 3, 3])
        if not (isinstance(n, list) and len(n) == 3 and all(isinstance(x, int) and 2 <= x <= 60 for x in n)):
            raise ValueError("%s: nCPs must be three integers from 2 to 60" % name)
        if not (isinstance(deg, list) and len(deg) == 3 and all(isinstance(x, int) and 1 <= x <= 5 for x in deg)):
            raise ValueError("%s: degree must be three integers from 1 to 5" % name)
        if any(deg[a] > n[a] - 1 for a in range(3)):
            raise ValueError("%s: degree can be at most nCPs - 1 in each direction" % name)
        cm = b.get("confineMovement", [False] * 3)
        if not (isinstance(cm, list) and len(cm) == 3 and all(isinstance(x, bool) for x in cm)):
            raise ValueError("%s: confineMovement must be three booleans" % name)
        cbc = b.get("confineBoundaryControlPoints", True)
        if not isinstance(cbc, bool):
            raise ValueError("%s: confineBoundaryControlPoints must be a boolean" % name)
        sl = {f: 0 for f in FACES}
        sl.update(b.get("confineSlices") or {})
        for f in FACES:
            dirn = "uvw".index(f[0])
            if not (isinstance(sl[f], int) and 0 <= sl[f] <= n[dirn] // 2):
                raise ValueError("%s: confineSlices %s must be 0 to half of nCPs" % (name, f))
        md = b.get("maxDisplacement")
        if md is not None and not (_num(md) and md > 0):
            raise ValueError("%s: maxDisplacement must be empty or above 0" % name)
        regions = b.get("regions") or []
        if not (isinstance(regions, list) and len(regions) <= 50):
            raise ValueError("%s: at most 50 regions" % name)
        boxes.append({
            "name": name, "type": "cartesian", "definition": "axisAligned",
            "lower": [float(x) for x in lo], "upper": [float(x) for x in hi],
            "nCPs": n, "degree": deg, "confineMovement": cm,
            "confineBoundaryControlPoints": cbc,
            "confineSlices": {f: sl[f] for f in FACES},
            "maxDisplacement": None if md is None else float(md),
            "regions": [_validate_region(name, r, n) for r in regions],
        })
    return {"boxes": boxes}


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _bool(v):
    return v in (True, "true", "on", "yes", 1)


def from_dynamic_mesh_dict(path):
    """Model from an existing dynamicMeshDict (cartesian axisAligned boxes)."""
    d = foamdict.parse_file(path)
    coeffs = d.get("volumetricBSplinesMotionSolverCoeffs")
    if not isinstance(coeffs, dict):
        raise ValueError("%s has no volumetricBSplinesMotionSolverCoeffs" % path)
    boxes = []
    for name, b in coeffs.items():
        if not isinstance(b, dict):
            continue
        if b.get("type") != "cartesian" or b.get("controlPointsDefinition") != "axisAligned":
            raise ValueError("box %s: only cartesian axisAligned boxes are supported" % name)
        slices = {}
        for f, key in SLICE_KEYS.items():
            layers = b.get(key, [])
            # each layer is a (x y z) bool vector; only fully fixed layers are modelled
            if any(not all(_bool(v) for v in layer) for layer in layers):
                raise ValueError("box %s: %s with partly free layers is not supported" % (name, key))
            slices[f] = len(layers)
        boxes.append({
            "name": name, "type": "cartesian", "definition": "axisAligned",
            "lower": [float(x) for x in b["lowerCpBounds"]],
            "upper": [float(x) for x in b["upperCpBounds"]],
            "nCPs": [int(b["nCPs" + c]) for c in "UVW"],
            "degree": [int(b["degree" + c]) for c in "UVW"],
            "confineMovement": [_bool(b.get("confine%sMovement" % c, False)) for c in "UVW"],
            "confineBoundaryControlPoints": _bool(b.get("confineBoundaryControlPoints", True)),
            "confineSlices": slices,
        })
    return validate({"boxes": boxes})


def load(case):
    path = os.path.join(case, "boxes.json")
    if os.path.exists(path):
        with open(path) as fh:
            return validate(json.load(fh))
    return from_dynamic_mesh_dict(os.path.join(case, "constant/dynamicMeshDict"))


def _fmt(x):
    return "%.9g" % x


def to_dynamic_mesh_dict(model):
    """Full constant/dynamicMeshDict text for the model."""
    model = validate(model)
    out = ["""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      dynamicMeshDict;
}
// Generated by tools/boxes.py from boxes.json - edit the boxes in the viewer
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

solver volumetricBSplinesMotionSolver;

volumetricBSplinesMotionSolverCoeffs
{
"""]
    tf = lambda v: "true" if v else "false"  # noqa: E731
    for b in model["boxes"]:
        lines = [
            "type    cartesian;",
            *("nCPs%s   %d;" % (c, b["nCPs"][a]) for a, c in enumerate("UVW")),
            *("degree%s %d;" % (c, b["degree"][a]) for a, c in enumerate("UVW")),
            "",
            "controlPointsDefinition axisAligned;",
            "lowerCpBounds           (%s);" % " ".join(_fmt(x) for x in b["lower"]),
            "upperCpBounds           (%s);" % " ".join(_fmt(x) for x in b["upper"]),
            "",
            *("confine%sMovement %s;" % (c, tf(b["confineMovement"][a])) for a, c in enumerate("UVW")),
            "confineBoundaryControlPoints %s;" % tf(b["confineBoundaryControlPoints"]),
        ]
        for f in FACES:
            if b["confineSlices"][f]:
                lines.append("%s ( %s );" % (SLICE_KEYS[f], " ".join(["(true true true)"] * b["confineSlices"][f])))
        out.append("    %s\n    {\n%s\n    }\n" % (b["name"], "\n".join(("        " + l) if l else "" for l in lines)))
    out.append("}\n")
    return "".join(out)


def knots(n_cps, degree):
    """Clamped uniform knot vector, as OpenFOAM's NURBSbasis."""
    inner = n_cps - degree - 1
    return [0.0] * (degree + 1) + [(k + 1) / (inner + 1) for k in range(inner)] + [1.0] * (degree + 1)


def lattice(b):
    """Box as used by the mapping code: axes (CP coordinates per direction) and knots."""
    n, lo, hi = b["nCPs"], b["lower"], b["upper"]
    return {
        "name": b["name"], "n": n, "degree": b["degree"], "model": b,
        "axes": [[lo[a] + (hi[a] - lo[a]) * i / (n[a] - 1) for i in range(n[a])] for a in range(3)],
        "knots": [knots(n[a], b["degree"][a]) for a in range(3)],
    }


def main():
    case = sys.argv[1]
    model = load(case)
    if "--write" in sys.argv[2:]:
        with open(os.path.join(case, "constant/dynamicMeshDict"), "w") as fh:
            fh.write(to_dynamic_mesh_dict(model))
        print("%s: wrote constant/dynamicMeshDict (%d boxes)" % (case, len(model["boxes"])))
    else:
        print(json.dumps(model, indent=1))


if __name__ == "__main__":
    main()
