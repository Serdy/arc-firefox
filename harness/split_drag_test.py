#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of drag to split (chrome/arc/arc-split-view.uc.js, docs/decisions/0012-split-view.md).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). No other network.
Drags are trusted drag events through the pres shell (`startDragSessionForTests`, the session DataTransfer),
as in the Firefox browser tests. The Firefox tab drag code runs as for a mouse drag (row shift, drop). Checks:

- the zone logic: the pointer in the middle or at an edge of a row, the page half;
- sidebar: Firefox draws the dragged row under the pointer (Arc layout); a tab held over the middle of a tab
  shows the split mark, also when the pointer moves a little; the drop opens a split view
  (target left, dragged tab right, dragged tab focused); Firefox makes no tab group;
- the edge of a row and a drop without a hold reorder (no split view);
- a split view as the target shows the "full" mark; the drop changes nothing;
- a tab in an open folder: the split view stays in the folder; a folder row gets no split mark;
- the divider of the pinned section and the Essentials grid keep their drop rules;
- page: the left and the right half of the page; the current tab keeps its place and its section;
  a refused page drop (the current tab is in a split view) shows a note and changes nothing;
- the auto-hide sidebar; the pref arc.splitview.dragToSplit off gives the Firefox behaviour back.

Screenshots (dark and light): shots/split-drag/.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import async_js, check, chrome, chrome_json, ff, set_dark, wait_for  # noqa: E402
from split_view_test import Server, open_tab, select, state, tab_js  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "split-drag"
APP = ffcli.test_app()

