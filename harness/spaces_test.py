#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of Spaces (chrome/arc/arc-spaces.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
Checks:

- the loader loads the files, the first start has one space ("Home"), the space row is under the tab list,
- "+" and the form create a space; it becomes active, has a new tab, and the tabs of "Home" are hidden,
- the Cmd+T box and "+ New Tab" open tabs in the active space,
- a click on an icon and Ctrl+1..9 switch spaces; the last used tab of the space gets the focus,
- a pinned tab shows in all spaces,
- a switch to an empty space opens a new tab there,
- closing the last tab of a space keeps the window and the other spaces (a new tab opens),
- the tab context menu "Move to Space", the space menu with real mouse events (right-click and Ctrl+click
  on an icon, on the empty row and on "+"; colour, rename form), also in the auto-hide overlay,
- the space row has no "⋯" button; each icon has the space name as its tooltip,
- 12 spaces: the other spaces are dots, "+" and the active icon stay visible; 30 spaces: the row scrolls,
- the colour of the active space tints the window (--arc-bg),
- auto-hide: the overlay shows the space row, and a click on an icon switches,
- a second window works and has its own active space,
- a restart with session restore keeps the spaces, the active space and the tab of each space,
- delete asks first; "move" moves the tabs to the first space, "close" closes them; the last space stays.

Screenshots: shots/spaces/.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import ff as ffcli
import space_menu

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "spaces"
APP = ffcli.test_app()
PAGE = "https://example.com/"
PAGE2 = "https://www.iana.org/help/example-domains"

STATE_JS = """
const ids = arcSpaces.spaces().map((s) => s.id);
const idx = (id) => ids.indexOf(id);
const root = document.documentElement;
const bar = document.getElementById("arc-spaces-bar").getBoundingClientRect();
const list = document.getElementById("tabbrowser-tabs").getBoundingClientRect();
return JSON.stringify({
  spaces: arcSpaces.spaces().map((s) => [s.name, s.icon, s.color]),
  active: idx(arcSpaces.active()),
  selected: gBrowser.tabs.indexOf(gBrowser.selectedTab),
  tabs: gBrowser.tabs.map((t) => ({
    url: t.linkedBrowser.currentURI.spec,
    space: idx(arcSpaces.spaceOf(t)),
    saved: SessionStore.getCustomTabValue(t, "arcSpace"),
    hidden: t.hidden,
    pinned: t.pinned,
  })),
  icons: [...document.querySelectorAll("#arc-spaces-icons .arc-space-button")].map((b) => ({
    label: b.getAttribute("label"),
    active: b.hasAttribute("active"),
  })),
  bar: { y: bar.y, h: bar.height, w: bar.width, listBottom: list.bottom },
  colored: root.hasAttribute("arc-space-colored"),
  bg: getComputedStyle(root).getPropertyValue("--arc-bg").trim(),
  windows: Services.wm.getEnumerator("navigator:browser").toArray?.().length ?? null,
});
"""
STATE_STEP = "eval-chrome " + shlex.quote(" ".join(STATE_JS.split()))
TIPS_JS = (
    'JSON.stringify([...document.querySelectorAll("#arc-spaces-icons .arc-space-button")]'
    '.map((b) => b.getAttribute("tooltiptext")))'
)


def ff(*args: str) -> str:
    return ffcli.run(*args)


def ff_json(*args: str):
    return json.loads(ff(*args))


def chrome(js: str):
    return ff_json("eval-chrome", js)


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def state() -> dict:
    return json.loads(chrome(STATE_JS))


def steps_states(*steps: str) -> list[dict]:
    """Run steps in one WebDriver session. Each STATE_STEP adds one state to the result."""
    out = ff("steps", *steps)
    return [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]


def visible(st: dict) -> list[str]:
    return [t["url"] for t in st["tabs"] if not t["hidden"]]


def in_space(st: dict, space: int) -> list[str]:
    return [t["url"] for t in st["tabs"] if t["space"] == space and not t["pinned"]]


def check_only_active_visible(st: dict, what: str) -> None:
    ok = all(t["hidden"] == (t["space"] != st["active"] and not t["pinned"]) for t in st["tabs"])
    check(ok, f"{what}: only tabs of the active space (and pinned tabs) are visible: {st['tabs']}")
    selected = st["tabs"][st["selected"]]
    check(not selected["hidden"], f"{what}: the selected tab is visible")


def icon(index: int) -> str:
    return f"#arc-spaces-icons .arc-space-button:nth-child({index + 1})"


