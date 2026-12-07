#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the Arc split view (chrome/arc/arc-split-view.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). No other network.
Checks:

- the tab context menu (real right-click): "Add Split View" on one tab, "Open in Split View" on two tabs;
- Ctrl+Shift+= opens a split view with the tab picker and the Cmd+L box; a typed URL loads in the new pane;
  Ctrl+Shift+- separates it; the keys with "+" and "_" exist too;
- one sidebar row with both tabs (one wrapper, both favicons and titles on one line), two panes side by side;
- the splitter resizes the panes (real mouse drag);
- a click in a pane focuses it; Cmd+L shows its URL; Cmd+Shift+C copies its URL;
- Cmd+W closes the focused pane only; the other tab stays as a normal tab;
- spaces: both tabs in one space, a space switch hides the row, "Move to Space" moves both tabs;
- space pins: "Pin Tab" pins both tabs, the row is in the pinned section;
  Cmd+W on a pinned pane keeps the tab;
- folders: a split view moves into a folder as one row;
- Peek: both panes stay visible under a Peek; "Open in Split View" puts the Peek page next to its tab;
- auto-hide sidebar: the panes fill the window;
- restart with session restore: the split views, their tabs, spaces and sections come back.

The test writes to the macOS clipboard. It puts the text that was there before back at the end.
Screenshots (dark and light): shots/split-view/.
"""

from __future__ import annotations

import json
import shlex
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import (  # noqa: E402
    FLUSH_JS,
    async_js,
    check,
    chrome,
    chrome_json,
    ff,
    set_dark,
    wait_for,
)

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "split-view"
APP = ffcli.test_app()

COLORS = ["#fde2e2", "#e2f5e2", "#e2e8fd", "#fdf6d8", "#f1e2fd", "#d8f6f6", "#fde8d8", "#e8e8e8"]


class Server:
    """/p/<name>: a page with the title <name> and a colour from the name."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                name = self.path.split("?")[0].rsplit("/", 1)[-1] or "root"
                color = COLORS[sum(map(ord, name)) % len(COLORS)]
                body = (
                    f"<!doctype html><title>{name}</title>"
                    f"<body style='background:{color};font:32px sans-serif'>"
                    f"<h1>{name}</h1></body>"
                )
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, name: str) -> str:
        return f"{self.base}/p/{name}"

    def stop(self) -> None:
        self.httpd.shutdown()


# Find a tab by its URL (also an unloaded tab after a restart).
TAB = (
    "gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === {u}"
    " || (t.hasAttribute('pending') && SessionStore.getLazyTabValue(t, 'url') === {u}))"
)


def tab_js(url: str) -> str:
    return TAB.format(u=json.dumps(url))


STATE_JS = """
const now = (t) => t.linkedBrowser.currentURI.spec;
const url = (t) => (t.hasAttribute("pending") && SessionStore.getLazyTabValue(t, "url")) || now(t);
const r = (el) => {
  const b = el.getBoundingClientRect();
  return { x: b.x, y: b.y, w: b.width, h: b.height };
};
const sv = gBrowser.activeSplitView;
const rows = [...gBrowser.tabContainer.arrowScrollbox.children].filter((el) => !el.hidden
  && !el.hasAttribute("arc-other-space")
  && ["tab", "tab-split-view-wrapper", "tab-group"].includes(el.tagName))
  .map((el) => el.tagName === "tab" ? "T:" + url(el)
    : el.tagName === "tab-group" ? "G:" + el.label + "[" + el.tabsAndSplitViews
      .filter((x) => x.tabs || !arcSpaces.isKeeper(x)).map((x) => x.tabs
      ? "S:" + x.tabs.map(url).join("|") : url(x)).join(",") + "]"
    : "S:" + el.tabs.map(url).join("|"));
const sections = arcSpacePins.sections();
const sec = (list) => list.map((el) => el.tagName === "tab-split-view-wrapper"
  ? "S:" + el.tabs.map(url).join("|")
  : el.tagName === "tab" ? "T:" + url(el) : "G:" + el.label);
return JSON.stringify({
  splits: gBrowser.splitViews.map((s) => s.tabs.map(url)),
  active: sv ? sv.tabs.map(url) : null,
  selected: url(gBrowser.selectedTab),
  rows,
  pinned: sec(sections.pinned),
  today: sec(sections.today),
  panels: sv ? sv.tabs.map((t) => {
    const p = document.getElementById(t.linkedPanel);
    const shown = p.classList.contains("split-view-panel-active");
    return { ...r(p), shown, docActive: t.linkedBrowser.docShellIsActive };
  }) : [],
  row: sv ? { wrapper: r(sv), tabs: sv.tabs.map((t) => r(t)), labels: sv.tabs.map((t) => t.label),
    icons: sv.tabs.map((t) => r(t.querySelector(".tab-icon-stack"))) } : null,
  box: gURLBar.hasAttribute("arc-floating"),
  boxValue: gURLBar.value,
  space: arcSpaces.active(),
  peek: !!arcPeek.current,
});
"""


