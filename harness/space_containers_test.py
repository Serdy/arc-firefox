#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the container per space (chrome/arc/arc-space-containers.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). GitHub is the local mock
(harness/github_mock.py). No other network.
Checks:

- the space menu (real right-click): "Container" with No Container, the Firefox containers, "New Container…"
  (name, colour and icon from the space), "Reopen Tabs in Container…"; the space icon gets the container ring;
- new tabs of a space with a container open in it: an empty space, the Cmd+T box, "+ New Tab", the Firefox
  new tab command, "New Tab Below", a page link with target=_blank, a link from an Essential (no container),
  Peek, a split view pane, a live folder (it reads GitHub with the container cookies); a space without a
  container opens tabs in no container; Essentials keep no container (Essentials per container off for this);
- cookies: a cookie set in the container space is not in the other spaces;
- a container change asks first: "Not Now" keeps the tabs, "Reopen Tabs in Container…" reopens them later
  with the same order, space pins, folder, split view and selected tab;
- "Move to Space" to a space with another container asks once for all tabs; "Reopen", "Keep Container",
  "Always do this" (pref arc.spaces.containerOnMove);
- restart with session restore: the space containers, the tab containers and the container cookies stay.

Screenshots (dark and light): shots/space-containers/.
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
import space_menu  # noqa: E402
from essentials_test import FLUSH_JS, async_js, check, chrome, chrome_json, ff, set_dark, wait_for  # noqa: E402
from floating_urlbar_test import FOCUSED, LOADED, RESULTS  # noqa: E402
from folders_test import Mock  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "space-containers"
APP = ffcli.test_app()


class Server:
    """/p/<name>: a page with a link. /set/<name>: sets the cookie who=<name>. /show: title = the cookies."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def send(self, body: str, extra: dict | None = None) -> None:
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                parts = self.path.split("?")[0].strip("/").split("/")
                if parts[0] == "set" and len(parts) == 2:
                    self.send(
                        f"<!doctype html><title>set {parts[1]}</title>",
                        {"Set-Cookie": f"who={parts[1]}; Path=/; Max-Age=86400; SameSite=Lax"},
                    )
                elif parts[0] == "show":
                    cookie = self.headers.get("Cookie", "")
                    self.send(f"<!doctype html><title>C:{cookie}</title><pre>{cookie}</pre>")
                else:
                    name = parts[-1] or "root"
                    self.send(
                        f"<!doctype html><title>{name}</title><h1>{name}</h1>"
                        f"<a id=blank href='/p/{name}-blank' target=_blank>new tab</a>"
                    )

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return self.base + path

    def stop(self) -> None:
        self.httpd.shutdown()


def q(s: str) -> str:
    return shlex.quote(s)


def space_id(name: str) -> str:
    return chrome(f"return arcSpaces.spaces().find((s) => s.name === {json.dumps(name)}).id")


def container_of(name: str) -> int:
    return chrome(f"return arcSpaces.spaces().find((s) => s.name === {json.dumps(name)}).container")


def icon(name: str) -> str:
    return f'#arc-spaces-icons .arc-space-button[data-space-id="{space_id(name)}"]'


# A tab by URL (also an unloaded tab).
TAB = (
    "gBrowser.tabs.find((t) => !t.closing && (t.linkedBrowser.currentURI.spec === {u}"
    " || (!t.linkedPanel && SessionStore.getLazyTabValue(t, 'url') === {u})))"
)


def tab_js(url: str) -> str:
    return TAB.format(u=json.dumps(url))


SELECTED_JS = (
    "const t = gBrowser.selectedTab; return JSON.stringify({url: t.linkedBrowser.currentURI.spec,"
    " ucid: t.userContextId, space: arcSpaces.spaceOf(t),"
    " oa: t.linkedBrowser.contentPrincipal.originAttributes.userContextId})"
)


def selected() -> dict:
    return chrome_json(SELECTED_JS)


def tab_info(url: str) -> dict:
    return chrome_json(
        f"const t = {tab_js(url)}; return JSON.stringify(t ? {{ucid: t.userContextId,"
        " space: arcSpaces.spaceOf(t), pinned: SessionStore.getCustomTabValue(t, 'arcSpacePinned') || '',"
        " folder: t.group?.label ?? null, split: t.splitview ? t.splitview.tabs.length : 0,"
        " other: t.hasAttribute('arc-container-other')} : null)"
    )


def wait_loaded(url: str) -> None:
    wait_for(
        f"const t = {tab_js(url)}; return t && !t.hasAttribute('busy')"
        " && !t.linkedBrowser.webProgress?.isLoadingDocument ? 1 : 0",
        f"{url} loads",
    )


def shots(name: str) -> None:
    for dark in (True, False):
        set_dark(dark)
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))


OPEN_SUBMENU_JS = async_js(
    """
