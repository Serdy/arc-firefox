#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of space pins (chrome/arc/arc-space-pins.uc.js and .uc.css). Decision: 0008.

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
Checks:

- layout: space header, pinned rows, the divider with "Clear", "+ New Tab", unpinned rows, in this order;
  the Firefox "+ New Tab" buttons are hidden,
- tab context menu (real right-click events): "Pin Tab", "Unpin Tab" next to "Add to Essentials",
- drag across the divider (Firefox drop code, scripted drag events): pin and unpin,
- "+ New Tab" (real click) opens the Cmd+T box; a new tab opens at the top of the unpinned section;
  "New Tab Below" stays below its tab; a link of a pinned tab opens with the unpinned tabs,
- the pinned URL: the dot, "Reset to Pinned URL", "Replace Pinned URL with Current",
- Cmd+W and the close button of a pinned row: the tab stays, goes back to its pinned URL, unloads
  (no request),
- "Clear" (real click): the unpinned tabs close, the pinned tabs stay; Undo Close Tab,
- folders are in the pinned section; a tab moved into a folder is pinned,
- spaces: each space has its own sections and header; the auto-hide overlay shows them,
- auto-archive: unpinned tabs not used for 12 hours close; pinned tabs stay; the first 12 hours after an
  update close nothing,
- restart with session restore: sections, order, pinned URLs and the dot stay; migration of older tabs.

Screenshots (dark and light): shots/space-pins/.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import (  # noqa: E402
    CLICK_JS,
    FLUSH_JS,
    Server,
    async_js,
    check,
    chrome,
    chrome_json,
    ff,
    set_dark,
    wait_for,
)

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "space-pins"
APP = ffcli.test_app()

STATE_JS = """
const r = (el) => {
  if (!el) return null;
  const b = el.getBoundingClientRect();
  return { x: b.x, y: b.y, w: b.width, h: b.height, bottom: b.bottom };
};
const url = (t) => arcEssentials.tabUrl(t);
const s = arcSpacePins.sections();
const row = (t) => ({
  url: url(t),
  pinnedUrl: arcEssentials.essentialUrl(t),
  value: SessionStore.getCustomTabValue(t, "arcSpacePinned"),
  changed: t.hasAttribute("arc-essential-changed"),
  dot: getComputedStyle(t.querySelector(".tab-content"), "::before").content !== "none",
  pending: t.hasAttribute("pending") || !t.linkedPanel,
  selected: t.selected,
  hidden: t.hidden,
  rect: r(t),
});
const item = (el) => el.tagName === "tab-group" ? { folder: el.label, rect: r(el) } : row(el);
const display = (id) => {
  const el = document.getElementById(id);
  return el ? getComputedStyle(el).display : null;
};
return JSON.stringify({
  layout: document.documentElement.hasAttribute("arc-sidebar"),
  active: arcSpaces.active(),
  spaceName: document.querySelector("#arc-space-header .arc-space-header-name").value,
  spaceIcon: document.querySelector("#arc-space-header .arc-space-header-icon").value,
  header: r(arcSpacePins.header),
  line: r(document.getElementById("arc-pins-line")),
  clear: {
    hidden: document.getElementById("arc-pins-clear").hidden,
    rect: r(document.getElementById("arc-pins-clear")),
  },
  newTab: r(document.getElementById("arc-pins-newtab")),
  firefoxNewTab: [display("vertical-tabs-newtab-button"), display("tabs-newtab-button")],
  pinned: s.pinned.map(item),
  today: s.today.map(item),
  selected: url(gBrowser.selectedTab),
  count: gBrowser.tabs.length,
  allTabsOk: gBrowser.tabs.every((t) => t.tagName === "tab"),
});
"""


def state() -> dict:
    return chrome_json(STATE_JS)


def urls(items: list[dict]) -> list[str]:
    return [i.get("url") or f"folder:{i.get('folder')}" for i in items]


def row_sel(url: str) -> str:
    return f'#tabbrowser-arrowscrollbox .tabbrowser-tab[arc-test-url="{url}"]'


