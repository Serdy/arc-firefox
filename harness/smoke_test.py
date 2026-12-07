#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end smoke test for harness/ff.py.

Starts the harness Firefox, opens a page, checks the browser UI, takes a
chrome-context screenshot, fires an extension command with `ff key`, and stops.
Uses only the throwaway profile in .ff-profile/.
"""

from __future__ import annotations

import json
import struct
import time
from pathlib import Path

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots"
PROBE = ROOT / "harness" / "fixtures" / "command-probe"
PROBE_ID = "command-probe@arc-firefox"
PAGE = "data:text/html,<title>harness smoke</title><h1>harness smoke</h1>"


def ff(*args: str) -> str:
    return ffcli.run(*args)


def ff_json(*args: str):
    return json.loads(ff(*args))


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} is not a PNG"
    return struct.unpack(">II", data[16:24])


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def tab_count() -> int:
    return ff_json("eval-chrome", "gBrowser.tabs.length")


def main() -> None:
    ff("stop")
    print(ff("start"))
    try:
        page = ff_json("open", PAGE)
        check(page["title"] == "harness smoke", "page loads in content context")

        ui = ff_json(
            "eval-chrome",
            """
            const vis = (id) => {
              const el = document.getElementById(id);
              if (!el) return false;
              const r = el.getBoundingClientRect();
              return r.width > 0 && r.height > 0;
            };
            return {
              version: Services.appinfo.version,
              tabs: vis("TabsToolbar") || vis("vertical-tabs"),
              navbar: vis("nav-bar"),
              urlbar: vis("urlbar"),
              title: gBrowser.selectedTab.label,
              profile: Services.dirsvc.get("ProfD", Ci.nsIFile).path,
            };
        """,
        )
        print(f"     Firefox {ui['version']}")
        check(ui["profile"] == str(ffcli.PROFILE), "runs on the throwaway profile")
        check(ui["tabs"] and ui["navbar"] and ui["urlbar"], "tab strip, nav bar and urlbar are visible")
        check(ui["title"] == "harness smoke", "selected tab label matches the page")

        full = Path(ff("shot", str(SHOTS / "smoke-chrome.png")))
        content = Path(ff("shot", "--content", str(SHOTS / "smoke-content.png")))
        fw, fh = png_size(full)
        cw, ch = png_size(content)
        print(f"     chrome shot {fw}x{fh}, content shot {cw}x{ch}")
        check(fh > ch, "chrome-context screenshot includes the browser UI above the page")

        ff("install-ext", str(PROBE))
        before = tab_count()
        ff("key", "Alt+Shift+Y")
        time.sleep(1)
        check(tab_count() == before + 1, "`ff key` in chrome context fires an extension command")
        ff("ext-command", PROBE_ID, "probe")
        time.sleep(1)
        check(tab_count() == before + 2, "`ff ext-command` fires an extension command")
    finally:
        print(ff("stop"))
    print(f"PASS  screenshot: {full}")


if __name__ == "__main__":
    main()