const menu = document.getElementById("arc-space-menu-container");
const popup = menu.menupopup;
const shown = new Promise((res) => {
  popup.addEventListener("popupshown", () => res(true), { once: true });
  setTimeout(() => res(false), 1500);
});
menu.openMenu(true);
const opened = await shown;
return JSON.stringify({
  opened,
  items: [...popup.children].filter((c) => c.localName === "menuitem").map((c) => ({
    id: c.id, label: c.getAttribute("label"), checked: c.getAttribute("checked") === "true",
    disabled: c.disabled, iconic: c.classList.contains("menuitem-iconic") })),
});
"""
)


def container_menu(space: str) -> dict:
    res = space_menu.open_menu(chrome, icon(space), "right")
    check(
        res["opened"] and "Container" in res["items"],
        f"the space menu of {space} has Container: {res['items']}",
    )
    sub = chrome_json(OPEN_SUBMENU_JS)
    check(sub["opened"], "the Container submenu opens")
    return sub


def pick(item_id: str) -> None:
    space_menu.activate(chrome, item_id)


STUBS_JS = """
window.arcTestAsk = [];
arcSpaceContainers.askName = (space) => { arcTestAsk.push(["name", space.name]); return space.name; };
arcSpaceContainers.askReopen = (space, count, id) => {
  arcTestAsk.push(["reopen", space.name, count, id]); return window.arcTestReopen ?? false; };
