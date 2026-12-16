#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of Essentials (chrome/arc/arc-essentials.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
Checks:

- grid: pinned tabs show as square tiles with the favicon and no title, 4 per row (3 in a narrow sidebar),
  above the tab list; the selected tile is brighter; the audio indicator is on the tile,
- add and remove with the tab context menu (real right-click events): "Add to Essentials",
  "Remove from Essentials"; the Firefox "Pin Tab" items are hidden,
- a tab dragged onto the grid becomes an Essential (Firefox drag code, scripted drag events),
- reorder (Firefox move API, as the drop does): the order stays after a restart,
- a click on a tile (real mouse events) selects the tab and keeps its page state,
- spaces: the tiles show in all spaces; a click on a tile keeps the active space,
- auto-hide overlay: the grid shows in the overlay, a click on a tile selects the tab,
- the Essential URL: a tile that leaves its page gets a dot; "Reset to Essential URL" and
  "Replace Essential URL with Current" (context menu); a redirect of the Essential URL is no change,
- Cmd+W on an Essential: the tab stays, goes back to its Essential URL, unloads (no request), and the last
  used tab gets the focus; a click loads it again,
- favicons of unloaded Essentials come from the Firefox favicon cache only (no request),
- restart with and without session restore: tiles, order, Essential URLs and the dot stay.

Screenshots (dark and light): shots/essentials/.
"""

from __future__ import annotations

import base64
import json
import math
import shlex
import struct
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "essentials"
APP = ffcli.test_app()

COLORS = {
    "mail": (0xE0, 0x4A, 0x3F),
    "cal": (0x3F, 0x7F, 0xE0),
    "music": (0x2E, 0xB8, 0x5C),
    "docs": (0xE8, 0xA1, 0x2E),
    "news": (0x8A, 0x63, 0xD2),
    "chat": (0x36, 0xA3, 0xA3),
    "shop": (0xD9, 0x57, 0x9A),
    "other": (0x55, 0x55, 0x55),
}


def png(rgb: tuple[int, int, int], size: int = 32) -> bytes:
    """A round coloured icon as PNG (no dependencies)."""
    rows = b""
    r2 = (size / 2) ** 2
    for y in range(size):
        row = b"\x00"
        for x in range(size):
            inside = (x - size / 2 + 0.5) ** 2 + (y - size / 2 + 0.5) ** 2 <= r2
            row += bytes((*rgb, 255)) if inside else b"\x00\x00\x00\x00"
        rows += row

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def tone_wav(seconds: float = 2.0, rate: int = 8000) -> bytes:
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(seconds * rate))
    )
    header = b"RIFF" + struct.pack("<I", 36 + len(frames)) + b"WAVEfmt "
    header += (
        struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(frames))
    )
    return header + frames


class Server:
    """Pages /p/<name> with a favicon /icon/<name>.png, /redirect/<name> → /p/<name>-landing, /audio."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def send(self, code: int, body: bytes, kind: str, extra: dict | None = None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?")[0]
                outer.requests.append(path)
                parts = path.strip("/").split("/")
                if parts[0] == "p" and len(parts) == 2:
                    name = parts[1]
                    base = name.split("-")[0]
                    icon = base if base in COLORS else "other"
                    audio = '<audio src="/tone.wav" autoplay loop></audio>' if name == "audio" else ""
                    body = (
                        f"<!doctype html><title>{name}</title><link rel=icon href=/icon/{icon}.png>"
                        f"<h1>{name}</h1>{audio}"
                    ).encode()
                    self.send(200, body, "text/html; charset=utf-8")
                elif parts[0] == "icon":
                    self.send(
                        200, png(COLORS.get(parts[1].removesuffix(".png"), COLORS["other"])), "image/png"
                    )
                elif parts[0] == "redirect":
                    self.send(302, b"", "text/plain", {"Location": f"/p/{parts[1]}-landing"})
                elif parts[0] == "tone.wav":
                    self.send(200, tone_wav(), "audio/wav")
                else:
                    self.send(404, b"not found", "text/plain")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return self.base + path

    def count(self, prefix: str) -> int:
        return sum(1 for r in self.requests if r.startswith(prefix))

    def stop(self) -> None:
        self.httpd.shutdown()