def mark_rows() -> None:
    """Give each tab row its URL as an attribute, for CSS selectors in the test."""
    chrome("for (const t of gBrowser.tabs) t.setAttribute('arc-test-url', arcEssentials.tabUrl(t)); return 1")


def click(selector: str) -> dict:
    return chrome_json(async_js(CLICK_JS % json.dumps([selector, 0])))


def click_close_button(url: str) -> dict:
    """Real mouse events on the close button of a row (hover first: the button shows on hover)."""
    mark_rows()
    js = """
const [selector] = %s;
const tab = document.querySelector(selector);
const tb = tab.getBoundingClientRect();
const real = { isDOMEventSynthesized: false };
window.synthesizeMouseEvent("mousemove", tb.x + tb.width / 2, tb.y + tb.height / 2, {}, real);
await new Promise((res) => setTimeout(res, 200));
const el = tab.querySelector(".tab-close-button");
const b = el.getBoundingClientRect();
const x = b.x + b.width / 2, y = b.y + b.height / 2;
const hit = document.elementFromPoint(x, y);
const send = (type) => window.synthesizeMouseEvent(type, x, y, { button: 0 }, real);
send("mousemove"); send("mousedown"); send("mouseup");
await new Promise((res) => setTimeout(res, 300));
return JSON.stringify({ hit: el === hit || el.contains(hit), icon: getComputedStyle(el).listStyleImage });
"""
    return chrome_json(async_js(js % json.dumps([row_sel(url)])))


MENU_IDS = [
    "arc-space-pin",
    "arc-space-unpin",
    "arc-essentials-add",
    "arc-essentials-remove",
    "arc-essentials-reset",
    "arc-essentials-replace",
]

CONTEXT_JS = """
const [selector, ids] = %s;
const el = document.querySelector(selector);
const menu = document.getElementById("tabContextMenu");
const b = el.getBoundingClientRect();
const x = b.x + b.width / 2, y = b.y + b.height / 2;
const shown = new Promise((res) => {
  menu.addEventListener("popupshown", () => res(true), { once: true });
  setTimeout(() => res(false), 1500);
});
const send = (type) =>
  window.synthesizeMouseEvent(type, x, y, { button: 2 }, { isDOMEventSynthesized: false });
send("mousedown"); send("contextmenu"); send("mouseup");
const opened = await shown;
const visible = ids.filter((id) => { const i = document.getElementById(id); return i && !i.hidden; });
const order = [...menu.children].map((c) => c.id).filter((id) => ids.includes(id));
return JSON.stringify({
  opened,
  context: TabContextMenu.contextTab === el,
  visible,
  labels: Object.fromEntries(visible.map((id) => [id, document.getElementById(id).getAttribute("label")])),
  order,
});
"""

ACTIVATE_JS = """
const [id] = %s;
const menu = document.getElementById("tabContextMenu");
const hidden = new Promise((res) => menu.addEventListener("popuphidden", () => res(true), { once: true }));
menu.activateItem(document.getElementById(id));
await hidden;
await new Promise((res) => setTimeout(res, 500));
return 1;
"""


def context_menu(url: str) -> dict:
    mark_rows()
    return chrome_json(async_js(CONTEXT_JS % json.dumps([row_sel(url), MENU_IDS])))


def activate(item_id: str) -> None:
    chrome(async_js(ACTIVATE_JS % json.dumps([item_id])))


def close_menu() -> None:
    chrome('document.getElementById("tabContextMenu").hidePopup(); return 1')


