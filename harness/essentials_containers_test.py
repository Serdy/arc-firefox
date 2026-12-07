#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of Essentials per container (docs/decisions/0014-essentials-per-container.md).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
Spaces: Home and Studio (no container), Work (container A), Lab (container B).
Checks:

- grids: Home and Studio share the default grid; Work and Lab each have their own grid; a space switch
  shows the grid of its container and hides the other Essentials (hidden, no size, not in visibleTabs);
- "Add to Essentials" (real right-click) adds the tab to the grid of its container; "Remove from Essentials"
  makes it a normal tab of the space, in its container;
- a selected Essential of another grid switches to a space of that grid; a space switch with a selected
  Essential of another grid selects a tab of the new space;
- cookies: an Essential in Work sends the Work cookie, the same URL in Home does not;
- Cmd+W on an Essential in a container: reset, unload; the next load uses the container cookie;
- "Copy Essentials from No Container" (space menu, Container submenu): the default grid opens again in the
  container, unloaded; then the item is disabled;
- drag: a tab dropped on the grid becomes an Essential of its container; a drag reorder in the tab list
  gives the same result as with the pref off (the hidden Essentials do not change the drop index);
- restart with and without session restore: each space shows the same grid;
- pref arc.essentials.perContainer off: one global grid (all Essentials in all spaces); on again: grids.

Screenshots (dark and light): shots/essentials-containers/.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
import space_menu  # noqa: E402
from essentials_test import (  # noqa: E402
    CONTEXT_JS,
    DRAG_JS,
    FLUSH_JS,
    activate,
    async_js,
    check,
    chrome,
    chrome_json,
    ff,
    set_dark,
    wait_for,
)
from space_containers_test import STUBS_JS, Server, container_menu, space_id, tab_js, wait_loaded  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "essentials-containers"
APP = ffcli.test_app()
PREF = "arc.essentials.perContainer"

GRID_JS = """
const u = (t) => (!t.linkedPanel && SessionStore.getLazyTabValue(t, "url"))
  || arcEssentials.essentialUrl(t) || t.linkedBrowser.currentURI.spec;
const pinned = gBrowser.tabs.filter((t) => t.pinned && !t.closing);
return JSON.stringify({
  active: arcSpaces.spaces().find((s) => s.id === arcSpaces.active()).name,
  shown: pinned.filter((t) => !t.hidden).map((t) => [u(t), t.userContextId]),
  hidden: pinned.filter((t) => t.hidden).map((t) => [u(t), t.userContextId]),
  sized: pinned.filter((t) => !t.hidden).every((t) => t.getBoundingClientRect().width > 0),
  noSize: pinned.filter((t) => t.hidden).every((t) => t.getBoundingClientRect().width === 0),
  inVisible: pinned.filter((t) => t.hidden).some((t) => gBrowser.visibleTabs.includes(t)),
  marked: pinned.filter((t) => t.hidden).every((t) => t.hasAttribute("arc-other-grid")),
  firstShown: pinned.findIndex((t) => t.hidden) < 0
    || pinned.slice(pinned.findIndex((t) => t.hidden)).every((t) => t.hidden),
  selected: gBrowser.selectedTab.pinned ? "E:" + u(gBrowser.selectedTab) : "T:" + u(gBrowser.selectedTab),
  line: pinned.filter((t) => !t.hidden)
    .map((t) => getComputedStyle(t.querySelector(".tab-context-line")).display),
});
"""


def grid(space: str | None = None) -> dict:
    if space:
        chrome(f"arcSpaces.switchTo({json.dumps(space_id(space))}); return 1")
    return chrome_json(GRID_JS)


def shown(st: dict) -> list:
    return [[u.split("/", 3)[-1], c] for u, c in st["shown"]]


def open_page(srv: Server, space: str, path: str) -> str:
    """A new tab in a space (its container), loaded and selected. Returns the URL."""
    chrome(f"arcSpaces.switchTo({json.dumps(space_id(space))}); BrowserCommands.openTab(); return 1")
    url = srv.url(path)
    ff("open", url)
    wait_loaded(url)
    return url