def set_dark(dark: bool) -> None:
    chrome(f'Services.prefs.setIntPref("ui.systemUsesDarkTheme", {int(dark)}); return 1')
    ff("sleep", "0.5")


def test_create_and_switch() -> None:
    ff("open", PAGE)
    st = state()
    check(st["spaces"] == [["Home", "🏠", "grey"]], f"first start: one space Home: {st['spaces']}")
    check(st["active"] == 0 and st["icons"][0]["active"], "Home is active")
    bar = st["bar"]
    check(bar["h"] >= 30 and bar["w"] > 150, f"space row is visible: {bar}")
    check(abs(bar["y"] - bar["listBottom"]) < 2, f"space row is under the tab list: {bar}")
    check(st["tabs"][0]["saved"] != "", "the tab has the SessionStore value arcSpace")
    check(not st["colored"], "Home (grey) does not tint the window")
    home_bg = st["bg"]

    # "+" and the form.
    (st,) = steps_states(
        "click #arc-spaces-add",
        "sleep 0.5",
        "type Work",
        "eval-chrome 'document.querySelector(\"#arc-space-panel [data-color=purple]\").click(); return 1'",
        'eval-chrome \'document.getElementById("arc-space-icon").value = "💼"; return 1\'',
        "key Enter",
        "sleep 0.5",
        STATE_STEP,
    )
    check(st["spaces"][1] == ["Work", "💼", "purple"], f"the form creates Work: {st['spaces']}")
    check(st["active"] == 1 and st["icons"][1]["active"], "the new space is active")
    check(
        in_space(st, 1) == ["about:newtab"] or in_space(st, 1) == ["about:blank"],
        f"Work has a new tab: {st['tabs']}",
    )
    check_only_active_visible(st, "after create")
    check(st["colored"] and st["bg"] != home_bg, f"Work tints the window: {st['bg']}")
    panel = chrome('document.getElementById("arc-space-panel").state')
    check(panel == "closed", "the form closes")

    # Tabs in Work: the current tab, the Cmd+T box and "+ New Tab" then the box.
    ff("open", PAGE2)
    (st,) = steps_states(
        "key Cmd+T", "type https://example.org/", "sleep 1", "key Enter", "sleep 2", STATE_STEP
    )
    check(len(in_space(st, 1)) == 2, f"the Cmd+T box opens the tab in Work: {in_space(st, 1)}")
    (st,) = steps_states(
        "click #arc-pins-newtab",
        "type https://example.net/",
        "sleep 1",
        "key Enter",
        "sleep 2",
        STATE_STEP,
    )
    check(len(in_space(st, 1)) == 3, f"+ New Tab opens the tab in Work: {in_space(st, 1)}")
    check_only_active_visible(st, "Work with 3 tabs")
    chrome("gBrowser.selectedTab = gBrowser.visibleTabs[0]; return 1")
    work_selected = state()["selected"]
    ff("shot", str(SHOTS / "work-dark.png"))

    # Switch with a click and with Ctrl+N.
    ff("click", icon(0))
    ff("sleep", "0.3")
    st = state()
    check(st["active"] == 0 and visible(st) == [PAGE], f"click on Home: Home tabs only: {visible(st)}")
    check_only_active_visible(st, "click on Home")
    check(not st["colored"], "Home: no tint")
    ff("shot", str(SHOTS / "home-dark.png"))

    a, b = steps_states("key Ctrl+2", "sleep 0.3", STATE_STEP, "key Ctrl+1", "sleep 0.3", STATE_STEP)
    check(a["active"] == 1, "Ctrl+2 switches to Work")
    check(a["selected"] == work_selected, "Work: the last used tab gets the focus")
    check(b["active"] == 0, "Ctrl+1 switches to Home")
    (c,) = steps_states("key Ctrl+9", "sleep 0.3", STATE_STEP)
    check(c["active"] == 0, "Ctrl+9 with 2 spaces does nothing")
    keys = chrome('document.getElementById("key_selectTab1").getAttribute("modifiers")')
    check(keys == "accel", f"Cmd+1..9 is still tab select: {keys}")


