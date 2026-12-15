#!/usr/bin/env bash
# Install the arc-firefox chrome layer (autoconfig loader + chrome/arc scripts)
# into one Firefox.app and one profile.
#
#   scripts/install.sh [--app /path/Firefox.app] [--profile /path/profile] [--yes] [--dry-run] [--uninstall] [--check]
#
# --app      default: /Applications/Firefox.app
# --profile  default: the default profile of that Firefox, from profiles.ini. The script asks
#            you to confirm it (--yes: no question).
#
# Files it writes:
#   <app>/Contents/Resources/config.js
#   <app>/Contents/Resources/defaults/pref/config-prefs.js
#   <profile>/chrome/arc/*.uc.js, *.uc.css, *.sys.mjs
#
# --check    read only: show if the loader is in the app and the scripts are in the profile.
#            Exit 0 when all files are installed and match this repo, else 1.
#
# An in-app Firefox update keeps these files. A new .dmg install replaces the app and removes them.
# Quit that Firefox before you install. Changes apply on the next start.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MARKER="arc-firefox loader"
APP="/Applications/Firefox.app"
PROFILE=""
YES=0
DRY_RUN=0
UNINSTALL=0
CHECK=0

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app) APP="${2:-}"; shift 2 ;;
    --profile) PROFILE="${2:-}"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --check) CHECK=1; shift ;;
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

FF_DIR="$HOME/Library/Application Support/Firefox"
INI="$FF_DIR/profiles.ini"

# Print the value of KEY in each section whose name matches the glob SECTION, one per line.
ini_values() {
  awk -v want="$1" -v key="$2" '
    { sub(/\r$/, "") }
    /^\[.*\]$/ { sec = substr($0, 2, length($0) - 2); next }
    {
      i = index($0, "=")
      if (i > 0 && substr($0, 1, i - 1) == key && sec ~ want) { print substr($0, i + 1) }
    }' "$INI"
}

# Absolute path of a profile Path value. Relative paths are relative to the Firefox folder.
profile_dir() {
  case "$1" in
    /*) echo "$1" ;;
    *) echo "$FF_DIR/$1" ;;
  esac
}

# The profile that this Firefox app last used, from <profile>/compatibility.ini.
used_by_app() {
  grep -q "^LastAppDir=$APP/" "$1/compatibility.ini" 2>/dev/null
}

find_profile() {
  [[ -f "$INI" ]] || die "no $INI. Start Firefox once, or give --profile."
  local cands=() c d matched=()
  # Each Firefox install has an [Install<hash>] section with its default profile.
  while IFS= read -r c; do
    [[ -n "$c" ]] || continue
    d="$(profile_dir "$c")"
    [[ " ${cands[*]-} " == *" $d "* ]] || cands+=("$d")
  done < <(ini_values '^Install' Default)
  # Old profiles.ini files have no Install section: use the profile with Default=1.
  if [[ ${#cands[@]} -eq 0 ]]; then
    c="$(awk '
      { sub(/\r$/, "") }
      /^\[.*\]$/ { if (def && path != "") { print path; exit } prof = ($0 ~ /^\[Profile/); def = 0; path = ""; next }
      prof && /^Default=1/ { def = 1 }
      prof && /^Path=/ { path = substr($0, 6) }
      END { if (def && path != "") print path }' "$INI" | head -n 1)"
    [[ -n "$c" ]] && cands+=("$(profile_dir "$c")")
  fi
  if [[ ${#cands[@]} -gt 1 ]]; then
    for d in "${cands[@]}"; do
      if used_by_app "$d"; then matched+=("$d"); fi
    done
    if [[ ${#matched[@]} -eq 1 ]]; then
      cands=("${matched[@]}")
    else
      echo "install.sh: $INI has more than one Firefox install. Default profiles:" >&2
      printf '  %s\n' "${cands[@]}" >&2
      die "give the profile with --profile (about:profiles shows the Root Directory)."
    fi
  fi
  [[ ${#cands[@]} -eq 1 ]] || die "no default profile in $INI. Give --profile."
  PROFILE="${cands[0]}"
}

APP="${APP%/}"
[[ -x "$APP/Contents/MacOS/firefox" ]] || die "not a Firefox.app: $APP"
if [[ -z "$PROFILE" ]]; then
  find_profile
  echo "profile from $INI:"
  echo "  $PROFILE"
  if [[ $YES -eq 0 && $CHECK -eq 0 ]]; then
    printf 'Use this profile? [y/N] '
    answer=""
    read -r answer || true
    [[ "$answer" == [yY] || "$answer" == [yY][eE][sS] ]] || die "stopped. Give --profile, or answer y."
  fi
fi
PROFILE="${PROFILE%/}"
[[ -d "$PROFILE" ]] || die "profile directory not found: $PROFILE"

RES="$APP/Contents/Resources"
CONFIG="$RES/config.js"
PREFS="$RES/defaults/pref/config-prefs.js"
DEST="$PROFILE/chrome/arc"

# State of one installed file: ok, missing, other (not ours) or old (differs from this repo).
file_state() {
  local target="$1" source="$2" mark="$3"
  if [[ ! -f "$target" ]]; then echo missing
  elif [[ -n "$mark" ]] && ! grep -q "$mark" "$target"; then echo other
  elif cmp -s "$source" "$target"; then echo ok
  else echo old
  fi
}

if [[ $CHECK -eq 1 ]]; then
  version="$(defaults read "$APP/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo unknown)"
  echo "app:     $APP (Firefox $version)"
  config_state="$(file_state "$CONFIG" "$ROOT/autoconfig/config.js" "$MARKER")"
  prefs_state="$(file_state "$PREFS" "$ROOT/autoconfig/config-prefs.js" "arc-firefox")"
  echo "  config.js:       $config_state"
  echo "  config-prefs.js: $prefs_state"
  if [[ $config_state == ok && $prefs_state == ok ]]; then
    loader="installed"
  elif [[ $config_state == missing && $prefs_state == missing ]]; then
    loader="missing. Run scripts/install.sh."
  elif [[ $config_state == missing ]]; then
    loader="broken: config-prefs.js without config.js, Firefox does not start. Run scripts/install.sh."
  elif [[ $config_state == other || $prefs_state == other ]]; then
    loader="another autoconfig file is installed (not arc-firefox)"
  else
    loader="incomplete or out of date. Run scripts/install.sh."
  fi
  echo "loader:  $loader"
  echo "profile: $PROFILE"
  total=0; present=0; old=0
  for f in "$ROOT"/chrome/arc/*.uc.js "$ROOT"/chrome/arc/*.uc.css "$ROOT"/chrome/arc/*.sys.mjs; do
    [[ -f "$f" ]] || continue
    total=$((total + 1))
    case "$(file_state "$DEST/$(basename "$f")" "$f" "")" in
      ok) present=$((present + 1)) ;;
      old) present=$((present + 1)); old=$((old + 1)); echo "  out of date: $(basename "$f")" ;;
      *) echo "  missing:     $(basename "$f")" ;;
    esac
  done
  echo "scripts: $present of $total installed, $old out of date"
  [[ $loader == installed && $present -eq $total && $old -eq 0 ]]
  exit $?
fi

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
