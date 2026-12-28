#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Run the end-to-end tests in parallel.

Each worker slot has its own Firefox instance:
- profile .ff-profiles/w<N>/ (FF_PROFILE),
- Firefox.app clone .ff-app/w<N>/Firefox.app (FF_APP; an APFS clone of .ff-app/Firefox.app),
- Marionette port <port-base> + N (FF_MARIONETTE_PORT).
A slot runs one test file at a time. The longest tests start first.
Firefox runs headless: no window, no Dock icon, no focus change. `--visible` shows the windows.
A focus guard fails the run when a test Firefox becomes the frontmost app (headless runs only).

    uv run harness/run_tests.py                 # all tests, 6 slots
    uv run harness/run_tests.py -j 3 spaces folders
    uv run harness/run_tests.py --changed       # tests for the changed files, plus smoke
    uv run harness/run_tests.py --list

Logs: .ff-profiles/logs/<test>.log. Exit code 1 when a test fails.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app_version import app_version, version_warning

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "harness"
APP = ROOT / ".ff-app" / "Firefox.app"
INSTANCES = ROOT / ".ff-profiles"
LOGS = INSTANCES / "logs"
TIMES = INSTANCES / "timings.json"
EXTENSION_SOURCES = ["extension", "package.json", "package-lock.json"]

ESSENTIALS_USERS = [
    "essentials",
    "space_pins",
    "pin_restore",
    "popup_windows",
    "startup_size",
    "peek",
    "split_view",
    "split_drag",
    "space_containers",
    "essentials_containers",
    "space_rules",
]
CHROME_TESTS = [
    "floating_urlbar",
    "floating_urlbar_arc",
    "urlbar_suggest",
    "arc_sidebar",
    "spaces",
    "folders",
    "arc_import",
    "essentials",
    "space_pins",
    "pin_restore",
    "peek",
    "split_view",
    "split_drag",
    "space_containers",
    "essentials_containers",
    "space_rules",
    "tab_dedup",
    "tab_toast",
]


@dataclass
class Test:
    name: str
    file: str
    args: list[str] = field(default_factory=list)
    estimate: float = 60.0  # seconds, until .ff-profiles/timings.json has a measured time
    default: bool = True  # in the full run (no test names, no --changed)


TESTS = {
    t.name: t
    for t in [
        Test("smoke", "smoke_test.py", estimate=10),
        Test("install", "install_test.py", estimate=10),
        Test("install_profile", "install_profile_test.py", estimate=5),
        Test("command_bar", "command_bar_test.py", estimate=30),
        Test("floating_urlbar", "floating_urlbar_test.py", estimate=100),
        Test("floating_urlbar_arc", "floating_urlbar_test.py", ["--arc-layout"], estimate=100),
        Test("urlbar_suggest", "urlbar_suggest_test.py", estimate=40),
        Test("arc_sidebar", "arc_sidebar_test.py", estimate=40),
        Test("spaces", "spaces_test.py", estimate=45),
        Test("folders", "folders_test.py", estimate=80),
        Test("arc_import", "arc_import_test.py", estimate=25),
        Test("essentials", "essentials_test.py", estimate=60),
        Test("space_pins", "space_pins_test.py", estimate=80),
        Test("pin_restore", "pin_restore_test.py", estimate=70),
        Test("popup_windows", "popup_windows_test.py", estimate=15),
        Test("startup_size", "startup_size_test.py", estimate=30),
        Test("peek", "peek_test.py", estimate=90),
        Test("split_view", "split_view_test.py", estimate=60),
        Test("split_drag", "split_drag_test.py", estimate=45),
        Test("space_containers", "space_containers_test.py", estimate=70),
        Test("essentials_containers", "essentials_containers_test.py", estimate=60),
        Test("space_rules", "space_rules_test.py", estimate=90),
        Test("tab_dedup", "tab_dedup_test.py", estimate=15),
        Test("tab_toast", "tab_toast_test.py", estimate=20),
    ]
}