# Start a tab drag and move it along points. The drag stays open for a screenshot; DROP_JS ends it.
# The events go through the pres shell (`dispatchDOMEventViaPresShellForTesting`, as EventUtils.sendDragEvent
# in the Firefox browser tests), with the DataTransfer of the drag session. So the Firefox tab drag code runs
# as for a mouse drag: the dragged row follows the pointer, and Firefox moves the other rows out of its way.
# A point: { to: <url> | "content" | "grid" | "line" | "label:<name>", at: "mid" | "edge" | <fraction>,
#            fx: <fraction of the content width>, dy: <pixels from the divider line>, hold: <ms>,
#            jitter: <pixels; the pointer moves up and down while it holds, like a hand> }.
# "mid": the pointer in the middle of the target row. "edge": the pointer 10 % into the near edge of the row.
# The target place comes from the row place of now (with the Firefox row shift) at each step.
DRAG_JS = """
const [srcUrl, points] = %s;
const ds = Cc["@mozilla.org/widget/dragservice;1"].getService(Ci.nsIDragService);
const now = (t) => t.linkedBrowser.currentURI.spec;
const byUrl = (u) => gBrowser.tabs.find((t) => now(t) === u);
const src = byUrl(srcUrl);
const rs = src.getBoundingClientRect();
const sx = rs.x + rs.width / 2, sy = rs.y + rs.height / 2;
const place = (p, from) => {
  if (p.to === "content") {
    const r = gBrowser.tabpanels.getBoundingClientRect();
    return [r.x + r.width * p.fx, r.y + r.height / 2];
  }
  if (p.to === "grid") {
    const r = document.getElementById("pinned-tabs-container").getBoundingClientRect();
    return [r.x + r.width / 2, r.y + r.height / 2];
  }
  if (p.to === "line") {
    const r = document.getElementById("arc-pins-line").getBoundingClientRect();
    return [r.x + r.width / 2, r.y + r.height / 2 + (p.dy || 0)];
  }
  let el;
  if (p.to.startsWith("label:")) {
    const g = gBrowser.tabGroups.find((x) => x.label === p.to.slice(6));
    el = g.labelElement.closest(".tab-group-label-container");
  } else {
    const t = byUrl(p.to);
    el = t.splitview ?? t;
  }
  const r = el.getBoundingClientRect();
  const above = from < r.y;
  let y;
  if (p.at === "mid") {
    y = r.y + r.height / 2;
  } else if (p.at === "edge") {
    y = above ? r.y + r.height * 0.1 : r.bottom - r.height * 0.1;
  } else {
    y = r.y + r.height * p.at;
  }
  return [r.x + r.width / 2, y];
};
const fire = (el, type, x, y, dt) => {
  const event = new DragEvent(type, { bubbles: true, cancelable: true,
    clientX: x, clientY: y, screenX: x + mozInnerScreenX, screenY: y + mozInnerScreenY, dataTransfer: dt });
  windowUtils.dispatchDOMEventViaPresShellForTesting(el, event);
  return event;
};
const send = (type, x, y, dt) => fire(document.elementFromPoint(x, y), type, x, y, dt);
const wait = (ms) => new Promise((res) => setTimeout(res, ms));
window.synthesizeMouseEvent("mousedown", sx, sy, { button: 0 }, { isDOMEventSynthesized: false });
ds.startDragSessionForTests(window, Ci.nsIDragService.DRAGDROP_ACTION_MOVE);
const session = ds.getCurrentSession(window);
const startDt = new DataTransfer();
send("dragstart", sx, sy, startDt);
session.dataTransfer = startDt;
const dt = () => session.dataTransfer;
let [x0, y0] = [sx, sy];
let last = src;
const over = (x, y) => {
  const el = document.elementFromPoint(x, y);
  if (el !== last) {
    send("dragenter", x, y, dt());
    fire(last, "dragleave", x, y, dt());
    last = el;
  }
  send("dragover", x, y, dt());
};
for (const p of points) {
  for (let i = 1; i <= 8; i++) {
    const [tx, ty] = place(p, y0);
    const x = x0 + ((tx - x0) * i) / 8, y = y0 + ((ty - y0) * i) / 8;
    over(x, y);
    await wait(25);
    if (i === 8) {
      [x0, y0] = [x, y];
    }
  }
  for (let t = 0, k = 0; t < (p.hold || 0); t += 50, k++) {
    const j = p.jitter ? (k %% 2 ? p.jitter : -p.jitter) : 0;
    over(x0, y0 + j);
    await wait(50);
  }
}
// The Firefox "new tab group" mark: call its trigger on the last target (the Firefox timer starts only
// when the pointer stops, and the hold above can stop it with moves).
let grouping = null;
const lastTo = points.at(-1).to;
if (points.at(-1).probe && byUrl(lastTo)) {
  const dnd = gBrowser.tabContainer.tabDragAndDrop;
  const el = byUrl(lastTo);
  dnd._triggerDragOverGrouping(el);
  grouping = el.hasAttribute("dragover-groupTarget");
  dnd._resetGroupTarget(el);
  gBrowser.tabContainer.removeAttribute("movingtab-group");
}
window.__arcTestDrag = { session, src, send, fire, x: x0, y: y0 };
const zoneEl = document.getElementById("arc-split-drop");
const ptr = document.elementFromPoint(x0, y0);
const dr = src.getBoundingClientRect();
return JSON.stringify({
  marks: [...document.querySelectorAll("[arc-split-target]")].map((el) => ({
    kind: el.getAttribute("arc-split-target"),
    urls: (el.tabs ?? [el]).map(now),
  })),
  source: src.getAttribute("arc-split-source"),
  // The dragged row is under the pointer (Firefox draws it there).
  underPointer: dr.top <= y0 && y0 <= dr.bottom,
  groupTarget: !!document.querySelector("[dragover-groupTarget]"),
  grouping,
  zone: ["arc-shown", "arc-active", "arc-side", "arc-refuse"].reduce(
    (o, a) => ({ ...o, [a]: zoneEl.getAttribute(a) }), {}),
  note: zoneEl.querySelector(".arc-split-drop-note").textContent,
  selected: now(gBrowser.selectedTab),
});
"""