# A scripted drag of a tab row through the Firefox drop code: dragstart, dragover steps, drop at
# (target row, fraction of its height), or at the divider line plus dy pixels.
DRAG_JS = """
const [srcUrl, target, frac, lineDy] = %s;
const ds = Cc["@mozilla.org/widget/dragservice;1"].getService(Ci.nsIDragService);
const byUrl = (u) => gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === u);
const src = byUrl(srcUrl);
const rs = src.getBoundingClientRect();
const sx = rs.x + rs.width / 2, sy = rs.y + rs.height / 2;
let tx, ty;
if (target) {
  const rt = byUrl(target).getBoundingClientRect();
  tx = rt.x + rt.width / 2; ty = rt.y + rt.height * frac;
} else {
  const rl = document.getElementById("arc-pins-line").getBoundingClientRect();
  tx = rl.x + rl.width / 2; ty = rl.y + lineDy;
}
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
const el = document.elementFromPoint(tx, ty);
ev("dragover", el, tx, ty);
ev("drop", el, tx, ty);
ev("dragend", src, tx, ty);
session.endDragSession(true);
window.synthesizeMouseEvent("mouseup", tx, ty, { button: 0 }, { isDOMEventSynthesized: false });
await new Promise((res) => setTimeout(res, 600));
return 1;
"""


def drag(src: str, target: str | None = None, frac: float = 0.5, line_dy: float = 0) -> dict:
    chrome(async_js(DRAG_JS % json.dumps([src, target, frac, line_dy])))
    return state()


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))
    set_dark(True)


def open_loaded(urls_: list[str]) -> None:
    for u in urls_:
        chrome(f"gBrowser.addTrustedTab({json.dumps(u)}); return 1")
    wait_for(
        f"const want = {json.dumps(urls_)};"
        " return want.every((u) => gBrowser.tabs.some((t) => t.linkedBrowser.currentURI.spec === u"
        " && !t.hasAttribute('busy')))",
        f"{len(urls_)} pages load",
    )


def check_order(st: dict, what: str) -> None:
    """The sections show in this order: header, pinned rows, divider line, + New Tab, unpinned rows."""
    pinned = [i["rect"] for i in st["pinned"] if not i.get("hidden")]
    today = [i["rect"] for i in st["today"] if not i.get("hidden")]
    ok = st["header"]["bottom"] <= (pinned[0]["y"] if pinned else st["line"]["y"]) + 1
    ok = ok and all(p["bottom"] <= st["line"]["y"] + 1 for p in pinned)
    ok = ok and st["line"]["bottom"] <= st["newTab"]["y"] + 1
    ok = ok and all(st["newTab"]["bottom"] <= t["y"] + 1 for t in today)
    check(ok, f"{what}: header, pinned, divider, + New Tab, unpinned (top to bottom)")


def test_layout(srv: Server) -> list[str]:
    ff("open", srv.url("/p/start"))
    names = ["mail", "cal", "music", "docs", "news"]
    pages = [srv.url(f"/p/{n}") for n in names]
    open_loaded(pages)
    st = state()
    check(st["layout"], "the Arc layout applies")
    check(st["pinned"] == [], "a new profile has no space pins")
    check(st["allTabsOk"], "gBrowser.tabs has only tabs (not the divider)")
    check(
        st["firefoxNewTab"] == ["none", "none"],
        f"the Firefox + New Tab buttons are hidden: {st['firefoxNewTab']}",
    )
    check(
        st["spaceName"] == "Home" and st["spaceIcon"] == "🏠", f"header: {st['spaceIcon']} {st['spaceName']}"
    )

    for url in pages[:2]:
        menu = context_menu(url)
        check(menu["opened"] and menu["context"], f"right-click on {url} opens the tab menu")
        check(
            menu["visible"] == ["arc-space-pin", "arc-essentials-add"],
            f"unpinned tab menu: Pin Tab, Add to Essentials: {menu['visible']}",
        )
        check(
            menu["order"][:3] == ["arc-space-pin", "arc-space-unpin", "arc-essentials-add"],
            "Pin Tab is next to Add to Essentials",
        )
        check(menu["labels"]["arc-space-pin"] == "Pin Tab", "label: Pin Tab")
        activate("arc-space-pin")
    st = state()
    check(urls(st["pinned"]) == pages[:2], f"Pin Tab: 2 space pins in order: {urls(st['pinned'])}")
    check(
        all(p["value"] == "1" and p["pinnedUrl"] == p["url"] for p in st["pinned"]),
        "space pins have arcSpacePinned=1 and their pinned URL",
    )
    check(set(pages[2:]) <= set(urls(st["today"])), "the other tabs are unpinned")
    check(not st["clear"]["hidden"], "Clear shows when unpinned tabs exist")
    check_order(st, "layout")
    shots("sections")
    return pages