# Changed file (glob) -> tests. A changed file that matches no rule runs all tests.
# All chrome/arc scripts load in each window, so a chrome change also runs the tests that use that feature.
CHANGE_MAP: list[tuple[str, list[str]]] = [
    ("*.md", []),
    ("docs/*", []),
    ("LICENSE", []),
    (".gitignore", []),
    (".claude/*", []),
    ("ruff.toml", []),
    ("test/*", []),
    ("extension/*", ["command_bar"]),
    ("package.json", ["command_bar"]),
    ("package-lock.json", ["command_bar"]),
    ("autoconfig/*", ["install", *CHROME_TESTS]),
    ("scripts/install.sh", ["install", "install_profile", *CHROME_TESTS]),
    (
        "chrome/arc/floating-urlbar.*",
        ["floating_urlbar", "floating_urlbar_arc", "urlbar_suggest", "arc_sidebar", "split_view"],
    ),
    ("chrome/arc/arc-urlbar-tabs.sys.mjs", ["floating_urlbar", "floating_urlbar_arc", "urlbar_suggest"]),
    ("chrome/arc/arc-sidebar.*", ["arc_sidebar", "floating_urlbar_arc", "spaces", *ESSENTIALS_USERS]),
    (
        "chrome/arc/arc-spaces.*",
        ["spaces", "folders", "arc_import", "space_rules", "urlbar_suggest", *ESSENTIALS_USERS],
    ),
    (
        "chrome/arc/arc-space-containers.*",
        ["space_containers", "spaces", "arc_import", "folders", "space_rules", *ESSENTIALS_USERS],
    ),
    (
        "chrome/arc/arc-space-rules.*",
        [
            "space_rules",
            "spaces",
            "space_containers",
            "space_pins",
            "peek",
            "folders",
            "split_view",
            "tab_dedup",
        ],
    ),
    (
        "chrome/arc/arc-tab-dedup.*",
        [
            "tab_dedup",
            "space_rules",
            "spaces",
            "peek",
            "split_view",
            "space_pins",
            "floating_urlbar_arc",
            "tab_toast",
        ],
    ),
    ("chrome/arc/arc-tab-toast.*", ["tab_toast", "tab_dedup", "space_rules"]),
    ("chrome/arc/arc-toast.*", ["tab_toast"]),
    ("chrome/arc/arc-copy-url.*", ["tab_toast"]),
    (
        "chrome/arc/arc-folders.*",
        [
            "folders",
            "arc_import",
            "space_pins",
            "pin_restore",
            "split_view",
            "split_drag",
            "space_containers",
            "space_rules",
        ],
    ),
    ("chrome/arc/arc-pin-*", ["pin_restore", "spaces", "folders", "arc_import", *ESSENTIALS_USERS]),
    ("chrome/arc/arc-live-folders.sys.mjs", ["folders", "space_containers"]),
    ("chrome/arc/arc-import.*", ["arc_import", "essentials_containers"]),
    ("chrome/arc/arc-essentials.*", [*ESSENTIALS_USERS, "arc_import"]),
    ("chrome/arc/arc-space-pins.*", [*ESSENTIALS_USERS, "arc_import", "floating_urlbar_arc"]),
    ("chrome/arc/arc-peek*", ["peek", "split_view", "copy_url", "space_containers", "space_rules"]),
    ("chrome/arc/arc-split-view.*", ["split_view", "split_drag", "peek", "space_pins", "space_containers"]),
    ("harness/ff.py", list(TESTS)),
    ("harness/run_tests.py", ["smoke"]),
    ("harness/hero_demo.py", []),
    ("harness/app_version.py", ["smoke"]),
    ("harness/space_menu.py", ["spaces", "arc_import", "folders", "space_containers", "space_rules"]),
    ("harness/github_mock.py", ["folders", "space_containers"]),
    ("harness/suggest_mock.py", ["floating_urlbar", "floating_urlbar_arc"]),
    ("harness/fixtures/command-probe/*", ["smoke"]),
    ("harness/fixtures/arc/*", ["arc_import"]),
    ("harness/fixtures/slow-window.uc.js", ["pin_restore"]),
    ("harness/essentials_test.py", [*ESSENTIALS_USERS, "space_rules"]),
    (
        "harness/floating_urlbar_test.py",
        ["floating_urlbar", "floating_urlbar_arc", "urlbar_suggest", "space_containers", "space_rules"],
    ),
    ("harness/folders_test.py", ["folders", "space_containers"]),
    ("harness/split_view_test.py", ["split_view", "split_drag"]),
    ("harness/space_rules_test.py", ["space_rules", "tab_dedup"]),
    ("harness/peek_test.py", ["peek", "tab_dedup"]),
    ("harness/space_containers_test.py", ["space_containers", "essentials_containers"]),
    *[
        (f"harness/{t.file}", [t.name])
        for t in TESTS.values()
        if t.file
        not in (
            "floating_urlbar_test.py",
            "split_view_test.py",
            "folders_test.py",
            "space_containers_test.py",
            "space_rules_test.py",
            "peek_test.py",
        )
    ],
]


