#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the space rules (chrome/arc/arc-space-rules.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process. The test host names (app.work.example, …)
resolve to the local machine with the pref network.dns.localDomains. No other network.
Spaces: Home (no container), Work (container "Work"), Studio (no container).
Checks:

- matching: each rule type (host, *.domain, URL contains, regex), only http and https, the first rule wins,
  the pattern check (normal form, errors);
- the editor (real right-click on the space icon, "Rules…"): add, remove, reorder, a bad regex,
  the test field, "Show the rules of all spaces";
- a link from another app (the Firefox command line handler, like `open URL`): the tab opens in the target
  space and its container, the window switches; no rule = the current space; a second window that shows the
  target space gets the link;
- the Cmd+T box with a typed URL; a URL typed in an empty tab (the tab moves, or opens again in the
  container);
- links: target=_blank, a link in a new tab (foreground and background), a container that the user chose;
- navigation in a tab with a page: the page stays, the URL opens in the target space; pref "off";
  a page that already belongs to the target stays;
- not routed: an Essential, Peek, a tab already in the target space;
- the tab context menu "Always Open <host> in This Space";
- delete a space: its rules go; rename: the rules stay;
- restart: the rules stay; a cold start with a URL from another app (`ff start --url`) opens it in its space.

Screenshots (dark and light): shots/space-rules/.
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
import space_menu  # noqa: E402
from essentials_test import (  # noqa: E402
    FLUSH_JS,
    activate,
    async_js,
    check,
    chrome,
    chrome_json,
    close_menu,
    context_menu,
    ff,
    set_dark,
    wait_for,
)
from floating_urlbar_test import FOCUSED, LOADED, RESULTS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "space-rules"
APP = ffcli.test_app()
HOSTS = [
    "app.work.example",
    "docs.work.example",
    "work.example",
    "evil-work.example",
    "work.login.example",
    "other.login.example",
    "news.example",
]


class Server:
    """A page per URL. Its title is host + path. ?blank=<url> and ?same=<url> add links (#blank, #same)."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                links = ""
                if "blank" in query:
                    links += f"<a id=blank target=_blank href='{query['blank'][0]}'>new tab</a> "
                if "same" in query:
                    links += f"<a id=same href='{query['same'][0]}'>same tab</a>"
                host = (self.headers.get("Host") or "").split(":")[0]
                body = f"<!doctype html><title>{host}{parts.path}</title><h1>{host}{parts.path}</h1>{links}"
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, host: str, path: str = "/") -> str:
        return f"http://{host}:{self.port}{path}"

    def stop(self) -> None:
        self.httpd.shutdown()


def space_id(name: str) -> str:
    return chrome(f"return arcSpaces.spaces().find((s) => s.name === {json.dumps(name)}).id")


def icon(name: str) -> str:
    return f'#arc-spaces-icons .arc-space-button[data-space-id="{space_id(name)}"]'


TAB = "gBrowser.tabs.find((t) => !t.closing && t.linkedBrowser.currentURI.spec === {u})"


def tab_js(url: str) -> str:
    return TAB.format(u=json.dumps(url))


INFO = (
    "JSON.stringify(t ? {{url: t.linkedBrowser.currentURI.spec, ucid: t.userContextId,"
    " space: arcSpaces.spaceOf(t),"
    " oa: t.linkedBrowser.contentPrincipal.originAttributes.userContextId, selected: t.selected,"
    " pinned: t.pinned, active: arcSpaces.active()}} : null)"
)


def selected() -> dict:
    return chrome_json(f"const t = gBrowser.selectedTab; return {INFO.format()}")


def tab_info(url: str) -> dict | None:
    return chrome_json(f"const t = {tab_js(url)}; return {INFO.format()}")


def count(url: str) -> int:
    return chrome(
        "return gBrowser.tabs.filter((t) => !t.closing"
        f" && t.linkedBrowser.currentURI.spec === {json.dumps(url)}).length"
    )


def wait_tab(url: str, what: str) -> dict:
    wait_for(
        f"const t = {tab_js(url)}; return t && !t.hasAttribute('busy')"
        " && !t.linkedBrowser.webProgress?.isLoadingDocument"
        " && t.linkedBrowser.contentPrincipal.isContentPrincipal ? 1 : 0",
        what,
    )
    return tab_info(url)


def open_in(space: str, url: str) -> None:
    """Open a page in a space, selected, with no rules (arcSkipRoute), and wait for it."""
    chrome(
        f"arcSpaces.switchTo({json.dumps(space_id(space))});"
        f" const t = gBrowser.addTrustedTab({json.dumps(url)}, {{arcSkipRoute: true}});"
        f" gBrowser.selectedTab = t; return 1"
    )
    wait_tab(url, f"{url} loads in {space}")


def last_route() -> dict | None:
    return chrome("return arcSpaceRules.lastRoute && {...arcSpaceRules.lastRoute, tab: undefined}")


def reset_route() -> None:
    chrome("arcSpaceRules.lastRoute = null; return 1")


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))


# A window screenshot does not show a XUL panel (its own OS widget). For the screenshot only, the editor
# box goes into a box in the window at the place of the panel, and back after.
PANEL_IN_WINDOW_JS = """
const panel = document.querySelector("#arc-rules-panel");
const box = document.querySelector("#arc-rules-editor");
const r = box.getBoundingClientRect();
const x = box.screenX - window.mozInnerScreenX, y = box.screenY - window.mozInnerScreenY;
const frame = document.createElement("div");
frame.id = "arc-test-panel-frame";
frame.style.cssText = `position: fixed; z-index: 1000; left: ${x}px; top: ${y}px; padding: 12px;
  border-radius: 8px; background: var(--arrowpanel-background); color: var(--arrowpanel-color);
  border: 1px solid var(--arrowpanel-border-color); box-shadow: 0 4px 16px rgb(0 0 0 / 0.35);`;
