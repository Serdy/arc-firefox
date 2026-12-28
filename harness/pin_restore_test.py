#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the pin store (chrome/arc/arc-pin-restore.uc.js, arc-pin-store.sys.mjs). Decision: 0020.

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
The profile has two spaces (one with a container), space pins, a folder with a subfolder, and an Essential.
Each case must bring all of them back, one time, in the same order:

- quit (the Cmd+Q path) and start, with "Open previous windows and tabs" off and on,
- close the last window, then open a new window in the same process (macOS),
- close the main window while a popup window is open, close the popup, then open a new window,
- close the last window, quit, start,
- "Undo Close Window" and "Restore Previous Session" after that: no double pins, the unpinned tabs come back,
- two windows with the same pins: each pin comes one time; two windows with different pins keep them,
  also when our scripts load late in the second window (fixtures/slow-window.uc.js),
- "Close Double Pins…" in the space menu,
- a pin that the user closed or unpinned does not come back; Duplicate Tab makes a second pin,
- a private window gets no pins and does not change the store,
- a damaged store file: Firefox starts, and the backup file gives the pins.
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import FLUSH_JS, Server, check, chrome, chrome_json, ff, wait_for  # noqa: E402

APP = ffcli.test_app()
SLOW_WINDOW = Path(__file__).resolve().parent / "fixtures" / "slow-window.uc.js"

SETUP_JS = """
const base = %r;
const home = arcSpaces.spaces()[0].id;
const ctx = ContextualIdentityService.create("Work", "briefcase", "blue").userContextId;
const work = arcSpaces.createSpace({ name: "Work", icon: "W", color: "blue", container: ctx }).id;
const open = (name, space, userContextId = 0) => {
  const tab = gBrowser.addTrustedTab(base + name, { userContextId, arcKeepContainer: true });
  SessionStore.setCustomTabValue(tab, "arcSpace", space);
  return tab;
};
arcSpacePins.pin([open("home-1", home), open("home-2", home)]);
arcSpacePins.pin([open("work-1", work, ctx), open("work-2", work, ctx)]);
const docs = [open("doc-1", work, ctx)];
const folder = arcFolders.createFolder({ space: work, name: "Docs", icon: "D", tabs: docs });
arcFolders.createFolder({ name: "Deep", tabs: [open("deep-1", work, ctx)], parent: folder });
gBrowser.pinTab(open("essential", home));
open("today", home);
arcSpaces.switchTo(work);
return 1;
"""

# The pins of all spaces, the folders and the Essentials. Space ids are stable (a pref).
STATE_JS = """
const meta = JSON.parse(Services.prefs.getStringPref("arc.folders", "{}"));
const name = (t) => arcEssentials.tabUrl(t).split("/").pop();
const keeper = (t) => SessionStore.getCustomTabValue(t, "arcFolderKeeper") === "1";
const label = (id) => gBrowser.tabGroups.find((g) => g.id === id)?.label ?? null;
const kept = gBrowser.tabs.filter((t) => !t.closing && !keeper(t) && (t.pinned || arcSpacePins.isPinned(t)));
const of = (s) => kept.filter((t) => !t.pinned && arcSpaces.spaceOf(t) === s.id);
return JSON.stringify({
  spaces: arcSpaces.spaces().map((s) => of(s).map((t) => [name(t), t.userContextId, t.group?.label ?? null])),
  pinnedUrls: kept.map((t) => [name(t), arcEssentials.essentialUrl(t).split("/").pop()]).sort(),
  essentials: kept.filter((t) => t.pinned).map(name),
  folders: gBrowser.tabGroups.map((g) => [
    g.label, meta[g.id]?.icon ?? null, label(meta[g.id]?.parent), g.tabs.filter(keeper).length]),
});
"""
TODAY_JS = "return gBrowser.tabs.filter((t) => arcEssentials.tabUrl(t).endsWith('/today')).length"