def git(*args: str) -> list[str]:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return [line for line in res.stdout.splitlines() if line] if res.returncode == 0 else []


def changed_files(base: str) -> list[str]:
    merge_base = git("merge-base", base, "HEAD")
    files = set(git("diff", "--name-only", merge_base[0])) if merge_base else set()
    files |= set(git("diff", "--name-only", "HEAD"))
    files |= set(git("ls-files", "--others", "--exclude-standard"))
    return sorted(files)


def tests_for(files: list[str]) -> tuple[list[str], list[str]]:
    """Return (tests, reasons). Smoke always runs."""
    selected = {"smoke"}
    reasons = []
    for f in files:
        rule = next((r for r in CHANGE_MAP if fnmatch.fnmatch(f, r[0])), None)
        if rule is None:
            reasons.append(f"{f}: no rule, all tests")
            selected |= set(TESTS)
        elif rule[1]:
            reasons.append(f"{f}: {', '.join(rule[1])}")
            selected |= set(rule[1])
    return [t for t in TESTS if t in selected and TESTS[t].default], reasons


def port_free(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) != 0


def free_ports(base: int, count: int) -> list[int]:
    ports, port = [], base
    while len(ports) < count:
        if port_free(port):
            ports.append(port)
        port += 1
    return ports


def app_clone(slot: int) -> Path:
    """An APFS clone of .ff-app/Firefox.app for one slot. A clone costs no disk space and takes < 1 s.

    install-chrome writes config.js into the app, and install_test.py removes it again.
    Each slot has its own app, so the tests do not change each other's app.
    """
    clone = ROOT / ".ff-app" / f"w{slot}" / "Firefox.app"
    stamp = clone.parent / "source-mtime"
    source = str((APP / "Contents" / "MacOS" / "firefox").stat().st_mtime)
    if clone.exists() and stamp.exists() and stamp.read_text() == source:
        return clone
    subprocess.run(["rm", "-rf", str(clone)], check=True)
    clone.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-cR", str(APP), str(clone)], check=True)
    stamp.write_text(source)
    return clone