def test_pinned_and_empty() -> None:
    # A pinned tab shows in all spaces.
    chrome('const t = gBrowser.addTrustedTab("https://example.com/?pinned"); gBrowser.pinTab(t); return 1')
    ff("sleep", "1")
    ff("key", "Ctrl+2")
    st = state()
    pinned = [t for t in st["tabs"] if t["pinned"]]
    check(len(pinned) == 1 and not pinned[0]["hidden"], "Work: the pinned tab is visible")
    check_only_active_visible(st, "Work with a pinned tab")

    # A new empty space: the switch opens a new tab in it.
    chrome('arcSpaces.createSpace({name: "Empty", icon: "🧪", color: "green"}); return 1')
    ff("sleep", "0.3")
    before = len(state()["tabs"])
    ff("key", "Ctrl+3")
    ff("sleep", "0.5")
    st = state()
    check(st["active"] == 2 and len(st["tabs"]) == before + 1, "switch to an empty space opens a new tab")
    check(in_space(st, 2) == [st["tabs"][st["selected"]]["url"]], "the new tab is in the space and selected")
    check_only_active_visible(st, "empty space")

    # Close the last tab of the space: the window stays, the other spaces keep their tabs.
    n_home, n_work = len(in_space(st, 0)), len(in_space(st, 1))
    chrome("gBrowser.removeTab(gBrowser.selectedTab, {animate: false}); return 1")
    ff("sleep", "0.5")
    st = state()
    check(
        len(in_space(st, 0)) == n_home and len(in_space(st, 1)) == n_work, "the other spaces keep their tabs"
    )
    check(
        st["active"] == 2 and not in_space(st, 2) and st["tabs"][st["selected"]]["pinned"],
        "closing the last tab with a pinned tab: the space is empty, the pinned tab is selected",
    )

    # Unpin: the tab joins the active space.
    chrome("gBrowser.unpinTab(gBrowser.tabs.find((t) => t.pinned)); return 1")
    ff("sleep", "0.3")
    st = state()
    check(len(in_space(st, 2)) == 1, "an unpinned tab joins the active space")
    check_only_active_visible(st, "after unpin")

    # Close the last tab without a pinned tab: a new tab opens in the space, the window stays.
    chrome("gBrowser.removeTab(gBrowser.selectedTab, {animate: false}); return 1")
    ff("sleep", "0.5")
    st = state()
    check(
        len(in_space(st, 0)) == n_home and len(in_space(st, 1)) == n_work, "the other spaces keep their tabs"
    )
    check(
        st["active"] == 2 and len(in_space(st, 2)) == 1,
        f"closing the last tab opens a new one: {in_space(st, 2)}",
    )
    check_only_active_visible(st, "after closing the last tab")
    chrome('gBrowser.addTrustedTab("https://example.com/?lab"); return 1')
    ff("sleep", "0.5")


