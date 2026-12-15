#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""Test of scripts/install.sh: a failed install rolls back, and Firefox still starts.

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and the throwaway profile.
A fake `cp` or `mv` in PATH fails for one file. Cases:

1. Fresh install, the copy of config-prefs.js fails: no autoconfig file stays, Firefox starts.
2. Update over an installed old version, the rename of a profile file fails (config.js and
   config-prefs.js are already renamed): the old files come back byte for byte, Firefox starts
   and the loader runs.
3. Normal install: all files match the repo, Firefox starts, the loader runs.
4. --uninstall removes config-prefs.js before config.js.
5. --check: reads only. It shows an installed, an out-of-date, a broken and a missing loader.

No temp file stays after a case.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
APP = ffcli.test_app()
PROFILE = ffcli.PROFILE
INSTALL = ROOT / "scripts" / "install.sh"
RES = APP / "Contents" / "Resources"
CONFIG = RES / "config.js"
PREFS = RES / "defaults" / "pref" / "config-prefs.js"
DEST = PROFILE / "chrome" / "arc"

# Fails when one argument contains $ARC_FAIL_MATCH, else runs the real tool.
SHIM = """#!/bin/sh
for a in "$@"; do
  case "$a" in *"$ARC_FAIL_MATCH"*) echo "shim: simulated failure: {tool} $a" >&2; exit 1 ;; esac
done
exec /bin/{tool} "$@"
"""


def ff(*args: str) -> str:
    return ffcli.run(*args)


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def install(*extra: str, fail_tool: str | None = None, fail_match: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if fail_tool:
        shim_dir = Path(tempfile.mkdtemp(prefix="arc-shim-"))
        shim = shim_dir / fail_tool
        shim.write_text(SHIM.replace("{tool}", fail_tool))
        shim.chmod(0o755)
        env["PATH"] = f"{shim_dir}:{env['PATH']}"
        env["ARC_FAIL_MATCH"] = fail_match
    cmd = [str(INSTALL), "--app", str(APP), "--profile", str(PROFILE), *extra]
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def temp_files() -> list[str]:
    dirs = [RES, PREFS.parent, DEST]
    return [str(p) for d in dirs if d.is_dir() for p in d.iterdir() if ".arc-install." in p.name]


def firefox_starts() -> object:
    """Start the copy, return window.arcLoaderFiles (None without the loader), stop."""
    ff("stop")
    ff("start", "--headless")
    try:
        return json.loads(ff("eval-chrome", "window.arcLoaderFiles ?? null"))
    finally:
        ff("stop")


def snapshot(paths: dict[Path, Path]) -> dict[Path, tuple[int, bytes]]:
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in paths if p.exists()}


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    PROFILE.mkdir(exist_ok=True)
    ff("stop")
    install("--uninstall")
    check(not CONFIG.exists() and not PREFS.exists(), "start state: no autoconfig files")

    print("-- 1. fresh install, copy of config-prefs.js fails")
    res = install(fail_tool="cp", fail_match="config-prefs.js.arc-install")
    check(res.returncode != 0, f"install fails (exit {res.returncode})")
    check("rolled back" in res.stderr, "install reports the rollback")
    check(not CONFIG.exists(), "config.js is not installed")
    check(not PREFS.exists(), "config-prefs.js is not installed")
    check(not temp_files(), "no temp files stay")
    check(firefox_starts() is None, "Firefox starts (no loader)")

    print("-- 2. update over an old version, rename of a profile file fails")
    res = install()
    check(res.returncode == 0, "install of the 'old' version")
    old = {p: p.read_bytes() + b"\n// old version\n" for p in (CONFIG, PREFS)}
    for p, data in old.items():
        p.write_bytes(data)
    res = install(fail_tool="mv", fail_match="floating-urlbar.uc.js.arc-install")
    check(res.returncode != 0, f"install fails (exit {res.returncode})")
    renamed = "+ install" in res.stdout and "config-prefs.js" in res.stdout
    check(renamed, "config files were renamed before the failure")
    check(all(p.read_bytes() == data for p, data in old.items()), "old config files are back")
    check(not temp_files(), "no temp files stay")
    loaded = firefox_starts()
    ok = isinstance(loaded, list) and "floating-urlbar.uc.js" in loaded
    check(ok, f"Firefox starts, loader runs: {loaded}")

    print("-- 3. normal install")
    res = install()
    check(res.returncode == 0, "install succeeds")
    sources = {CONFIG: ROOT / "autoconfig" / "config.js", PREFS: ROOT / "autoconfig" / "config-prefs.js"}
    sources |= {DEST / f.name: f for f in (ROOT / "chrome" / "arc").iterdir() if f.is_file()}
    check(all(t.read_bytes() == s.read_bytes() for t, s in sources.items()), "installed files match the repo")
    check(not temp_files(), "no temp files stay")
    order = [line for line in res.stdout.splitlines() if line.startswith("+ install")]
    check("config.js" in order[0] and "config-prefs.js" in order[1], "config.js goes before config-prefs.js")
    loaded = firefox_starts()
    check(isinstance(loaded, list) and len(loaded) >= 2, f"Firefox starts, loader runs: {loaded}")

    print("-- 4. uninstall order")
    res = install("--uninstall", "--dry-run")
    rms = [line for line in res.stdout.splitlines() if " rm " in line]
    check("config-prefs.js" in rms[0] and rms[1].endswith("config.js"), "config-prefs.js is removed first")

    print("-- 5. --check")
    before = snapshot(sources)
    arc = ROOT / "chrome" / "arc"
    scripts = len([*arc.glob("*.uc.js"), *arc.glob("*.uc.css"), *arc.glob("*.sys.mjs")])
    res = install("--check")
    check(res.returncode == 0 and "loader:  installed" in res.stdout, "installed: exit 0, loader installed")
    check(f"{scripts} of {scripts} installed, 0 out of date" in res.stdout, "all scripts installed")
    check(snapshot(sources) == before, "--check changes no file")
    script = DEST / "floating-urlbar.uc.js"
    script.write_bytes(script.read_bytes() + b"\n// old\n")
    res = install("--check")
    check(res.returncode == 1 and "out of date: floating-urlbar.uc.js" in res.stdout, "an old script: exit 1")
    config = CONFIG.read_bytes()
    CONFIG.unlink()
    res = install("--check")
    broken = res.returncode == 1 and "Firefox does not start" in res.stdout
    check(broken, "config-prefs.js without config.js: broken")
    CONFIG.write_bytes(config)
    install("--uninstall")
    res = install("--check")
    check(res.returncode == 1 and "loader:  missing" in res.stdout, "uninstalled: exit 1, loader missing")
    check("scripts: 0 of" in res.stdout, "uninstalled: no scripts")

    print("PASS")


if __name__ == "__main__":
    main()