# The window closes during these steps, so they run in a sandbox with its own timers.
LATER_JS = """
const box = Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal());
Object.assign(box, { Services, Ci, ChromeUtils });
Cu.evalInSandbox(`
  const { setTimeout } = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
  const { BrowserWindowTracker } = ChromeUtils.importESModule("resource:///modules/BrowserWindowTracker.sys.mjs");
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const windows = () => [...Services.wm.getEnumerator("navigator:browser")];
  const popup = (w) => !w.toolbar.visible;
  const until = async (test) => { while (!test()) { await sleep(50); } };
  const closeAll = async (test = () => true) => {
    windows().filter(test).forEach((w) => w.BrowserCommands.tryToCloseWindow());
    await until(() => !windows().some(test));
  };
  const quit = () => Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit);
  (async () => { await sleep(200); %s })();
`, box);
return 1;
"""
QUIT = "quit();"
CLOSE_QUIT = "await closeAll(); await sleep(300); quit();"
REOPEN = "await closeAll(); await sleep(300); BrowserWindowTracker.openWindow();"
POPUP = "await closeAll((w) => !popup(w)); await sleep(500); await closeAll(); await sleep(300);" + (
    "BrowserWindowTracker.openWindow();"
)
POPUPS_JS = """
return JSON.stringify([...Services.wm.getEnumerator("navigator:browser")].filter((w) => !w.toolbar.visible)
  .map((w) => ({ api: !!w.arcPinRestore, tabs: w.gBrowser.tabs.length })));
"""
KEYS_JS = """
return [...Services.wm.getEnumerator("navigator:browser")].map((w) => w.arcPinRestore?.key).filter(Boolean);
"""

# Call a function when the pin store of a new window is ready.
WHEN_READY_JS = """((w, run) => {
  const timer = setInterval(() => {
    if (w.arcPinRestore?.store.get(w.arcPinRestore.key)) { clearInterval(timer); run(); }
  }, 50);
})"""

# A second window with the same pins and other ids, like two restored windows before 0020.
COPY_WINDOW_JS = """
const state = SessionStore.getWindowState(window);
for (const t of state.windows[0].tabs) delete t.extData?.arcPinId;
state.windows[0].tabs = state.windows[0].tabs.filter((t) => t.entries?.length);
const w = OpenBrowserWindow();
WHEN_READY(w, () => w.SessionStore.setWindowState(w, JSON.stringify(state), true));
return 1;
""".replace("WHEN_READY", WHEN_READY_JS)
OTHER_PIN_JS = """
const w = OpenBrowserWindow();
WHEN_READY(w, () => w.arcSpacePins.pin([w.gBrowser.addTrustedTab(%r)]));
return 1;
""".replace("WHEN_READY", WHEN_READY_JS)
FORGET_IDS_JS = """
for (const w of Services.wm.getEnumerator("navigator:browser")) {
  for (const t of w.gBrowser.tabs) SessionStore.deleteCustomTabValue(t, "arcPinId");
}
return 1;
"""
CLOSE_SECOND_JS = """
for (const w of [...Services.wm.getEnumerator("navigator:browser")]) {
  if (w.gBrowser.tabs.some((t) => w.arcEssentials.tabUrl(t).endsWith("/second"))) w.close();
}
return 1;
"""
COPIES_JS = """
const keeper = (t) => SessionStore.getCustomTabValue(t, "arcFolderKeeper") === "1";
const pins = (w) => w.gBrowser.tabs.filter((t) => (t.pinned || w.arcSpacePins?.isPinned(t)) && !keeper(t));
return JSON.stringify([...Services.wm.getEnumerator("navigator:browser")].map((w) => pins(w).length));
"""

# All normal windows have our scripts, took the saved pins and saved all their pins.
READY_JS = """
const saved = (w) => {
  const { store, key } = w.arcPinRestore ?? {};
  const kept = w.gBrowser.tabs.filter((t) => !t.closing && (t.pinned || w.arcSpacePins?.isPinned(t)));
  return store?.get(key)?.tabs.length === kept.length && store.orphans().length === 0;
};
const windows = [...Services.wm.getEnumerator("navigator:browser")].filter((w) => w.toolbar.visible);
return windows.length && windows.every(saved) ? 1 : 0;
"""


def poll(js: str, what: str, timeout: float = 20) -> None:
    """Wait until `js` is true. Each try has its own session.

    A session starts in the newest window. While that window opens or closes, the session or its script fails
    ("contentBrowser is null", "Browsing context has been discarded"). wait_for() has one session only.
    """
    deadline = time.time() + timeout
    error = ""
    while time.time() < deadline:
        try:
            if chrome(js):
                print(f"ok   wait: {what}")
                return
            error = ""
        except (Exception, SystemExit) as e:
            error = str(e)
        time.sleep(0.1)
    raise SystemExit(f"FAIL wait: {what} {error}")