def tab_sel(url: str) -> str:
    """A CSS selector for the tab of a URL (the test marks it)."""
    chrome(
        f"document.querySelectorAll('[arc-test-tab]').forEach((t) => t.removeAttribute('arc-test-tab'));"
        f" {tab_js(url)}.setAttribute('arc-test-tab', 'true'); return 1"
    )
    return ".tabbrowser-tab[arc-test-tab]"


def menu(selector: str) -> dict:
    return chrome_json(async_js(CONTEXT_JS % json.dumps([selector])))


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))


def setup() -> tuple[int, int]:
    chrome(STUBS_JS)
    chrome(
        'arcSpaces.createSpace({name: "Studio", icon: "🔬", color: "green"});'
        ' arcSpaces.createSpace({name: "Work", icon: "💼", color: "blue"});'
        ' arcSpaces.createSpace({name: "Lab", icon: "🌱", color: "teal"}); return 1'
    )
    ids = []
    for name in ("Work", "Lab"):
        sid = json.dumps(space_id(name))
        ids.append(
            chrome(
                f"const c = arcSpaceContainers.newContainer({sid}, {json.dumps(name)});"
                f" arcSpaceContainers.setContainer({sid}, c, {{reopenTabs: false}}); return c"
            )
        )
    check(all(ids) and ids[0] != ids[1], f"two containers: {ids}")
    check(chrome(f'return Services.prefs.getBoolPref("{PREF}", true)'), "the pref is on by default")
    return ids[0], ids[1]


def test_grids(srv: Server, a: int, b: int) -> None:
    for path in ("/p/mail", "/p/cal", "/show"):
        url = open_page(srv, "Home", path)
        chrome(f"arcEssentials.add([{tab_js(url)}]); return 1")
    st = grid("Home")
    check(shown(st) == [["p/mail", 0], ["p/cal", 0], ["show", 0]], f"Home: the default grid: {shown(st)}")
    st = grid("Studio")
    check(shown(st) == [["p/mail", 0], ["p/cal", 0], ["show", 0]], f"Studio shares the default grid: {st}")
    st = grid("Work")
    check(st["shown"] == [] and len(st["hidden"]) == 3, f"Work: an empty grid: {st}")
    check(st["noSize"] and not st["inVisible"] and st["marked"], f"the other Essentials are hidden: {st}")
    shots("work-empty")

    # "Add to Essentials" with a real right-click on a tab of Work: the grid of its container.
    url = open_page(srv, "Work", "/p/docs")
    res = menu(tab_sel(url))
    check(
        res["opened"] and "arc-essentials-add" in res["visible"], f"the tab menu has Add to Essentials: {res}"
    )
    activate("arc-essentials-add")
    st = grid()
    check(shown(st) == [["p/docs", a]], f"Work: the new Essential is in its grid: {shown(st)}")
    check(st["sized"] and st["firstShown"], f"the visible Essentials are the first pinned tabs: {st}")
    check(st["line"] == ["none"], f"no container line on an Essential of the space container: {st['line']}")
    url = open_page(srv, "Lab", "/p/news")
    menu(tab_sel(url))
    activate("arc-essentials-add")
    st = grid()
    check(shown(st) == [["p/news", b]], f"Lab: its own grid: {shown(st)}")
    check(len(st["hidden"]) == 4, f"Lab hides the default and Work grids: {st['hidden']}")
    st = grid("Work")
    check(shown(st) == [["p/docs", a]], f"Work: only its grid: {shown(st)}")
    shots("work")
    st = grid("Home")
    check(
        shown(st) == [["p/mail", 0], ["p/cal", 0], ["show", 0]] and st["firstShown"],
        f"Home: the same default grid, in its order: {shown(st)}",
    )
    shots("home")

    # Remove from Essentials (real right-click on the tile).
    url = open_page(srv, "Work", "/p/tmp")
    chrome(f"arcEssentials.add([{tab_js(url)}]); return 1")
    check(shown(grid()) == [["p/docs", a], ["p/tmp", a]], "Work: a second Essential")
    res = menu(tab_sel(url))
    check(res["visible"] == ["arc-essentials-remove"], f"the tile menu: {res['visible']}")
    activate("arc-essentials-remove")
    st = grid()
    info = chrome_json(
        f"const t = {tab_js(url)}; return JSON.stringify({{pinned: t.pinned, ucid: t.userContextId,"
        " space: arcSpaces.spaceOf(t) === arcSpaces.active(), hidden: t.hidden})"
    )
    check(shown(st) == [["p/docs", a]], f"Remove from Essentials: the tile goes: {shown(st)}")
    check(
        info == {"pinned": False, "ucid": a, "space": True, "hidden": False},
        f"the removed tab is a normal tab of Work, in its container: {info}",
    )


