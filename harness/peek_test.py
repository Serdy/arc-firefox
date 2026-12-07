#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of Peek (chrome/arc/arc-peek.uc.js, .uc.css and the ArcPeek actor).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process. It answers as two sites: http://127.0.0.1:<port>
and http://localhost:<port>. The test makes no other network calls.
Link clicks are real mouse events (Window.synthesizeMouseEvent from the browser window into the page).
Checks:

- a link to another site from an Essential opens a Peek; the Essential stays on its page with its state,
- a link to the same site from an Essential navigates the tab (no Peek),
- a link to another site from a space pin opens a Peek; from an unpinned tab it navigates the tab,
- a kept tab opens the other site by script: window.open(url), a target=_blank link made in a click
  handler and location.href open a Peek; window.opener, postMessage and window.close() work;
  window.open with popup features stays a popup window; window.open to the same site is a Peek too,
- the AWS access portal: a same-site hash link with target=_blank and rel=noopener noreferrer (also a
  React-like handler with preventDefault + window.open) opens a Peek; the redirect to the other site
  stays in it,
- Shift+click opens a Peek from any tab, and no new window,
- close: Esc in the page, a click on the backdrop, the close button, Cmd+W, a select of another tab;
  the Peek tab is not in "Recently Closed Tabs",
- links in the Peek page load in the Peek; Cmd+L shows the Peek URL,
- "Open as Tab": the page with its history and state becomes the first unpinned tab of the active space,
- "Copy Link" copies the Peek URL,
- prefs: arc.peek.auto = false, arc.peek.modifier,
- spaces (a space switch closes the Peek, "Open as Tab" in the second space), the auto-hide overlay,
- restart with session restore: no Peek tab comes back.

Screenshots (dark and light): shots/peek/.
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
    CLICK_JS,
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
SHOTS = ROOT / "shots" / "peek"
APP = ffcli.test_app()