arcSpaceContainers.askMove = (space, count, id) => {
  arcTestAsk.push(["move", space.name, count, id]);
  return window.arcTestMove ?? { reopen: false, remember: false };
};
return 1;
"""


def asked() -> list:
    return chrome("const a = window.arcTestAsk; window.arcTestAsk = []; return a")


def test_menu() -> int:
    chrome(
        'arcSpaces.createSpace({name: "Work", icon: "💼", color: "blue"});'
        ' arcSpaces.createSpace({name: "Studio", icon: "🔬", color: "green"}); return 1'
    )
    chrome(STUBS_JS)
    sub = container_menu("Work")
    labels = [i["label"] for i in sub["items"]]
    check(
        labels[0] == "No Container" and sub["items"][0]["checked"],
        f"No Container is first and checked: {labels}",
    )
    check(
        all(x in labels for x in ("Personal", "Work", "New Container…", "Reopen Tabs in Container…")),
        f"the Firefox containers, New Container… and Reopen…: {labels}",
    )
    check(
        all(i["iconic"] for i in sub["items"] if i["label"] in ("Personal", "Work")),
        "the containers show their icon and colour",
    )
    reopen_item = next(i for i in sub["items"] if i["id"] == "arc-space-container-reopen")
    check(reopen_item["disabled"], "Reopen… is disabled: no tabs in another container")
    pick("arc-space-container-new")
    c = container_of("Work")
    ident = chrome_json(
        f"const i = ContextualIdentityService.getPublicIdentityFromId({c});"
        " return JSON.stringify({name: ContextualIdentityService.getUserContextLabel(i.userContextId),"
        " color: i.color, icon: i.icon})"
    )
    check(
        c > 0 and ident == {"name": "Work", "color": "blue", "icon": "briefcase"},
        f"New Container…: the container has the name, colour and icon of the space: {c} {ident}",
    )
    check(asked() == [["name", "Work"]], "New Container… asks for the name only (no tabs to reopen)")
    btn = chrome_json(
        f"const b = document.querySelector({json.dumps(icon('Work'))}); return JSON.stringify({{"
        " ring: b.hasAttribute('arc-container'), tip: b.getAttribute('tooltiptext'),"
        " outline: getComputedStyle(b).outlineStyle})"
    )
    check(
        btn["ring"] and btn["outline"] == "solid" and btn["tip"].endswith("· Container: Work"),
        f"the space icon has the container ring and tooltip: {btn}",
    )
    sub = container_menu("Work")
    checked = [i["label"] for i in sub["items"] if i["checked"]]
    check(checked == ["Work"], f"the new container is checked: {checked}")
    space_menu.close_menu(chrome)
    return c


def test_new_tabs(srv: Server, mock: Mock, c: int) -> None:
    work_id = space_id("Work")
    home = space_id("Home")
    chrome(f"arcSpaces.switchTo({json.dumps(work_id)}); return 1")
    st = selected()
    check(
        st["ucid"] == c and st["space"] == work_id,
        f"an empty space opens its first tab in its container: {st}",
    )

    url = srv.url("/p/cmdt")
    ff("steps", "key Cmd+T", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = selected()
    check(st["url"] == url and st["ucid"] == c and st["oa"] == c, f"the Cmd+T box: {st}")

    url = srv.url("/p/plus")
    ff("steps", "click #arc-pins-newtab", FOCUSED, f"type {url}", RESULTS, "key Enter", LOADED)
    st = selected()
    check(st["url"] == url and st["ucid"] == c, f"+ New Tab: {st}")

    chrome("BrowserCommands.openTab(); return 1")
    st = selected()
    check(st["ucid"] == c and st["space"] == work_id, f"the Firefox new tab command: {st}")
    chrome("gBrowser.addAdjacentNewTab(gBrowser.selectedTab); return 1")
    st = selected()
    check(st["ucid"] == c, f"New Tab Below: {st}")

    # A link with target=_blank in a page of the space.
    ff("open", srv.url("/p/links"))
    ff("eval-content", "document.getElementById('blank').click(); return 1")
    blank = srv.url("/p/links-blank")
    wait_loaded(blank)
    info = tab_info(blank)
    check(info["ucid"] == c and info["space"] == work_id, f"a target=_blank link: {info}")

    # A link from an Essential (Firefox pinned tab, no container) opens in the container of the space.
    # With Essentials per container (0014) Work does not show this Essential, so the pref is off here.
    chrome('Services.prefs.setBoolPref("arc.essentials.perContainer", false); return 1')
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); return 1")
    ess_url = srv.url("/p/essential")
    ff("open", ess_url)
    wait_loaded(ess_url)
    chrome("gBrowser.pinTab(gBrowser.selectedTab); return 1")
    chrome(f"arcSpaces.switchTo({json.dumps(work_id)}); return 1")
    link = srv.url("/p/from-essential")
    chrome(
        f"const ess = {tab_js(ess_url)}; gBrowser.selectedTab = ess;"
        f" openLinkIn({json.dumps(link)}, 'tab', {{triggeringPrincipal: ess.linkedBrowser.contentPrincipal,"
        " userContextId: 0, relatedToCurrent: true, inBackground: false}); return 1"
    )
    wait_loaded(link)
    info = tab_info(link)
    ess = tab_info(ess_url)
    check(info["ucid"] == c and info["space"] == work_id, f"a link from an Essential: {info}")
    check(ess["ucid"] == 0, f"the Essential keeps no container: {ess}")
    title = chrome(f"return {tab_js(link)}.linkedBrowser.contentTitle")
    check(title == "from-essential", f"the link loads in the container: {title!r}")
    chrome(f"gBrowser.selectedTab = {tab_js(link)}; return 1")
    chrome('Services.prefs.clearUserPref("arc.essentials.perContainer"); return 1')

    # Peek over a tab of the space.
    peek_url = srv.url("/p/peek")
    chrome(f"arcPeek.open({tab_js(link)}, {json.dumps(peek_url)}); return 1")
    wait_for("return arcPeek.current ? 1 : 0", "Peek opens")
    p = chrome_json("return JSON.stringify({ucid: arcPeek.current.tab.userContextId})")
    check(p["ucid"] == c, f"Peek: {p}")
    chrome("arcPeek.close({ animate: false }); return 1")
    wait_for("return arcPeek.current ? 0 : 1", "Peek closes")

    # A split view pane.
    chrome(f"gBrowser.selectedTab = {tab_js(link)}; arcSplitView.open(); return 1")
    wait_for("return gBrowser.activeSplitView ? 1 : 0", "the split view opens")
    panes = chrome("return gBrowser.activeSplitView.tabs.map((t) => t.userContextId)")
    check(panes == [c, c], f"split view: the new pane: {panes}")
    chrome("gBrowser.removeTab(gBrowser.activeSplitView.tabs[1]); return 1")
    ff("key", "Escape")

    # A space without a container: no container.
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); BrowserCommands.openTab(); return 1")
    st = selected()
    check(st["ucid"] == 0 and st["space"] == home, f"Home (no container): {st}")

    # A live folder in the container space: GitHub with the container session, tabs in the container.
    mock.state({"author:@me": [{"repo": "acme/api", "number": 12, "title": "Fix login"}]})
    chrome(
        f'Services.prefs.setStringPref("arc.livefolders.github.testBase", {json.dumps(mock.base)});'
        " Services.cookies.add('127.0.0.1', '/', 'user_session', 'ok', false, true, true,"
        f" Date.now() + 3600000, {{userContextId: {c}}},"
        " Ci.nsICookie.SAMESITE_LAX, Ci.nsICookie.SCHEME_HTTP);"
        " return 1"
    )
    chrome(f"arcSpaces.switchTo({json.dumps(work_id)}); return 1")
    res = space_menu.open_menu(chrome, icon("Work"), "right")
    check(res["space"] == work_id, f"the space menu of Work: {res['space']}")
    pick("arc-space-menu-new-live-github")
    pr = mock.base + "/acme/api/pull/12"
    wait_for(f"return {tab_js(pr)} ? 1 : 0", "the live folder opens the pull request tab", timeout=15)
    info = tab_info(pr)
    check(info["ucid"] == c and info["space"] == work_id, f"live folder tab: {info}")
    log = [e for e in mock.log() if e["path"] == "/pulls"]
    check(log and all(e["cookie"] for e in log), f"the live folder sends the container cookie: {log}")
    shots("new-tabs")


def show_in(space: str, srv: Server) -> str:
    """Open /show in a new tab of a space. Returns "C:" and the "who" cookie that the server got."""
    chrome(f"arcSpaces.switchTo({json.dumps(space_id(space))}); BrowserCommands.openTab(); return 1")
    url = srv.url("/show")
    ff("open", url)
    wait_loaded(url)
    title = chrome("return gBrowser.selectedBrowser.contentTitle")
    chrome("gBrowser.removeTab(gBrowser.selectedTab); return 1")
    # Only the "who" cookie. Cookies are per host, not per port: the GitHub mock cookie is there too.
    who = [c.strip() for c in title.removeprefix("C:").split(";") if c.strip().startswith("who=")]
    return "C:" + ";".join(who)


def set_in(space: str, srv: Server, name: str) -> None:
    chrome(f"arcSpaces.switchTo({json.dumps(space_id(space))}); BrowserCommands.openTab(); return 1")
    url = srv.url(f"/set/{name}")
    ff("open", url)
    wait_loaded(url)


def test_cookies(srv: Server) -> None:
    set_in("Work", srv, "Work")
    check(show_in("Work", srv) == "C:who=Work", "Work has its cookie")
    check(show_in("Home", srv) == "C:", "Home does not get the Work cookie")
    check(show_in("Studio", srv) == "C:", "Studio does not get the Work cookie")
    set_in("Home", srv, "home")
    check(show_in("Work", srv) == "C:who=Work", "Work keeps its cookie after Home sets one")
    check(show_in("Studio", srv) == "C:who=home", "spaces without a container share the default cookies")


ORDER_JS = """
const u = (t) => (!t.linkedPanel && SessionStore.getLazyTabValue(t, "url"))
  || t.linkedBrowser.currentURI.spec;