document.documentElement.append(frame);
frame.append(box);
return 1;
"""
PANEL_BACK_JS = """
const frame = document.querySelector("#arc-test-panel-frame");
document.querySelector("#arc-rules-panel").append(document.querySelector("#arc-rules-editor"));
frame.remove();
return 1;
"""


def panel_shots(name: str) -> None:
    chrome(PANEL_IN_WINDOW_JS)
    try:
        shots(name)
    finally:
        chrome(PANEL_BACK_JS)


# A link from another app to a running Firefox: the default command line handler with "-url URL"
# (macOS gives an Apple Event URL to Firefox the same way). BrowserContentHandler -> openURI(OPEN_EXTERNAL).
EXTERNAL_JS = """
const cmd = Cu.createCommandLine(["-url", %s], null, Ci.nsICommandLine.STATE_REMOTE_EXPLICIT);
Cc["@mozilla.org/browser/final-clh;1"].getService(Ci.nsICommandLineHandler).handle(cmd);
return 1;
"""


def external(url: str) -> None:
    chrome(EXTERNAL_JS % json.dumps(url))


def test_match(srv: Server) -> dict:
    home, work, studio = space_id("Home"), space_id("Work"), space_id("Studio")
    norm = chrome_json(
        "const out = {}; const n = (t, p) => { try { return arcSpaceRules.normalize(t, p); }"
        " catch (e) { return 'ERR ' + e.message; } };"
        " out.url = n('host', 'https://Work.Login.example/app?x=1');"
        " out.wild = n('host', ' *.Work.EXAMPLE ');"
        " out.space = n('host', 'a b'); out.empty = n('host', ''); out.regex = n('regex', '(');"
        " out.contains = n('contains', ' /Studio/ '); return JSON.stringify(out)"
    )
    check(
        norm["url"] == "work.login.example" and norm["wild"] == "*.work.example",
        f"normalize: a URL gives its host, *.domain stays, lower case: {norm}",
    )
    check(
        norm["space"].startswith("ERR Not a valid host")
        and norm["empty"].startswith("ERR Type a pattern")
        and norm["regex"].startswith("ERR Not a valid regular expression")
        and norm["contains"] == "/Studio/",
        f"normalize: errors for a bad host, an empty pattern and a bad regex: {norm}",
    )
    chrome(
        f"arcSpaceRules.addRule({json.dumps(work)}, 'host', '*.work.example');"
        f" arcSpaceRules.addRule({json.dumps(work)}, 'host', 'work.login.example');"
        f" arcSpaceRules.addRule({json.dumps(studio)}, 'contains', '/studio/');"
        f" arcSpaceRules.addRule({json.dumps(studio)}, 'regex', '^https?://news\\\\.example(:\\\\d+)?/(sport|tech)/');"
        " return 1"
    )
    cases = {
        srv.url("app.work.example", "/a"): work,
        srv.url("work.example", "/"): work,
        "HTTPS://APP.WORK.EXAMPLE/Upper": work,
        srv.url("evil-work.example", "/"): None,
        "https://work.example.attacker.example/": None,
        srv.url("work.login.example", "/app"): work,
        srv.url("other.login.example", "/app"): None,
        srv.url("news.example", "/STUDIO/x"): studio,
        srv.url("news.example", "/sport/1"): studio,
        srv.url("news.example", "/weather"): None,
        "ftp://app.work.example/": None,
        "about:studio/": None,
    }
    got = chrome(f"return {json.dumps(list(cases))}.map((u) => arcSpaceRules.route(u))")
    for (url, want), have in zip(cases.items(), got, strict=True):
        check(have == want, f"route {url} -> {have}")

    docs = srv.url("docs.work.example", "/d")
    chrome(f"arcSpaceRules.addRule({json.dumps(home)}, 'host', 'docs.work.example'); return 1")
    check(
        chrome(f"return arcSpaceRules.route({json.dumps(docs)})") == work,
        "order: the first rule (*.work) wins",
    )
    rid = chrome("return arcSpaceRules.rules().at(-1).id")
    for _ in range(4):
        chrome(f"arcSpaceRules.moveRule({json.dumps(rid)}, -1); return 1")
    check(chrome("return arcSpaceRules.rules()[0].id") == rid, "order: moveRule moves the rule to the top")
    check(
        chrome(f"return arcSpaceRules.route({json.dumps(docs)})") == home,
        "order: now docs.work goes to Home",
    )
    chrome(f"arcSpaceRules.removeRule({json.dumps(rid)}); return 1")
    check(chrome("return arcSpaceRules.rules().length") == 4, "removeRule")
    return {"home": home, "work": work, "studio": studio}


EDITOR_JS = """
const q = (s) => document.querySelector(s);
const p = q("#arc-rules-panel");
return JSON.stringify({
  state: p.state,
  title: q("#arc-rules-title").textContent,
  rows: [...document.querySelectorAll("#arc-rules-list .arc-rules-rule")].map((li) => ({
    id: li.dataset.ruleId,
    kind: li.querySelector(".arc-rules-kind").textContent,
    pattern: li.querySelector(".arc-rules-pattern").textContent,
    space: li.querySelector(".arc-rules-space")?.textContent ?? null,
    up: !li.querySelector(".arc-rules-up").disabled,
    down: !li.querySelector(".arc-rules-down").disabled,
  })),
  empty: !q("#arc-rules-empty").hidden,
  error: q("#arc-rules-error").textContent,
  test: q("#arc-rules-test-result").textContent,
});
"""


def editor() -> dict:
    return chrome_json(EDITOR_JS)


def editor_add(kind: str, pattern: str) -> None:
    chrome(
        f'document.querySelector("#arc-rules-type").value = {json.dumps(kind)};'
        f' document.querySelector("#arc-rules-pattern").value = {json.dumps(pattern)};'
        ' document.querySelector("#arc-rules-add").click(); return 1'
    )


def editor_click(rule_id: str, cls: str) -> None:
    chrome(f"document.querySelector('.arc-rules-rule[data-rule-id=\"{rule_id}\"] .{cls}').click(); return 1")


def editor_test(text: str) -> str:
    chrome(
        f'const i = document.querySelector("#arc-rules-test"); i.value = {json.dumps(text)};'
        ' i.dispatchEvent(new Event("input")); return 1'
    )
    return editor()["test"]


def test_editor(ids: dict) -> None:
    res = space_menu.open_menu(chrome, icon("Work"), "right")
    check(res["opened"] and "Rules…" in res["items"], f"the space menu of Work has Rules…: {res['items']}")
    items = res["items"]
    check(items.index("Rules…") == items.index("Container") + 1, f"Rules… is after Container: {items}")
    space_menu.activate(chrome, "arc-space-menu-rules")
    wait_for('return document.querySelector("#arc-rules-panel").state === "open" ? 1 : 0', "the editor opens")
    ed = editor()
    check(ed["title"] == "Rules for 💼 Work", f"editor title: {ed['title']}")
    check(
        [(r["kind"], r["pattern"]) for r in ed["rows"]]
        == [("Host", "*.work.example"), ("Host", "work.login.example")],
        f"the editor shows the rules of Work only: {ed['rows']}",
    )
    check(
        not ed["rows"][0]["up"] and ed["rows"][-1]["up"] and not ed["rows"][-1]["down"], "↑ and ↓ at the ends"
    )
    panel_shots("editor")

    editor_add("contains", "jira.work")
    ed = editor()
    check(
        ed["rows"][-1]["pattern"] == "jira.work" and ed["error"] == "", f"add a rule in the editor: {ed}"
    )
    added = ed["rows"][-1]["id"]
    rule = chrome(f"return arcSpaceRules.rules().find((r) => r.id === {json.dumps(added)})")
    check(rule["space"] == ids["work"] and rule["type"] == "contains", f"the rule is in the pref: {rule}")
    editor_add("regex", "([")
    ed = editor()
    check(
        ed["error"].startswith("Not a valid regular expression") and len(ed["rows"]) == 3,
        f"a bad regex: an error, no rule: {ed['error']}",
    )
    editor_click(added, "arc-rules-up")
    ed = editor()
    check([r["pattern"] for r in ed["rows"]][1] == "jira.work", f"↑ moves the rule: {ed['rows']}")
    order = chrome("return arcSpaceRules.rules().map((r) => r.pattern)")
    check(
        order[1:3] == ["jira.work", "work.login.example"] and order[3] == "/studio/",
        f"↑ puts the rule before its neighbour, the Studio rules keep their place: {order}",
    )
    editor_click(added, "arc-rules-remove")
    ed = editor()
    check(len(ed["rows"]) == 2 and added not in [r["id"] for r in ed["rows"]], "✕ removes the rule")
    check(chrome("return arcSpaceRules.rules().length") == 4, "the pref has 4 rules again")

    test = editor_test("work.login.example/app")
    check(test == "→ 💼 Work (rule: Host work.login.example)", f"the test field: {test}")
    test = editor_test("https://news.example/studio/1")
    check(test == "→ 🔬 Studio (rule: URL contains /studio/)", f"the test field, other space: {test}")
    test = editor_test("example.org")
    check(test == "→ the current space (no rule)", f"the test field, no rule: {test}")
    chrome('const b = document.querySelector("#arc-rules-all"); b.click(); return 1')
    ed = editor()
    check(
        len(ed["rows"]) == 4 and ed["rows"][2]["space"] == "🔬 Studio",
        f"all spaces: 4 rules with their space: {[r['space'] for r in ed['rows']]}",
    )
    panel_shots("editor-all")
    chrome('document.querySelector("#arc-rules-done").click(); return 1')
    wait_for('return document.querySelector("#arc-rules-panel").state === "closed" ? 1 : 0', "Done closes it")


# The other window shows Work, this window Home (the most recent window).
TWO_WINDOWS_JS = """
const main = window;
const { BrowserWindowTracker } = ChromeUtils.importESModule("resource:///modules/BrowserWindowTracker.sys.mjs");
arcSpaces.switchTo(home);
const other = OpenBrowserWindow();
await new Promise((res) => other.addEventListener("load", res, { once: true }));
for (let i = 0; i < 100 && !other.arcSpaceRules; i++) await new Promise((res) => setTimeout(res, 50));
other.arcSpaces.switchTo(work);
// The link goes to the most recent window. Make this window (Home) the most recent one.
main.focus();
await new Promise((res) => setTimeout(res, 300));
const top = BrowserWindowTracker.getTopWindow() === main ? "main" : "other";
const before = other.gBrowser.tabs.length;
const cmd = Cu.createCommandLine(["-url", url], null, Ci.nsICommandLine.STATE_REMOTE_EXPLICIT);
Cc["@mozilla.org/browser/final-clh;1"].getService(Ci.nsICommandLineHandler).handle(cmd);
await new Promise((res) => setTimeout(res, 1500));
const inOther = other.gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === url);
const inMain = main.gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === url);
const out = { top, inOther: !!inOther, inMain: !!inMain, ucid: inOther?.userContextId ?? null,
  otherActive: other.arcSpaces.active(), mainActive: main.arcSpaces.active(),
  how: arcSpaceRules.lastRoute?.how,
  added: other.gBrowser.tabs.length - before };
