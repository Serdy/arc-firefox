#!/usr/bin/env bash
# Install the arc-firefox chrome layer (autoconfig loader + chrome/arc scripts)
# into one Firefox.app and one profile.
#
#   scripts/install.sh --app /path/Firefox.app --profile /path/profile [--dry-run] [--uninstall]
#
# Files it writes:
#   <app>/Contents/Resources/config.js
#   <app>/Contents/Resources/defaults/pref/config-prefs.js
#   <profile>/chrome/arc/*.uc.js, *.uc.css, *.sys.mjs
#
# A Firefox update replaces the app bundle and removes config.js. Run this script again after an update.
# Quit that Firefox before you install. Changes apply on the next start.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MARKER="arc-firefox loader"
APP=""
PROFILE=""
DRY_RUN=0
UNINSTALL=0

usage() {
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app) APP="${2:-}"; shift 2 ;;
    --profile) PROFILE="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "install.sh: unknown argument: $1" >&2; usage 2 ;;
  esac
done

die() { echo "install.sh: $*" >&2; exit 1; }
run() {
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    echo "+ $*"
    "$@"
  fi
}

[[ -n "$APP" && -n "$PROFILE" ]] || usage 2
APP="${APP%/}"
PROFILE="${PROFILE%/}"
[[ -x "$APP/Contents/MacOS/firefox" ]] || die "not a Firefox.app: $APP"
[[ -d "$PROFILE" ]] || die "profile directory not found: $PROFILE"

RES="$APP/Contents/Resources"
CONFIG="$RES/config.js"
PREFS="$RES/defaults/pref/config-prefs.js"
DEST="$PROFILE/chrome/arc"

if [[ -f "$CONFIG" ]] && ! grep -q "$MARKER" "$CONFIG"; then
  die "$CONFIG exists and is not ours. Remove it yourself first."
fi
if [[ -f "$PREFS" ]] && ! grep -q "arc-firefox" "$PREFS"; then
  die "$PREFS exists and is not ours. Remove it yourself first."
fi
if pgrep -f "$APP/Contents/MacOS/firefox" >/dev/null; then
  echo "install.sh: warning: this Firefox is running. Restart it after the install." >&2
fi

echo "app:     $APP"
echo "profile: $PROFILE"

# config-prefs.js turns on autoconfig and names config.js. When config-prefs.js exists
# without config.js, Firefox does not start ("Failed to read the configuration file").
# So config-prefs.js is installed after config.js and removed before it.
if [[ $UNINSTALL -eq 1 ]]; then
  for f in "$PREFS" "$CONFIG"; do
    if [[ -f "$f" ]]; then run rm "$f"; fi
  done
  for f in "$ROOT"/chrome/arc/*; do
    if [[ -f "$DEST/$(basename "$f")" ]]; then run rm "$DEST/$(basename "$f")"; fi
  done
  if [[ -d "$DEST" ]]; then run rmdir "$DEST" || true; fi
  if [[ $DRY_RUN -eq 1 ]]; then echo "dry run: nothing changed"; else echo "uninstalled"; fi
  exit 0
fi

# Install order: config.js, config-prefs.js, then the profile files.
SOURCES=("$ROOT/autoconfig/config.js" "$ROOT/autoconfig/config-prefs.js")
TARGETS=("$CONFIG" "$PREFS")
for f in "$ROOT"/chrome/arc/*.uc.js "$ROOT"/chrome/arc/*.uc.css "$ROOT"/chrome/arc/*.sys.mjs; do
  if [[ -f "$f" ]]; then
    SOURCES+=("$f")
    TARGETS+=("$DEST/$(basename "$f")")
  fi
done

if [[ $DRY_RUN -eq 1 ]]; then
  for i in "${!TARGETS[@]}"; do echo "[dry-run] install ${SOURCES[$i]} -> ${TARGETS[$i]}"; done
  echo "dry run: nothing changed"
  exit 0
fi

# Each file is copied to a temp name in its target folder, then renamed over the target.
# A rename in one folder is atomic: a target is the old file or the new file, never a part.
# The temp names end in ".new" or ".old". Firefox reads only *.js prefs and the loader only
# *.uc.js / *.uc.css, so Firefox ignores temp files.
TAG=".arc-install.$$"
STAGED=()
BACKUPS=()
COMMITTED=()
CREATED_DIRS=()

cleanup_temp() {
  local f
  for f in ${STAGED[@]+"${STAGED[@]}"} ${BACKUPS[@]+"${BACKUPS[@]}"}; do
    rm -f "$f" 2>/dev/null || true
  done
}

# Put back the old file of each committed target, or remove the target if it is new.
# Reverse order, so config-prefs.js goes before config.js.
rollback() {
  echo "install.sh: install failed, rolling back" >&2
  local i t
  for ((i = ${#COMMITTED[@]} - 1; i >= 0; i--)); do
    t="${TARGETS[${COMMITTED[$i]}]}"
    if [[ -f "$t$TAG.old" ]]; then
      mv -f "$t$TAG.old" "$t" || echo "install.sh: could not restore $t" >&2
    else
      rm -f "$t" || echo "install.sh: could not remove $t" >&2
    fi
  done
  cleanup_temp
  for ((i = ${#CREATED_DIRS[@]} - 1; i >= 0; i--)); do
    rmdir "${CREATED_DIRS[$i]}" 2>/dev/null || true
  done
  if [[ -f "$PREFS" && ! -f "$CONFIG" ]]; then
    rm -f "$PREFS" || echo "install.sh: could not remove $PREFS. Remove it, or Firefox does not start." >&2
  fi
  echo "install.sh: rolled back to the files from before the install" >&2
}

abort() {
  local code="$1"
  trap - ERR INT TERM
  set +e
  rollback
  exit "$code"
}
trap 'abort $?' ERR
trap 'abort 130' INT TERM

for d in "$RES/defaults/pref" "$DEST"; do
  if [[ ! -d "$d" ]]; then
    top="$d"
    while [[ ! -d "$(dirname "$top")" ]]; do top="$(dirname "$top")"; done
    mkdir -p "$d"
    CREATED_DIRS+=("$top")
  fi
done

# 1. Stage the new files and back up the old files. Firefox still sees only the old files.
for i in "${!TARGETS[@]}"; do
  t="${TARGETS[$i]}"
  STAGED+=("$t$TAG.new")
  cp "${SOURCES[$i]}" "$t$TAG.new"
  chmod 0644 "$t$TAG.new"
  cmp -s "${SOURCES[$i]}" "$t$TAG.new"
  if [[ -f "$t" ]]; then
    BACKUPS+=("$t$TAG.old")
    cp -p "$t" "$t$TAG.old"
  fi
done

# 2. Rename the new files over the targets, in install order.
for i in "${!TARGETS[@]}"; do
  t="${TARGETS[$i]}"
  echo "+ install ${SOURCES[$i]} -> $t"
  mv -f "$t$TAG.new" "$t"
  COMMITTED+=("$i")
done

# 3. Verify the installed files.
for i in "${!TARGETS[@]}"; do
  if ! cmp -s "${SOURCES[$i]}" "${TARGETS[$i]}"; then
    echo "install.sh: verify failed: ${TARGETS[$i]}" >&2
    false
  fi
done
grep -q "$MARKER" "$CONFIG"
grep -q "general.config.filename" "$PREFS"

trap - ERR INT TERM
cleanup_temp
echo "installed"
