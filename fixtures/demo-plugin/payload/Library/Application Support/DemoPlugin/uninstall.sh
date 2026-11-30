#!/bin/sh
# Demo Plugin uninstaller.
#   --dry-run     only list what would be removed
#   --root <dir>  remove from another root folder instead of / (used by the tests' sandbox)
# Seeded defect: the user preference file written by the installer is never removed.
root=""
dry=0
while [ $# -gt 0 ]; do
  case "$1" in
    --root) root="$2"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 64 ;;
  esac
done
removed=0
for p in "$root/Library/Audio/Plug-Ins/VST3/DemoPlugin.vst3" "$root/Library/Application Support/DemoPlugin"; do
  if [ -e "$p" ] || [ -L "$p" ]; then
    removed=1
    if [ "$dry" -eq 1 ]; then
      echo "would remove $p"
    else
      rm -rf "$p" && echo "removed $p"
    fi
  fi
done
[ "$removed" -eq 0 ] && echo "Nothing to remove"
exit 0
