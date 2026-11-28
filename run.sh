#!/bin/sh
# Run a case inside the OpenFOAM (ESI) container.
# Usage: ./run.sh cases/<case>
#
# Cases with an Allrun.pre (mesh generation) get their paint turned into
# control-point bounds between Allrun.pre and Allrun; that step runs on the
# host because the OpenFOAM image has no Python.
set -e
cd "$(dirname "$0")"
IMAGE=docker.io/opencfd/openfoam-default:2512
NAME=$(basename "${1:?usage: ./run.sh cases/<case>}")
# Container engine: podman if present, else docker (override with ENGINE=...)
ENGINE=${ENGINE:-$(command -v podman >/dev/null 2>&1 && echo podman || echo docker)}
foam() {
    # Cases decompose into 6 processes; oversubscribe so machines with fewer
    # cores still run (slower)
    $ENGINE run --rm \
        -e OMPI_ALLOW_RUN_AS_ROOT=1 -e OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
        -e OMPI_MCA_rmaps_base_oversubscribe=1 \
        -v "$PWD/cases:/cases:Z" -v "$PWD/src:/src:Z" "$IMAGE" \
        bash -lc "cd /cases/$NAME && $1"
}
if [ -x "cases/$NAME/Allrun.pre" ]; then
    foam "./Allclean && ./Allrun.pre"
    python3 tools/paint_to_bounds.py "cases/$NAME"
    foam "./Allrun"
else
    foam "./Allclean && ./Allrun"
fi

# OpenFOAM's run functions do not pass on a solver crash; look in the logs.
# ("trapFpe: Floating point exception trapping enabled" is a normal start-up line.)
if grep -lE "FOAM FATAL|Signal: |exited on signal" "cases/$NAME"/log.* 2>/dev/null; then
    echo "run.sh: $NAME failed, see the log file(s) above" >&2
    exit 1
fi