def state() -> dict:
    return chrome_json(STATE_JS)


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("sleep", "0.3")
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))
    set_dark(True)


def open_tab(url: str, select: bool = True) -> None:
    sel = "gBrowser.selectedTab = t;" if select else ""
    chrome(f"const t = gBrowser.addTrustedTab({json.dumps(url)}); {sel} return 1")
    wait_for(
        f"const t = {tab_js(url)}; return t && !t.hasAttribute('busy')"
        " && t.linkedBrowser.currentURI.spec === "
        f"{json.dumps(url)} ? 1 : 0",
        f"{url} loads",
    )


def select(url: str) -> None:
    chrome(f"gBrowser.selectedTab = {tab_js(url)}; return 1")


def mark(url: str, name: str) -> str:
    chrome(f"{tab_js(url)}.setAttribute('arc-test', {json.dumps(name)}); return 1")
    return f'.tabbrowser-tab[arc-test="{name}"]'


# A right-click on a tab row opens the tab context menu: mousedown, contextmenu, mouseup with button 2.
CONTEXT_JS = """
const [selector] = %s;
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
await document.l10n.translateFragment(menu);
const item = (id) => { const i = document.getElementById(id); return { hidden: i.hidden, disabled: i.disabled,
  label: i.getAttribute("label") }; };
return JSON.stringify({ opened, context: TabContextMenu.contextTab === el,
  add: item("context_moveTabToSplitView"), separate: item("context_separateSplitView") });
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


def context_menu(selector: str) -> dict:
    return chrome_json(async_js(CONTEXT_JS % json.dumps([selector])))


def activate(item_id: str) -> None:
    chrome(async_js(ACTIVATE_JS % json.dumps([item_id])))


def steps_state(*before: str, shot: str | None = None) -> dict:
    """Run the steps in one WebDriver session (the urlbar keeps its focus), then read the state."""
    js = " ".join(line.strip() for line in STATE_JS.strip().splitlines())
    cmds = [*before, "eval-chrome " + shlex.quote(js)]
    if shot:
        cmds.append(f"shot {shlex.quote(str(SHOTS / shot))}")
    out = ff("steps", *cmds).splitlines()
    line = next(x for x in reversed(out) if x.startswith('"'))
    return json.loads(json.loads(line))


def check_row(st: dict, urls: list[str], what: str) -> None:
    check(st["active"] == urls, f"{what}: split view {urls}: {st['active']}")
    row = st["row"]
    a, b = row["tabs"]
    check(
        abs(a["y"] - b["y"]) < 1 and a["x"] + a["w"] <= b["x"] + 1 and row["wrapper"]["h"] < 60,
        f"{what}: one sidebar row, both tabs side by side: {row}",
    )
    check(all(i["w"] > 0 for i in row["icons"]), f"{what}: both favicons show: {row['icons']}")
    p, q = st["panels"]
    check(
        p["shown"] and q["shown"] and abs(p["y"] - q["y"]) < 1 and p["x"] + p["w"] < q["x"] and p["w"] > 200,
        f"{what}: two panes side by side: {st['panels']}",
    )
    check(p["docActive"] and q["docActive"], f"{what}: both panes render")


def test_menu(srv: Server) -> None:
    a = srv.url("menu-a")
    open_tab(a)
    sel = mark(a, "a")
    menu = context_menu(sel)
    check(menu["opened"] and menu["context"], f"right-click opens the tab menu: {menu}")
    check(
        not menu["add"]["hidden"]
        and not menu["add"]["disabled"]
        and menu["add"]["label"] == "Add Split View",
        f"one tab: 'Add Split View': {menu['add']}",
    )
    activate("context_moveTabToSplitView")
    st = wait_for(
        "const sv = gBrowser.activeSplitView; return sv && sv.tabs.length === 2"
        " && sv.tabs[1].linkedBrowser.currentURI.spec === 'about:opentabs' ? 1 : 0",
        "'Add Split View' opens a split view with the tab picker",
    )
    st = state()
    check_row(st, [a, "about:opentabs"], "Add Split View")
    shots("menu-add")
    # Cmd+W on the picker pane: the first tab stays as a normal tab.
    select("about:opentabs")
    ff("key", "Cmd+W")
    wait_for(
        "return gBrowser.splitViews.length === 0 ? 1 : 0", "Cmd+W on the picker pane ends the split view"
    )
    st = state()
    check(
        st["selected"] == a and f"T:{a}" in st["rows"], f"the other tab stays as a normal tab: {st['rows']}"
    )

    b, c = srv.url("menu-b"), srv.url("menu-c")
    open_tab(c)
    open_tab(b)
    sel_b = mark(b, "b")
    chrome(f"gBrowser.addRangeToMultiSelectedTabs({tab_js(b)}, {tab_js(c)}); return 1")
    menu = context_menu(sel_b)
    check(
        not menu["add"]["hidden"]
        and not menu["add"]["disabled"]
        and menu["add"]["label"] == "Open in Split View",
        f"two tabs: 'Open in Split View': {menu['add']}",
    )
    activate("context_moveTabToSplitView")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "'Open in Split View'")
    st = state()
    check(sorted(st["active"]) == sorted([b, c]), f"two selected tabs in one split view: {st['active']}")
    check_row(st, st["active"], "Open in Split View")
    menu = context_menu(sel_b)
    check(
        menu["add"]["hidden"] and not menu["separate"]["hidden"],
        f"a split tab: 'Separate Split View', no 'Add Split View': {menu}",
    )
    activate("context_separateSplitView")
    wait_for("return gBrowser.splitViews.length === 0 ? 1 : 0", "'Separate Split View'")
    st = state()
    check(f"T:{b}" in st["rows"] and f"T:{c}" in st["rows"], f"both tabs stay: {st['rows']}")


def test_shortcut(srv: Server) -> None:
    keys = chrome(
        'return [...document.querySelectorAll("#arc-split-view-keyset key")].map((k) =>'
        ' k.getAttribute("modifiers") + ":" + k.getAttribute("key"))'
    )
    check(
        sorted(keys) == sorted(["control,shift:=", "control,shift:+", "control,shift:-", "control,shift:_"]),
        f"keys: {keys}",
    )
    d, typed = srv.url("key-d"), srv.url("key-typed")
    open_tab(d)
    st = steps_state("key Ctrl+Shift+=", "sleep 0.6", shot="shortcut-box.png")
    check(
        st["active"] == [d, "about:opentabs"],
        f"Ctrl+Shift+= opens a split view with the picker: {st['active']}",
    )
    check(
        st["selected"] == "about:opentabs" and st["box"] and st["boxValue"] == "",
        f"the new pane has the focus and the empty Cmd+L box: {st['box']} {st['boxValue']!r}",
    )
    st = steps_state(
        "key Escape", "sleep 0.2", "key Cmd+L", "sleep 0.3", f"type {typed}", "key Enter", "sleep 0.5"
    )
    wait_for(
        "return gBrowser.activeSplitView?.tabs[1].linkedBrowser.currentURI.spec === "
        f"{json.dumps(typed)} ? 1 : 0",
        "a URL typed in the box loads in the new pane",
    )
    st = state()
    check(st["active"] == [d, typed] and len(st["splits"]) == 1, f"the split view: {st['active']}")
    check_row(st, [d, typed], "Ctrl+Shift+=")
    ff("key", "Ctrl+Shift+=")
    ff("sleep", "0.4")
    st = state()
    check(len(st["splits"]) == 1 and st["active"] == [d, typed], "Ctrl+Shift+= in a split view adds no pane")
    chrome("gURLBar.blur(); return 1")
    ff("key", "Ctrl+Shift+-")
    wait_for("return gBrowser.splitViews.length === 0 ? 1 : 0", "Ctrl+Shift+- separates the split view")
    st = state()
    check(f"T:{d}" in st["rows"] and f"T:{typed}" in st["rows"], f"both tabs stay: {st['rows']}")


SPLITTER_JS = """
const [dx] = %s;
const sp = gBrowser.tabpanels.querySelector(".split-view-splitter");
const panels = gBrowser.activeSplitView.panels;
const widths = () => panels.map((p) => Math.round(p.getBoundingClientRect().width));
const before = widths();
const b = sp.getBoundingClientRect();
const x = b.x + b.width / 2, y = b.y + b.height / 2;
const send = (type, at) =>
  window.synthesizeMouseEvent(type, at, y, { button: 0 }, { isDOMEventSynthesized: false });