def test_select(a: int) -> None:
    grid("Home")
    chrome(f"gBrowser.selectedTab = gBrowser.tabs.find((t) => t.pinned && t.userContextId === {a}); return 1")
    st = grid()
    check(
        st["active"] == "Work" and st["selected"].endswith("/p/docs"),
        f"a selected Essential of another grid switches to its space: {st['active']} {st['selected']}",
    )
    st = grid("Home")
    check(
        st["active"] == "Home" and st["selected"].startswith("T:") and len(st["shown"]) == 3,
        f"a space switch away from a selected Essential of another grid selects a tab of the space: {st}",
    )
    check(any(u.endswith("/p/docs") for u, _ in st["hidden"]), "the Work Essential is hidden again")


def test_cookies(srv: Server, a: int) -> None:
    # The cookie of Work, set in a normal tab of Work (container A).
    open_page(srv, "Work", "/set/Work")
    open_page(srv, "Home", "/set/home")
    url = open_page(srv, "Work", "/show")
    chrome("arcEssentials.add([gBrowser.selectedTab]); return 1")
    titles = chrome_json(
        async_js(
            f"""
const tabs = gBrowser.tabs.filter((t) => t.pinned && arcEssentials.essentialUrl(t) === {json.dumps(url)});
const out = {{}};
for (const t of tabs) {{
  t.linkedBrowser.reload();
}}
await new Promise((r) => setTimeout(r, 1500));
for (const t of tabs) out[t.userContextId] = t.linkedBrowser.contentTitle;
return JSON.stringify(out);
"""
        )
    )
    check(
        titles.get(str(a)) == "C:who=Work" and titles.get("0") == "C:who=home",
        f"cookies: the same Essential URL in Work and Home sends the cookie of its container: {titles}",
    )


def test_cmd_w(srv: Server, a: int) -> None:
    chrome(f"arcSpaces.switchTo({json.dumps(space_id('Work'))}); return 1")
    show = srv.url("/show")
    sel = (
        f"gBrowser.tabs.find((t) => t.pinned && t.userContextId === {a}"
        f" && arcEssentials.essentialUrl(t) === {json.dumps(show)})"
    )
    chrome(f"gBrowser.selectedTab = {sel}; return 1")
    other = srv.url("/p/other")
    ff("open", other)
    wait_for(f"return {sel}.hasAttribute('arc-essential-changed') ? 1 : 0", "the Essential left its page")
    ff("key", "Cmd+W")
    wait_for(f"const t = {sel}; return t.hasAttribute('pending') && !t.selected ? 1 : 0", "Cmd+W unloads it")
    st = chrome_json(
        f"const t = {sel}; const s = JSON.parse(SessionStore.getTabState(t));"
        " return JSON.stringify({url: s.entries.map((e) => e.url), ucid: t.userContextId,"
        " changed: t.hasAttribute('arc-essential-changed'), space: arcSpaces.active()})"
    )
    check(
        st["url"] == [show] and st["ucid"] == a and not st["changed"],
        f"Cmd+W: back to the Essential URL, in its container: {st}",
    )
    chrome(f"gBrowser.selectedTab = {sel}; return 1")
    wait_for(
        f"const t = {sel}; return !t.hasAttribute('pending') && t.linkedBrowser.contentTitle.startsWith('C:')"
        " ? t.linkedBrowser.contentTitle : 0",
        "the Essential loads again",
    )
    title = chrome(f"return {sel}.linkedBrowser.contentTitle")
    check(title == "C:who=Work", f"the reset Essential loads with the container cookie: {title!r}")


