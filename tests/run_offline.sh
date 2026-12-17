#!/bin/sh
# The OS also restricts native dependencies and child processes.
set -eu
cd "$(dirname "$0")/.."
python_bin="${PYTHON:-$(command -v python)}"
case "$(uname -s)" in
  Darwin)
    exec sandbox-exec -p '(version 1) (allow default) (deny network-outbound)
      (allow network-outbound (remote ip "localhost:*"))' "$python_bin" -m pytest "$@"
    ;;
  Linux)
    exec unshare --user --map-root-user --net sh -ec '
      ip link set lo up
      exec "$@"
    ' sh "$python_bin" -m pytest "$@"
    ;;
  *)
    echo "Brak systemowej izolacji sieci na tej platformie" >&2
    exit 1
    ;;
esac