def test_unpin_menu(pages: list[str]) -> None:
    menu = context_menu(pages[1])
    check(
        menu["visible"] == ["arc-space-unpin", "arc-essentials-add"],
        f"pinned tab menu: Unpin Tab, Add to Essentials: {menu['visible']}",
    )
    activate("arc-space-unpin")
    st = state()
    check(urls(st["pinned"]) == pages[:1], "Unpin Tab removes the tab from the pinned section")
    check(
        urls(st["today"])[0] == pages[1], f"the unpinned tab is the first unpinned tab: {urls(st['today'])}"
    )
    check(
        st["today"][0]["value"] == "0" and st["today"][0]["pinnedUrl"] == "",
        "Unpin Tab: value 0, no pinned URL",
    )
    check_order(st, "after unpin")
    context_menu(pages[1])
    activate("arc-space-pin")
    check(urls(state()["pinned"]) == pages[:2], "Pin Tab again: the tab is the last space pin")


def test_drag(pages: list[str]) -> None:
    docs = pages[3]
    st = drag(docs, pages[0], 0.75)
    check(docs in urls(st["pinned"]), f"a tab dropped above the divider is pinned: {urls(st['pinned'])}")
    check(
        [u for u in urls(st["pinned"]) if u != docs] == pages[:2],
        "the other pins keep their order (the Firefox drop code sets the place)",
    )
    check_order(st, "after drag up")
    st = drag(docs, line_dy=30)
    check(
        docs in urls(st["today"]) and docs not in urls(st["pinned"]),
        "a pin dropped below the divider is unpinned",
    )
    check(urls(st["today"])[0] == docs, f"it is the first unpinned tab: {urls(st['today'])}")
    st = drag(docs, line_dy=-6)
    check(
        urls(st["pinned"])[-1] == docs,
        f"a tab dropped just above the line is the last pin: {urls(st['pinned'])}",
    )
    st = drag(docs, pages[4], 0.5)
    check(docs in urls(st["today"]), "a pin dropped on an unpinned row is unpinned")
    check_order(st, "after drags")


def test_new_tab(srv: Server, pages: list[str]) -> None:
    before = state()
    out = ff(
        "steps",
        "click #arc-pins-newtab",
        "sleep 0.5",
        "eval-chrome "
        + shlex.quote(
            "return JSON.stringify({"
            ' floating: document.getElementById("urlbar").hasAttribute("arc-floating"),'
            " count: gBrowser.tabs.length })"
        ),
        f"type {srv.url('/p/chat')}",
        "sleep 1",
        "key Enter",
        "sleep 1.5",
    )
    opened = json.loads(json.loads([ln for ln in out.splitlines() if ln.startswith('"{')][0]))
    check(
        opened["floating"] and opened["count"] == before["count"], f"+ New Tab opens the Cmd+T box: {opened}"
    )
    st = state()
    check(
        urls(st["today"])[0] == srv.url("/p/chat") and st["selected"] == srv.url("/p/chat"),
        f"the new tab is the first unpinned tab: {urls(st['today'])}",
    )
    check(st["today"][0]["value"] == "", "a new tab has no section value (unpinned)")
    check_order(st, "after + New Tab")

    # "New Tab Below" on the second unpinned tab: the new tab stays below it.
    second = urls(st["today"])[1]
    context_menu(second)
    activate("context_openANewTab")
    chrome('document.getElementById("urlbar").view?.close?.(); return 1')
    ff("key", "Escape")
    st = state()
    today = urls(st["today"])
    check(today.index(second) + 1 < len(today), "New Tab Below opened a tab")
    below = st["today"][today.index(second) + 1]
    check(
        below["url"] in ("about:newtab", "about:blank", ""),
        f"New Tab Below: the new tab is below its tab: {today}",
    )
    chrome("gBrowser.removeTab(gBrowser.selectedTab); return 1")

    # A link of a pinned tab: Firefox opens it next to its opener; it goes to the unpinned section.
    chrome(
        f"const opener = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === {json.dumps(pages[0])});"
        " gBrowser.selectedTab = opener;"
        f" gBrowser.addTab({json.dumps(srv.url('/p/shop'))}, {{ relatedToCurrent: true, ownerTab: opener,"
        " triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal() }); return 1"
    )
    ff("sleep", "0.8")
    st = state()
    check(
        urls(st["today"])[0] == srv.url("/p/shop") and srv.url("/p/shop") not in urls(st["pinned"]),
        f"a link of a pinned tab opens at the top of the unpinned tabs: {urls(st['today'])}",
    )
    shots("new-tab")