def test_copy(b: int) -> None:
    sub = container_menu("Lab")
    item = next((i for i in sub["items"] if i["id"] == "arc-space-container-copy-essentials"), None)
    check(item is not None and not item["disabled"], f"Lab: 'Copy Essentials from No Container': {item}")
    space_menu.activate(chrome, "arc-space-container-copy-essentials")
    st = grid("Lab")
    check(
        shown(st) == [["p/news", b], ["p/mail", b], ["p/cal", b], ["show", b]],
        f"Lab: the default grid is copied into its container: {shown(st)}",
    )
    lazy = chrome(
        f"return gBrowser.tabs.filter((t) => t.pinned && t.userContextId === {b}).slice(1)"
        ".every((t) => t.hasAttribute('pending') && arcEssentials.essentialUrl(t))"
    )
    check(lazy, "the copies are unloaded and have their Essential URL")
    st = grid("Home")
    check(
        len(st["shown"]) == 3 and all(c == 0 for _, c in st["shown"]), f"Home keeps its grid: {st['shown']}"
    )
    sub = container_menu("Lab")
    item = next(i for i in sub["items"] if i["id"] == "arc-space-container-copy-essentials")
    check(item["disabled"], "a second copy has nothing to do: the item is disabled")
    space_menu.close_menu(chrome)
    container_menu("Home")
    hidden = chrome('return document.getElementById("arc-space-container-copy-essentials").hidden')
    space_menu.close_menu(chrome)
    check(hidden, "a space without a container has no copy item")


REORDER_JS = """
const ds = Cc["@mozilla.org/widget/dragservice;1"].getService(Ci.nsIDragService);
const vis = () => gBrowser.visibleTabs.filter((t) => !t.pinned);
const name = (t) => t.linkedBrowser.currentURI.spec.split("/").pop();
const before = vis().map(name);
const src = vis()[3], dst = vis()[0];
const centre = (el, f) => {
  const r = el.getBoundingClientRect();
  return [r.x + r.width / 2, r.y + r.height * f];
};
const [sx, sy] = centre(src, 0.5);
const [tx, ty] = centre(dst, 0.2);
ds.startDragSessionForTests(window, Ci.nsIDragService.DRAGDROP_ACTION_MOVE);
const session = ds.getCurrentSession(window);
const dt = new DataTransfer();
const ev = (type, el, x, y) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true,
  clientX: x, clientY: y, screenX: x + mozInnerScreenX, screenY: y + mozInnerScreenY, dataTransfer: dt }));
window.synthesizeMouseEvent("mousedown", sx, sy, { button: 0 }, { isDOMEventSynthesized: false });
ev("dragstart", src, sx, sy);
session.dataTransfer = dt;
for (let i = 1; i <= 10; i++) {
  const x = sx + ((tx - sx) * i) / 10, y = sy + ((ty - sy) * i) / 10;
  ev("dragover", document.elementFromPoint(x, y), x, y);
  await new Promise((res) => setTimeout(res, 50));
}
const target = document.elementFromPoint(tx, ty);
ev("dragover", target, tx, ty);
ev("drop", target, tx, ty);
ev("dragend", src, tx, ty);
session.endDragSession(true);
window.synthesizeMouseEvent("mouseup", tx, ty, { button: 0 }, { isDOMEventSynthesized: false });
await new Promise((res) => setTimeout(res, 500));
const after = vis().map(name);
// The move as positions: the place in "before" of each tab in "after".
const moved = after.map((n) => before.indexOf(n));
return JSON.stringify({ before, after, moved, pinned: src.pinned,
  hidden: gBrowser.tabs.filter((t) => t.pinned && t.hidden).length });
"""


