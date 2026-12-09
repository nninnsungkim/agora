#!/bin/sh
set -eu
resources="$(cd "$(dirname "$0")/../Resources" && pwd)"
logs="$HOME/Library/Logs/Agora Rehearsal"
mkdir -p "$logs"
exec "$resources/runtime/bin/python3.14" -I -B "$resources/launcher.py" "$@" >> "$logs/launcher.log" 2>&1