DROP_JS = """
const { session, src, send, fire, x, y } = window.__arcTestDrag;
delete window.__arcTestDrag;
send("dragover", x, y, session.dataTransfer);
const drop = send("drop", x, y, session.dataTransfer);
// The platform gives dragend the drop result: "move" when a drop handler took the drop, else "none".
session.dataTransfer.dropEffect = drop.defaultPrevented ? "move" : "none";
fire(src, "dragend", x, y, session.dataTransfer);
session.endDragSession(true);
window.synthesizeMouseEvent("mouseup", x, y, { button: 0 }, { isDOMEventSynthesized: false });
await new Promise((res) => setTimeout(res, 500));
return JSON.stringify({ zoneShown: document.getElementById("arc-split-drop").hasAttribute("arc-shown"),
  marks: document.querySelectorAll("[arc-split-target], [arc-split-source]").length });
"""


def drag(src: str, *points: dict, shot: str | None = None) -> tuple[dict, dict]:
    """Drag src along the points, then drop. Returns (state during the drag, state after the drop)."""
    during = chrome_json(async_js(DRAG_JS % json.dumps([src, list(points)])))
    if shot:
        shots(shot)
    after = chrome_json(async_js(DROP_JS))
    check(not after["zoneShown"] and after["marks"] == 0, f"the drag marks go away after the drop: {after}")
    return during, after


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("sleep", "0.2")
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))
    set_dark(True)


def windows() -> int:
    return chrome("let n = 0; for (const w of Services.wm.getEnumerator('navigator:browser')) n++; return n")


def groups() -> list[str]:
    return chrome("return gBrowser.tabGroups.map((g) => g.label)")


def test_zone_logic() -> None:
    res = chrome_json(
        """
const s = arcSplitView;
const row = { top: 100, height: 40 };
return JSON.stringify({
  edge: s.edge,
  mid: s.zone(120, row),
  top: s.zone(105, row),
  bottom: s.zone(135, row),
  inTop: s.zone(110, row),
  inBottom: s.zone(130, row),
  flat: s.zone(100, { top: 100, height: 0 }),
  left: s.side(100, { left: 0, width: 1000 }),
  right: s.side(600, { left: 0, width: 1000 }),
  hold: s.holdMs,
});
"""
    )
    check(res["edge"] == 0.25, f"zone: the edge part of a row is 25 % (Zen): {res['edge']}")
    check(
        [res["mid"], res["inTop"], res["inBottom"]] == ["split", "split", "split"],
        f"zone: the middle of the row under the pointer splits: {res}",
    )
    check(
        [res["top"], res["bottom"], res["flat"]] == ["reorder", "reorder", "reorder"],
        f"zone: the edges reorder: {res}",
    )
    check([res["left"], res["right"]] == ["left", "right"], f"zone: page halves: {res}")
    check(res["hold"] == 300, f"zone: hold time {res['hold']} ms")


def test_row_split(srv: Server) -> list[str]:
    a, b, c = srv.url("row-a"), srv.url("row-b"), srv.url("row-c")
    for u in (a, b, c):
        open_tab(u)
    select(c)
    splits_before = len(state()["splits"])
    # A hand is never still: the pointer moves 3 px up and down while it holds.
    during, _ = drag(a, {"to": b, "at": "mid", "hold": 450, "jitter": 3, "probe": True}, shot="row-mark")
    check(during["underPointer"], f"row: Firefox draws the dragged row under the pointer: {during}")
    check(
        during["marks"] == [{"kind": "split", "urls": [b]}] and during["source"] == "split",
        f"row: the row under the pointer shows the split mark: {during}",
    )
    check(
        not during["groupTarget"] and during["grouping"] is False, f"row: no Firefox tab group mark: {during}"
    )
    wait_for(f"return {tab_js(a)}.splitview ? 1 : 0", "row: the drop opens a split view")
    st = state()
    check(
        [b, a] in st["splits"] and len(st["splits"]) == splits_before + 1,
        f"row: B left, A right: {st['splits']}",
    )
    check(st["selected"] == a, f"row: the dragged tab has the focus: {st['selected']}")
    check(st["active"] == [b, a], f"row: the split view is shown: {st['active']}")
    check(f"S:{b}|{a}" in st["rows"] and f"T:{c}" in st["rows"], f"row: one row for both tabs: {st['rows']}")
    check(groups() == [], f"row: Firefox makes no tab group: {groups()}")
    shots("row-split")
    return [a, b, c]