def test_drag(srv: Server, a: int) -> None:
    chrome(f"arcSpaces.switchTo({json.dumps(space_id('Work'))}); return 1")
    url = open_page(srv, "Work", "/p/shop")
    res = chrome_json(async_js(DRAG_JS % json.dumps([url])))
    check(res["pinned"] and res["inGrid"], f"a tab dropped on the Work grid becomes an Essential: {res}")
    st = grid()
    check(["p/shop", a] in shown(st), f"it is in the Work grid: {shown(st)}")
    for name in ("r1", "r2", "r3", "r4"):
        open_page(srv, "Work", f"/p/{name}")
    on = chrome_json(async_js(REORDER_JS))
    chrome(f'Services.prefs.setBoolPref("{PREF}", false); return 1')
    wait_for(
        "return gBrowser.tabs.every((t) => !t.pinned || !t.hidden) ? 1 : 0", "pref off: no hidden Essentials"
    )
    off = chrome_json(async_js(REORDER_JS))
    chrome(f'Services.prefs.clearUserPref("{PREF}"); return 1')
    wait_for("return gBrowser.tabs.some((t) => t.pinned && t.hidden) ? 1 : 0", "pref on: grids again")
    check(
        on["hidden"] > 0 and off["hidden"] == 0,
        f"the reorder runs with and without hidden Essentials: {on} {off}",
    )
    check(on["before"] != on["after"] and not on["pinned"], f"the drag reorders the tab list: {on}")
    check(
        on["moved"] == off["moved"],
        f"hidden Essentials do not change the drop: {on['moved']} == {off['moved']}",
    )


def snapshot() -> dict:
    out = {}
    for name in ("Home", "Studio", "Work", "Lab"):
        out[name] = shown(grid(name))
    return out


def test_restart(srv: Server) -> None:
    chrome(f"arcSpaces.switchTo({json.dumps(space_id('Work'))}); return 1")
    before = snapshot()
    chrome(f"arcSpaces.switchTo({json.dumps(space_id('Work'))}); return 1")
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for(
        "return window.arcSpaces && gBrowser.tabs.some((t) => t.pinned) ? 1 : 0", "the session comes back"
    )
    ff("sleep", "1")
    st = grid()
    check(st["active"] == "Work", f"restart: Work is active: {st['active']}")
    check(shown(st) == before["Work"], f"restart: the Work grid: {shown(st)}")
    check(st["noSize"] and st["marked"] and st["firstShown"], f"restart: the other grids are hidden: {st}")
    chrome(STUBS_JS)
    after = snapshot()
    check(after == before, f"restart with session restore: the same grids: {after}")
    shots("restart")

    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start"))
    wait_for(
        "return window.arcSpaces && gBrowser.tabs.some((t) => t.pinned) ? 1 : 0", "pinned tabs come back"
    )
    ff("sleep", "1")
    chrome(STUBS_JS)
    after = snapshot()
    check(after == before, f"restart without session restore: the same grids: {after}")


def test_pref_off() -> None:
    total = chrome("return gBrowser.tabs.filter((t) => t.pinned).length")
    chrome(f'Services.prefs.setBoolPref("{PREF}", false); return 1')
    wait_for("return gBrowser.tabs.every((t) => !t.pinned || !t.hidden) ? 1 : 0", "pref off")
    for name in ("Home", "Work", "Lab"):
        st = grid(name)
        check(
            len(st["shown"]) == total and not st["hidden"], f"pref off: {name} shows all {total} Essentials"
        )
    shots("pref-off")
    chrome(f'Services.prefs.clearUserPref("{PREF}"); return 1')
    wait_for("return gBrowser.tabs.some((t) => t.pinned && t.hidden) ? 1 : 0", "pref on")
    st = grid("Home")
    check(all(c == 0 for _, c in st["shown"]), f"pref on: Home shows the default grid again: {shown(st)}")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = Server()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
        a, b = setup()
        test_grids(srv, a, b)
        test_select(a)
        test_cookies(srv, a)
        test_cmd_w(srv, a)
        test_copy(b)
        test_drag(srv, a)
        test_restart(srv)
        test_pref_off()
        set_dark(True)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