def ff(*args: str) -> str:
    return ffcli.run(*args)


def chrome(js: str):
    return json.loads(ff("eval-chrome", js))


def chrome_json(js: str):
    return json.loads(chrome(js))


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def async_js(body: str) -> str:
    return "return (async () => {" + body + "})()"


STATE_JS = """
const pc = document.getElementById("pinned-tabs-container");
const list = document.getElementById("tabbrowser-arrowscrollbox").getBoundingClientRect();
const r = (el) => {
  const b = el.getBoundingClientRect();
  return { x: b.x, y: b.y, w: b.width, h: b.height };
};
return JSON.stringify({
  columns: pc.style.getPropertyValue("--arc-essentials-columns"),
  grid: r(pc),
  listTop: list.y,
  layout: document.documentElement.hasAttribute("arc-sidebar"),
  active: arcSpaces.active(),
  selected: gBrowser.selectedTab.pinned ? "E:" + arcEssentials.essentialUrl(gBrowser.selectedTab)
    : "T:" + gBrowser.selectedTab.linkedBrowser.currentURI.spec,
  tiles: arcEssentials.tabs().map((t) => {
    const bg = t.querySelector(".tab-background");
    const dot = getComputedStyle(t.querySelector(".tab-content"), "::after");
    return {
      url: arcEssentials.essentialUrl(t),
      now: arcEssentials.tabUrl(t),
      changed: t.hasAttribute("arc-essential-changed"),
      dot: dot.content !== "none" && dot.display !== "none",
      pending: t.hasAttribute("pending"),
      selected: t.selected,
      hidden: t.hidden,
      image: t.getAttribute("image") || "",
      label: getComputedStyle(t.querySelector(".tab-label-container")).display,
      rect: r(bg),
      bg: getComputedStyle(bg).backgroundColor,
    };
  }),
  tabs: gBrowser.tabs.filter((t) => !t.pinned && !t.hidden).map((t) => t.linkedBrowser.currentURI.spec),
  count: gBrowser.tabs.length,
});
"""


def state() -> dict:
    return chrome_json(STATE_JS)


def tile_sel(index: int) -> str:
    return f"#pinned-tabs-container > .tabbrowser-tab:nth-child({index + 1})"


def set_dark(dark: bool) -> None:
    chrome(f'Services.prefs.setIntPref("ui.systemUsesDarkTheme", {int(dark)}); return 1')
    ff("sleep", "0.5")


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))


# Real mouse events at the centre of an element (Window.synthesizeMouseEvent, like EventUtils).
CLICK_JS = """
const [selector, button] = %s;
const el = document.querySelector(selector);
const b = el.getBoundingClientRect();
const x = b.x + b.width / 2, y = b.y + b.height / 2;
const send = (type) => window.synthesizeMouseEvent(type, x, y, { button }, { isDOMEventSynthesized: false });
const hit = document.elementFromPoint(x, y);
send("mousemove"); send("mousedown"); send("mouseup");
await new Promise((res) => setTimeout(res, 300));
return JSON.stringify({ hit: el === hit || el.contains(hit) });
"""


def click(selector: str) -> dict:
    return chrome_json(async_js(CLICK_JS % json.dumps([selector, 0])))


# A right-click opens the tab context menu: mousedown, contextmenu, mouseup with button 2.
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
const ids = ["arc-essentials-add", "arc-essentials-remove", "arc-essentials-reset", "arc-essentials-replace",
  "context_pinTab", "context_unpinTab", "context_pinSelectedTabs", "context_unpinSelectedTabs"];