def test_menus() -> None:
    # "Move to Space" in the tab context menu.
    st = state()
    moving = st["selected"]
    js = """
const menu = document.getElementById("tabContextMenu");
TabContextMenu.contextTab = gBrowser.selectedTab;
return new Promise((r) => {
  menu.addEventListener("popupshown", () => {
    const item = document.querySelector("#arc-move-to-space menuitem:nth-child(1)");
    const res = { hidden: document.getElementById("arc-move-to-space").hidden, label: item.label };
    item.doCommand();
    menu.hidePopup();
    r(JSON.stringify(res));
  }, { once: true });
  menu.openPopup(gBrowser.selectedTab, "after_start");
});
"""
    res = json.loads(chrome(js))
    check(not res["hidden"] and "Home" in res["label"], f"tab context menu has Move to Space: {res}")
    st = state()
    check(
        st["tabs"][moving]["space"] == 0 and st["tabs"][moving]["hidden"],
        "Move to Space moves the tab to Home",
    )
    check(st["active"] == 2, "the window stays in the active space")
    check_only_active_visible(st, "after Move to Space")

    # The space menu with real mouse events: right-click and Ctrl+click (macOS) on an icon and the empty row.
    # Firefox's sidebar-main cancels a contextmenu event it does not know. menu.openPopup() misses that.
    ids = [s["id"] for s in json.loads(chrome("JSON.stringify(arcSpaces.spaces())"))]
    res = space_menu.open_menu(chrome, icon(2), "right")
    check(res["hit"], "the mouse point is on the icon")
    check(res["opened"] and res["state"] == "open", f"right-click opens the space menu: {res}")
    check(
        res["items"]
        == [
            "Rename…",
            "Colour",
            "Container",
            "Rules…",
            "New Folder…",
            "New Live Folder",
            "Delete Space…",
            "Import from Arc…",
        ],
        f"space menu: {res['items']}",
    )
    check(
        res["space"] == ids[2] and res["activeAfter"] == res["activeBefore"],
        f"menu for that icon, no switch: {res}",
    )
    space_menu.activate(chrome, "arc-space-menu-color-orange")
    ff("sleep", "0.3")
    check(state()["spaces"][2][2] == "orange", "context menu Colour changes the colour")

    res = space_menu.open_menu(chrome, icon(1), "ctrl")
    check(res["opened"] and res["space"] == ids[1], f"Ctrl+click opens the space menu: {res}")
    check(res["activeAfter"] == res["activeBefore"], "Ctrl+click does not switch the space")
    space_menu.close_menu(chrome)

    check(chrome('!document.getElementById("arc-spaces-more")'), "the space row has no ⋯ button")
    tips = chrome(TIPS_JS)
    names = [s[0] for s in state()["spaces"]]
    check(
        all(json.loads(tips)[i].startswith(name) for i, name in enumerate(names)),
        f"each icon has the space name as tooltip: {tips}",
    )
    for kind in ("right", "ctrl"):
        res = space_menu.open_menu(chrome, "#arc-spaces-icons", kind, at="start")
        check(res["hit"] and res["hitSpace"] is None, f"the mouse point is on the empty row: {res}")
        check(
            res["opened"]
            and res["space"] == res["activeBefore"]
            and res["activeAfter"] == res["activeBefore"],
            f"{kind} on the empty row opens the menu of the active space: {res}",
        )
        check(
            {"New Folder…", "New Live Folder", "Import from Arc…"} <= set(res["items"]),
            f"the menu of the empty row has the folder and import items: {res['items']}",
        )
        space_menu.close_menu(chrome)
    res = space_menu.open_menu(chrome, "#arc-spaces-add", "right")
    check(
        res["opened"] and res["space"] == res["activeBefore"], f"right-click on + opens the space menu: {res}"
    )
    space_menu.close_menu(chrome)

    # Rename (Ctrl+click on the third icon) opens the form with the name; Enter saves.
    *_, st = steps_states(
        "eval-chrome " + shlex.quote(space_menu.open_js(icon(2), "ctrl")),
        "eval-chrome " + shlex.quote(space_menu.activate_js("arc-space-menu-rename")),
        "sleep 0.5",
        "key Cmd+A",
        "type Lab",
        "key Enter",
        "sleep 0.3",
        STATE_STEP,
    )
    check(st["spaces"][2][0] == "Lab", f"Rename saves the new name: {st['spaces']}")


def test_autohide() -> None:
    chrome('Services.prefs.setBoolPref("arc.sidebar.autohide", true); return 1')
    ff("sleep", "0.4")
    (peek, after) = steps_states(
        "move 600 400",
        "move 1 400",
        "sleep 0.4",
        STATE_STEP,
        f"shot {SHOTS / 'autohide-peek.png'}",
        f"click {shlex.quote(icon(1))}",
        "sleep 0.4",
        STATE_STEP,
    )
    check(peek["bar"]["w"] > 150 and peek["bar"]["y"] > 0, "auto-hide overlay shows the space row")

    # The space menu in the overlay. The mouse then goes into the menu (out of the sidebar).
    # The menu and the overlay stay open; after the menu closes, the overlay hides.
    for kind, index in (("right", 0), ("ctrl", 2)):
        ff("steps", "move 600 400", "move 1 400", "sleep 0.4")
        res = space_menu.open_menu(chrome, icon(index), kind)
        check(res["peekAtOpen"] and res["opened"], f"overlay: {kind} opens the space menu: {res}")
        check(res["state"] == "open" and res["peekLater"], f"overlay: menu and overlay stay open: {res}")
        closed = space_menu.activate(
            chrome, "arc-space-menu-color-grey" if index == 0 else "arc-space-menu-color-orange"
        )
        check(closed == {"state": "closed", "peek": False}, f"overlay: hides after the menu closes: {closed}")

    check(after["active"] == 1, "a click on an icon in the overlay switches the space")
    check_only_active_visible(after, "switch in the overlay")
    chrome('Services.prefs.setBoolPref("arc.sidebar.autohide", false); return 1')
    ff("sleep", "0.4")


