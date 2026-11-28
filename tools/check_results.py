#!/usr/bin/env python3
"""Compare a run's objective per cycle with the reference results.

Reference values (tools/reference_results.json) come from runs with
OpenFOAM v2512. The first cycle is a plain flow solution on the initial
shape and should match closely; later cycles may drift a little between
machines, as small round-off differences are carried through the
optimisation.

Usage: check_results.py [case ...]      (default: every case with a reference)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from export_surface import log_values  # noqa: E402

FIRST_CYCLE_TOL = 1e-4   # relative
LATER_CYCLE_TOL = 5e-3   # relative


def check(case, ref):
    log = os.path.join("cases", case, "log.adjointOptimisationFoam")
    if not os.path.exists(log):
        print("%s: not run yet" % case)
        return None
    name = ref["objective"]
    mine = [c[name] for c in log_values(os.path.join("cases", case), [name]) if name in c]
    ok = True
    print("%s (%s)" % (case, name))
    print("  cycle  this run          reference         difference")
    for i, r in enumerate(ref["values"]):
        if i >= len(mine):
            print("  %5d  %-16s  %-16.9g  -" % (i + 1, "missing", r))
            ok = False
            continue
        rel = abs(mine[i] - r) / abs(r)
        tol = FIRST_CYCLE_TOL if i == 0 else LATER_CYCLE_TOL
        flag = "" if rel <= tol else "  <-- above %.2g %%" % (tol * 100)
        ok &= rel <= tol
        print("  %5d  %-16.9g  %-16.9g  %.2e%s" % (i + 1, mine[i], r, rel, flag))
    print("  %s\n" % ("PASS" if ok else "FAIL"))
    return ok


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(os.path.join(here, ".."))
    refs = json.load(open(os.path.join(here, "reference_results.json")))["cases"]
    cases = sys.argv[1:] or list(refs)
    results = [check(c, refs[c]) for c in cases if c in refs]
    for c in cases:
        if c not in refs:
            print("%s: no reference" % c)
    if any(r is False for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