return JSON.stringify({
  opened,
  context: TabContextMenu.contextTab === el,
  visible: ids.filter((id) => { const i = document.getElementById(id); return i && !i.hidden; }),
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


def context_menu(selector: str) -> dict:
    return chrome_json(async_js(CONTEXT_JS % json.dumps([selector])))


def activate(item_id: str) -> None:
    chrome(async_js(ACTIVATE_JS % json.dumps([item_id])))


def close_menu() -> None:
    chrome('document.getElementById("tabContextMenu").hidePopup(); return 1')


def wait_for(js: str, what: str, timeout: float = 8.0):
    body = f"""
const end = Date.now() + {int(timeout * 1000)};
while (Date.now() < end) {{
  const v = (() => {{ {js} }})();
  if (v) return JSON.stringify(v);
  await new Promise((res) => setTimeout(res, 100));
}}
return JSON.stringify(null);
"""
    value = chrome_json(async_js(body))
    check(value is not None, f"wait: {what}")
    return value


def open_tab(url: str, select: bool = False) -> None:
    sel = "gBrowser.selectedTab = t;" if select else ""
    chrome(f"const t = gBrowser.addTrustedTab({json.dumps(url)}); {sel} return 1")


def add_by_url(url: str) -> None:
    """New tabs open at the top of the unpinned tabs (0008): find the tab by its URL, not its place."""
    found = f"gBrowser.tabs.find((t) => !t.pinned && t.linkedBrowser.currentURI.spec === {json.dumps(url)})"
    wait_for(f"return {found} ? 1 : 0", f"{url} loads")
    chrome(f"arcEssentials.add([{found}]); return 1")


def essential_index(st: dict, url: str) -> int:
    return [t["url"] for t in st["tiles"]].index(url)


def test_grid(srv: Server) -> list[str]:
    ff("open", srv.url("/p/start"))
    names = ["mail", "cal", "music", "docs"]
    urls = [srv.url(f"/p/{n}") for n in names]
    for u in urls:
        open_tab(u)
    has_tab = "(u) => gBrowser.tabs.some((t) => t.linkedBrowser.currentURI.spec === u)"
    loaded = f"{json.dumps(urls)}.every({has_tab})"
    wait_for(f"return {loaded} ? 1 : 0", "the four pages load")
    chrome(
        f"const urls = {json.dumps(urls)};"
        " const byUrl = (u) => gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === u);"
        " arcEssentials.add(urls.map(byUrl));"
        " return 1"
    )
    wait_for("return arcEssentials.tabs().every((t) => t.getAttribute('image'))", "the tiles have favicons")
    st = state()
    check(st["layout"], "the Arc layout applies")
    check(
        [t["url"] for t in st["tiles"]] == urls,
        f"4 Essentials with their URLs: {[t['url'] for t in st['tiles']]}",
    )
    check(st["columns"] == "4", f"4 columns at the default width: {st['columns']}")
    ys = {round(t["rect"]["y"]) for t in st["tiles"]}
    check(len(ys) == 1, f"one row of 4 tiles: {ys}")
    for t in st["tiles"]:
        check(
            40 <= t["rect"]["w"] <= 60 and abs(t["rect"]["h"] - 44) <= 1,
            f"tile size near square, {t['rect']['w']:.0f}x{t['rect']['h']:.0f}",
        )
    check(all(t["label"] == "none" for t in st["tiles"]), "no title on the tiles")
    check(
        all(t["image"].startswith("data:image/png") for t in st["tiles"]), "tile icons are the page favicons"
    )
    check(
        st["grid"]["y"] + st["grid"]["h"] <= st["listTop"] + 1,
        f"the grid is above the tab list: {st['grid']}",
    )
    check(not any(t["changed"] or t["dot"] for t in st["tiles"]), "no dot on tiles at their Essential URL")

    # A fifth Essential starts a second row.
    open_tab(srv.url("/p/news"))
    add_by_url(srv.url("/p/news"))
    st = state()
    check(len({round(t["rect"]["y"]) for t in st["tiles"]}) == 2, "5 Essentials: two rows")

    # A narrow sidebar: 3 per row.
    chrome('document.querySelector("sidebar-main").style.width = "170px"; return 1')
    ff("sleep", "0.5")
    narrow = state()
    check(narrow["columns"] == "3", f"3 columns in a narrow sidebar: {narrow['columns']}")
    check(
        len({round(t["rect"]["x"]) for t in narrow["tiles"]}) == 3,
        "narrow: 3 tile columns",
    )
    ff("shot", str(SHOTS / "grid-narrow.png"))
    chrome('document.querySelector("sidebar-main").style.width = ""; return 1')
    ff("sleep", "0.5")
    check(state()["columns"] == "4", "back to 4 columns")

    # The selected tile is brighter than the others.
    click(tile_sel(1))
    st = state()
    check(st["tiles"][1]["selected"], "a click on a tile selects it")
    check(st["tiles"][1]["bg"] != st["tiles"][0]["bg"], f"selected tile background: {st['tiles'][1]['bg']}")
    shots("grid")
    return urls + [srv.url("/p/news")]


def test_audio(srv: Server) -> None:
    chrome('Services.prefs.setIntPref("media.autoplay.default", 0); return 1')
    open_tab(srv.url("/p/audio"), select=True)
    add_by_url(srv.url("/p/audio"))
    wait_for(
        "return arcEssentials.tabs().find((t) => t.hasAttribute('soundplaying')) ? 1 : 0",
        "the audio Essential plays (soundplaying)",
        timeout=15,
    )
    info = chrome_json(
        "const t = arcEssentials.tabs().find((t) => t.hasAttribute('soundplaying'));"
        " const o = t.querySelector('.tab-icon-overlay'); const a = o.getBoundingClientRect();"
        " const b = t.querySelector('.tab-background').getBoundingClientRect();"
        " return JSON.stringify({ display: getComputedStyle(o).display,"
        " img: getComputedStyle(o).listStyleImage, inside: a.width > 0 && a.x >= b.x"
        " && a.right <= b.right + 0.5 && a.y >= b.y && a.bottom <= b.bottom + 0.5 })"
    )
    check(
        info["display"] != "none" and "audio-playing" in info["img"] and info["inside"],
        f"the audio indicator shows on the tile: {info}",
    )
    shots("audio")
    chrome(
        "const t = arcEssentials.tabs().find((t) => t.hasAttribute('soundplaying'));"
        " gBrowser.removeTab(t); return 1"
    )


def test_context_menu(srv: Server) -> None:
    url = srv.url("/p/chat")
    open_tab(url, select=True)
    ff("sleep", "0.5")
    menu = context_menu('#tabbrowser-arrowscrollbox .tabbrowser-tab[label="chat"]')
    check(menu["opened"] and menu["context"], f"right-click on a tab opens the tab context menu: {menu}")
    check(
        menu["visible"] == ["arc-essentials-add"],
        f"tab menu: only 'Add to Essentials', no Firefox pin items: {menu['visible']}",
    )
    activate("arc-essentials-add")
    st = state()
    check(st["tiles"][-1]["url"] == url, f"'Add to Essentials' adds the tab at the end: {st['tiles'][-1]}")

    sel = tile_sel(len(st["tiles"]) - 1)
    menu = context_menu(sel)
    check(menu["opened"] and menu["context"], "right-click on a tile opens the tab context menu")
    check(
        menu["visible"] == ["arc-essentials-remove"],
        f"tile menu: 'Remove from Essentials': {menu['visible']}",
    )
    activate("arc-essentials-remove")
    st = state()
    check(url not in [t["url"] for t in st["tiles"]], "'Remove from Essentials' removes the tile")
    info = chrome_json(
        f"const t = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)});"
        " return JSON.stringify({ pinned: t.pinned,"
        " value: SessionStore.getCustomTabValue(t, 'arcEssentialUrl'),"
        " space: arcSpaces.spaceOf(t) === arcSpaces.active(), hidden: t.hidden })"
    )
    check(
        info == {"pinned": False, "value": "", "space": True, "hidden": False},
        f"the removed tab is a normal tab of the active space: {info}",
    )


DRAG_JS = """
const [url] = %s;
const ds = Cc["@mozilla.org/widget/dragservice;1"].getService(Ci.nsIDragService);
const src = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === url);
const tile = gBrowser.tabs.find((t) => t.pinned);
const centre = (el) => {
  const r = el.getBoundingClientRect();
  return [r.x + r.width / 2, r.y + r.height / 2];
};
const [sx, sy] = centre(src);
const [tx, ty] = centre(tile);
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
return JSON.stringify({ pinned: src.pinned, url: arcEssentials.essentialUrl(src),
  inGrid: document.getElementById("pinned-tabs-container").contains(target) });
"""


def test_drag_to_grid(srv: Server) -> None:
    url = srv.url("/p/shop")
    open_tab(url, select=True)
    ff("sleep", "0.8")
    res = chrome_json(async_js(DRAG_JS % json.dumps([url])))
    check(res["inGrid"] and res["pinned"], f"a tab dropped on the grid becomes an Essential: {res}")
    check(res["url"] == url, "the dropped tab has its Essential URL")


def test_reorder(urls: list[str]) -> list[str]:
    before = [t["url"] for t in state()["tiles"]]
    # The Firefox drop code moves the tab with moveTabTo. A scripted drag in the grid does not give a
    # stable drop position (see 0007, Tests).
    chrome("const t = arcEssentials.tabs().at(-1); gBrowser.moveTabTo(t, { tabIndex: 0 }); return 1")
    after = [t["url"] for t in state()["tiles"]]
    check(after == [before[-1], *before[:-1]], f"reorder: the last tile is now the first: {after}")
    st = state()
    check(st["tiles"][0]["rect"]["x"] < st["tiles"][1]["rect"]["x"], "the grid shows the new order")
    return after


def test_click_keeps_state(srv: Server) -> None:
    click(tile_sel(2))
    ff("sleep", "0.5")
    ff("eval-content", "window.arcMark = 42; return 1")
    click("#tabbrowser-arrowscrollbox .tabbrowser-tab:not([hidden])")
    check(not state()["selected"].startswith("E:"), "a click on a normal tab leaves the Essential")
    click(tile_sel(2))
    mark = json.loads(ff("eval-content", "return window.arcMark ?? null"))
    check(mark == 42, f"a click on the tile selects it again and keeps the page state: {mark}")


def test_spaces(urls: list[str]) -> None:
    before = state()
    chrome(
        'const s = arcSpaces.createSpace({ name: "Work", icon: "💼", color: "blue" });'
        " arcSpaces.switchTo(s.id); return 1"
    )
    ff("sleep", "0.5")
    st = state()
    check(st["active"] != before["active"], "a second space is active")
    check(
        [t["url"] for t in st["tiles"]] == [t["url"] for t in before["tiles"]]
        and not any(t["hidden"] for t in st["tiles"]),
        "the same Essentials show in the second space",
    )
    check(st["grid"]["h"] > 40, "the grid is visible in the second space")
    click(tile_sel(0))
    st2 = state()
    check(
        st2["tiles"][0]["selected"] and st2["active"] == st["active"], "a tile click keeps the active space"
    )
    shots("space-work")
    ff("key", "Ctrl+1")
    ff("sleep", "0.5")
    st3 = state()
    check(
        st3["active"] == before["active"] and len(st3["tiles"]) == len(before["tiles"]),
        "Ctrl+1: back to Home, same tiles",
    )


def test_overlay() -> None:
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")
    hidden = chrome_json(
        'const r = document.getElementById("pinned-tabs-container").getBoundingClientRect();'
        " return JSON.stringify({ right: r.right,"
        " autohide: document.documentElement.hasAttribute('arc-autohide') })"
    )
    check(hidden["autohide"] and hidden["right"] <= 0, f"auto-hide: the grid is off screen: {hidden}")
    out = ff(
        "steps",
        "move 1 400",
        "sleep 0.5",
        "eval-chrome "
        + shlex.quote(
            'const r = document.getElementById("pinned-tabs-container").getBoundingClientRect();'
            " return JSON.stringify({ x: r.x, w: r.width, h: r.height,"
            " peek: document.documentElement.hasAttribute('arc-sidebar-peek') })"
        ),
        f"shot {SHOTS / 'overlay.png'}",
        "eval-chrome " + shlex.quote(async_js(CLICK_JS % json.dumps([tile_sel(3), 0]))),
        "eval-chrome "
        + shlex.quote("return JSON.stringify({ sel: gBrowser.selectedTab === arcEssentials.tabs()[3] })"),
    )
    lines = [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]
    peek, clicked, sel = lines[0], lines[1], lines[2]
    check(peek["peek"] and peek["x"] >= 0 and peek["h"] > 40, f"the overlay shows the grid: {peek}")
    check(clicked["hit"] and sel["sel"], f"a click on a tile in the overlay selects it: {clicked} {sel}")
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.5")


def test_changed_and_reset(srv: Server) -> None:
    st = state()
    index = 1
    essential = st["tiles"][index]["url"]
    click(tile_sel(index))
    ff("open", srv.url("/p/other"))
    st = state()
    t = st["tiles"][index]
    check(t["changed"] and t["dot"], f"a tile that left its Essential URL gets the dot: {t}")
    check(t["url"] == essential, "the Essential URL does not change")
    shots("changed")

    ff("open", essential + "#section")
    check(not state()["tiles"][index]["changed"], "a fragment of the Essential URL is no change")
    ff("open", srv.url("/p/other"))

    menu = context_menu(tile_sel(index))
    check(
        menu["visible"] == ["arc-essentials-remove", "arc-essentials-reset", "arc-essentials-replace"],
        f"tile menu of a changed tile: remove, reset, replace: {menu['visible']}",
    )
    activate("arc-essentials-reset")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(essential)}",
        "'Reset to Essential URL' loads the Essential URL",
    )
    check(not state()["tiles"][index]["changed"], "after reset: no dot")

    ff("open", srv.url("/p/cal-today"))
    context_menu(tile_sel(index))
    activate("arc-essentials-replace")
    t = state()["tiles"][index]
    check(
        t["url"] == srv.url("/p/cal-today") and not t["changed"], f"'Replace Essential URL with Current': {t}"
    )
    chrome(
        f"arcEssentials.setEssentialUrl(arcEssentials.tabs()[{index}], {json.dumps(essential)});"
        f" arcEssentials.reset(arcEssentials.tabs()[{index}]); return 1"
    )
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(essential)}",
        "back to the Essential URL",
    )

    # A redirect of the Essential URL (http → landing page) is the Essential page.
    open_tab(srv.url("/redirect/docs"), select=True)
    wait_for(
        "return gBrowser.selectedBrowser.currentURI.spec.endsWith('/p/docs-landing')", "the redirect lands"
    )
    chrome("arcEssentials.add([gBrowser.selectedTab]); return 1")
    ff("sleep", "0.3")
    t = state()["tiles"][-1]
    check(
        t["url"] == srv.url("/p/docs-landing") and not t["changed"], f"pinned after a redirect: no dot: {t}"
    )
    chrome(
        "const t = arcEssentials.tabs().at(-1);"
        f" arcEssentials.setEssentialUrl(t, {json.dumps(srv.url('/redirect/docs'))});"
        " arcEssentials.reset(t); return 1"
    )
    wait_for(
        "return gBrowser.selectedBrowser.currentURI.spec.endsWith('/p/docs-landing')",
        "the redirect lands again",
    )
    ff("sleep", "0.3")
    t = state()["tiles"][-1]
    check(not t["changed"], f"the Essential URL redirects: the landing page is no change: {t}")
    landing = chrome("return arcEssentials.landingUrl(arcEssentials.tabs().at(-1))")
    check(landing == srv.url("/p/docs-landing"), f"landing URL stored: {landing}")
    ff("open", srv.url("/p/other"))
    check(state()["tiles"][-1]["changed"], "another page after the redirect: the dot")
    chrome("gBrowser.removeTab(arcEssentials.tabs().at(-1)); return 1")