ORDER_JS = "return gBrowser.tabs.map((t) => t.linkedBrowser.currentURI.spec)"
RESTORE_JS = """
const order = %s;
order.forEach((u, i) => gBrowser.moveTabTo(gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === u),
  { tabIndex: i }));
return 1;
"""


def test_edges(srv: Server) -> None:
    d, e = srv.url("edge-d"), srv.url("edge-e")
    open_tab(d)
    open_tab(e)
    before = state()
    start = chrome(ORDER_JS)
    check(start.index(e) + 1 == start.index(d), f"edge: E is just above D: {start}")
    # The near edge of a row: no split mark, and the order stays. Firefox would make a tab group here.
    during, _ = drag(e, {"to": d, "at": "edge", "hold": 450})
    check(during["marks"] == [] and during["source"] is None, f"edge: no split mark at the edge: {during}")
    check(not during["groupTarget"], f"edge: no Firefox tab group mark: {during}")
    check(chrome(ORDER_JS) == start, f"edge: the near edge keeps the order: {chrome(ORDER_JS)}")
    # The far edge of a row: the Firefox reorder (E goes after D).
    during, _ = drag(e, {"to": d, "at": 0.9, "hold": 450})
    check(during["marks"] == [], f"edge: no split mark at the far edge: {during['marks']}")
    moved = chrome(ORDER_JS)
    check(moved.index(d) + 1 == moved.index(e), f"edge: the far edge moves E after D: {moved}")
    st = state()
    check(
        st["splits"] == before["splits"] and groups() == [], f"edge: no split view, no group: {st['splits']}"
    )
    chrome(RESTORE_JS % json.dumps(start))

    # The middle without a hold: no split mark. The rows do not move while the pointer is in the middle of
    # a row, so the drop goes to the gap that the list shows: here the old place of D.
    start = chrome(ORDER_JS)
    during, _ = drag(d, {"to": e, "at": "mid", "hold": 0})
    check(during["marks"] == [] and during["source"] is None, f"no hold: no split mark: {during}")
    check(chrome(ORDER_JS) == start, f"no hold: D goes back to the gap: {chrome(ORDER_JS)}")
    st = state()
    check(
        st["splits"] == before["splits"] and groups() == [],
        f"no hold: no split view, no group: {st['splits']}",
    )


def test_full(srv: Server, row: list[str]) -> None:
    a, b, _ = row
    f = srv.url("full-f")
    open_tab(f)
    before = state()
    during, _ = drag(f, {"to": b, "at": "mid", "hold": 450}, shot="row-full")
    check(
        during["marks"] == [{"kind": "full", "urls": [b, a]}],
        f"full: a split view shows the full mark: {during}",
    )
    st = state()
    check(st["splits"] == before["splits"], f"full: the drop adds no pane: {st['splits']}")
    check(st["rows"] == before["rows"], f"full: the dragged tab stays in its place: {st['rows']}")