def test_second_window() -> None:
    js = """
const w = OpenBrowserWindow();
return new Promise((r) => {
  w.addEventListener("load", () => setTimeout(() => {
    const res = { ok: !!w.arcSpaces, spaces: w.arcSpaces?.spaces().length,
                  active: w.arcSpaces?.spaces().findIndex((s) => s.id === w.arcSpaces.active()),
                  hidden: w.gBrowser.tabs.filter((t) => t.hidden).length };
    w.arcSpaces?.switchTo(w.arcSpaces.spaces()[2].id);
    res.after = w.arcSpaces?.spaces().findIndex((s) => s.id === w.arcSpaces.active());
    res.mainActive = arcSpaces.spaces().findIndex((s) => s.id === arcSpaces.active());
    w.close();
    r(JSON.stringify(res));
  }, 1500), { once: true });
});
"""
    res = json.loads(chrome(js))
    check(res["ok"] and res["spaces"] == 3 and res["hidden"] == 0, f"second window has spaces: {res}")
    check(res["after"] == 2 and res["mainActive"] == 1, f"each window has its own active space: {res}")


def test_restart() -> tuple[dict, dict]:
    before = state()
    # A normal quit flushes and saves the session. `ff stop` sends SIGTERM, so do it first.
    chrome(
        "const dir = 'moz-src:///browser/components/sessionstore/';"
        " const { TabStateFlusher } = ChromeUtils.importESModule(dir + 'TabStateFlusher.sys.mjs');"
        " const { SessionSaver } = ChromeUtils.importESModule(dir + 'SessionSaver.sys.mjs');"
        " return TabStateFlusher.flushWindow(window).then(() => SessionSaver.run()).then(() => 1)"
    )
    ff("stop")
    ff("start", "--restore-session")
    ff("sleep", "3")
    after = state()
    check(after["spaces"] == before["spaces"], f"restart keeps the spaces: {after['spaces']}")
    check(after["active"] == before["active"], "restart keeps the active space")
    pairs = lambda st: sorted((t["url"], t["space"], t["hidden"]) for t in st["tabs"])  # noqa: E731
    check(
        pairs(after) == pairs(before),
        f"restart keeps the space of each tab:\n{pairs(before)}\n{pairs(after)}",
    )
    check_only_active_visible(after, "after restart")
    ff("shot", str(SHOTS / "after-restart.png"))
    return before, after


def test_delete() -> None:
    st = state()
    work = [t for t in st["tabs"] if t["space"] == 1]
    home = [t for t in st["tabs"] if t["space"] == 0]
    js = """
const asked = [];
arcSpaces.ask = (space, count, target) => { asked.push([space.name, count, target.name]); return "%s"; };
const choice = arcSpaces.deleteWithPrompt(arcSpaces.spaces()[%d].id);
return JSON.stringify({ asked, choice });
"""
    # Delete the active space Work, "move": its tabs go to Home, Home becomes active.
    res = json.loads(chrome(js % ("move", 1)))
    check(res["asked"] == [["Work", len(work), "Home"]], f"delete asks first: {res}")
    ff("sleep", "0.5")
    st = state()
    check([s[0] for s in st["spaces"]] == ["Home", "Lab"], f"Work is gone: {st['spaces']}")
    check(st["active"] == 0, "delete of the active space switches to the first space")
    check(len(in_space(st, 0)) == len(home) + len(work), "move: the tabs of Work are in Home")
    check_only_active_visible(st, "after delete (move)")

    # Cancel keeps the space.
    res = json.loads(chrome(js.replace('"%s"', "null") % 1))
    check(res["choice"] is None and len(state()["spaces"]) == 2, "cancel keeps the space")

    # Delete Lab, "close": its tabs close.
    n_lab = len(in_space(st, 1))
    n = len(st["tabs"])
    json.loads(chrome(js % ("close", 1)))
    ff("sleep", "0.5")
    st = state()
    check(
        len(st["spaces"]) == 1 and len(st["tabs"]) == n - n_lab,
        f"close: Lab and its tabs are gone: {st['tabs']}",
    )
    check(not chrome("arcSpaces.removeSpace(arcSpaces.spaces()[0].id)"), "the last space cannot be deleted")
    check(
        chrome('document.querySelectorAll("#arc-spaces-icons .arc-space-button").length') == 1,
        "one icon left",
    )