other.close();
return JSON.stringify(out);
"""


def test_external(srv: Server, ids: dict, c: int) -> None:
    open_in("Home", srv.url("news.example", "/start"))
    url = srv.url("app.work.example", "/from-slack")
    external(url)
    st = wait_tab(url, "the external link loads")
    check(
        st["space"] == ids["work"]
        and st["ucid"] == c
        and st["oa"] == c
        and st["selected"]
        and st["active"] == ids["work"],
        f"external link: a new tab in Work, in its container, the window switches: {st}",
    )
    url = srv.url("other.login.example", "/none")
    external(url)
    st = wait_tab(url, "the external link with no rule loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == c,
        f"external link, no rule: the current space (Work): {st}",
    )
    url = srv.url("news.example", "/studio/mail")
    external(url)
    st = wait_tab(url, "the external Studio link loads")
    check(
        st["space"] == ids["studio"] and st["ucid"] == 0 and st["active"] == ids["studio"],
        f"external link to Studio (no container): {st}",
    )
    shots("external")

    # Two windows. The other window shows Work, this window Home: the link goes to the other window.
    url = srv.url("app.work.example", "/two-windows")
    args = f"const [work, home, url] = {json.dumps([ids['work'], ids['home'], url])};"
    res = chrome_json(async_js(args + TWO_WINDOWS_JS))
    check(
        res["inOther"] and not res["inMain"] and res["ucid"] == c and res["mainActive"] == ids["home"],
        f"two windows: the window that shows Work gets the link, this window stays in Home: {res}",
    )
    check(
        res["top"] != "main" or res["how"] == "window", f"two windows: the link went through openURI: {res}"
    )


def test_typed(srv: Server, ids: dict, c: int) -> None:
    open_in("Home", srv.url("news.example", "/typed-start"))
    url = srv.url("app.work.example", "/typed")
    ff("steps", "key Cmd+T", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = wait_tab(url, "the typed URL loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and st["oa"] == c and st["selected"],
        f"the Cmd+T box: the typed URL opens in Work and its container: {st}",
    )
    check(
        tab_info(srv.url("news.example", "/typed-start"))["space"] == ids["home"],
        "the Home tab stays in Home",
    )

    # A URL typed in an empty tab of Home. Studio has the same container (none): the tab itself moves.
    chrome(f"arcSpaces.switchTo({json.dumps(ids['home'])}); BrowserCommands.openTab(); return 1")
    wait_for("return gBrowser.selectedBrowser.currentURI.spec === 'about:newtab' ? 1 : 0", "an empty tab")
    chrome("gBrowser.selectedTab.setAttribute('arc-test-empty', '1'); return 1")
    url = srv.url("news.example", "/studio/typed")
    ff("steps", "key Cmd+L", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = wait_tab(url, "the URL typed in the empty tab loads")
    moved = chrome(f"return {tab_js(url)}.hasAttribute('arc-test-empty')")
    check(
        st["space"] == ids["studio"] and st["ucid"] == 0 and st["selected"] and moved,
        f"empty tab, same container: the tab moves to Studio: {st} moved={moved}",
    )
    check(last_route()["how"] == "move", f"route: {last_route()}")

    # Work has another container: the URL opens again in a new tab in the container. The empty tab goes.
    chrome(f"arcSpaces.switchTo({json.dumps(ids['home'])}); BrowserCommands.openTab(); return 1")
    wait_for("return gBrowser.selectedBrowser.currentURI.spec === 'about:newtab' ? 1 : 0", "an empty tab")
    chrome("gBrowser.selectedTab.setAttribute('arc-test-empty2', '1'); return 1")
    url = srv.url("work.login.example", "/typed-empty")
    ff("steps", "key Cmd+L", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = wait_tab(url, "the URL typed in the empty tab loads in Work")
    gone = chrome("return !document.querySelector('tab[arc-test-empty2]')")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and st["oa"] == c and st["selected"] and gone,
        f"empty tab, other container: a new tab in Work's container, the empty tab is gone: {st} gone={gone}",
    )
    check(count(url) == 1, "one tab for the URL")


def test_links(srv: Server, ids: dict, c: int) -> None:
    work_url = srv.url("app.work.example", "/blank")
    same_url = srv.url("app.work.example", "/same")
    page = srv.url("news.example", f"/links?blank={work_url}&same={same_url}")
    open_in("Home", page)

    ff("click", "#blank", "--content")
    st = wait_tab(work_url, "the target=_blank link loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and st["oa"] == c and st["selected"],
        f"target=_blank: a new tab in Work and its container: {st}",
    )
    check(count(work_url) == 1, "target=_blank: one tab for the URL")
    src = tab_info(page)
    check(src and src["space"] == ids["home"], f"the page with the link stays in Home: {src}")

    # A link in a new tab (middle click: openLinkIn "tab" with the page principal and its container).
    def link_in_tab(url: str, background: bool, ucid: int = 0) -> None:
        chrome(
            f"arcSpaces.switchTo({json.dumps(ids['home'])}); gBrowser.selectedTab = {tab_js(page)};"
            f" const b = gBrowser.selectedBrowser; openLinkIn({json.dumps(url)}, 'tab', {{"
            " triggeringPrincipal: b.contentPrincipal, originPrincipal: b.contentPrincipal,"
            f" userContextId: {ucid}, relatedToCurrent: true,"
            f" inBackground: {json.dumps(background)} }}); return 1"
        )

    url = srv.url("app.work.example", "/middle")
    link_in_tab(url, background=False)
    st = wait_tab(url, "the link in a new tab loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and st["oa"] == c and st["selected"],
        f"link in a new tab (foreground): Work, container, switch: {st}",
    )
    url = srv.url("work.login.example", "/background")
    link_in_tab(url, background=True)
    st = wait_tab(url, "the background link loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and not st["selected"] and st["active"] == ids["home"],
        f"link in a background tab: in Work, the window stays in Home: {st}",
    )
    url = srv.url("app.work.example", "/personal")
    link_in_tab(url, background=False, ucid=1)
    st = wait_tab(url, "the link in a container tab loads")
    check(
        st["space"] == ids["work"] and st["ucid"] == 1,
        f"Open Link in New Container Tab (Personal): Work, the chosen container stays: {st}",
    )

    # Navigation in a tab with a page: the page stays, the URL opens in Work.
    chrome(f"arcSpaces.switchTo({json.dumps(ids['home'])}); gBrowser.selectedTab = {tab_js(page)}; return 1")
    ff("click", "#same", "--content")
    st = wait_tab(same_url, "the same-tab link loads")
    src = tab_info(page)
    check(
        st["space"] == ids["work"]
        and st["ucid"] == c
        and st["selected"]
        and src
        and src["space"] == ids["home"],
        f"same-tab link: a new tab in Work, the page stays in its tab in Home: {st} {src}",
    )
    check(last_route()["how"] == "newtab", f"route: {last_route()}")

    # Pref "off": the tab navigates in place.
    chrome('Services.prefs.setStringPref("arc.spaces.rules.sameTab", "off"); return 1')
    chrome(f"arcSpaces.switchTo({json.dumps(ids['home'])}); gBrowser.selectedTab = {tab_js(page)}; return 1")
    reset_route()
    ff("click", "#same", "--content")
    wait_for(
        f"const t = gBrowser.tabs.filter((t) => t.linkedBrowser.currentURI.spec === {json.dumps(same_url)});"
        " return t.length === 2 && !t.some((x) => x.hasAttribute('busy')) ? 1 : 0",
        "the link loads in place",
    )
    in_place = chrome_json(
        "const t = gBrowser.selectedTab; return JSON.stringify({url: t.linkedBrowser.currentURI.spec,"
        " space: arcSpaces.spaceOf(t), ucid: t.userContextId})"
    )
    check(
        in_place == {"url": same_url, "space": ids["home"], "ucid": 0} and last_route() is None,
        f"pref off: the link loads in the same tab in Home: {in_place}",
    )
    chrome('Services.prefs.clearUserPref("arc.spaces.rules.sameTab"); return 1')

    # A page that already belongs to the target, kept in Home on purpose: it navigates in place.
    kept = srv.url("app.work.example", f"/kept?same={srv.url('docs.work.example', '/next')}")
    open_in("Home", kept)
    reset_route()
    ff("click", "#same", "--content")
    nxt = srv.url("docs.work.example", "/next")
    st = wait_tab(nxt, "the kept page navigates")
    check(
        st["space"] == ids["home"] and last_route() is None,
        f"a Work page kept in Home navigates in place: {st}",
    )


def test_skip(srv: Server, ids: dict, c: int) -> None:
    # An Essential (a Firefox pinned tab) navigates in place.
    ess = srv.url("news.example", "/essential")
    open_in("Home", ess)
    chrome(f"gBrowser.pinTab({tab_js(ess)}); return 1")
    reset_route()
    target = srv.url("app.work.example", "/from-essential")
    ff("eval-content", f"location.href = {json.dumps(target)}; return 1")
    st = wait_tab(target, "the Essential navigates")
    check(
        st["pinned"] and st["active"] == ids["home"] and last_route() is None,
        f"an Essential is not routed: {st}",
    )
    chrome(f"gBrowser.unpinTab({tab_js(target)}); gBrowser.removeTab({tab_js(target)}); return 1")

    # Peek stays over its page.
    parent = srv.url("news.example", "/peek-parent")
    open_in("Home", parent)
    peek = srv.url("app.work.example", "/peek")
    chrome(f"arcPeek.open({tab_js(parent)}, {json.dumps(peek)}); return 1")
    wait_for("return arcPeek.current ? 1 : 0", "Peek opens")
    st = wait_tab(peek, "the Peek page loads")
    check(st["space"] == ids["home"] and st["active"] == ids["home"], f"Peek is not routed: {st}")
    chrome("arcPeek.close({ animate: false }); return 1")
    wait_for("return arcPeek.current ? 0 : 1", "Peek closes")

    # A new tab in the target space: no routing.
    open_in("Work", srv.url("app.work.example", "/in-work"))
    reset_route()
    url = srv.url("work.example", "/already")
    ff("steps", "key Cmd+T", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = wait_tab(url, "the typed URL loads in Work")
    check(
        st["space"] == ids["work"] and st["ucid"] == c and last_route() is None,
        f"a tab already in the target space: no routing: {st}",
    )


def test_tab_menu(srv: Server, ids: dict) -> None:
    url = srv.url("news.example", "/weather")
    open_in("Studio", url)
    chrome(f"{tab_js(url)}.setAttribute('arc-test-tab', '1'); return 1")
    sel = "tab[arc-test-tab]"

    def item() -> dict:
        return chrome_json(
            'const i = document.getElementById("arc-rules-tab-always");'
            " return JSON.stringify({hidden: i.hidden, label: i.getAttribute('label'),"
            " checked: i.getAttribute('checked') === 'true'})"
        )

    res = context_menu(sel)
    it = item()
    check(
        res["opened"]
        and not it["hidden"]
        and it["label"] == "Always Open news.example in This Space"
        and not it["checked"],
        f"tab menu: the item shows, not checked: {it}",
    )
    shots("tab-menu")
    activate("arc-rules-tab-always")
    first = chrome("return arcSpaceRules.rules()[0]")
    check(
        first["type"] == "host" and first["pattern"] == "news.example" and first["space"] == ids["studio"],
        f"the rule is first in the list: {first}",
    )
    check(
        chrome(f"return arcSpaceRules.route({json.dumps(srv.url('news.example', '/anything'))})")
        == ids["studio"],
        "news.example now goes to Studio",
    )
    context_menu(sel)
    check(item()["checked"], "tab menu: the item is checked now")
    activate("arc-rules-tab-always")
    check(chrome("return arcSpaceRules.rules().length") == 4, "a second click removes the rule")
    context_menu(sel)
    activate("arc-rules-tab-always")
    check(chrome("return arcSpaceRules.rules().length") == 5, "the rule is back (for the restart)")
    chrome(f"{tab_js(url)}.removeAttribute('arc-test-tab'); return 1")
    close_menu()


def test_space_changes(ids: dict) -> None:
    chrome(f"arcSpaces.updateSpace({json.dumps(ids['studio'])}, {{name: 'Studio 2'}}); return 1")
    check(
        len(chrome(f"return arcSpaceRules.rules().filter((r) => r.space === {json.dumps(ids['studio'])})"))
        == 3,
        "rename: the rules stay (by space id)",
    )
    chrome(f"arcSpaces.updateSpace({json.dumps(ids['studio'])}, {{name: 'Studio'}}); return 1")
    tmp = chrome('return arcSpaces.createSpace({name: "Temp", icon: "⭐", color: "red"}).id')
    chrome(f"arcSpaceRules.addRule({json.dumps(tmp)}, 'host', 'temp.example'); return 1")
    check(chrome("return arcSpaceRules.rules().length") == 6, "a rule for Temp")
    chrome(f"arcSpaces.removeSpace({json.dumps(tmp)}, 'close'); return 1")
    left = chrome(f"return arcSpaceRules.rules().filter((r) => r.space === {json.dumps(tmp)}).length")
    check(left == 0 and chrome("return arcSpaceRules.rules().length") == 5, "delete a space: its rules go")


def test_restart(srv: Server, ids: dict, c: int) -> None:
    before = chrome("return arcSpaceRules.rules()")
    chrome(f"arcSpaces.switchTo({json.dumps(ids['home'])}); return 1")
    chrome(FLUSH_JS)
    # `ff stop` kills Firefox (SIGTERM): the last pref change can be not on disk yet.
    chrome("Services.prefs.savePrefFile(null); return 1")
    ff("stop")
    url = srv.url("app.work.example", "/cold-start")
    print(ff("start", "--restore-session", "--url", url))
    wait_for("return window.arcSpaceRules && window.arcSpaces ? 1 : 0", "the scripts load")
    after = chrome("return arcSpaceRules.rules()")
    check(after == before, f"restart: the rules stay: {after} (before: {before})")
    st = wait_tab(url, "the cold start URL loads")
    check(
        st["space"] == ids["work"]
        and st["ucid"] == c
        and st["oa"] == c
        and st["selected"]
        and st["active"] == ids["work"],
        f"cold start with a URL from another app: the tab is in Work and its container, selected: {st}",
    )
    wait_for(
        "return gBrowser.tabs.some((t) => t.linkedBrowser.currentURI.spec"
        f" === {json.dumps(srv.url('news.example', '/weather'))})"
        " || gBrowser.tabs.some((t) => !t.linkedPanel) ? 1 : 0",
        "the session comes back",
    )
    ff("sleep", "1")
    check(count(url) == 1, f"cold start: one tab for the URL ({count(url)})")
    st = selected()
    check(
        st["url"] == url and st["active"] == ids["work"], f"cold start: the routed tab stays selected: {st}"
    )
    shots("cold-start")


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
        chrome(
            'Services.prefs.setBoolPref("sidebar.verticalTabs", true);'
            f' Services.prefs.setStringPref("network.dns.localDomains", {json.dumps(",".join(HOSTS))});'
            " return 1"
        )
        wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-space-rules.uc.js" in loaded and "arc-space-rules.uc.css" in loaded, f"loader: {loaded}")
        chrome(
            'const w = arcSpaces.createSpace({name: "Work", icon: "💼", color: "blue"}).id;'
            ' arcSpaces.createSpace({name: "Studio", icon: "🔬", color: "green"});'
            ' const c = arcSpaceContainers.newContainer(w, "Work");'
            " arcSpaceContainers.setContainer(w, c, {reopenTabs: false});"
            " return 1"
        )
        c = chrome('return arcSpaces.spaces().find((s) => s.name === "Work").container')
        check(c > 0, f"Work has a container: {c}")
        ids = test_match(srv)
        test_editor(ids)
        test_external(srv, ids, c)
        test_typed(srv, ids, c)
        test_links(srv, ids, c)
        test_skip(srv, ids, c)
        test_tab_menu(srv, ids)
        test_space_changes(ids)
        test_restart(srv, ids, c)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
