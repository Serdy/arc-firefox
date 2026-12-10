#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Test of the profile finder in scripts/install.sh (no --profile).

It runs only in a temp HOME with a fake profiles.ini, a fake Firefox.app and fake profiles.
It never reads the real profiles.ini and never starts Firefox. Each case runs with the macOS
system bash (3.2) and with the bash in PATH.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "scripts" / "install.sh"


def check(cond: bool, msg: str, r: subprocess.CompletedProcess | None = None) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        if r:
            print(r.stdout + r.stderr)
        raise SystemExit(1)


class Home:
    """A temp HOME with Firefox's folder layout, and a fake Firefox.app."""

    def __init__(self, bash: str) -> None:
        self.bash = bash
        self.root = Path(tempfile.mkdtemp(prefix="arc-home-"))
        self.ff = self.root / "Library" / "Application Support" / "Firefox"
        self.ff.mkdir(parents=True)
        self.app = self.root / "Apps" / "Firefox.app"
        exe = self.app / "Contents" / "MacOS" / "firefox"
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
        (self.app / "Contents" / "Resources").mkdir()

    def profile(self, rel: str, app_dir: Path | None = None) -> Path:
        d = self.ff / rel
        d.mkdir(parents=True)
        if app_dir:
            browser = f"{app_dir}/Contents/Resources/browser"
            (d / "compatibility.ini").write_text(f"[Compatibility]\nLastAppDir={browser}\n")
        return d

    def ini(self, text: str) -> None:
        (self.ff / "profiles.ini").write_text(text)

    def run(self, *args: str, stdin: str = "", app: Path | None = None) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.root)}
        cmd = [self.bash, str(INSTALL), "--app", str(app or self.app), *args]
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env)

    def done(self) -> None:
        shutil.rmtree(self.root)


ONE_INSTALL = """[Install4F96D1932A9F858E]
Default=Profiles/abc.default-release
Locked=1

[Profile1]
Name=default
IsRelative=1
Path=Profiles/xyz.default
Default=1

[Profile0]
Name=default-release
IsRelative=1
Path=Profiles/abc.default-release

[General]
StartWithLastProfile=1
Version=2
"""


def cases(bash: str) -> None:
    print(f"--- {bash}")

    h = Home(bash)
    try:
        prof = h.profile("Profiles/abc.default-release")
        h.profile("Profiles/xyz.default")
        h.ini(ONE_INSTALL)

        r = h.run("--dry-run", stdin="y\n")
        check(r.returncode == 0, "one install: answer y, dry run exits 0", r)
        check(f"profile: {prof}" in r.stdout, "one install: picks the Install default, not Default=1", r)
        check("Use this profile?" in r.stdout, "one install: asks to confirm", r)
        check(
            "[dry-run] install" in r.stdout and not (prof / "chrome").exists(), "dry run: nothing written", r
        )

        r = h.run("--dry-run", stdin="n\n")
        check(r.returncode == 1 and "stopped" in r.stderr, "answer n: stops with exit 1", r)

        r = h.run("--dry-run", stdin="")
        check(r.returncode == 1 and "stopped" in r.stderr, "no answer (stdin closed): stops", r)

        r = h.run("--yes")
        check(
            r.returncode == 0 and "Use this profile?" not in r.stdout,
            "--yes: no question, install exits 0",
            r,
        )
        check((prof / "chrome" / "arc" / "arc-spaces.uc.js").is_file(), "--yes: profile files installed", r)
        check(
            (h.app / "Contents" / "Resources" / "config.js").is_file(), "--yes: config.js in the fake app", r
        )

        r = h.run("--uninstall", "--yes")
        check(
            r.returncode == 0 and not (prof / "chrome" / "arc").exists(),
            "--uninstall --yes: files removed",
            r,
        )
        check(
            not (h.app / "Contents" / "Resources" / "config.js").exists(), "--uninstall: config.js removed", r
        )

        r = h.run("--dry-run", "--profile", str(h.ff / "Profiles" / "xyz.default"))
        check(r.returncode == 0 and "Use this profile?" not in r.stdout, "--profile: no question", r)
    finally:
        h.done()

    h = Home(bash)
    try:
        other_app = h.root / "Apps" / "Firefox Nightly.app"
        mine = h.profile("Profiles/rel.default-release", h.app)
        h.profile("Profiles/nightly.default-nightly", other_app)
        h.ini(
            "[InstallAAAA]\nDefault=Profiles/nightly.default-nightly\n\n"
            "[InstallBBBB]\nDefault=Profiles/rel.default-release\n\n[General]\nVersion=2\n"
        )
        r = h.run("--dry-run", "--yes")
        check(
            r.returncode == 0 and f"profile: {mine}" in r.stdout,
            "two installs: compatibility.ini picks the app",
            r,
        )

        (mine / "compatibility.ini").unlink()
        r = h.run("--dry-run", "--yes")
        check(
            r.returncode == 1 and "more than one Firefox install" in r.stderr,
            "two installs, no match: stops",
            r,
        )
        check(str(mine) in r.stderr, "two installs, no match: lists the profiles", r)
    finally:
        h.done()

    h = Home(bash)
    try:
        old = h.profile("Profiles/old.default")
        h.ini(
            "[General]\nVersion=2\n\n[Profile0]\nName=default\nIsRelative=1\nPath=Profiles/old.default\nDefault=1\n"
        )
        r = h.run("--dry-run", "--yes")
        check(r.returncode == 0 and f"profile: {old}" in r.stdout, "no Install section: Default=1", r)

        absolute = h.root / "Elsewhere" / "custom"
        absolute.mkdir(parents=True)
        h.ini(f"[Install1234]\nDefault={absolute}\n\n[Profile0]\nName=c\nIsRelative=0\nPath={absolute}\n")
        r = h.run("--dry-run", "--yes")
        check(r.returncode == 0 and f"profile: {absolute}" in r.stdout, "absolute profile path", r)

        (h.ff / "profiles.ini").write_text(ONE_INSTALL.replace("\n", "\r\n"))
        h.profile("Profiles/abc.default-release")
        r = h.run("--dry-run", "--yes")
        check(r.returncode == 0 and "abc.default-release\n" in r.stdout, "CRLF profiles.ini", r)

        (h.ff / "profiles.ini").unlink()
        r = h.run("--dry-run", "--yes")
        check(
            r.returncode == 1 and "no " in r.stderr and "profiles.ini" in r.stderr,
            "no profiles.ini: stops",
            r,
        )
    finally:
        h.done()


def main() -> None:
    bashes = ["/bin/bash"]
    path_bash = shutil.which("bash")
    if path_bash and Path(path_bash).resolve() != Path("/bin/bash").resolve():
        bashes.append(path_bash)
    for b in bashes:
        cases(b)
    print("PASS")


if __name__ == "__main__":
    main()