def test_cmd_w(srv: Server) -> None:
    st = state()
    index = 0
    essential = st["tiles"][index]["url"]
    path = essential.removeprefix(srv.base)
    # The last used normal tab gets the focus after the close.
    chrome(
        "const t = gBrowser.visibleTabs.filter((t) => !t.pinned).at(-1); gBrowser.selectedTab = t; return 1"
    )
    last = state()["selected"]
    click(tile_sel(index))
    own_icon = state()["tiles"][index]["image"]
    ff("open", srv.url("/p/other"))
    wait_for(
        f"return arcEssentials.tabs()[{index}].getAttribute('image') !== {json.dumps(own_icon)}", "other icon"
    )
    before = state()
    check(
        before["tiles"][index]["changed"] and before["tiles"][index]["selected"],
        "the Essential left its page",
    )
    other_icon = before["tiles"][index]["image"]
    requests = srv.count(path)
    ff("key", "Cmd+W")
    wait_for(
        f"const t = arcEssentials.tabs()[{index}]; return t.hasAttribute('pending') && !t.selected",
        "Cmd+W: the Essential unloads",
    )
    ff("sleep", "1.5")
    st = state()
    t = st["tiles"][index]
    check(
        len(st["tiles"]) == len(before["tiles"]) and st["count"] == before["count"],
        "Cmd+W keeps the Essential (no tab closes)",
    )
    check(t["pending"] and not t["selected"], f"Cmd+W unloads the Essential: {t}")
    check(
        t["now"] == essential and not t["changed"] and not t["dot"], f"Cmd+W: back to the Essential URL: {t}"
    )
    check(t["image"] == own_icon != other_icon, "Cmd+W: the tile shows the icon of the Essential URL again")
    check(st["selected"] == last, f"Cmd+W: the last used tab gets the focus: {st['selected']} (want {last})")
    check(srv.count(path) == requests, "Cmd+W: no load of the unloaded Essential")
    shots("unloaded")
    click(tile_sel(index))
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(essential)}"
        " && !gBrowser.selectedTab.hasAttribute('pending')",
        "a click loads the Essential URL again",
    )
    check(srv.count(path) == requests + 1, "the click loads the page once")


