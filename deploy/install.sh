#!/bin/sh
# Install the viewer server as a podman Quadlet user service.
# Usage: deploy/install.sh [port] [export root]
#   port         default 8500
#   export root  directory with OpenFOAM cases that STL-project exports may
#                be written into (optional)
set -e
PORT=${1:-8500}
EXPORT_ROOT=${2:-}
REPO=$(cd "$(dirname "$0")/.." && pwd)
DEST="$HOME/.config/containers/systemd"
mkdir -p "$DEST"
sed -e "s|@REPO@|$REPO|g" -e "s|@PORT@|$PORT|g" \
    "$REPO/deploy/adjoint-paint-viewer.container.in" > "$DEST/adjoint-paint-viewer.container"
if [ -n "$EXPORT_ROOT" ]; then
    EXPORT_ROOT=$(cd "$EXPORT_ROOT" && pwd)
    sed -i -e "s|^Exec=\(.*\)|Exec=\1 --export-root /export|" \
        -e "s|^Volume=\(.*\)|Volume=\1\nVolume=$EXPORT_ROOT:/export:z|" \
        "$DEST/adjoint-paint-viewer.container"
fi
"$REPO/tools/export_all.sh"
systemctl --user daemon-reload
systemctl --user restart adjoint-paint-viewer.service
echo "viewer on port $PORT"