def test_pinned_url(srv: Server, pages: list[str]) -> None:
    mail = pages[0]
    mark_rows()
    click(row_sel(mail))
    ff("open", srv.url("/p/other"))
    st = state()
    p = st["pinned"][0]
    check(p["changed"] and p["dot"] and p["pinnedUrl"] == mail, f"a pin that left its URL gets the dot: {p}")
    shots("changed")
    menu = context_menu(srv.url("/p/other"))
    check(
        "arc-essentials-reset" in menu["visible"]
        and menu["labels"]["arc-essentials-reset"] == "Reset to Pinned URL",
        f"menu: Reset to Pinned URL: {menu['labels']}",
    )
    check(
        menu["labels"].get("arc-essentials-replace") == "Replace Pinned URL with Current",
        "menu: Replace Pinned URL with Current",
    )
    activate("arc-essentials-reset")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(mail)}",
        "Reset loads the pinned URL",
    )
    check(not state()["pinned"][0]["changed"], "Reset: no dot")

    ff("open", srv.url("/p/other"))
    context_menu(srv.url("/p/other"))
    activate("arc-essentials-replace")
    st = state()
    check(
        st["pinned"][0]["pinnedUrl"] == srv.url("/p/other") and not st["pinned"][0]["changed"],
        "Replace: the current URL is the pinned URL",
    )
    ff("open", mail)
    context_menu(mail)
    activate("arc-essentials-replace")
    check(state()["pinned"][0]["pinnedUrl"] == mail, "Replace again: back to the first URL")


def test_cmd_w(srv: Server, pages: list[str]) -> None:
    mail = pages[0]
    path = mail.removeprefix(srv.base)
    last = urls(state()["today"])[1]
    mark_rows()
    click(row_sel(last))
    click(row_sel(mail))
    ff("open", srv.url("/p/other"))
    before = state()
    requests = srv.count(path)
    ff("key", "Cmd+W")
    wait_for(
        f"const t = gBrowser.tabs.find((t) => arcEssentials.essentialUrl(t) === {json.dumps(mail)});"
        " return t.hasAttribute('pending') && !t.selected",
        "Cmd+W: the pin unloads",
    )
    ff("sleep", "1")
    st = state()
    p = st["pinned"][0]
    check(
        st["count"] == before["count"] and urls(st["pinned"])[0] == mail, "Cmd+W keeps the pin in its section"
    )
    check(
        p["pending"] and p["url"] == mail and not p["changed"],
        f"Cmd+W: unloaded, back on its pinned URL: {p}",
    )
    check(st["selected"] == last, f"Cmd+W: the last used tab gets the focus: {st['selected']} (want {last})")
    check(srv.count(path) == requests, "Cmd+W: no load of the unloaded pin")
    shots("unloaded")

    # The close button of a pinned row: the same. It is a minus.
    cal = pages[1]
    mark_rows()
    click(row_sel(cal))
    ff("open", srv.url("/p/other"))
    click(row_sel(last))
    res = click_close_button(srv.url("/p/other"))
    check(res["hit"], f"the close button of the pinned row gets the click: {res}")
    check("svg+xml" in res["icon"], f"the close button of a pinned row is a minus: {res['icon'][:60]}")
    wait_for(
        f"const t = gBrowser.tabs.find((t) => arcEssentials.essentialUrl(t) === {json.dumps(cal)});"
        f" return t.hasAttribute('pending') && arcEssentials.tabUrl(t) === {json.dumps(cal)}",
        "the close button unloads the pin and resets its URL",
    )
    st = state()
    check(st["count"] == before["count"] and cal in urls(st["pinned"]), "the close button keeps the pin")

    # The close button of an unpinned row closes the tab (Firefox).
    victim = urls(st["today"])[-1]
    click_close_button(victim)
    ff("sleep", "0.5")
    st = state()
    check(
        victim not in urls(st["today"]) and st["count"] == before["count"] - 1,
        "the close button closes an unpinned tab",
    )
    mark_rows()
    click(row_sel(mail))
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(mail)}"
        " && !gBrowser.selectedTab.hasAttribute('pending')",
        "a click loads the pinned URL again",
    )
    check(srv.count(path) == requests + 1, "the click loads the page once")