ROW_JS = """
const box = document.getElementById("arc-spaces-icons");
const b = box.getBoundingClientRect();
const add = document.getElementById("arc-spaces-add").getBoundingClientRect();
const side = document.querySelector("sidebar-main").getBoundingClientRect();
const active = box.querySelector(".arc-space-button[active]").getBoundingClientRect();
const hitAdd = document.elementFromPoint(add.x + add.width / 2, add.y + add.height / 2);
return JSON.stringify({
  n: box.children.length,
  compact: box.hasAttribute("compact"),
  widths: [...box.children].map((c) => Math.round(c.getBoundingClientRect().width)),
  scroll: box.scrollWidth > box.clientWidth,
  scrollLeft: box.scrollLeft,
  addVisible: add.width > 0 && add.right <= side.right + 0.5 && hitAdd?.closest?.("#arc-spaces-add") != null,
  activeVisible: active.left >= b.left - 0.5 && active.right <= b.right + 0.5,
  rowInSidebar: b.left >= side.left - 0.5 && add.right <= side.right + 0.5,
});
"""


def row_state() -> dict:
    return json.loads(chrome(ROW_JS))


def add_spaces(count: int) -> None:
    chrome(
        f"for (let i = 0; i < {count}; i++)"
        " arcSpaces.createSpace({ name: `Many ${i}`, icon: '🎨', color: 'blue' });"
        " return 1"
    )
    ff("sleep", "0.4")


def test_overflow() -> None:
    """Many spaces: the other spaces are dots (like Arc), "+" stays visible, the active icon is visible."""
    add_spaces(11)
    st = row_state()
    check(st["n"] == 12 and st["compact"], f"12 spaces: the row is compact: {st}")
    check(st["addVisible"] and st["rowInSidebar"], f"12 spaces: + is visible in the sidebar: {st}")
    check(sorted(st["widths"])[:-1] == [12] * 11, f"12 spaces: 11 dots and one full icon: {st['widths']}")
    ids = [s["id"] for s in json.loads(chrome("JSON.stringify(arcSpaces.spaces())"))]
    for index in (11, 0):
        chrome(f'arcSpaces.switchTo("{ids[index]}"); return 1')
        ff("sleep", "0.3")
        st = row_state()
        check(
            st["activeVisible"] and st["addVisible"],
            f"12 spaces, space {index + 1} active: icon and + visible: {st}",
        )
    ff("shot", str(SHOTS / "twelve-spaces.png"))
    tips = json.loads(chrome(TIPS_JS))
    check(tips[5].startswith("Many 4"), f"a dot has the space name as tooltip: {tips[5]}")

    add_spaces(18)
    ids = [s["id"] for s in json.loads(chrome("JSON.stringify(arcSpaces.spaces())"))]
    chrome(f'arcSpaces.switchTo("{ids[-1]}"); return 1')
    ff("sleep", "0.3")
    st = row_state()
    check(st["n"] == 30 and st["scroll"], f"30 spaces: the row scrolls: {st}")
    check(
        st["activeVisible"] and st["addVisible"] and st["rowInSidebar"],
        f"30 spaces: last space and + visible: {st}",
    )
    ff("shot", str(SHOTS / "thirty-spaces.png"))
    chrome(
        'const box = document.getElementById("arc-spaces-icons"); const r = box.getBoundingClientRect();'
        " window.synthesizeMouseEvent('mousemove', r.x + 5, r.y + r.height / 2, {},"
        " { isDOMEventSynthesized: false });"
        " box.dispatchEvent(new WheelEvent('wheel',"
        " { deltaY: -200, deltaMode: 0, bubbles: true, cancelable: true }));"
        " return 1"
    )
    ff("sleep", "0.3")
    after = row_state()
    check(
        after["scrollLeft"] < st["scrollLeft"],
        f"the mouse wheel scrolls the row: {st['scrollLeft']} -> {after['scrollLeft']}",
    )


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        # Like the user: Settings > Tabs and browsing > Browser layout > Vertical tabs.
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-spaces.uc.js" in loaded and "arc-spaces.uc.css" in loaded, f"loader: {loaded}")
        set_dark(True)
        test_create_and_switch()
        test_pinned_and_empty()
        test_menus()
        test_autohide()
        test_second_window()
        test_restart()
        set_dark(False)
        ff("key", "Ctrl+2")
        ff("sleep", "0.3")
        ff("shot", str(SHOTS / "work-light.png"))
        ff("key", "Ctrl+1")
        ff("sleep", "0.3")
        ff("shot", str(SHOTS / "home-light.png"))
        test_delete()
        test_overflow()
        print("PASS")
    finally:
        try:
            chrome(
                'Services.prefs.clearUserPref("ui.systemUsesDarkTheme");'
                ' Services.prefs.clearUserPref("arc.sidebar.autohide"); return 1'
            )
        finally:
            ff("stop")


if __name__ == "__main__":
    main()