def test_folders(srv: Server) -> None:
    f1, g1, h1, k1 = srv.url("folder-in"), srv.url("folder-drag"), srv.url("box-in"), srv.url("box-drag")
    for u in (f1, g1, h1, k1):
        open_tab(u)
    chrome(
        "const g = arcFolders.createFolder({ name: 'Work' });"
        f" arcFolders.moveTabToFolder({tab_js(f1)}, g); return 1"
    )
    wait_for(f"return {tab_js(f1)}.group?.label === 'Work' ? 1 : 0", "folder Work")
    select(k1)
    during, _ = drag(g1, {"to": f1, "at": "mid", "hold": 450})
    check(
        during["marks"] == [{"kind": "split", "urls": [f1]}],
        f"folder: a tab in a folder shows the mark: {during}",
    )
    wait_for(f"return {tab_js(g1)}.splitview ? 1 : 0", "folder: the drop opens a split view")
    st = state()
    folder = next((r for r in st["rows"] if r.startswith("G:Work")), "")
    check(f"S:{f1}|{g1}" in folder, f"folder: the split view is in the folder: {folder}")

    # A collapsed folder row: no split mark (a drop there goes into the folder, Firefox).
    chrome(
        "const g = arcFolders.createFolder({ name: 'Box' });"
        f" arcFolders.moveTabToFolder({tab_js(h1)}, g); return 1"
    )
    wait_for(f"return {tab_js(h1)}.group?.label === 'Box' ? 1 : 0", "folder Box")
    select(k1)
    chrome("gBrowser.tabGroups.find((g) => g.label === 'Box').collapsed = true; return 1")
    before = state()
    during, _ = drag(k1, {"to": "label:Box", "at": 0.5, "hold": 450})
    check(during["marks"] == [], f"folder row: no split mark: {during['marks']}")
    check(state()["splits"] == before["splits"], "folder row: no split view")
    chrome("gBrowser.tabGroups.find((g) => g.label === 'Box').collapsed = false; return 1")


def test_divider_and_grid(srv: Server) -> None:
    m, n = srv.url("line-m"), srv.url("grid-n")
    open_tab(n)
    open_tab(m)
    pin = tab_js(srv.url("row-c"))
    chrome(f"arcSpacePins.pin([{pin}]); return 1")
    wait_for(
        f"return SessionStore.getCustomTabValue({pin}, 'arcSpacePinned') === '1' ? 1 : 0",
        "a pinned tab for the divider",
    )
    before = state()
    during, _ = drag(m, {"to": "line", "dy": 0, "hold": 450})
    check(during["marks"] == [], f"divider: no split mark on the divider: {during['marks']}")
    wait_for(
        f"return SessionStore.getCustomTabValue({tab_js(m)}, 'arcSpacePinned') === '1' ? 1 : 0",
        "divider: a drop just above the line pins the tab",
    )
    check(state()["splits"] == before["splits"], "divider: no split view")

    ess = srv.url("grid-tile")
    open_tab(ess)
    chrome(f"gBrowser.pinTab({tab_js(ess)}); return 1")
    wait_for(f"return {tab_js(ess)}.pinned ? 1 : 0", "an Essential in the grid")
    during, _ = drag(n, {"to": "grid", "hold": 450})
    check(during["marks"] == [], f"grid: no split mark over the Essentials grid: {during['marks']}")
    wait_for(f"return {tab_js(n)}.pinned ? 1 : 0", "grid: the drop makes an Essential")
    check(state()["splits"] == before["splits"], "grid: no split view")