def test_folders(srv: Server, pages: list[str]) -> None:
    st = state()
    tab_url = urls(st["today"])[-1]
    chrome(
        f"const t = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === {json.dumps(tab_url)});"
        ' arcFolders.createFolder({ name: "Work", tabs: [t] }); return 1'
    )
    ff("sleep", "0.5")
    st = state()
    check("folder:Work" in urls(st["pinned"]), f"a folder is in the pinned section: {urls(st['pinned'])}")
    check(tab_url not in urls(st["today"]), "the tab in the folder left the unpinned section")
    value = chrome(
        f"const t = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === {json.dumps(tab_url)});"
        " return SessionStore.getCustomTabValue(t, 'arcSpacePinned')"
    )
    check(value == "1", "a tab in a folder is a space pin")
    other = urls(st["today"])[-1]
    chrome(
        f"const t = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === {json.dumps(other)});"
        " arcFolders.moveTabToFolder(t, gBrowser.tabContainer.allGroups[0]); return 1"
    )
    ff("sleep", "0.5")
    st = state()
    check(other not in urls(st["today"]), "Move to Folder: the tab goes to the pinned section")
    check_order(st, "with a folder")
    # Two Essentials above the space, for the screenshot (the Arc layout of one space).
    open_loaded([srv.url("/p/mail-e"), srv.url("/p/cal-e")])
    chrome(
        f"const e = {json.dumps([srv.url('/p/mail-e'), srv.url('/p/cal-e')])};"
        " arcEssentials.add(gBrowser.tabs.filter((t) => e.includes(arcEssentials.tabUrl(t)))); return 1"
    )
    ff("sleep", "0.5")
    check_order(state(), "with Essentials")
    shots("folder")


def test_clear(pages: list[str]) -> None:
    st = state()
    pinned = urls(st["pinned"])
    today = urls(st["today"])
    check(len(today) >= 2, f"unpinned tabs before Clear: {today}")
    res = click("#arc-pins-clear")
    check(res["hit"], "the Clear button gets the click")
    ff("sleep", "0.8")
    st = state()
    check(
        st["today"] == [] and urls(st["pinned"]) == pinned,
        f"Clear closes the unpinned tabs only: {urls(st['today'])}",
    )
    check(st["clear"]["hidden"], "Clear hides with no unpinned tabs")
    check_order(st, "after Clear")
    shots("cleared")
    chrome("SessionStore.undoCloseTab(window, 0); return 1")
    ff("sleep", "1")
    st = state()
    check(
        len(st["today"]) == 1 and urls(st["pinned"]) == pinned,
        f"Undo Close Tab: the tab is back with the unpinned tabs: {urls(st['today'])}",
    )