const space = %s;
const rows = [...gBrowser.tabContainer.arrowScrollbox.children].filter((el) =>
  ["tab", "tab-group", "tab-split-view-wrapper"].includes(el.localName));
const out = [];
for (const el of rows) {
  if (el.localName === "tab") {
    if (!el.pinned && !arcSpaces.isKeeper(el) && arcSpaces.spaceOf(el) === space) {
      const pin = SessionStore.getCustomTabValue(el, "arcSpacePinned") || "";
      out.push("T:" + u(el) + ":" + el.userContextId + ":" + pin);
    }
  } else if (el.localName === "tab-group") {
    if (arcSpaces.groupSpace(el) === space) {
      out.push("G:" + el.label + "[" + el.tabs.filter((t) => !arcSpaces.isKeeper(t))
        .map((t) => u(t) + ":" + t.userContextId).join(",") + "]");
    }
  } else if (arcSpaces.spaceOf(el.tabs[0]) === space) {
    out.push("S:" + el.tabs.map((t) => u(t) + ":" + t.userContextId).join("|"));
  }
}
return JSON.stringify({ rows: out, selected: u(gBrowser.selectedTab),
  ucid: gBrowser.selectedTab.userContextId,
  closed: SessionStore.getClosedTabCountForWindow(window), count: gBrowser.tabs.length });