def test_favicon_cache(srv: Server) -> None:
    cached = srv.url("/p/cached")
    uncached = srv.url("/p/uncached")
    icon = png(COLORS["music"])
    data_url = "data:image/png;base64," + base64.b64encode(icon).decode()
    chrome(
        async_js(
            'const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");'
            f" const page = Services.io.newURI({json.dumps(cached)});"
            " await PlacesUtils.history.insert({ url: page, visits: [{ date: new Date() }] });"
            f" const icon = Services.io.newURI({json.dumps(srv.url('/icon/cached.png'))});"
            " await PlacesUtils.favicons.setFaviconForPage(page, icon,"
            f" Services.io.newURI({json.dumps(data_url)}));"
            " return 1"
        )
    )
    before = len(srv.requests)
    chrome(
        f"for (const url of {json.dumps([cached, uncached])}) {{"
        " const t = gBrowser.addTrustedTab(url,"
        " { createLazyBrowser: true, inBackground: true, skipAnimation: true });"
        " arcEssentials.add([t]); } return 1"
    )
    wait_for(
        f"const t = arcEssentials.tabs().find((t) => arcEssentials.essentialUrl(t) === {json.dumps(cached)});"
        " return (t.getAttribute('image') || '').startsWith('data:image/png')",
        "an unloaded Essential gets its icon from the favicon cache",
    )
    ff("sleep", "1")
    info = chrome_json(
        f"const url = {json.dumps(uncached)};"
        " const t = arcEssentials.tabs().find((t) => arcEssentials.essentialUrl(t) === url);"
        " return JSON.stringify({ image: t.getAttribute('image') || '',"
        " pending: t.hasAttribute('pending') || !t.linkedPanel })"
    )
    check(
        info["image"] == "" and info["pending"], f"no cache: the default icon, the tab stays unloaded: {info}"
    )
    check(
        len(srv.requests) == before,
        f"no requests for unloaded Essentials or their icons: {srv.requests[before:]}",
    )
    shots("cached-icon")
    chrome(
        f"const urls = {json.dumps([cached, uncached])};"
        " gBrowser.removeTabs(arcEssentials.tabs()"
        ".filter((t) => urls.includes(arcEssentials.essentialUrl(t)))); return 1"
    )