def build_extension() -> None:
    xpis = sorted((ROOT / "dist").glob("arc-command-bar-*.xpi"))
    paths = [p for s in EXTENSION_SOURCES for p in [ROOT / s, *(ROOT / s).rglob("*")] if p.exists()]
    newest_source = max((p.stat().st_mtime for p in paths), default=0)
    if xpis and xpis[-1].stat().st_mtime >= newest_source:
        return
    print("build: npm run build", flush=True)
    if not (ROOT / "node_modules").exists():
        subprocess.run(["npm", "install", "--silent"], cwd=ROOT, check=True)
    subprocess.run(["npm", "run", "build", "--silent"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)


def load_times() -> dict[str, float]:
    try:
        return json.loads(TIMES.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


@dataclass
class Result:
    test: Test
    slot: int
    ok: bool
    seconds: float
    log: Path


class Runner:
    def __init__(self, tests: list[Test], jobs: int, ports: list[int], visible: bool) -> None:
        self.visible = visible
        times = load_times()
        self.queue = sorted(tests, key=lambda t: -times.get(t.name, t.estimate))
        self.jobs = jobs
        self.ports = ports
        self.lock = threading.Lock()
        self.results: list[Result] = []
        self.procs: dict[int, subprocess.Popen] = {}
        self.stopping = False

    def env(self, slot: int) -> dict[str, str]:
        return {
            **os.environ,
            "FF_PROFILE": str(INSTANCES / f"w{slot}"),
            "FF_APP": str(app_clone(slot)),
            "FF_MARIONETTE_PORT": str(self.ports[slot]),
            "PYTHONUNBUFFERED": "1",
            "FF_VISIBLE": "1" if self.visible else "0",
        }

    def stop_firefox(self, env: dict[str, str]) -> None:
        subprocess.run(["uv", "run", "-q", str(HARNESS / "ff.py"), "stop"], env=env, capture_output=True)

    def worker(self, slot: int) -> None:
        env = self.env(slot)
        while True:
            with self.lock:
                if self.stopping or not self.queue:
                    return
                test = self.queue.pop(0)
            log = LOGS / f"{test.name}.log"
            start = time.monotonic()
            with open(log, "w") as out:
                proc = subprocess.Popen(
                    ["uv", "run", "-q", str(HARNESS / test.file), *test.args],
                    cwd=ROOT,
                    env=env,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                self.procs[slot] = proc
                code = proc.wait()
            seconds = time.monotonic() - start
            # A failed test can leave its Firefox open.
            self.stop_firefox(env)
            result = Result(test, slot, code == 0, seconds, log)
            with self.lock:
                self.results.append(result)
                status = "PASS" if result.ok else "FAIL"
                print(f"{status}  {test.name:<20} {seconds:6.1f}s  (slot {slot})", flush=True)

    def run(self) -> list[Result]:
        threads = [threading.Thread(target=self.worker, args=(i,), daemon=True) for i in range(self.jobs)]
        for t in threads:
            t.start()
        try:
            for t in threads:
                while t.is_alive():
                    t.join(0.5)
        except KeyboardInterrupt:
            self.stopping = True
            print("\ninterrupted: stopping the tests", flush=True)
            for slot, proc in self.procs.items():
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                self.stop_firefox(self.env(slot))
            raise
        return self.results


def lsappinfo(target: str) -> str:
    res = subprocess.run(["lsappinfo", "info", target], capture_output=True, text=True)
    return res.stdout


class FocusGuard:
    """Check that no test Firefox takes the focus from the user (headless runs).

    A thread polls the frontmost app every 0.1 s. It also reads the LaunchServices type of each
    test Firefox: a headless Firefox is "BackgroundOnly" (no Dock icon, it cannot become active).
    A test Firefox is a firefox binary inside this repo's .ff-app/.
    """

    INTERVAL = 0.1

    def __init__(self) -> None:
        self.app_root = str(ROOT / ".ff-app") + "/"
        self.violations: list[str] = []
        self.types: dict[int, str] = {}
        self.samples = 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def test_firefox_pids(self) -> list[int]:
        pattern = f"^{re.escape(self.app_root)}.*/Contents/MacOS/firefox "
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout
        return [int(x) for x in out.split()]

    def front_pid(self) -> int | None:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
        m = re.search(r"pid = (\d+)", lsappinfo(asn)) if asn else None
        return int(m.group(1)) if m else None

    def check(self) -> None:
        pids = self.test_firefox_pids()
        for pid in pids:
            if pid in self.types:
                continue
            # Firefox checks in with LaunchServices as "Foreground" (Info.plist default). A headless Firefox
            # changes to "BackgroundOnly" ~50 ms later. It can connect to the window server (cgsConnection)
            # some ms before that change, but it is not "signalled" (ready) yet and cannot become active.
            # So the guard reads the type only after both flags are gone.
            info = lsappinfo(str(pid))
            m = re.search(r'pid = (\d+) (.*)type="(\w+)"', info)
            starting = "!cgsConnection" in m.group(2) or "!signalled" in m.group(2) if m else True
            if m and int(m.group(1)) == pid and not starting:
                self.types[pid] = m.group(3)
                if m.group(3) != "BackgroundOnly":
                    self.violations.append(f"{time.strftime('%T')} test Firefox pid {pid}: {m.group(3)} app")
                    print(f"focus guard: pid {pid}:\n{info}", file=sys.stderr, flush=True)
        front = self.front_pid()
        if front in pids:
            self.violations.append(f"{time.strftime('%T')} test Firefox pid {front} is the frontmost app")
        self.samples += 1

    def loop(self) -> None:
        while not self.done.wait(self.INTERVAL):
            try:
                self.check()
            except Exception as e:  # noqa: BLE001 - the guard must not stop the test run
                self.violations.append(f"guard error: {e}")
                return

    def stop(self) -> None:
        self.done.set()
        self.thread.join()

    def summary(self) -> str:
        if self.violations:
            return "FAIL\n" + "\n".join(f"  {v}" for v in dict.fromkeys(self.violations))
        kinds = ", ".join(sorted(set(self.types.values()))) or "none seen"
        return f"ok ({self.samples} samples, {len(self.types)} Firefox processes: {kinds})"


def report(results: list[Result], wall: float) -> None:
    print()
    print(f"{'test':<22}{'result':<8}{'time':>8}")
    for r in sorted(results, key=lambda r: -r.seconds):
        print(f"{r.test.name:<22}{'pass' if r.ok else 'FAIL':<8}{r.seconds:7.1f}s")
    total = sum(r.seconds for r in results)
    print(f"{'sum of tests':<30}{total:7.1f}s")
    print(f"{'wall time':<30}{wall:7.1f}s")
    for r in results:
        if not r.ok:
            lines = r.log.read_text(errors="replace").splitlines()
            print(f"\n--- {r.test.name} (last 30 lines of {r.log.relative_to(ROOT)}) ---")
            print("\n".join(lines[-30:]))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("tests", nargs="*", help=f"test names (default: all): {', '.join(TESTS)}")
    p.add_argument("-j", "--jobs", type=int, default=6, help="parallel Firefox instances (default 6)")
    p.add_argument(
        "--changed",
        nargs="?",
        const="origin/main",
        metavar="BASE",
        help="only the tests for files changed since BASE (default origin/main), the work tree and new files",
    )
    p.add_argument("--port-base", type=int, default=2850, help="first Marionette port (default 2850)")
    p.add_argument(
        "--visible",
        "--headed",
        action="store_true",
        help="show the windows (debugging, one test only). They take the focus from you and from each other",
    )
    p.add_argument("--list", action="store_true", help="print the test names and exit")
    args = p.parse_args()

    if args.list:
        for t in TESTS.values():
            print(t.name if t.default else f"{t.name}  (only by name)")
        return 0
    if args.changed is not None:
        names, reasons = tests_for(changed_files(args.changed))
        print("\n".join(f"changed: {r}" for r in reasons) or "changed: nothing")
    elif args.tests:
        unknown = [t for t in args.tests if t.removesuffix("_test").removesuffix(".py") not in TESTS]
        if unknown:
            p.error(f"unknown tests: {', '.join(unknown)}")
        names = [t.removesuffix(".py").removesuffix("_test") for t in args.tests]
    else:
        names = [t.name for t in TESTS.values() if t.default]
    tests = [TESTS[n] for n in names]
    if not tests:
        print("no tests to run")
        return 0
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        print("FAIL: no .ff-app/Firefox.app; run `uv run harness/ff.py app-copy`", file=sys.stderr)
        return 1
    if warning := version_warning(APP):
        print(warning, file=sys.stderr)
    if any(t.name == "command_bar" for t in tests):
        build_extension()

    jobs = max(1, min(args.jobs, len(tests)))
    INSTANCES.mkdir(exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    ports = free_ports(args.port_base, jobs)
    print(
        f"run: {len(tests)} tests, {jobs} slots, ports {ports[0]}-{ports[-1]}, Firefox {app_version(APP)}",
        flush=True,
    )
    start = time.monotonic()
    guard = None if args.visible else FocusGuard()
    try:
        results = Runner(tests, jobs, ports, args.visible).run()
    finally:
        if guard:
            guard.stop()
    wall = time.monotonic() - start
    report(results, wall)
    if guard:
        print(f"\nfocus guard: {guard.summary()}")

    times = load_times()
    times.update({r.test.name: round(r.seconds, 1) for r in results if r.ok})
    TIMES.write_text(json.dumps(times, indent=2) + "\n")
    failed = [r.test.name for r in results if not r.ok]
    if guard and guard.violations:
        failed.append("focus guard")
    print(f"\n{'FAIL: ' + ', '.join(failed) if failed else 'PASS'}  ({len(results)} tests, {wall:.0f}s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