send("mousemove", x); send("mousedown", x);
for (let i = 1; i <= 10; i++) {
  send("mousemove", x + (dx * i) / 10);
  await new Promise((r) => setTimeout(r, 20));
}
send("mouseup", x + dx);
await new Promise((r) => setTimeout(r, 300));
return JSON.stringify({ before, after: widths(), splitter: b.width });
"""

# A real click in the middle of a pane: mousedown and mouseup on its browser.
PANE_CLICK_JS = """
const [index] = %s;
const t = gBrowser.activeSplitView.tabs[index];
const b = t.linkedBrowser.getBoundingClientRect();
const x = b.x + b.width / 2, y = b.y + b.height / 2;
const send = (type) =>
  window.synthesizeMouseEvent(type, x, y, { button: 0 }, { isDOMEventSynthesized: false });
send("mousemove"); send("mousedown"); send("mouseup");
await new Promise((r) => setTimeout(r, 400));
return JSON.stringify({ selected: gBrowser.selectedTab === t });
"""

CLIPBOARD_READ = """
const t = Cc["@mozilla.org/widget/transferable;1"].createInstance(Ci.nsITransferable);
t.init(null);
t.addDataFlavor("text/plain");
try {
  Services.clipboard.getData(t, Services.clipboard.kGlobalClipboard, null);
  const out = {};
  t.getTransferData("text/plain", out);
  return out.value.QueryInterface(Ci.nsISupportsString).data;
} catch {
  return null;
}
"""


def clipboard() -> str | None:
    return chrome(CLIPBOARD_READ)


def set_clipboard(text: str) -> None:
    chrome(
        'Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper)'
        f".copyString({json.dumps(text)}); return 1"
    )


def test_resize_and_focus(srv: Server) -> tuple[str, str]:
    left, right = srv.url("pane-left"), srv.url("pane-right")
    open_tab(right)
    open_tab(left)
    chrome(f"arcSplitView.open([{tab_js(left)}, {tab_js(right)}]); return 1")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "split view")
    st = state()
    check_row(st, [left, right], "arcSplitView.open")
    shots("split")
    out = chrome_json(async_js(SPLITTER_JS % json.dumps([-200])))
    a, b = out["before"], out["after"]
    check(abs(a[0] - a[1]) < 4, f"the panes start with the same width: {a}")
    check(a[0] - b[0] > 150 and b[1] - a[1] > 150, f"a drag of the splitter resizes the panes: {a} -> {b}")
    shots("resized")
    chrome_json(async_js(SPLITTER_JS % json.dumps([200])))

    # Focus a pane with a click. Cmd+L, Cmd+Shift+C act on it.
    for index, url in ((1, right), (0, left)):
        got = chrome_json(async_js(PANE_CLICK_JS % json.dumps([index])))
        check(got["selected"], f"a click in pane {index + 1} focuses it")
        st = steps_state("key Cmd+L", "sleep 0.4")
        check(st["box"] and st["boxValue"] == url, f"Cmd+L in pane {index + 1} shows {url}: {st['boxValue']}")
        ff("steps", "key Escape")
        set_clipboard("arc-test-before")
        ff("key", "Cmd+Shift+C")
        ff("sleep", "0.3")
        got = clipboard()
        check(got == url, f"Cmd+Shift+C in pane {index + 1} copies {url}: {got}")
    st = state()
    check(st["active"] == [left, right], "the split view stays after the keys")
    return left, right


def test_cmd_w(srv: Server, left: str, right: str) -> None:
    select(right)
    ff("key", "Cmd+W")
    wait_for("return gBrowser.splitViews.length === 0 ? 1 : 0", "Cmd+W closes the focused pane")
    st = state()
    check(st["selected"] == left, f"the other pane gets the focus: {st['selected']}")
    check(
        f"T:{left}" in st["rows"] and not any(right in r for r in st["rows"]),
        f"only that pane closed: {st['rows']}",
    )
    check(not st["panels"], "no split panes are left")


def test_spaces_and_pins(srv: Server) -> list[str]:
    home = chrome("return arcSpaces.active()")
    p1, p2 = srv.url("pin-one"), srv.url("pin-two")
    open_tab(p2)
    open_tab(p1)
    chrome(f"arcSplitView.open([{tab_js(p1)}, {tab_js(p2)}]); return 1")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "split view")
    spaces = chrome(f"return [{tab_js(p1)}, {tab_js(p2)}].map((t) => arcSpaces.spaceOf(t))")
    check(spaces == [home, home], f"both tabs in the active space: {spaces}")

    # Pin Tab on the second pane pins both. The row moves into the pinned section.
    chrome(f"arcSpacePins.pin([{tab_js(p2)}]); return 1")
    wait_for(
        f"return [{tab_js(p1)}, {tab_js(p2)}]"
        ".every((t) => SessionStore.getCustomTabValue(t, 'arcSpacePinned') === '1') ? 1 : 0",
        "Pin Tab pins both tabs of the split view",
    )
    st = state()
    check(f"S:{p1}|{p2}" in st["pinned"], f"the row is in the pinned section: {st['pinned']}")
    shots("pinned")

    # Cmd+W on a pinned pane: the tab leaves the split view and stays (unloaded, back at its pinned URL).
    select(p2)
    ff("key", "Cmd+W")
    wait_for(
        f"const t = {tab_js(p2)};"
        " return gBrowser.splitViews.length === 0 && t && t.hasAttribute('pending') ? 1 : 0",
        "Cmd+W on a pinned pane unloads it and keeps it",
    )
    st = state()
    check(st["selected"] == p1, f"the other pane gets the focus: {st['selected']}")
    check(f"T:{p1}" in st["pinned"] and f"T:{p2}" in st["pinned"], f"both tabs stay pinned: {st['pinned']}")
    chrome(f"arcSplitView.open([{tab_js(p1)}, {tab_js(p2)}]); return 1")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "pinned split view again")

    # A pinned tab and an unpinned tab: the first tab sets the section of both.
    t1, t2 = srv.url("mix-pinned"), srv.url("mix-today")
    open_tab(t2)
    open_tab(t1)
    chrome(f"arcSpacePins.pin([{tab_js(t1)}]); return 1")
    chrome(f"arcSplitView.open([{tab_js(t1)}, {tab_js(t2)}]); return 1")
    wait_for(
        f"const t = {tab_js(t2)};"
        " return t.splitview && SessionStore.getCustomTabValue(t, 'arcSpacePinned') === '1' ? 1 : 0",
        "the second tab joins the section of the first tab",
    )
    st = state()
    check(f"S:{t1}|{t2}" in st["pinned"], f"mixed split view is in the pinned section: {st['pinned']}")

    # Folder: a split view moves into a folder as one row.
    chrome(
        "const g = arcFolders.createFolder({ name: 'Work' });"
        f" arcFolders.moveTabToFolder({tab_js(t1)}, g); return 1"
    )
    wait_for(
        f"return {tab_js(t1)}.splitview?.group?.label === 'Work' ? 1 : 0",
        "the split view moves into the folder",
    )
    st = state()
    folder = next((r for r in st["rows"] if r.startswith("G:Work")), "")
    check(f"S:{t1}|{t2}" in folder, f"the folder has the split view as one row: {folder}")
    shots("folder")

    # Spaces: a second space hides the row; "Move to Space" moves both tabs.
    chrome("arcSpaces.createSpace({ name: 'Two', icon: '2', color: 'blue' }); return 1")
    two = chrome("return arcSpaces.spaces().at(-1).id")
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); return 1")
    s1, s2 = srv.url("space-one"), srv.url("space-two")
    open_tab(s2)
    open_tab(s1)
    chrome(f"arcSplitView.open([{tab_js(s1)}, {tab_js(s2)}]); return 1")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "split view in space 1")
    chrome(f"arcSpaces.switchTo({json.dumps(two)}); return 1")
    ff("sleep", "0.4")
    hidden = chrome(f"const t = {tab_js(s1)}; return [t.hidden, t.splitview.hidden, {tab_js(s2)}.hidden]")
    check(hidden == [True, True, True], f"a space switch hides the split row: {hidden}")
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); return 1")
    ff("sleep", "0.4")
    hidden = chrome(f"const t = {tab_js(s1)}; return [t.hidden, t.splitview.hidden, {tab_js(s2)}.hidden]")
    check(hidden == [False, False, False], f"the split row is back in its space: {hidden}")
    chrome(f"arcSpaces.moveTab({tab_js(s2)}, {json.dumps(two)}); return 1")
    ff("sleep", "0.4")
    moved = chrome(
        f"return [{tab_js(s1)}, {tab_js(s2)}].map((t) => [arcSpaces.spaceOf(t), t.hidden, !!t.splitview])"
    )
    check(moved == [[two, True, True], [two, True, True]], f"'Move to Space' moves both tabs: {moved}")
    chrome(f"arcSpaces.switchTo({json.dumps(two)}); return 1")
    ff("sleep", "0.4")
    st = state()
    check(
        f"S:{s1}|{s2}" in st["rows"] and not any(r.startswith("G:") or "pin-" in r for r in st["rows"]),
        f"space 2 shows the split row, no rows of space 1: {st['rows']}",
    )
    shots("space-two")
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); return 1")
    ff("sleep", "0.3")
    return [p1, p2, t1, t2, s1, s2, two]


PEEK_STATE_JS = """
const p = arcPeek.current;
const under = p?.parent.splitview?.tabs ?? [];
return JSON.stringify({
  open: !!p && !p.closing,
  under: under.map((t) => {
    const panel = document.getElementById(t.linkedPanel);
    const b = panel.getBoundingClientRect();
    return { shown: panel.classList.contains("split-view-panel-active") && b.width > 200,
      active: t.linkedBrowser.docShellIsActive, x: b.x, w: b.width };
  }),
  card: (() => { const b = document.getElementById(p.tab.linkedPanel).querySelector(".browserContainer")
    .getBoundingClientRect(); return { x: b.x, w: b.width }; })(),
  area: (() => { const b = gBrowser.tabpanels.getBoundingClientRect(); return { x: b.x, w: b.width }; })(),
  splitButton: !document.getElementById("arc-peek-split").hidden,
});
"""


def wait_peek(url: str) -> None:
    wait_for(
        "const p = arcPeek.current; return p && !p.closing && p.tab.linkedBrowser.currentURI.spec === "
        f"{json.dumps(url)} && !p.tab.hasAttribute('busy') && document.getElementById(p.tab.linkedPanel)"
        ".hasAttribute('arc-peek-shown') ? 1 : 0",
        f"Peek shows {url}",
    )
    ff("sleep", "0.3")


def click_ui(selector: str) -> None:
    chrome(
        async_js(
            f"const b = document.querySelector({json.dumps(selector)}).getBoundingClientRect();"
            " const send = (type) => window.synthesizeMouseEvent(type, b.x + b.width / 2, b.y + b.height / 2,"
            " { button: 0 }, { isDOMEventSynthesized: false });"
            ' send("mousemove"); send("mousedown"); send("mouseup");'
            " await new Promise((r) => setTimeout(r, 500)); return 1"
        )
    )


def test_peek(srv: Server) -> None:
    a, b, target = srv.url("peek-a"), srv.url("peek-b"), srv.url("peek-target")
    open_tab(b)
    open_tab(a)
    chrome(f"arcSplitView.open([{tab_js(a)}, {tab_js(b)}]); return 1")
    wait_for("return gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "split view")
    chrome(f"arcPeek.open({tab_js(a)}, {json.dumps(target)}); return 1")
    wait_peek(target)
    st = chrome_json(PEEK_STATE_JS)
    check(
        st["open"] and len(st["under"]) == 2 and all(u["shown"] and u["active"] for u in st["under"]),
        f"Peek over a split view: both panes stay visible and rendered: {st['under']}",
    )
    card, area = st["card"], st["area"]
    check(0.8 <= card["w"] / area["w"] <= 0.92, f"the Peek card covers both panes: {card} in {area}")
    check(not st["splitButton"], "no 'Open in Split View' button over a split view")
    shots("peek-over-split")
    ff("key", "Escape")
    wait_for("return !arcPeek.current ? 1 : 0", "Esc closes the Peek")
    st = state()
    check(st["active"] == [a, b] and st["selected"] == a, f"the split view is back: {st['active']}")
    check(all(p["shown"] and p["docActive"] for p in st["panels"]), "both panes show after the Peek")

    # A Peek from a normal tab: "Open in Split View".
    c, target2 = srv.url("peek-c"), srv.url("peek-target-two")
    open_tab(c)
    chrome(f"arcPeek.open({tab_js(c)}, {json.dumps(target2)}); return 1")
    wait_peek(target2)
    st = chrome_json(PEEK_STATE_JS)
    check(st["splitButton"], "a Peek from a normal tab has 'Open in Split View'")
    area = st["area"]
    check(
        0.8 <= st["card"]["w"] / area["w"] <= 0.92,
        f"the card is in the middle with another split view open: {st}",
    )
    click_ui("#arc-peek-split")
    wait_for(
        "return !arcPeek.current && gBrowser.activeSplitView?.tabs.length === 2 ? 1 : 0", "Open in Split View"
    )
    st = state()
    check(
        st["active"] == [c, target2] and st["selected"] == target2,
        f"Peek page next to its tab: {st['active']}",
    )
    peek_values = chrome(
        f"const t = {tab_js(target2)}; return [t.hidden, t.hasAttribute('arc-peek-tab'),"
        " SessionStore.getCustomTabValue(t, 'arcPeek'), arcSpaces.spaceOf(t) === arcSpaces.spaceOf("
        + tab_js(c)
        + ")]"
    )
    check(
        peek_values == [False, False, "", True], f"the Peek tab is a normal tab of the space: {peek_values}"
    )
    check_row(st, [c, target2], "Open in Split View from Peek")
    shots("peek-to-split")


def test_autohide() -> None:
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.6")
    st = state()
    p, q = st["panels"]
    check(p["x"] < 20 and q["x"] + q["w"] > 1260, f"auto-hide: the panes fill the window: {st['panels']}")
    shots("autohide")
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.6")


def test_restart(srv: Server, kept: list[str]) -> None:
    p1, p2, t1, t2, s1, s2, two = kept
    before = state()
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for(f"return {tab_js(p1)} && gBrowser.splitViews.length >= 4 ? 1 : 0", "the session comes back")
    ff("sleep", "1.5")
    pairs = chrome(
        "return gBrowser.splitViews.map((s) => s.tabs.map((t) =>"
        " t.linkedBrowser.currentURI.spec !== 'about:blank'"
        " ? t.linkedBrowser.currentURI.spec : SessionStore.getLazyTabValue(t, 'url')))"
    )
    for pair in ([p1, p2], [t1, t2], [s1, s2], before["active"]):
        check(pair in pairs, f"restart: the split view {pair} comes back: {pairs}")
    vals = chrome(
        f"return [{tab_js(p1)}, {tab_js(p2)}, {tab_js(s1)}, {tab_js(s2)}].map((t) =>"
        " [SessionStore.getCustomTabValue(t, 'arcSpacePinned'), arcSpaces.spaceOf(t)])"
    )
    home = vals[0][1]
    check(vals[0][0] == "1" and vals[1][0] == "1", f"restart: the pinned split view stays pinned: {vals}")
    check(vals[2][1] == two and vals[3][1] == two and home != two, f"restart: spaces of the tabs: {vals}")
    st = state()
    check(st["active"] == before["active"], f"restart: the active split view: {st['active']}")
    check(
        f"G:Work[S:{t1}|{t2}]" in st["rows"],
        f"restart: the folder keeps the split view: {st['rows']}",
    )
    shots("restart")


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
    saved = None
    try:
        saved = clipboard()
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-split-view.uc.js" in loaded and "arc-split-view.uc.css" in loaded, f"loader: {loaded}")
        check(
            chrome('return Services.prefs.getBoolPref("browser.tabs.splitView.enabled")'),
            "native split view on",
        )
        test_menu(srv)
        test_shortcut(srv)
        left, right = test_resize_and_focus(srv)
        test_cmd_w(srv, left, right)
        kept = test_spaces_and_pins(srv)
        test_peek(srv)
        test_autohide()
        test_restart(srv, kept)
        print("PASS")
    finally:
        if saved is not None:
            try:
                set_clipboard(saved)
            except BaseException:
                pass
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
