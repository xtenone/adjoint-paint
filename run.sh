#!/bin/sh
# Run a case with OpenFOAM v2512 (ESI).
# Usage: ./run.sh cases/<case>
#
# Uses an OpenFOAM installation that is already sourced in this shell
# (WM_PROJECT_DIR set), else the official container through podman or docker.
# Force a choice with ENGINE=native|podman|docker; IMAGE=... picks another
# container image (e.g. a newer OpenFOAM).
#
# Cases with an Allrun.pre (mesh generation) get their paint turned into
# control-point bounds between Allrun.pre and Allrun; that step runs on the
# host because the OpenFOAM image has no Python.
set -e
cd "$(dirname "$0")"
IMAGE=${IMAGE:-docker.io/opencfd/openfoam-default:2512}
NAME=$(basename "${1:?usage: ./run.sh cases/<case>}")
if [ -z "$ENGINE" ]; then
    if [ -n "$WM_PROJECT_DIR" ]; then
        ENGINE=native
    elif command -v podman >/dev/null 2>&1; then
        ENGINE=podman
    else
        ENGINE=docker
    fi
fi
if [ "$ENGINE" = native ]; then
    [ -n "$WM_PROJECT_DIR" ] || { echo "run.sh: ENGINE=native but no OpenFOAM sourced" >&2; exit 1; }
    case "$WM_PROJECT_VERSION" in
        *2512*|*2606*) ;;
        *) echo "run.sh: warning: OpenFOAM $WM_PROJECT_VERSION, the cases are tested with v2512 and v2606" >&2 ;;
    esac
    echo "run.sh: native OpenFOAM $WM_PROJECT_VERSION"
else
    echo "run.sh: $ENGINE, $IMAGE"
fi

# Cases decompose into 6 processes; oversubscribe so machines with fewer
# cores still run (slower)
export OMPI_MCA_rmaps_base_oversubscribe=1
foam() {
    if [ "$ENGINE" = native ]; then
        (cd "cases/$NAME" && bash -c "$1")
    else
        # cases/ and src/ keep their relative layout (/cases, /src)
        $ENGINE run --rm \
            -e OMPI_ALLOW_RUN_AS_ROOT=1 -e OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
            -e OMPI_MCA_rmaps_base_oversubscribe=1 \
            -v "$PWD/cases:/cases:Z" -v "$PWD/src:/src:Z" "$IMAGE" \
            bash -lc "cd /cases/$NAME && $1"
    fi
}
# Boxes edited in the viewer (boxes.json) are the source of the morphing boxes
if [ -f "cases/$NAME/boxes.json" ]; then
    python3 tools/boxes.py "cases/$NAME" --write
fi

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