"""


def order(space: str) -> dict:
    return chrome_json(ORDER_JS % json.dumps(space_id(space)))


def test_reopen(srv: Server) -> int:
    studio = space_id("Studio")
    chrome(f"arcSpaces.switchTo({json.dumps(studio)}); return 1")
    urls = {n: srv.url(f"/p/{n}") for n in ("a1", "a2", "a3", "a4", "a5")}
    first = chrome("return gBrowser.selectedTab.linkedBrowser.currentURI.spec")
    ff("open", urls["a1"])
    for n in ("a2", "a3", "a4", "a5"):
        chrome(f"gBrowser.selectedTab = gBrowser.addTrustedTab({json.dumps(urls[n])}); return 1")
        wait_loaded(urls[n])
    check(first != urls["a1"], "the first tab of Studio loads a1")
    chrome(
        f"arcSpacePins.pin([{tab_js(urls['a1'])}]);"
        f" arcFolders.createFolder({{space: {json.dumps(studio)}, name: 'AF',"
        f" tabs: [{tab_js(urls['a2'])}]}});"
        f" arcSplitView.open([{tab_js(urls['a3'])}, {tab_js(urls['a4'])}], {{ask: false}});"
        f" gBrowser.selectedTab = {tab_js(urls['a5'])}; return 1"
    )
    wait_for("return gBrowser.splitViews.length ? 1 : 0", "the split view in Studio")
    before = order("Studio")
    check(all(":0" in r for r in before["rows"]), f"Studio tabs have no container: {before['rows']}")

    # "Not Now": the tabs stay, new tabs use the container.
    chrome("window.arcTestReopen = false; return 1")
    container_menu("Studio")
    pick("arc-space-container-new")
    c2 = container_of("Studio")
    calls = asked()
    check(
        calls[0] == ["name", "Studio"] and calls[1][:3] == ["reopen", "Studio", 5] and calls[1][3] == c2,
        f"a container change asks before it reopens 5 tabs: {calls}",
    )
    after = order("Studio")
    check(after["rows"] == before["rows"], f"Not Now: the tabs stay: {after['rows']}")
    check(tab_info(urls["a5"])["other"], "a tab in another container than its space shows the container line")
    shots("not-now")

    # "Reopen Tabs in Container…" from the space menu.
    sub = container_menu("Studio")
    item = next(i for i in sub["items"] if i["id"] == "arc-space-container-reopen")
    check(not item["disabled"], "Reopen Tabs in Container… is enabled")
    chrome("window.arcTestReopen = true; return 1")
    pick("arc-space-container-reopen")
    calls = asked()
    check(calls and calls[0][:3] == ["reopen", "Studio", 5], f"Reopen… asks once: {calls}")
    wait_loaded(urls["a5"])
    after = order("Studio")
    expected = [r.replace(":0", f":{c2}") for r in before["rows"]]
    check(
        after["rows"] == expected,
        f"reopen: same order, pins, folder, split view: {after['rows']} vs {expected}",
    )
    check(
        after["selected"] == urls["a5"] and after["ucid"] == c2,
        f"reopen: the selected tab stays selected: {after['selected']} {after['ucid']}",
    )
    check(
        after["count"] == before["count"],
        f"reopen: the old tabs close: {after['count']} vs {before['count']}",
    )
    check(after["closed"] == before["closed"], "reopen: the old tabs are not in Undo Close Tab")
    check(not tab_info(urls["a5"])["other"], "a tab in the space container has no container line")
    sub = container_menu("Studio")
    item = next(i for i in sub["items"] if i["id"] == "arc-space-container-reopen")
    check(item["disabled"], "Reopen… is disabled again")
    space_menu.close_menu(chrome)
    shots("reopened")
    return c2


MOVE_JS = """
const [urls, space] = %s;
const tabs = urls.map((u) => gBrowser.tabs.find((t) => !t.closing && t.linkedBrowser.currentURI.spec === u));
gBrowser.selectedTab = tabs[0];
if (tabs.length > 1) tabs.forEach((t) => gBrowser.addToMultiSelectedTabs(t));
TabContextMenu.contextTab = tabs[0];
document.getElementById("arc-move-to-space-" + space).doCommand();
gBrowser.clearMultiSelectedTabs();
return 1;
"""


def move(urls: list[str], space: str) -> None:
    chrome(MOVE_JS % json.dumps([urls, space_id(space)]))


def test_move(srv: Server, c: int) -> None:
    home = space_id("Home")
    work_id = space_id("Work")
    m = {n: srv.url(f"/p/{n}") for n in ("m1", "m2", "m3", "m4")}
    chrome(f"arcSpaces.switchTo({json.dumps(home)}); return 1")
    for url in m.values():
        chrome(f"gBrowser.selectedTab = gBrowser.addTrustedTab({json.dumps(url)}); return 1")
        wait_loaded(url)

    chrome("window.arcTestMove = { reopen: true, remember: false }; return 1")
    move([m["m1"]], "Work")
    calls = asked()
    check(calls == [["move", "Work", 1, c]], f"move to Work asks: {calls}")
    info = tab_info(m["m1"])
    check(
        info["ucid"] == c and info["space"] == work_id,
        f"Reopen: the tab is in Work and its container: {info}",
    )

    chrome("window.arcTestMove = { reopen: false, remember: true }; return 1")
    move([m["m2"], m["m3"]], "Work")
    calls = asked()
    check(calls == [["move", "Work", 2, c]], f"two tabs: one question: {calls}")
    infos = [tab_info(m["m2"]), tab_info(m["m3"])]
    check(
        all(i["ucid"] == 0 and i["space"] == work_id and i["other"] for i in infos),
        f"Keep Container: the tabs move and keep no container: {infos}",
    )
    pref = chrome('return Services.prefs.getStringPref("arc.spaces.containerOnMove", "ask")')
    check(pref == "keep", f"Always do this saves the answer: {pref}")
    move([m["m4"]], "Work")
    check(asked() == [], "with the saved answer, no question")
    check(tab_info(m["m4"])["ucid"] == 0, "the saved answer keeps the container")

    chrome('Services.prefs.setStringPref("arc.spaces.containerOnMove", "reopen"); return 1')
    chrome(f"arcSpaces.switchTo({json.dumps(work_id)}); return 1")
    move([m["m1"]], "Home")
    info = tab_info(m["m1"])
    check(
        info["ucid"] == 0 and info["space"] == home and asked() == [],
        f"move to a space without a container: the tab reopens in no container: {info}",
    )
    chrome('Services.prefs.clearUserPref("arc.spaces.containerOnMove"); return 1')


SUMMARY_JS = """
const u = (t) => (!t.linkedPanel && SessionStore.getLazyTabValue(t, "url"))
  || t.linkedBrowser.currentURI.spec;