def test_spaces(srv: Server, pages: list[str]) -> None:
    home = state()
    chrome(
        'const s = arcSpaces.createSpace({ name: "Work", icon: "💼", color: "blue" });'
        " arcSpaces.switchTo(s.id); return 1"
    )
    ff("sleep", "0.5")
    st = state()
    check(st["spaceName"] == "Work" and st["spaceIcon"] == "💼", "the header shows the active space")
    check(
        st["pinned"] == [] and len(st["today"]) == 1,
        f"Work has its own sections: {urls(st['pinned'])} {urls(st['today'])}",
    )
    open_loaded([srv.url("/p/work-a"), srv.url("/p/work-b")])
    work_a = srv.url("/p/work-a")
    context_menu(work_a)
    activate("arc-space-pin")
    st = state()
    check(urls(st["pinned"]) == [work_a], f"Work: one pin: {urls(st['pinned'])}")
    check_order(st, "Work")
    shots("space-work")
    ff("key", "Ctrl+1")
    ff("sleep", "0.5")
    st = state()
    check(st["spaceName"] == "Home", "Ctrl+1: the header shows Home")
    check(
        urls(st["pinned"]) == urls(home["pinned"]) and urls(st["today"]) == urls(home["today"]),
        "Home sections are unchanged",
    )
    check(all(not p.get("hidden") for p in st["pinned"]), "Home pins are visible")
    check_order(st, "back in Home")


def test_overlay() -> None:
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")
    out = ff(
        "steps",
        "move 1 400",
        "sleep 0.5",
        "eval-chrome " + shlex.quote(STATE_JS),
        f"shot {SHOTS / 'overlay.png'}",
        "eval-chrome " + shlex.quote(async_js(CLICK_JS % json.dumps(["#arc-pins-newtab", 0]))),
        "eval-chrome "
        + shlex.quote(
            "return JSON.stringify({"
            ' floating: document.getElementById("urlbar").hasAttribute("arc-floating") })'
        ),
        "key Escape",
    )
    lines = [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]
    st, clicked, box = lines[0], lines[1], lines[2]
    check(
        st["header"]["x"] >= 0 and st["line"]["x"] >= 0 and st["newTab"]["x"] >= 0,
        "the overlay shows the header and the divider",
    )
    check_order(st, "overlay")
    check(
        clicked["hit"] and box["floating"], f"+ New Tab in the overlay opens the Cmd+T box: {clicked} {box}"
    )
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")


def test_archive(srv: Server) -> None:
    old = [srv.url("/p/old-1"), srv.url("/p/old-2")]
    open_loaded(old + [srv.url("/p/recent")])
    # Two tabs were last used 13 hours ago.
    chrome(
        f"const old = {json.dumps(old)};"
        " for (const t of gBrowser.tabs) if (old.includes(arcEssentials.tabUrl(t)))"
        " t.updateLastAccessed(Date.now() - 13 * 3600 * 1000); return 1"
    )
    st = state()
    pinned = urls(st["pinned"])
    hours = chrome('return Services.prefs.getIntPref("arc.spaces.archiveHours", 12)')
    check(hours == 12, f"auto-archive is on by default: {hours} hours")
    chrome('Services.prefs.setStringPref("arc.spaces.archiveSince", String(Date.now())); return 1')
    check(
        chrome("return arcSpacePins.archive().length") == 0,
        "nothing closes in the first 12 hours after the update",
    )
    chrome(
        'Services.prefs.setStringPref("arc.spaces.archiveSince",'
        " String(Date.now() - 48 * 3600 * 1000)); return 1"
    )
    chrome('Services.prefs.setIntPref("arc.spaces.archiveHours", 0); return 1')
    check(chrome("return arcSpacePins.archive().length") == 0, "archiveHours 0: off")
    chrome('Services.prefs.clearUserPref("arc.spaces.archiveHours"); return 1')
    # A pin that was not used for 13 hours stays.
    chrome(
        f"const p = gBrowser.tabs.find((t) => arcEssentials.tabUrl(t) === {json.dumps(pinned[0])});"
        " p.updateLastAccessed(Date.now() - 13 * 3600 * 1000); return 1"
    )
    closed_before = chrome("return SessionStore.getClosedTabCountForWindow(window)")
    closed = chrome("return arcSpacePins.archive().length")
    ff("sleep", "0.8")
    st = state()
    check(
        closed == len(old) and not set(old) & set(urls(st["today"])),
        f"unpinned tabs not used for 12 hours close: {closed}, left {urls(st['today'])}",
    )
    check(urls(st["pinned"]) == pinned, "pinned tabs stay")
    check(srv.url("/p/recent") in urls(st["today"]), "a recently used unpinned tab stays")
    after = chrome("return SessionStore.getClosedTabCountForWindow(window)")
    check(after >= closed_before + len(old), "archived tabs are in Recently Closed Tabs")