class Server:
    """/p/<name>: a page with links. #same: /p/<name>-same on the same site. #other: /p/<name>-other on the
    other site (127.0.0.1 <-> localhost). #blank: the same as #other with target=_blank.
    Buttons that open the other site by script: #open (window.open(url)), #dyn (a target=_blank link made and
    clicked in the click handler), #js (location.href), #popup (window.open with popup features).
    #open-same: window.open(url) to the same site.
    #role: the AWS access portal link (same-site hash href, target=_blank, rel=noopener noreferrer).
    #role-js: the same href without target; a delegated click handler calls preventDefault and
    window.open(href, "_blank", "noopener,noreferrer"). A page with the hash #/console redirects by script to
    /p/<name>-console on the other site.
    A page with an opener sends it a message; the opener puts it into its title ("msg:<path>")."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                path = self.path.split("?")[0]
                host = self.headers.get("Host", "")
                outer.requests.append(host + path)
                parts = path.strip("/").split("/")
                if parts[0] != "p" or len(parts) != 2:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                name = parts[1]
                other = outer.other_base(host)
                colour = "#fde68a" if host.startswith("127.") else "#bfdbfe"
                body = (
                    f"<!doctype html><title>{name}</title>"
                    "<body style='margin:0;padding:24px;font:18px system-ui;min-height:3000px;"
                    f"background:{colour}'>"
                    f"<h1>{name}</h1><p>{host}</p>"
                    # Fixed links: the test scrolls the page, and the links stay in view.
                    "<nav style='position:fixed;top:170px;left:24px;display:grid;gap:12px'>"
                    f"<a id=same href='/p/{name}-same'>same site</a>"
                    f"<a id=other href='{other}/p/{name}-other'>other site</a>"
                    f"<a id=blank target=_blank href='{other}/p/{name}-blank'>other site, new tab</a>"
                    f"<button id=open onclick='window.open(\"{other}/p/{name}-open\")'>window.open</button>"
                    '<button id=dyn onclick=\'const a = document.createElement("a");'
                    f' a.href = "{other}/p/{name}-dyn"; a.target = "_blank"; a.click()\'>new link</button>'
                    f"<button id=js onclick='location.href = \"{other}/p/{name}-js\"'>location.href</button>"
                    f'<button id=popup onclick=\'window.open("{other}/p/{name}-popup", "arcpopup",'
                    ' "width=500,height=400")\'>popup</button>'
                    f"<button id=open-same onclick='window.open(\"/p/{name}-open-same\")'>same site</button>"
                    # AWS access portal: a same-site hash link, target=_blank, rel=noopener noreferrer.
                    # The new page redirects by script to the other site (#/console -> <name>-console).
                    "<a id=role target=_blank rel='noopener noreferrer'"
                    " href='#/console?account_id=1&role_name=admin'>role link</a>"
                    # The same link without target: a React-like handler (delegated, bubble) calls
                    # preventDefault and window.open with noopener.
                    "<a id=role-js data-open href='#/console?account_id=2&role_name=admin'>role script</a>"
                    "</nav><script>"
                    "addEventListener('message', (e) => { document.title = 'msg:' + e.data; });"
                    "if (window.opener) window.opener.postMessage(location.pathname, '*');"
                    "document.addEventListener('click', (e) => { const a = e.target.closest('a[data-open]');"
                    " if (!a) return; e.preventDefault();"
                    " window.open(a.href, '_blank', 'noopener,noreferrer'); });"
                    "if (location.hash.startsWith('#/console'))"
                    f" setTimeout(() => location.replace('{other}/p/{name}-console'), 200);"
                    "</script></body>"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.a = f"http://127.0.0.1:{self.port}"
        self.b = f"http://localhost:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def other_base(self, host: str) -> str:
        return self.b if host.startswith("127.") else self.a

    def stop(self) -> None:
        self.httpd.shutdown()


STATE_JS = """
const peek = arcPeek.current;
const sel = gBrowser.selectedTab;
const panel = (t) => t && document.getElementById(t.linkedPanel);
const r = (el) => {
  if (!el) return null;
  const b = el.getBoundingClientRect();
  return { x: b.x, y: b.y, w: b.width, h: b.height };
};
const tp = r(document.getElementById("tabbrowser-tabpanels"));
return JSON.stringify({
  open: !!peek,
  peekUrl: peek ? peek.tab.linkedBrowser.currentURI.spec : null,
  peekHidden: peek ? peek.tab.hidden : null,
  peekSelected: peek ? peek.tab.selected : null,
  parentUrl: peek ? peek.parent.linkedBrowser.currentURI.spec : null,
  parentActive: peek ? peek.parent.linkedBrowser.docShellIsActive : null,
  parentShown: peek ? panel(peek.parent).classList.contains("split-view-panel-active") : null,
  parentRow: peek ? peek.parent.hasAttribute("arc-peek-parent") : null,
  shown: peek ? panel(peek.tab).hasAttribute("arc-peek-shown") : null,
  card: peek ? r(panel(peek.tab).querySelector(".browserContainer")) : null,
  panels: tp,
  selected: sel.linkedBrowser.currentURI.spec,
  urlbar: gURLBar.value,
  tabs: gBrowser.tabs.length,
  visible: gBrowser.visibleTabs.map((t) => t.linkedBrowser.currentURI.spec),
  peekTabs: gBrowser.tabs.filter((t) => t.hasAttribute("arc-peek-tab")).length,
  closed: SessionStore.getClosedTabCountForWindow(window),
  windows: BrowserWindowTracker.orderedWindows.length,
});
"""


def state() -> dict:
    return chrome_json(STATE_JS)


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("sleep", "0.4")
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))
    set_dark(True)


MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "meta": 8}  # nsIDOMWindowUtils.MODIFIER_*

# Real mouse events at a point of the page in the selected browser (CSS pixels of the page).
PAGE_CLICK_JS = """
const [x, y, modifiers] = %s;
const b = gBrowser.selectedBrowser.getBoundingClientRect();
const send = (type) => window.synthesizeMouseEvent(type, b.x + x, b.y + y,
  { button: 0, clickCount: 1, modifiers }, { isDOMEventSynthesized: false });