def settle() -> None:
    """Wait until the windows took the saved pins and saved their own entries."""
    poll(READY_JS, "the pin store is ready")
    ff("sleep", "0.6")


def later(steps: str) -> None:
    chrome(LATER_JS % steps)


def quit_and_start(steps: str, *args: str) -> None:
    pid = ffcli.read_state()["pid"]
    later(steps)
    deadline = time.time() + 20
    while ffcli.pid_alive(pid):
        if time.time() > deadline:
            raise SystemExit("FAIL: Firefox does not quit")
        time.sleep(0.1)
    ff("stop")
    ff("start", *args)
    settle()


def first_start(steps: str, *args: str) -> None:
    """Quit, delete the store and start: like the first start with a version that has the store."""
    pid = ffcli.read_state()["pid"]
    later(steps)
    while ffcli.pid_alive(pid):
        time.sleep(0.1)
    for path in ffcli.PROFILE.glob("arc-pins.jsonlz4*"):
        path.unlink()
    ff("stop")
    ff("start", *args)
    settle()


def window_keys() -> list[str]:
    with ffcli.session() as d, d.context(d.CONTEXT_CHROME):
        return d.execute_script(KEYS_JS)


def wait_one_window() -> None:
    poll("return [...Services.wm.getEnumerator('navigator:browser')].length === 1", "one window is left")


def wait_copies(test: str, what: str) -> list[int]:
    """Wait for the number of pins in each window: `test` is a JS condition on the sorted list `n`."""
    poll(f"const n = JSON.parse((() => {{ {COPIES_JS} }})()).sort((a, b) => a - b); return {test}", what)
    settle()
    return chrome_json(COPIES_JS)


KEEPERS_JS = """
const keeper = (t) => SessionStore.getCustomTabValue(t, "arcFolderKeeper") === "1";
return JSON.stringify([...Services.wm.getEnumerator("navigator:browser")].map((w) =>
  w.gBrowser.tabGroups.map((g) => g.tabs.filter(keeper).length)));
"""


def slow_window(on: bool) -> None:
    """Our scripts load late in the second window, at the next start."""
    target = ffcli.PROFILE / "chrome" / "arc" / SLOW_WINDOW.name
    if on:
        shutil.copy(SLOW_WINDOW, target)
    else:
        target.unlink()


def check_two_windows(what: str) -> None:
    held = chrome("return Services.prefs.getIntPref('arc.test.heldWindows', 0)")
    check(held == 1, f"{what}: the second window started late")
    copies = chrome_json(COPIES_JS)
    check(sorted(copies) == [1, 7], f"{what}: no pin moves or doubles: {copies}")


def reopen(steps: str) -> None:
    old = window_keys()
    later(steps)
    deadline = time.time() + 20
    new: list[str] = []
    while not new:
        if time.time() > deadline:
            raise SystemExit("FAIL: no new window")
        time.sleep(0.2)
        # Between the two windows there is no window for a WebDriver session.
        try:
            keys = window_keys()
        except Exception:
            continue
        new = [k for k in keys if k not in old] if not set(keys) & set(old) else []
    settle()


def state() -> dict:
    return chrome_json(STATE_JS)


def open_today(srv: Server) -> None:
    chrome(f"gBrowser.selectedTab = gBrowser.addTrustedTab({srv.url('/p/today')!r}); return 1")
    ff("sleep", "1.5")