def test_page(srv: Server) -> None:
    p1, p2, q1, q2 = srv.url("page-cur"), srv.url("page-drag"), srv.url("page-cur2"), srv.url("page-drag2")
    for u in (p2, p1, q2, q1):
        open_tab(u)
    chrome(f"arcSpacePins.pin([{tab_js(p1)}]); return 1")
    select(p1)
    during, _ = drag(p2, {"to": "content", "fx": 0.25, "hold": 300}, shot="page-left")
    z = during["zone"]
    check(
        z["arc-shown"] == ""
        and z["arc-active"] == ""
        and z["arc-side"] == "left"
        and z["arc-refuse"] is None,
        f"page: the left half shows: {z}",
    )
    check(
        during["selected"] == p1,
        f"page: the page shows the current tab during the drag: {during['selected']}",
    )
    wait_for(f"return {tab_js(p2)}.splitview ? 1 : 0", "page: the drop opens a split view")
    st = state()
    check(st["active"] == [p2, p1] and st["selected"] == p2, f"page: dragged tab left, focused: {st}")
    check(f"S:{p2}|{p1}" in st["pinned"], f"page: the current tab keeps its section (pinned): {st['pinned']}")
    shots("page-left-split")

    select(q1)
    during, _ = drag(q2, {"to": "content", "fx": 0.75, "hold": 300}, shot="page-right")
    check(during["zone"]["arc-side"] == "right", f"page: the right half shows: {during['zone']}")
    wait_for(f"return {tab_js(q2)}.splitview ? 1 : 0", "page: the right drop opens a split view")
    st = state()
    check(
        st["active"] == [q1, q2] and st["selected"] == q2, f"page: current tab left, dragged tab right: {st}"
    )
    check(
        f"S:{q1}|{q2}" in st["today"], f"page: the split view is unpinned like the current tab: {st['today']}"
    )

    # The current tab is in a split view: the page shows a note, and the drop changes nothing.
    r1 = srv.url("page-refused")
    open_tab(r1)
    select(q1)
    before = state()
    during, after = drag(r1, {"to": "content", "fx": 0.75, "hold": 300}, shot="page-refused")
    check(
        during["zone"]["arc-refuse"] == "" and "2 tabs" in during["note"],
        f"page: refused with a note: {during}",
    )
    st = state()
    check(st["splits"] == before["splits"], f"page: the refused drop adds no pane: {st['splits']}")
    check(windows() == 1, "page: the refused drop opens no window")

    # The dragged tab is the current tab: no drop zone. The drop goes back on the sidebar.
    select(r1)
    during, _ = drag(r1, {"to": "content", "fx": 0.5, "hold": 100}, {"to": r1, "at": 0.5})
    check(during["zone"]["arc-shown"] is None, f"page: no drop zone for the current tab: {during['zone']}")
    check(windows() == 1, "page: no new window")


def test_autohide(srv: Server) -> None:
    u, v = srv.url("hide-u"), srv.url("hide-v")
    open_tab(v)
    open_tab(u)
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")
    chrome("arcSidebar.show(); return 1")
    wait_for("return arcSidebar.peeking() ? 1 : 0", "auto-hide: the sidebar shows over the page")
    ff("sleep", "0.4")
    during, _ = drag(u, {"to": v, "at": "mid", "hold": 450}, shot="autohide-mark")
    check(during["marks"] == [{"kind": "split", "urls": [v]}], f"auto-hide: the split mark: {during}")
    wait_for(f"return {tab_js(u)}.splitview ? 1 : 0", "auto-hide: the drop opens a split view")
    check(state()["active"] == [v, u], "auto-hide: B left, A right")
    chrome("arcSidebar.hide(); arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")


def test_pref_off(srv: Server) -> None:
    w1, w2 = srv.url("off-a"), srv.url("off-b")
    open_tab(w2)
    open_tab(w1)
    chrome('Services.prefs.setBoolPref("arc.splitview.dragToSplit", false); return 1')
    try:
        before = state()
        during, _ = drag(w1, {"to": w2, "at": "mid", "hold": 450, "probe": True})
        check(during["marks"] == [] and during["zone"]["arc-shown"] is None, f"pref off: no marks: {during}")
        check(during["grouping"] is True, f"pref off: Firefox shows its tab group mark: {during}")
        check(state()["splits"] == before["splits"], "pref off: no split view")
    finally:
        chrome('Services.prefs.clearUserPref("arc.splitview.dragToSplit"); return 1')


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
        check(chrome("return !!document.getElementById('arc-split-drop')"), "the page drop zone exists")
        test_zone_logic()
        row = test_row_split(srv)
        test_edges(srv)
        test_full(srv, row)
        test_folders(srv)
        test_divider_and_grid(srv)
        test_page(srv)
        test_autohide(srv)
        test_pref_off(srv)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