send("mousemove"); send("mousedown"); send("mouseup");
await new Promise((res) => setTimeout(res, 400));
return 1;
"""


def click_link(selector: str, *mods: str) -> None:
    point = json.loads(
        ff(
            "eval-content",
            f"const b = document.querySelector({json.dumps(selector)}).getBoundingClientRect();"
            " return [b.x + b.width / 2, b.y + b.height / 2]",
        )
    )
    bits = 0
    for m in mods:
        bits |= MODIFIERS[m]
    chrome(async_js(PAGE_CLICK_JS % json.dumps([*point, bits])))


def click_ui(selector: str) -> dict:
    return chrome_json(async_js(CLICK_JS % json.dumps([selector, 0])))


def wait_open(url: str) -> dict:
    found = chrome_json(
        async_js(
            "const end = Date.now() + 8000; while (Date.now() < end) { const p = arcPeek.current;"
            " if (p && !p.closing && p.tab.linkedBrowser.currentURI.spec === "
            + json.dumps(url)
            + ") return '1';"
            " await new Promise((r) => setTimeout(r, 100)); } return '0'"
        )
    )
    if not found:
        print("state:", json.dumps(state()))
    wait_for(
        "const p = arcPeek.current; return p && !p.closing && p.tab.linkedBrowser.currentURI.spec === "
        f"{json.dumps(url)} && !p.tab.hasAttribute('busy') && document.getElementById(p.tab.linkedPanel)"
        ".hasAttribute('arc-peek-shown') ? 1 : 0",
        f"Peek shows {url}",
    )
    ff("sleep", "0.3")
    return state()


def wait_closed() -> dict:
    wait_for(
        "return !arcPeek.current && !gBrowser.tabs.some((t) => t.hasAttribute('arc-peek-tab')) ? 1 : 0",
        "the Peek closes",
    )
    return state()


def open_tab(url: str) -> None:
    chrome(f"gBrowser.selectedTab = gBrowser.addTrustedTab({json.dumps(url)}); return 1")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)}"
        " && !gBrowser.selectedTab.hasAttribute('busy') ? 1 : 0",
        f"{url} loads",
    )


def select_url(url: str) -> None:
    chrome(
        "gBrowser.selectedTab = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === "
        f"{json.dumps(url)}); return 1"
    )


def set_marker(value: int) -> None:
    ff("eval-content", f"window.arcMarker = {value}; window.scrollTo(0, 300); return 1")


def marker() -> list:
    return json.loads(ff("eval-content", "return [window.arcMarker ?? null, window.scrollY]"))


def check_peek(st: dict, url: str, parent: str, what: str) -> None:
    check(st["open"] and st["peekUrl"] == url, f"{what}: Peek shows {url}: {st['peekUrl']}")
    check(st["peekSelected"] and st["peekHidden"], f"{what}: the Peek tab is selected and hidden")
    check(st["parentUrl"] == parent, f"{what}: the tab under it stays on {parent}: {st['parentUrl']}")
    check(
        st["parentActive"] and st["parentShown"] and st["parentRow"],
        f"{what}: the tab under it stays rendered and its row looks selected",
    )
    check(url not in st["visible"], f"{what}: no row for the Peek tab: {st['visible']}")
    card, panels = st["card"], st["panels"]
    ratio_w, ratio_h = card["w"] / panels["w"], card["h"] / panels["h"]
    check(
        0.8 <= ratio_w <= 0.92 and 0.85 <= ratio_h <= 0.95,
        f"{what}: the card is {ratio_w:.2f} x {ratio_h:.2f} of the content area",
    )


def test_essential(srv: Server) -> str:
    home = f"{srv.a}/p/ess"
    open_tab(home)
    chrome("arcEssentials.add([gBrowser.selectedTab]); return 1")
    wait_for("return gBrowser.selectedTab.pinned ? 1 : 0", "the tab is an Essential")
    set_marker(7)
    before = state()

    click_link("#other")
    st = wait_open(f"{srv.b}/p/ess-other")
    check_peek(st, f"{srv.b}/p/ess-other", home, "Essential, other site")
    check(st["urlbar"].endswith("/p/ess-other"), f"the urlbar shows the Peek URL: {st['urlbar']}")
    shots("essential")

    ff("key", "Escape")
    st = wait_closed()
    check(st["selected"] == home, f"Esc: the Essential is selected again: {st['selected']}")
    check(st["tabs"] == before["tabs"], "Esc: the Peek tab is gone")
    check(st["closed"] == before["closed"], "Esc: the Peek is not in Recently Closed Tabs")
    check(marker() == [7, 300], f"the Essential keeps its page state: {marker()}")
    check(
        not chrome("return gBrowser.selectedTab.hasAttribute('arc-essential-changed')"),
        "the Essential did not leave its page (no dot)",
    )

    click_link("#same")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(home + '-same')} ? 1 : 0",
        "same site: the Essential navigates",
    )
    st = state()
    check(not st["open"] and st["tabs"] == before["tabs"], "same site: no Peek, no new tab")
    chrome("arcEssentials.reset(gBrowser.selectedTab); return 1")
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(home)} ? 1 : 0", "reset")
    return home


def test_space_pin(srv: Server) -> str:
    home = f"{srv.a}/p/pin"
    open_tab(home)
    chrome("arcSpacePins.pin([gBrowser.selectedTab]); return 1")
    ff("sleep", "0.3")
    click_link("#other")
    st = wait_open(f"{srv.b}/p/pin-other")
    check_peek(st, f"{srv.b}/p/pin-other", home, "space pin, other site")

    # Backdrop: a point left of the card.
    card = st["card"]
    chrome(
        async_js(
            f"const [x, y] = {json.dumps([card['x'] - 20, card['y'] + card['h'] / 2])};"
            " const send = (t) => window.synthesizeMouseEvent(t, x, y, { button: 0 },"
            " { isDOMEventSynthesized: false }); send('mousemove'); send('mousedown'); send('mouseup');"
            " return 1"
        )
    )
    st = wait_closed()
    check(st["selected"] == home, "backdrop click: the space pin is selected again")

    # target=_blank to another site from a pin: also a Peek.
    tabs = st["tabs"]
    click_link("#blank")
    st = wait_open(f"{srv.b}/p/pin-blank")
    check(st["tabs"] == tabs + 1 and len(st["visible"]) == len(state()["visible"]), "target=_blank: a Peek")
    click_ui("#arc-peek-close")
    st = wait_closed()
    check(st["selected"] == home, "close button: the space pin is selected again")
    return home


def mark_main_window() -> None:
    # Marionette can attach the next command to a new window. Mark the test window first.
    chrome("document.documentElement.setAttribute('arc-test-main', ''); return 1")


def close_other_windows() -> None:
    chrome(
        "const all = BrowserWindowTracker.orderedWindows;"
        " const main = all.find((w) => w.document.documentElement.hasAttribute('arc-test-main'));"
        " all.filter((w) => w !== main).forEach((w) => w.close());"
        " main.document.documentElement.removeAttribute('arc-test-main'); main.focus(); return 1"
    )
    wait_for("return BrowserWindowTracker.orderedWindows.length === 1 ? 1 : 0", "the other windows close")


def test_page_opens(srv: Server, ess: str) -> None:
    """The page in a kept tab opens the other site by script (the AWS access portal case)."""
    select_url(ess)
    ff("sleep", "0.3")
    set_marker(5)
    before = state()

    # (a) window.open(url): a Peek. The opener relation stays: the Peek page sends a message to the Essential.
    click_link("#open")
    url = f"{srv.b}/p/ess-open"
    st = wait_open(url)
    check_peek(st, url, ess, "window.open")
    check(st["tabs"] == before["tabs"] + 1, "window.open: one new tab, the Peek tab")
    has_opener = ff("eval-content", "return window.opener !== null")
    check(has_opener == "true", "window.open: the Peek page has an opener")
    wait_for(
        "return arcPeek.current?.parent.linkedBrowser.contentTitle === 'msg:/p/ess-open' ? 1 : 0",
        "window.open: postMessage from the Peek page reaches the Essential",
    )
    shots("window-open")
    # The page closes its window (an SSO popup does this): the Peek closes, the Essential is selected.
    ff("eval-content", "setTimeout(() => window.close(), 0); return 1")
    st = wait_closed()
    check(st["selected"] == ess, f"window.close(): the Essential is selected again: {st['selected']}")
    check(st["tabs"] == before["tabs"], "window.close(): the Peek tab is gone")

    # (b) A target=_blank link made and clicked in the click handler.
    click_link("#dyn")
    st = wait_open(f"{srv.b}/p/ess-dyn")
    check_peek(st, f"{srv.b}/p/ess-dyn", ess, "script target=_blank")
    ff("key", "Escape")
    wait_closed()

    # (c) location.href in the click handler: a Peek, the Essential stays on its page.
    click_link("#js")
    st = wait_open(f"{srv.b}/p/ess-js")
    check_peek(st, f"{srv.b}/p/ess-js", ess, "location.href")
    ff("key", "Escape")
    st = wait_closed()
    check(st["selected"] == ess, "location.href: the Essential stays on its page")
    check(marker() == [5, 300], f"location.href: the Essential keeps its page state: {marker()}")

    # (d) window.open with popup features: a popup window, no Peek.
    mark_main_window()
    click_link("#popup")
    wait_for(
        f"return BrowserWindowTracker.orderedWindows.length > {before['windows']} ? 1 : 0",
        "popup features: a new window",
    )
    popup = chrome_json(
        "const w = BrowserWindowTracker.orderedWindows.find((x) =>"
        " !x.document.documentElement.hasAttribute('arc-test-main'));"
        " return JSON.stringify({ toolbar: w.toolbar.visible, width: w.innerWidth,"
        " url: w.gBrowser.selectedBrowser.currentURI.spec })"
    )
    # Marionette can run this in the popup window. Read the marked main window.
    st = chrome_json(
        "const w = BrowserWindowTracker.orderedWindows.find((x) =>"
        " x.document.documentElement.hasAttribute('arc-test-main'));"
        " return JSON.stringify({ open: !!w.arcPeek.current,"
        " selected: w.gBrowser.selectedBrowser.currentURI.spec, tabs: w.gBrowser.tabs.length,"
        " peekTabs: w.document.querySelectorAll('[arc-peek-tab]').length })"
    )
    check(not st["open"] and st["peekTabs"] == 0, f"popup features: no Peek: {st}")
    check(
        st["selected"] == ess and st["tabs"] == before["tabs"], f"popup features: the main window stays: {st}"
    )
    check(not popup["toolbar"] and popup["width"] <= 520, f"popup features: the window is a popup: {popup}")
    wait_for(
        "const w = BrowserWindowTracker.orderedWindows.find((x) =>"
        " !x.document.documentElement.hasAttribute('arc-test-main'));"
        " return w.gBrowser.selectedBrowser.currentURI.spec === "
        f"{json.dumps(srv.b + '/p/ess-popup')} ? 1 : 0",
        "popup features: the popup loads the other site",
    )
    close_other_windows()
    check(
        not chrome("return Services.prefs.getBoolPref('arc.sidebar.autohide', false)"),
        "popup features: the popup does not turn on sidebar auto-hide",
    )

    # (e) window.open(url) to the same site: a Peek too (Arc: a new tab from a pinned tab is a Peek).
    select_url(ess)
    before = state()
    click_link("#open-same")
    same = f"{srv.a}/p/ess-open-same"
    st = wait_open(same)
    check_peek(st, same, ess, "window.open to the same site")
    ff("key", "Escape")
    wait_closed()

    # (f) The AWS access portal role link: a same-site hash href, target=_blank, rel=noopener noreferrer.
    # The new page redirects by script to the other site. The redirect stays in the Peek.
    console = f"{srv.b}/p/ess-console"
    for sel, what in (("#role", "AWS role link"), ("#role-js", "AWS role, preventDefault + window.open")):
        click_link(sel)
        st = wait_open(console)
        check_peek(st, console, ess, what)
        check(st["tabs"] == before["tabs"] + 1, f"{what}: one new tab, the Peek tab")
        check(
            ff("eval-content", "return window.opener === null") == "true",
            f"{what}: noopener: the Peek page has no opener",
        )
        if sel == "#role":
            shots("aws-role")
        ff("key", "Escape")
        st = wait_closed()
        check(st["selected"] == ess and st["tabs"] == before["tabs"], f"{what}: Esc selects the Essential")
    check(marker()[0] == 5, f"AWS role: the Essential keeps its page state: {marker()}")

    # (g) A same-site hash link without target and without a handler: the Essential stays a normal page.
    ff("eval-content", "document.querySelector('#role-js').removeAttribute('data-open'); return 1")
    click_link("#role-js")
    ff("sleep", "1")
    st = state()
    check(not st["open"] and st["tabs"] == before["tabs"], f"same-site hash link: no Peek, no new tab: {st}")
    check(
        st["selected"].startswith(ess + "#/console"),
        f"same-site hash link: the Essential navigates (hash): {st['selected']}",
    )
    chrome("arcEssentials.reset(gBrowser.selectedTab); return 1")
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(ess)} ? 1 : 0", "reset")


def test_unpinned(srv: Server) -> None:
    home = f"{srv.a}/p/plain"
    open_tab(home)
    tabs = state()["tabs"]
    click_link("#other")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(srv.b + '/p/plain-other')} ? 1 : 0",
        "unpinned tab: the link navigates the tab",
    )
    st = state()
    check(not st["open"] and st["tabs"] == tabs, "unpinned tab: no Peek")

    # Scripts in an unpinned tab: Firefox behaviour.
    click_link("#open")
    opened = f"{srv.a}/p/plain-other-open"
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(opened)} ? 1 : 0",
        "unpinned tab: window.open opens a new tab",
    )
    st = state()
    check(not st["open"] and opened in st["visible"], "unpinned tab: window.open, no Peek")
    chrome("gBrowser.removeTab(gBrowser.selectedTab); return 1")
    select_url(f"{srv.b}/p/plain-other")
    ff("sleep", "0.3")
    click_link("#js")
    js_url = json.dumps(srv.a + "/p/plain-other-js")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {js_url} ? 1 : 0",
        "unpinned tab: location.href navigates the tab",
    )
    check(not state()["open"], "unpinned tab: location.href, no Peek")


def test_shift_click(srv: Server) -> None:
    home = f"{srv.a}/p/shift"
    open_tab(home)
    before = state()
    click_link("#same", "shift")
    st = wait_open(f"{srv.a}/p/shift-same")
    check_peek(st, f"{srv.a}/p/shift-same", home, "Shift+click, same site")
    check(st["windows"] == before["windows"], "Shift+click: no new window")
    shots("shift-click")

    # Links in the Peek load in the Peek: a same-site link, then a link to another site.
    click_link("#same")
    st = wait_open(f"{srv.a}/p/shift-same-same")
    check(st["parentUrl"] == home, "a link in the Peek loads in the Peek")
    click_link("#other")
    st = wait_open(f"{srv.b}/p/shift-same-same-other")
    check(
        st["parentUrl"] == home and st["tabs"] == before["tabs"] + 1,
        "a link to another site loads in the Peek",
    )
    check(
        chrome("return gBrowser.selectedBrowser.canGoBack"),
        "the Peek has its own history",
    )
    click_link("#blank")
    st = wait_open(f"{srv.a}/p/shift-same-same-other-blank")
    check(
        st["parentUrl"] == home and st["tabs"] == before["tabs"] + 1, "a target=_blank link loads in the Peek"
    )

    # Cmd+L shows the Peek URL. Esc closes the box first, then the Peek stays open.
    out = ff(
        "steps",
        "key Cmd+L",
        "sleep 0.5",
        "eval-chrome "
        + shlex.quote(
            "return JSON.stringify({ value: gURLBar.value,"
            " floating: document.getElementById('urlbar').hasAttribute('arc-floating') })"
        ),
        f"shot {SHOTS / 'cmd-l.png'}",
        "key Escape",
        "sleep 0.5",
        "eval-chrome " + shlex.quote("return JSON.stringify({ open: !!arcPeek.current })"),
    )
    lines = [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]
    check(
        lines[0]["floating"] and lines[0]["value"].endswith("/p/shift-same-same-other-blank"),
        f"Cmd+L shows the Peek URL: {lines[0]}",
    )
    check(lines[1]["open"], "Esc in the Cmd+L box closes the box, not the Peek")

    ff("key", "Cmd+W")
    st = wait_closed()
    check(st["selected"] == home and st["tabs"] == before["tabs"], "Cmd+W closes the Peek, not the tab")
    check(st["closed"] == before["closed"], "Cmd+W: the Peek is not in Recently Closed Tabs")


def test_open_as_tab(srv: Server, pin: str) -> None:
    select_url(pin)
    ff("sleep", "0.3")
    click_link("#other")
    wait_open(f"{srv.b}/p/pin-other")
    click_link("#same")
    url = f"{srv.b}/p/pin-other-same"
    wait_open(url)
    set_marker(11)
    before = state()
    click_ui("#arc-peek-expand")
    wait_for("return !arcPeek.current ? 1 : 0", "Open as Tab")
    ff("sleep", "0.5")
    info = chrome_json(
        "const t = gBrowser.selectedTab; const s = arcSpacePins.sections();"
        " return JSON.stringify({ url: t.linkedBrowser.currentURI.spec, hidden: t.hidden,"
        " peek: t.hasAttribute('arc-peek-tab'), value: SessionStore.getCustomTabValue(t, 'arcPeek'),"
        " back: t.linkedBrowser.canGoBack, firstToday: s.today[0] === t, pinned: s.pinned.includes(t),"
        " space: arcSpaces.spaceOf(t), active: arcSpaces.active(),"
        " parentRow: gBrowser.tabs.some((x) => x.hasAttribute('arc-peek-parent')) })"
    )
    check(
        info["url"] == url and not info["hidden"] and not info["peek"], f"Open as Tab: a normal tab: {info}"
    )
    check(not info["value"], "Open as Tab: the Peek value is gone")
    check(info["back"], "Open as Tab: the tab keeps its history")
    check(info["firstToday"] and not info["pinned"], "Open as Tab: the first unpinned tab of the space")
    check(info["space"] == info["active"], "Open as Tab: in the active space")
    check(not info["parentRow"], "Open as Tab: the pin row is no longer marked")
    check(marker() == [11, 300], f"Open as Tab: the page keeps its state: {marker()}")
    check(state()["tabs"] == before["tabs"], "Open as Tab: the same tab, no reload into a new one")
    shots("open-as-tab")
    chrome("gBrowser.removeTab(gBrowser.selectedTab); return 1")


def test_copy_link(srv: Server, pin: str) -> None:
    select_url(pin)
    ff("sleep", "0.3")
    click_link("#other")
    url = f"{srv.b}/p/pin-other"
    wait_open(url)
    click_ui("#arc-peek-copy")
    copied = chrome(
        "const t = Cc['@mozilla.org/widget/transferable;1'].createInstance(Ci.nsITransferable);"
        " t.init(null); t.addDataFlavor('text/plain');"
        " Services.clipboard.getData(t, Services.clipboard.kGlobalClipboard);"
        " const out = {}; t.getTransferData('text/plain', out);"
        " return out.value.QueryInterface(Ci.nsISupportsString).data"
    )
    check(copied == url, f"Copy Link copies the Peek URL: {copied}")
    check(state()["open"], "Copy Link keeps the Peek open")

    # A click on another row in the sidebar selects that tab and closes the Peek.
    chrome(
        "gBrowser.visibleTabs.find((t) => !t.pinned && !t.hasAttribute('arc-peek-parent'))"
        ".setAttribute('arc-test-target', ''); return 1"
    )
    click_ui(".tabbrowser-tab[arc-test-target]")
    chrome("document.querySelector('[arc-test-target]')?.removeAttribute('arc-test-target'); return 1")
    st = wait_closed()
    check(st["selected"] not in (pin, url), f"another tab selected: the Peek closes: {st['selected']}")


def test_prefs(srv: Server, ess: str) -> None:
    chrome("gBrowser.selectedTab = gBrowser.tabs.find((t) => t.pinned); return 1")
    ff("sleep", "0.3")
    chrome('Services.prefs.setBoolPref("arc.peek.auto", false); return 1')
    tabs = state()["tabs"]
    click_link("#other")
    # Firefox default for a pinned tab (an "app tab"): a link to another host opens in a new tab.
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(srv.b + '/p/ess-other')} ? 1 : 0",
        "arc.peek.auto = false: the Firefox default for a pinned tab",
    )
    st = state()
    check(not st["open"] and st["peekTabs"] == 0, "arc.peek.auto = false: no Peek")
    check(st["tabs"] == tabs + 1, "arc.peek.auto = false: the link opens in a new tab (Firefox app tab)")
    chrome(
        'Services.prefs.clearUserPref("arc.peek.auto"); gBrowser.removeTab(gBrowser.selectedTab); return 1'
    )
    select_url(ess)

    home = f"{srv.a}/p/mod"
    open_tab(home)
    chrome('Services.prefs.setStringPref("arc.peek.modifier", "alt"); return 1')
    ff("sleep", "0.3")
    click_link("#same", "alt")
    wait_open(f"{srv.a}/p/mod-same")
    ff("key", "Escape")
    wait_closed()
    chrome('Services.prefs.setStringPref("arc.peek.modifier", "none"); return 1')
    ff("sleep", "0.3")
    windows = state()["windows"]
    mark_main_window()
    click_link("#same", "shift")
    wait_for(
        f"return BrowserWindowTracker.orderedWindows.length > {windows} ? 1 : 0",
        "arc.peek.modifier = none: Shift+click is the Firefox new window again",
    )
    check(not state()["open"], "arc.peek.modifier = none: no Peek")
    close_other_windows()
    chrome('Services.prefs.clearUserPref("arc.peek.modifier"); return 1')


def test_spaces(srv: Server) -> None:
    chrome('arcSpaces.createSpace({ name: "Work", icon: "💼" }); return 1')
    ff("sleep", "0.3")
    ff("key", "Ctrl+2")
    wait_for("return arcSpaces.active() === arcSpaces.spaces()[1].id ? 1 : 0", "space 2 is active")
    home = f"{srv.a}/p/work"
    open_tab(home)
    chrome("arcSpacePins.pin([gBrowser.selectedTab]); return 1")
    ff("sleep", "0.3")
    click_link("#other")
    wait_open(f"{srv.b}/p/work-other")
    ff("key", "Ctrl+1")
    st = wait_closed()
    check(
        chrome("return arcSpaces.active() === arcSpaces.spaces()[0].id"),
        "Ctrl+1 in a Peek: space 1, the Peek closes",
    )
    check(st["peekTabs"] == 0, "space switch: no Peek tab left")
    ff("key", "Ctrl+2")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(home)} ? 1 : 0", "back in space 2"
    )
    click_link("#other")
    wait_open(f"{srv.b}/p/work-other")
    click_ui("#arc-peek-expand")
    wait_for("return !arcPeek.current ? 1 : 0", "Open as Tab in space 2")
    info = chrome_json(
        "const t = gBrowser.selectedTab; return JSON.stringify({ space: arcSpaces.spaceOf(t),"
        " second: arcSpaces.spaces()[1].id, first: arcSpacePins.sections().today[0] === t })"
    )
    check(info["space"] == info["second"] and info["first"], f"Open as Tab joins space 2: {info}")
    ff("key", "Ctrl+1")
    ff("sleep", "0.5")


def test_autohide(srv: Server, pin: str) -> None:
    select_url(pin)
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.6")
    click_link("#other")
    st = wait_open(f"{srv.b}/p/pin-other")
    check(st["panels"]["x"] < 20, f"auto-hide: the Peek covers the full window width: {st['panels']}")
    out = ff(
        "steps",
        "move 1 400",
        "sleep 0.6",
        "eval-chrome "
        + shlex.quote(
            "return JSON.stringify({ overlay: document.documentElement.hasAttribute('arc-sidebar-peek'),"
            " open: !!arcPeek.current })"
        ),
        f"shot {SHOTS / 'autohide-overlay.png'}",
        "move 600 400",
        "sleep 0.6",
    )
    lines = [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]
    check(
        lines[0]["overlay"] and lines[0]["open"],
        f"auto-hide: the sidebar slides in over the Peek: {lines[0]}",
    )
    shots("autohide")
    ff("key", "Escape")
    wait_closed()
    chrome("arcSidebar.toggleAutohide(); return 1")
    ff("sleep", "0.6")


def test_restart(srv: Server, pin: str) -> None:
    select_url(pin)
    ff("sleep", "0.3")
    click_link("#other")
    wait_open(f"{srv.b}/p/pin-other")
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    wait_for(
        f"return gBrowser.tabs.some((t) => t.linkedBrowser.currentURI.spec === {json.dumps(pin)}"
        " || SessionStore.getLazyTabValue(t, 'url') === " + json.dumps(pin) + ") ? 1 : 0",
        "the session comes back",
    )
    ff("sleep", "2")
    left = chrome(
        "return gBrowser.tabs.filter((t) => SessionStore.getCustomTabValue(t, 'arcPeek') === '1'"
        f" || t.linkedBrowser.currentURI.spec === {json.dumps(srv.b + '/p/pin-other')}).length"
    )
    check(left == 0, f"restart: no Peek tab comes back ({left})")
    check(not state()["open"], "restart: no Peek is open")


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
        check("arc-peek.uc.js" in loaded and "arc-peek.uc.css" in loaded, f"loader: {loaded}")
        check(chrome("return !!window.arcPeek"), "arcPeek is ready")
        ess = test_essential(srv)
        pin = test_space_pin(srv)
        test_page_opens(srv, ess)
        test_unpinned(srv)
        test_shift_click(srv)
        test_open_as_tab(srv, pin)
        test_copy_link(srv, pin)
        test_prefs(srv, ess)
        test_spaces(srv)
        test_autohide(srv, pin)
        test_restart(srv, pin)
        set_dark(True)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