def same(before: dict, what: str) -> None:
    after = state()
    for part in before:
        check(after[part] == before[part], f"{what}: same {part}: {after[part]} (before: {before[part]})")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    srv = Server()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    ff("start")
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        chrome(SETUP_JS % srv.url("/p/"))
        ff("sleep", "2")
        before = state()
        check(
            [len(s) for s in before["spaces"]] == [2, 4] and before["essentials"] == ["essential"],
            f"setup: {before}",
        )
        check(
            sorted(f[:3] for f in before["folders"]) == [["Deep", None, "Docs"], ["Docs", "D", None]],
            f"setup: folders {before['folders']}",
        )

        # The bug: only the Essential came back.
        quit_and_start(QUIT)
        same(before, "quit, session restore off")
        check(chrome(TODAY_JS) == 0, "session restore off: the unpinned tab does not come back")
        check(
            chrome("return gBrowser.tabs.filter((t) => t.group && t.linkedPanel).length") == 0,
            "the restored pins are not loaded",
        )

        # The first start after an update from a version without the store: no file and no ids.
        first_start(QUIT)
        same(before, "first start with the store, session restore off")
        first_start(QUIT, "--restore-session")
        same(before, "first start with the store, session restore on")
        open_today(srv)
        # The user closed the window, opened a new one without pins, and then updated.
        first_start(CLOSE_QUIT)
        same(before, "first start with the store, pins in a closed window")
        open_today(srv)
        quit_and_start(QUIT)
        same(before, "quit again")

        # Two windows with the same pins (different ids), then one window: each pin comes one time.
        chrome(COPY_WINDOW_JS)
        copies = wait_copies("n.length === 2 && n[0] === n[1]", "a second window with the same pins")
        check(copies[0] == copies[1] > 0, f"two windows have the same number of pins: {copies}")
        keepers = chrome_json(KEEPERS_JS)
        check(keepers == [[1, 1], [1, 1]], f"each folder of both windows has one keeper tab: {keepers}")
        reopen(REOPEN)
        same(before, "two windows with the same pins closed, new window")
        chrome(COPY_WINDOW_JS)
        wait_copies("n.length === 2 && n[0] === n[1]", "a second window with the same pins")
        first_start(QUIT)
        same(before, "first start with the store, two windows with the same pins")
        later("const all = windows(); if (all.length > 1) { all[0].BrowserCommands.tryToCloseWindow(); }")
        wait_one_window()
        open_today(srv)
        quit_and_start(QUIT)
        same(before, "two windows, quit again")

        # "Close Double Pins…": pins that are double in one window.
        chrome(
            "const url = arcEssentials.essentialUrl;"
            " for (const t of gBrowser.tabs.filter((t) => arcEssentials.kept(t) && url(t)))"
            " SessionStore.duplicateTab(window, t); return 1"
        )
        ff("sleep", "2")
        chrome(
            "const e = gBrowser.tabs.filter((t) => t.label === 'essential' || arcEssentials.tabUrl(t)"
            ".endsWith('/essential')); e.forEach((t) => gBrowser.pinTab(t)); return 1"
        )
        ff("sleep", "0.6")
        check(len(state()["essentials"]) == 2 and len(state()["spaces"][1]) == 8, "the pins are double")
        res = chrome_json(
            "let text = ''; arcPinRestore.ask = (t) => { text = t; return true; };"
            " document.getElementById('arc-space-menu-double-pins').doCommand();"
            " return JSON.stringify(text)"
        )
        check(res.startswith("Close 7 double pins"), f"the menu item asks first: {res}")
        ff("sleep", "0.6")
        after = state()
        check(
            [sorted(x, key=str) for x in after["spaces"]] == [sorted(x, key=str) for x in before["spaces"]]
            and after["essentials"] == before["essentials"],
            f"Close Double Pins: one copy of each pin stays: {after}",
        )
        before = state()

        # Two windows with different pins, session restore on: each window keeps its pins.
        # The first window runs our scripts before the second window has them.
        chrome(OTHER_PIN_JS % srv.url("/p/second"))
        copies = wait_copies("n.length === 2 && n[0] === 1", "a second window with one pin")
        check(sorted(copies) == [1, 7], f"the second window has its own pin: {copies}")
        chrome(FLUSH_JS)
        slow_window(True)
        quit_and_start(QUIT, "--restore-session")
        check_two_windows("two windows, session restore on")
        chrome(FLUSH_JS)
        chrome(FORGET_IDS_JS)
        first_start(QUIT, "--restore-session")
        check_two_windows("first start, two windows")
        slow_window(False)
        chrome(CLOSE_SECOND_JS)
        wait_one_window()
        same(before, "first start, two windows")
        open_today(srv)
        quit_and_start(QUIT)
        chrome(
            "const second = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t).endsWith('/second'));"
            " gBrowser.removeTab(second); return 1"
        )
        ff("sleep", "0.6")
        same(before, "the pin of the closed second window came back, then closed")
        check(chrome("return arcPinRestore.doublePins().length") == 0, "no double pins are left")

        chrome("SessionStore.restoreLastSession(); return 1")
        wait_for(TODAY_JS, "Restore Previous Session brings the unpinned tab back")
        ff("sleep", "1.5")
        same(before, "Restore Previous Session: no double pins")

        quit_and_start(QUIT, "--restore-session")
        same(before, "quit, session restore on")
        check(chrome(TODAY_JS) == 1, "session restore on: the unpinned tab comes back")

        reopen(REOPEN)
        same(before, "last window closed, new window")

        check(chrome(TODAY_JS) == 0, "the new window has no unpinned tab")
        chrome("SessionStore.undoCloseWindow(0); return 1")
        poll(
            "return [...Services.wm.getEnumerator('navigator:browser')].some((w) =>"
            " w.gBrowser.tabs.some((t) => w.arcEssentials?.tabUrl(t).endsWith('/today')))",
            "Undo Close Window brings the unpinned tab back",
        )
        settle()
        ids = chrome(
            "return [...Services.wm.getEnumerator('navigator:browser')].flatMap((w) => [...w.gBrowser.tabs]"
            ".map((t) => SessionStore.getCustomTabValue(t, 'arcPinId')).filter(Boolean))"
        )
        total = sum(len(s) for s in before["spaces"]) + 1 + len(before["folders"])
        check(
            len(ids) == len(set(ids)) == total,
            f"Undo Close Window: each pin is open one time: {len(ids)}, {len(set(ids))}, {total}",
        )

        quit_and_start(CLOSE_QUIT)
        same(before, "all windows closed, quit")

        # A page opens a popup window (a photo). The user closes the main window, then the popup.
        chrome("Services.prefs.setBoolPref('dom.disable_open_during_load', false); return 1")
        ff("open", srv.url("/p/shop"))
        ff("eval-content", "return (window.open('/p/photo', '_blank', 'width=400,height=300'), 1)")
        wait_for(f"return JSON.parse((() => {{ {POPUPS_JS} }})()).length", "the popup opens")
        ff("sleep", "1")
        check(chrome_json(POPUPS_JS) == [{"api": False, "tabs": 1}], "a popup gets no pins")
        reopen(POPUP)
        same(before, "main window closed before a popup, new window")

        # The user removes pins: they do not come back.
        chrome(
            "const find = (n) => gBrowser.tabs.find((t) => arcEssentials.tabUrl(t).endsWith(n));"
            " gBrowser.removeTab(find('/home-1')); arcSpacePins.unpin([find('/work-1')]); return 1"
        )
        ff("sleep", "0.6")
        quit_and_start(QUIT)
        names = [[t[0] for t in s] for s in state()["spaces"]]
        check(
            "home-1" not in names[0] and "work-1" not in names[1] and "home-2" in names[0],
            f"a closed and an unpinned pin stay away: {names}",
        )

        chrome(
            "const pin = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t).endsWith('/home-2'));"
            " SessionStore.duplicateTab(window, pin); return 1"
        )
        ff("sleep", "1.5")
        before = state()
        home = [t[0] for t in before["spaces"][0]]
        check(home == ["home-2", "home-2"], f"Duplicate Tab: {home}")
        quit_and_start(QUIT)
        same(before, "a duplicated pin, quit")

        # A private window.
        res = chrome_json(
            "const w = OpenBrowserWindow({ private: true });"
            " return new Promise((r) => w.addEventListener('load', () => setTimeout(() => {"
            " const out = { api: !!w.arcPinRestore, tabs: w.gBrowser.tabs.length }; w.close();"
            " r(JSON.stringify(out)); }, 2000), { once: true }))"
        )
        check(res == {"api": False, "tabs": 1}, f"a private window gets no pins: {res}")
        same(before, "after a private window")

        # A damaged file: the backup gives the pins.
        chrome("return arcPinRestore.store.save().then(() => 1)")
        ff("stop")
        store = ffcli.PROFILE / "arc-pins.jsonlz4"
        check(store.exists() and Path(f"{store}.bak").exists(), "the store has a file and a backup")
        store.write_bytes(b"damaged")
        ff("start")
        settle()
        same(before, "damaged store file")
    finally:
        ff("stop")
    print("PASS")


if __name__ == "__main__":
    main()