# `ff stop` sends SIGTERM. A normal quit saves the session and the pin store (0020), so tests do it first.
FLUSH_JS = async_js(
    'const { TabStateFlusher } = ChromeUtils.importESModule("moz-src:///browser/components/sessionstore/TabStateFlusher.sys.mjs");'
    ' const { SessionSaver } = ChromeUtils.importESModule("moz-src:///browser/components/sessionstore/SessionSaver.sys.mjs");'
    " await TabStateFlusher.flushWindow(window); await SessionSaver.run();"
    " arcPinRestore.collect(); await arcPinRestore.store.save(); return 1"
)


def test_restart(srv: Server) -> None:
    # One tile left its page before the restart.
    click(tile_sel(1))
    ff("open", srv.url("/p/other"))
    before = state()
    check(before["tiles"][1]["changed"], "before restart: tile 2 has the dot")
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for("return arcEssentials.tabs().length > 0 ? 1 : 0", "the Essentials come back")
    ff("sleep", "2")
    st = state()
    check(
        [t["url"] for t in st["tiles"]] == [t["url"] for t in before["tiles"]],
        f"restart with session restore: same Essentials, same order: {[t['url'] for t in st['tiles']]}",
    )
    check(st["tiles"][1]["changed"] and st["tiles"][1]["dot"], "restart: the dot stays")
    check(not any(t["changed"] for i, t in enumerate(st["tiles"]) if i != 1), "restart: no other dots")
    check(st["columns"] == "4" and st["layout"], "restart: the grid")

    # Without session restore ("Open previous windows and tabs" off) Firefox still restores pinned tabs.
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start"))
    wait_for(
        "return arcEssentials.tabs().length > 0 ? 1 : 0", "the Essentials come back without session restore"
    )
    ff("sleep", "2")
    st = state()
    check(
        [t["url"] for t in st["tiles"]] == [t["url"] for t in before["tiles"]],
        f"restart without session restore: same Essentials and URLs: {[t['url'] for t in st['tiles']]}",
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
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-essentials.uc.js" in loaded and "arc-essentials.uc.css" in loaded, f"loader: {loaded}")
        urls = test_grid(srv)
        test_audio(srv)
        test_context_menu(srv)
        test_drag_to_grid(srv)
        urls = test_reorder(urls)
        test_click_keeps_state(srv)
        test_spaces(urls)
        test_overlay()
        test_changed_and_reset(srv)
        test_cmd_w(srv)
        test_favicon_cache(srv)
        test_restart(srv)
        set_dark(True)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