def test_restart(srv: Server) -> None:
    mark_rows()
    st = state()
    first = urls(st["pinned"])[0]
    click(row_sel(first))
    ff("open", srv.url("/p/other"))
    open_loaded([srv.url("/p/today-a")])
    before = state()
    check(before["pinned"][0]["changed"], "before restart: the first pin has the dot")
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for("return arcSpacePins.sections().pinned.length > 0 ? 1 : 0", "the pins come back")
    ff("sleep", "2")
    st = state()
    check(
        urls(st["pinned"]) == urls(before["pinned"]), f"restart: same pins, same order: {urls(st['pinned'])}"
    )
    check(urls(st["today"]) == urls(before["today"]), f"restart: same unpinned tabs: {urls(st['today'])}")
    check(
        [p.get("pinnedUrl") for p in st["pinned"]] == [p.get("pinnedUrl") for p in before["pinned"]],
        "restart: same pinned URLs",
    )
    check(st["pinned"][0]["changed"] and st["pinned"][0]["dot"], "restart: the dot stays")
    check_order(st, "after restart")
    check(st["allTabsOk"], "restart: gBrowser.tabs has only tabs")
    shots("restart")


def test_migration(srv: Server) -> None:
    # Tabs of an import before 0008: arcImportId, no section value. Folder tabs: no value either.
    chrome(
        f"for (const u of {json.dumps([srv.url('/p/import-a'), srv.url('/p/import-b')])}) {{"
        " const t = gBrowser.addTrustedTab(u, { createLazyBrowser: true, inBackground: true });"
        " SessionStore.setCustomTabValue(t, 'arcImportId', 'arc-' + u.slice(-1)); }"
        " for (const t of gBrowser.tabs) if (t.group) SessionStore.deleteCustomTabValue(t, 'arcSpacePinned');"
        " return 1"
    )
    ff("sleep", "0.5")
    # Make them look like tabs of an older version: no value, in the unpinned section.
    chrome(
        "for (const t of gBrowser.tabs) if (SessionStore.getCustomTabValue(t, 'arcImportId'))"
        " SessionStore.deleteCustomTabValue(t, 'arcSpacePinned'); return 1"
    )
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for("return arcSpacePins.sections().pinned.length > 0 ? 1 : 0", "restart")
    ff("sleep", "2")
    st = state()
    imported = [srv.url("/p/import-a"), srv.url("/p/import-b")]
    check(
        all(u in urls(st["pinned"]) for u in imported),
        f"migration: older imported tabs are pins: {urls(st['pinned'])}",
    )
    check(
        all(p["value"] == "1" for p in st["pinned"] if p.get("url") in imported),
        "migration: they get arcSpacePinned=1",
    )
    check_order(st, "after migration")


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
        ff("sleep", "1")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-space-pins.uc.js" in loaded and "arc-space-pins.uc.css" in loaded, f"loader: {loaded}")
        pages = test_layout(srv)
        test_unpin_menu(pages)
        test_drag(pages)
        test_new_tab(srv, pages)
        test_pinned_url(srv, pages)
        test_cmd_w(srv, pages)
        test_folders(srv, pages)
        test_spaces(srv, pages)
        test_overlay()
        test_clear(pages)
        test_archive(srv)
        test_restart(srv)
        test_migration(srv)
        set_dark(True)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