return JSON.stringify({
  spaces: arcSpaces.spaces().map((s) => [s.name, s.container]),
  tabs: gBrowser.tabs.filter((t) => !t.closing && !arcSpaces.isKeeper(t) && u(t).startsWith(%s))
    .map((t) => [u(t), t.userContextId, t.pinned ? "E" : arcSpaces.spaceOf(t)]).sort(),
});
"""


def test_restart(srv: Server) -> None:
    before = chrome_json(SUMMARY_JS % json.dumps(srv.base))
    chrome(FLUSH_JS)
    ff("stop")
    print(ff("start", "--restore-session"))
    count = len(before["tabs"])
    wait_for(
        "return window.arcSpaceContainers && gBrowser.tabs.filter((t) => !t.closing"
        " && ((!t.linkedPanel && SessionStore.getLazyTabValue(t, 'url'))"
        f" || t.linkedBrowser.currentURI.spec).startsWith({json.dumps(srv.base)})).length >= {count} ? 1 : 0",
        "the session comes back",
    )
    after = chrome_json(SUMMARY_JS % json.dumps(srv.base))
    check(after["spaces"] == before["spaces"], f"restart: the space containers: {after['spaces']}")
    check(after["tabs"] == before["tabs"], f"restart: the tab containers and spaces: {after['tabs']}")
    chrome(STUBS_JS)
    check(show_in("Work", srv) == "C:who=Work", "restart: Work keeps its cookie")
    check(show_in("Studio", srv) == "C:", "restart: Studio (now its own container) has no cookie")
    check(show_in("Home", srv) == "C:who=home", "restart: Home keeps the default cookie")
    chrome(f"arcSpaces.switchTo({json.dumps(space_id('Work'))}); BrowserCommands.openTab(); return 1")
    st = selected()
    check(st["ucid"] == before["spaces"][1][1], f"restart: new tabs still open in the container: {st}")
    shots("restart")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = Server()
    mock = Mock()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
        loaded = chrome("window.arcLoaderFiles")
        check(
            "arc-space-containers.uc.js" in loaded and "arc-space-containers.uc.css" in loaded,
            f"loader: {loaded}",
        )
        check(chrome('return Services.prefs.getBoolPref("privacy.userContext.enabled")'), "containers are on")
        c = test_menu()
        test_new_tabs(srv, mock, c)
        test_cookies(srv)
        test_reopen(srv)
        test_move(srv, c)
        test_restart(srv)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()
        mock.stop()


if __name__ == "__main__":
    main()
