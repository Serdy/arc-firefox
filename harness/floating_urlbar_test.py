#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the floating urlbar (chrome/arc/floating-urlbar.uc.js).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and the throwaway profile.
Installs the autoconfig loader and chrome/arc with `ff install-chrome`, adds a local mock search engine
(search page and suggestions from a server in this process) as the default engine, then checks on
https://example.com and about:newtab:
history autofill, switch to an open tab, open in a new tab, search, Esc,
click outside, a click on the normal urlbar, the open tabs in the empty box, and an open tab's site
that switches instead of autofill. Screenshots go to shots/floating-urlbar/.

The real-profile case: Firefox 160 default urlbar prefs (the harness sets no urlbar pref),
history on www. hosts from link visits (not typed), an open www. tab, and a test provider
that stands in for Firefox Suggest. "pr" and "pra" must autofill pravda.com.ua and switch to the tab.

Cmd+L: the box starts with the page URL selected. Before typing, the list shows the current page
(selected), then top sites without the current site. Enter on row 1 keeps the tab.
Enter opens in the current tab,
"Switch to Tab" switches, Esc and a click outside put the URL back, about:newtab works like Cmd+T.

Layouts: by default the test turns vertical tabs off (`sidebar.verticalTabs=false`), so the normal
urlbar is in the top toolbar and its cases run. `--arc-layout` keeps the Arc layout (arc-sidebar.uc.*),
where the urlbar shows only as the floating box; the normal-urlbar cases are skipped.

Each flow runs in one `ff steps` call: a new WebDriver session moves the focus to the page,
and that closes the box. The steps wait for the urlbar query or the page load, not for a fixed time.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "floating-urlbar"
APP = ffcli.test_app()

HISTORY = "https://developer.mozilla.org/en-US/"
OPEN_TAB = "https://www.iana.org/help/example-domains"
WIKI = "https://www.wikipedia.org/"
IANA_SITE = "https://www.iana.org/"
PAGE = "https://example.com/"
PRAVDA = "https://www.pravda.com.ua/"
PRAVDA_HISTORY = [
    PRAVDA,
    "https://www.pravda.com.ua/rus/",
    "https://www.pravda.com.ua/eng/",
    "https://www.pravda.com.ua/news/2026/11/04/8061179/",
]
RUST = "https://www.rust-lang.org/"
JUNK_URL = "https://en.wikipedia.org/wiki/Primetime_(film)"
SEARCH_ICON = "chrome://global/skin/icons/search-glass.svg"
LOCAL_ICON = ("data:", "page-icon:", "chrome:", "moz-icon:", "resource:")
ENGINE = "Mock Search"
# An engine URL with an IP address breaks Firefox engine code (no public suffix). This name resolves
# to 127.0.0.1 with the pref network.dns.localDomains.
SEARCH_HOST = "arc-search.example"


class SearchMock:
    """The search engine of the test: /search?q= (result page) and /suggest?q= (OpenSearch suggestions)."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                url = urlparse(self.path)
                query = parse_qs(url.query).get("q", [""])[0]
                if url.path == "/suggest":
                    words = [f"{query}s", f"{query} york", f"{query} today", f"{query} ukraine"]
                    body, kind = json.dumps([query, words]).encode(), "application/x-suggestions+json"
                elif url.path == "/search":
                    body, kind = f"<!doctype html><title>Search: {query}</title>".encode(), "text/html"
                else:
                    body, kind = b"not found", "text/plain"
                self.send_response(200 if url.path in ("/suggest", "/search") else 404)
                self.send_header("Content-Type", kind + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://{SEARCH_HOST}:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()


# Waits inside `ff steps`, for flows that need one WebDriver session.
WAIT_LIB = """
const sleep = (ms) => new Promise((res) => setTimeout(res, ms));
const until = async (fn, ms) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(50)) if (fn()) return true;
  return fn();
};
"""
# The urlbar has the focus (after Cmd+T or Cmd+L).
FOCUSED_JS = (
    WAIT_LIB
    + """
return (async () => {
  await until(() => gURLBar.focused, 5000);
  await sleep(50);
  return 1;
})();
"""
)
# The last urlbar query is done and its results show.
RESULTS_JS = (
    WAIT_LIB
    + """
return (async () => {
  await sleep(50);
  await gURLBar.lastQueryContextPromise;
  await until(() => gURLBar.view.isOpen, 3000);
  await sleep(150);
  return 1;
})();
"""
)
# After Enter: the box is closed and the selected tab does not load.
LOADED_JS = (
    WAIT_LIB
    + """
return (async () => {
  await sleep(300);
  const done = () => {
    const b = gBrowser.selectedBrowser;
    return !gURLBar.view.isOpen && !gBrowser.selectedTab.hasAttribute("busy")
      && !b.webProgress?.isLoadingDocument && b.currentURI.spec !== "about:blank";
  };
  await until(done, 20000);
  await sleep(100);
  return 1;
})();
"""
)

# One-line JSON string, so the test can read it from the end of the steps output.
STATE_JS = """
const { UrlbarShared } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarShared.mjs");
const T = UrlbarShared.RESULT_TYPE;
const names = Object.fromEntries(Object.entries(T).map(([k, v]) => [v, k]));
const input = gURLBar.inputField;
return JSON.stringify({
  open: arcFloatingUrlbar.isOpen(),
  mode: arcFloatingUrlbar.mode(),
  floatingAttr: gURLBar.hasAttribute("arc-floating"),
  value: gURLBar.value,
  selection: [input.selectionStart, input.selectionEnd],
  focused: gURLBar.focused,
  rows: gURLBar.view.isOpen ? gURLBar.view.visibleResults.map((r) => ({
    type: names[r.type],
    url: r.payload.url || null,
    suggestion: r.payload.suggestion || null,
    query: r.payload.query || null,
    provider: r.providerName,
    autofill: !!r.autofill,
    heuristic: r.heuristic,
  })) : [],
  labels: [...gURLBar.view.panel.querySelectorAll(".urlbarView-row[label]")]
    .filter((row) => !row.hidden && getComputedStyle(row, "::before").display !== "none")
    .map((row) => row.getAttribute("label")),
  engineButton: (() => {
    const b = gURLBar.querySelector(".searchmode-switcher");
    return !!b && getComputedStyle(b).display !== "none";
  })(),
  selectedRow: gURLBar.view.selectedRowIndex,
  icon: (() => {
    const i = document.getElementById("arc-floating-icon");
    return i && getComputedStyle(i).display !== "none" ? i.getAttribute("src") : null;
  })(),
  tabImage: gBrowser.selectedTab.image || null,
  inputFont: parseFloat(getComputedStyle(input).fontSize),
  rowFont: (() => {
    const t = gURLBar.view.panel.querySelector(".urlbarView-row:not([hidden]) .urlbarView-title");
    return t ? parseFloat(getComputedStyle(t).fontSize) : null;
  })(),
  rowHeight: (() => {
    const r = gURLBar.view.panel.querySelector(".urlbarView-row:not([hidden])");
    return r ? r.getBoundingClientRect().height : null;
  })(),
  rowIcons: gURLBar.view.isOpen
    ? [...gURLBar.view.panel.querySelectorAll(".urlbarView-row:not([hidden])")].map((row) => {
        const f = row.querySelector(".urlbarView-favicon");
        return f && getComputedStyle(f).display !== "none" ? f.getAttribute("src") : null;
      })
    : [],
  active: gBrowser.selectedBrowser.currentURI.spec,
  activeIndex: gBrowser.tabs.indexOf(gBrowser.selectedTab),
  tabs: gBrowser.tabs.map((t) => t.linkedBrowser.currentURI.spec),
});
"""
TOP_SITES_JS = """
const { AboutNewTab } = ChromeUtils.importESModule("resource:///modules/AboutNewTab.sys.mjs");
return JSON.stringify((AboutNewTab.getTopSites() || []).filter(Boolean).map((s) => s.url));
"""
# A click on the page: left edge, below the results view, away from page links.
CLICK_OUTSIDE = "click #tabbrowser-tabpanels --offset -600 420"
SELECT_TAB_SWITCH_JS = """
const { UrlbarShared } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarShared.mjs");
const i = gURLBar.view.visibleResults.findIndex(
  (r) => r.type === UrlbarShared.RESULT_TYPE.TAB_SWITCH && r.payload.url === arguments[0]);
if (i < 0) return "no tab-switch row";
gURLBar.view.selectedRowIndex = i;
return i;
"""
# Origin autofill needs typed visits (a user typed the site before), and Firefox computes
# frecency on idle. The fixture adds typed visits and computes frecency at once.
FRECENCY_JS = """
return (async () => {
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  const typed = PlacesUtils.history.TRANSITIONS.TYPED;
  for (const url of arguments[0]) {
    const visits = [1, 2, 3].map((i) => ({ transition: typed, date: new Date(Date.now() - i * 60000) }));
    await PlacesUtils.history.insert({ url, visits });
  }
  const r = Cc["@mozilla.org/places/frecency-recalculator;1"].getService().wrappedJSObject;
  await r.recalculateAnyOutdatedFrecencies();
  return true;
})();
"""
# History from link clicks, not typed: the Firefox autofill thresholds do not pass for it.
LINK_VISITS_JS = """
return (async () => {
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  const link = PlacesUtils.history.TRANSITIONS.LINK;
  for (const url of arguments[0]) {
    const visits = [1, 2, 3, 4].map((i) => ({ transition: link, date: new Date(Date.now() - i * 3600000) }));
    await PlacesUtils.history.insert({ url, title: "UP " + url, visits });
  }
  return true;
})();
"""
# A stand-in for Firefox Suggest ("Recommended" Wikipedia row). The real profile shows such rows;
# the test profile has no remote suggestions. The floating box must not show it; the normal urlbar does.
JUNK_PROVIDER_JS = """
const { UrlbarProvider } = ChromeUtils.importESModule("moz-src:///browser/components/urlbar/UrlbarUtils.sys.mjs");
const { UrlbarResult } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarResult.mjs");
const { UrlbarShared } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarShared.mjs");
class TestSuggest extends UrlbarProvider {
  get name() { return "TestSuggest"; }
  get type() { return UrlbarShared.PROVIDER_TYPE.NETWORK; }
  async isActive(c) { return c.searchString.startsWith("pr"); }
  async startQuery(c, add) {
    add(this, new UrlbarResult({
      type: UrlbarShared.RESULT_TYPE.URL,
      source: UrlbarShared.RESULT_SOURCE.SEARCH,
      payload: { url: arguments_url, title: "Wikipedia - Primetime (film)" },
    }));
  }
}
gURLBar.controller.parentController.manager.registerProvider(new TestSuggest());
return true;
"""
ENGINE_JS = """
return (async () => {
  const [name, base, host] = arguments_engine;
  Services.prefs.setStringPref("network.dns.localDomains", host);
  const { SearchService } = ChromeUtils.importESModule(
    "moz-src:///toolkit/components/search/SearchService.sys.mjs");
  await SearchService.init();
  const engine = SearchService.getEngineByName(name) ?? await SearchService.addUserEngine({
    name, url: base + "/search?q={searchTerms}", suggestUrl: base + "/suggest?q={searchTerms}" });
  await SearchService.setDefault(engine, SearchService.CHANGE_REASON.USER);
  return (await SearchService.getDefault()).name;
})();
"""


def ff(*args: str) -> str:
    return ffcli.run(*args)


def q(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


FOCUSED = f"eval-chrome {q(FOCUSED_JS)}"
RESULTS = f"eval-chrome {q(RESULTS_JS)}"
LOADED = f"eval-chrome {q(LOADED_JS)}"


def steps(*items: str) -> dict:
    """Run steps in one session; the last step must be `state`. Returns the parsed state."""
    out = ff("steps", *[f"eval-chrome {q(STATE_JS)}" if i == "state" else i for i in items])
    return json.loads(json.loads(out.splitlines()[-1]))


def state() -> dict:
    return steps("state")


def host(url: str | None) -> str:
    from urllib.parse import urlparse

    return (urlparse(url or "").hostname or "").removeprefix("www.")


def is_rust(url: str) -> bool:
    """www.rust-lang.org can load as https://rust-lang.org/."""
    from urllib.parse import urlparse

    return urlparse(url).hostname in ("rust-lang.org", "www.rust-lang.org")


def same_url(value: str, url: str) -> bool:
    """The urlbar can trim "https://" and a trailing "/"."""
    strip = lambda u: u.removeprefix("https://").removeprefix("http://").rstrip("/")  # noqa: E731
    return strip(value) == strip(url)


def check(cond: bool, msg: str, detail=None) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        if detail is not None:
            print(json.dumps(detail, indent=2, ensure_ascii=False))
        raise SystemExit(1)


def local_icon(src: str | None) -> bool:
    """An icon from the favicon cache, a tab image or Firefox. Not a network URL."""
    return bool(src) and (
        src.startswith(LOCAL_ICON) or src.lower().startswith("moz-remote-image://?url=data%3a")
    )


def check_row_icons(s: dict, name: str) -> None:
    """Every row has an icon. Site rows use local icons; search rows use the magnifier.
    Firefox rich search suggestions keep their own image (moz-remote-image:)."""
    check(len(s["rowIcons"]) == len(s["rows"]) and all(s["rowIcons"]), f"{name}: every row has an icon", s)
    for row, src in zip(s["rows"], s["rowIcons"], strict=True):
        if row["type"] in ("URL", "TAB_SWITCH"):
            check(local_icon(src), f"{name}: site row icon is local ({row['url']})", s)


def shot(name: str) -> str:
    return f"shot {SHOTS / (name + '.png')}"


def search_query(url: str) -> str | None:
    """The q= of a search URL of the mock engine."""
    u = urlparse(url)
    if u.hostname != SEARCH_HOST or u.path != "/search":
        return None
    return parse_qs(u.query).get("q", [None])[0]


def select_tab(index: int) -> None:
    ff("eval-chrome", f"gBrowser.selectedTab = gBrowser.tabs[{index}]; return true")
    time.sleep(0.3)


def main() -> None:
    global SHOTS
    arc_layout = "--arc-layout" in sys.argv[1:]
    if arc_layout:
        SHOTS = ROOT / "shots" / "floating-urlbar-arc"
    if not APP.exists():
        raise SystemExit("FAIL: no .ff-app/Firefox.app; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    search = SearchMock()
    ff("stop")
    ff("start", "--fresh", "--app", str(APP))
    ff("stop")
    print(ff("install-chrome"))
    print(ff("start", "--app", str(APP)))
    try:
        loaded = json.loads(ff("eval-chrome", "return window.arcLoaderFiles"))
        expected = {"floating-urlbar.uc.css", "floating-urlbar.uc.js"}
        check(expected <= set(loaded), "loader loads chrome/arc", loaded)
        ff(
            "eval-chrome",
            f'Services.prefs.setBoolPref("sidebar.verticalTabs", {json.dumps(arc_layout)}); return 1',
        )
        time.sleep(0.5)
        arc_on = json.loads(ff("eval-chrome", 'return document.documentElement.hasAttribute("arc-sidebar")'))
        check(arc_on == arc_layout, f"Arc layout is {'on' if arc_layout else 'off'}", arc_on)
        engine_js = ENGINE_JS.replace("arguments_engine", json.dumps([ENGINE, search.base, SEARCH_HOST]))
        check(json.loads(ff("eval-chrome", engine_js)) == ENGINE, "the mock engine is the default engine")

        # History: MDN and Wikipedia. Open tabs: example.com (0) and iana.org (1).
        ff("open", HISTORY)
        ff("open", WIKI)
        ff("open", PAGE)
        ff("open", OPEN_TAB, "--new-tab")
        if arc_layout:
            # New tabs open at the top of the unpinned tabs (0008). Pin the two base tabs: they stay at
            # index 0 and 1, and the tab indexes below stay right.
            ff(
                "eval-chrome",
                f"const byUrl = (u) => gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === u);"
                f" const page = byUrl({json.dumps(PAGE)}), open = byUrl({json.dumps(OPEN_TAB)});"
                " arcSpacePins.pin([page, open]); gBrowser.moveTabTo(page, { tabIndex: 0 });"
                " gBrowser.moveTabTo(open, { tabIndex: 1 }); return 1",
            )
        ff("eval-chrome", FRECENCY_JS.replace("arguments[0]", json.dumps([HISTORY, WIKI])))
        ff("eval-chrome", JUNK_PROVIDER_JS.replace("arguments_url", json.dumps(JUNK_URL)))
        select_tab(0)

        # 1. History prefix on example.com: autofill, then Enter opens a new tab.
        s = steps("key Cmd+T", FOCUSED, "type develo", RESULTS, shot("01-autofill-history"), "state")
        check(s["open"] and s["floatingAttr"], "Cmd+T opens the floating urlbar", s)
        check(len(s["tabs"]) == 2, "Cmd+T does not open a tab by itself", s)
        check(s["value"].startswith("developer.mozilla.org"), "'develo' autofills developer.mozilla.org", s)
        check(s["selection"] == [6, len(s["value"])], "the autofilled part is selected", s)
        s = steps("key Cmd+T", FOCUSED, "type develo", RESULTS, "key Enter", LOADED, "state")
        check(len(s["tabs"]) == 3, "Enter opens the result in a new tab", s)
        check(s["active"].startswith("https://developer.mozilla.org/"), "the new tab shows MDN", s)
        check(PAGE in s["tabs"], "example.com stays in its tab", s)
        check(not s["open"] and not s["floatingAttr"], "the box closes after Enter", s)

        # 2. Prefix of an open tab: pick the "Switch to tab" row.
        select_tab(0)
        s = steps("key Cmd+T", FOCUSED, "type iana.org/help", RESULTS, shot("02-open-tab"), "state")
        switch_rows = [r for r in s["rows"] if r["type"] == "TAB_SWITCH" and r["url"] == OPEN_TAB]
        check(bool(switch_rows), "a 'Switch to tab' row is shown", s)
        s = steps(
            "key Cmd+T",
            FOCUSED,
            "type iana.org/help",
            RESULTS,
            f"eval-chrome {q(SELECT_TAB_SWITCH_JS.replace('arguments[0]', json.dumps(OPEN_TAB)))}",
            "key Enter",
            LOADED,
            "state",
        )
        check(s["active"] == OPEN_TAB and s["activeIndex"] == 1, "Enter switches to the open tab", s)
        check(len(s["tabs"]) == 3, "tab switch opens no tab", s)

        # 3. A phrase with no match: search suggestions, Enter searches in a new tab.
        select_tab(0)
        s = steps("key Cmd+T", FOCUSED, "type 'pravda new'", RESULTS, shot("03-suggestions"), "state")
        check(s["rows"] and s["rows"][0]["type"] == "SEARCH", "first row is a search", s)
        suggestions = [r for r in s["rows"] if r["type"] == "SEARCH" and r["suggestion"]]
        check(len(suggestions) >= 2, "search suggestions are shown", s)
        s = steps("key Cmd+T", FOCUSED, "type 'pravda new'", RESULTS, "key Enter", LOADED, "state")
        check(search_query(s["active"]) == "pravda new", "Enter searches for the phrase", s)
        check(len(s["tabs"]) == 4 and PAGE in s["tabs"], "the search opens in a new tab", s)
        steps(shot("04-search-result"), "state")

        # 4. about:newtab: the box opens there, and Enter reuses the empty tab.
        ff("open", "about:newtab", "--new-tab")
        time.sleep(1)
        s = steps("key Cmd+T", FOCUSED, "type wiki", RESULTS, shot("05-newtab"), "state")
        check(s["open"] and s["active"] == "about:newtab", "the box opens on about:newtab", s)
        s = steps("key Cmd+T", FOCUSED, "type wiki", RESULTS, "key Enter", LOADED, "state")
        check(s["active"].startswith("https://www.wikipedia.org"), "Enter loads Wikipedia", s)
        check(len(s["tabs"]) == 5, "about:newtab is reused, no extra tab", s)

        # 5. Esc closes and puts the page URL back.
        s = steps("key Cmd+T", FOCUSED, "type abc", "key Escape", "sleep 0.5", "state")
        check(not s["open"] and not s["focused"], "Esc closes the box and leaves the urlbar", s)
        check("wikipedia.org" in s["value"], "Esc puts the page URL back in the urlbar", s)

        # 6. A click on the page closes the box and puts the page URL back. The click is below the results.
        s = steps("key Cmd+T", FOCUSED, "type abc", RESULTS, CLICK_OUTSIDE, "sleep 0.5", "state")
        check(not s["open"] and not s["floatingAttr"], "a click outside closes the box", s)
        check(
            "wikipedia.org" in s["value"] and len(s["tabs"]) == 5, "a click outside puts the page URL back", s
        )

        # 7. Cmd+T twice toggles the box.
        s = steps("key Cmd+T", "sleep 0.3", "key Cmd+T", "sleep 0.3", "state")
        check(not s["open"], "Cmd+T again closes the box", s)

        # 8. A click on the normal urlbar: it does not float and loads in the current tab.
        n = len(s["tabs"])
        normal = None
        if arc_layout:
            print("skip: normal urlbar cases (Arc layout)")
            ff("open", "https://example.org/")
            s = steps("state")
        else:
            s = steps("click #urlbar-input", "sleep 0.3", "type example.org", RESULTS, "state")
            check(s["focused"] and not s["floatingAttr"], "a click focuses the normal urlbar", s)
            check(s["icon"] is None, "normal urlbar: no floating icon", s)
            normal = {"input": s["inputFont"], "row": s["rowFont"], "height": s["rowHeight"]}
            check(all(normal.values()), "normal urlbar: font sizes and row height are read", s)
            s = steps(
                "click #urlbar-input",
                "sleep 0.3",
                "type example.org",
                RESULTS,
                "key Enter",
                LOADED,
                "state",
            )
        in_place = len(s["tabs"]) == n and s["active"] == "https://example.org/"
        check(in_place, "example.org loads in the current tab", s)

        # 9. Empty box: the open tabs of the window, most recent first, then history. Enter switches to row 1.
        mdn = next(i for i, url in enumerate(s["tabs"]) if url.startswith(HISTORY))
        for i in (mdn, 1, 0):
            select_tab(i)
        s = steps("key Cmd+T", RESULTS, shot("06-empty-open-tabs"), "state")
        check(s["value"] == "" and s["open"], "the box opens empty", s)
        rows = s["rows"]
        kinds = [r["type"] for r in rows]
        tab_count = kinds.count("TAB_SWITCH")
        check(
            tab_count and kinds[:tab_count] == ["TAB_SWITCH"] * tab_count,
            "empty box: 'Switch to Tab' rows come first",
            s,
        )
        check(
            all(k == "URL" for k in kinds[tab_count:]) and len(rows) <= 10,
            "empty box: history rows after the tabs (0016)",
            s,
        )
        urls = [r["url"] for r in rows[:tab_count]]
        expected = sorted(set(s["tabs"]) - {PAGE})
        check(sorted(urls) == expected, "empty box: every other open tab, not the current tab", s)
        check(urls[0] == OPEN_TAB and urls[1].startswith(HISTORY), "empty box: most recent tab first", s)
        check(s["selectedRow"] == 0 and rows[0]["heuristic"], "empty box: row 1 is selected", s)
        check(s["icon"] == SEARCH_ICON, "empty box: the input icon is the magnifier", s)
        check_row_icons(s, "empty box")
        if normal:
            check(
                s["inputFont"] >= normal["input"] * 1.4,
                "floating input font is larger than normal",
                [s, normal],
            )
            check(s["rowFont"] >= normal["row"] * 1.1, "floating row font is larger than normal", [s, normal])
            check(
                s["rowHeight"] >= normal["height"] * 1.25, "floating rows are taller than normal", [s, normal]
            )
        n = len(s["tabs"])
        s = steps("key Cmd+T", RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == OPEN_TAB and s["activeIndex"] == 1, "empty box: Enter switches to the tab", s)
        check(len(s["tabs"]) == n and not s["open"], "empty box: no new tab, the box closes", s)

        # 10. Typed site of an open tab: "Switch to Tab" is row 1, above the autofill.
        ff("eval-chrome", FRECENCY_JS.replace("arguments[0]", json.dumps([IANA_SITE])))
        select_tab(0)
        s = steps("key Cmd+T", FOCUSED, "type iana", RESULTS, shot("07-typed-open-tab"), "state")
        first = s["rows"][0] if s["rows"] else {}
        check(
            first.get("type") == "TAB_SWITCH" and first.get("url") == OPEN_TAB,
            "'iana': row 1 switches to the tab",
            s,
        )
        check(first.get("heuristic") and s["selectedRow"] == 0, "'iana': the tab row is selected", s)
        iana_full = "iana.org/help/example-domains"
        check(
            s["value"] == iana_full and s["selection"] == [4, len(iana_full)],
            "'iana': autofills the full tab URL inline (0016)",
            s,
        )
        second = s["rows"][1] if len(s["rows"]) > 1 else {}
        check(
            second.get("type") == "SEARCH" and second.get("query") == "iana",
            "'iana': row 2 searches 'iana'",
            s,
        )
        visits = [r for r in s["rows"] if r["type"] == "URL" and r["url"] == IANA_SITE]
        check(bool(visits), "'iana': a row opens the site in a new tab", s)
        s = steps("key Cmd+T", FOCUSED, "type iana", RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == OPEN_TAB and s["activeIndex"] == 1, "'iana' + Enter switches to the open tab", s)
        check(len(s["tabs"]) == n, "'iana' + Enter opens no duplicate tab", s)

        # 11. The real-profile case: www. hosts from link visits, an open www. tab, Firefox Suggest.
        ff("eval-chrome", LINK_VISITS_JS.replace("arguments[0]", json.dumps([*PRAVDA_HISTORY, RUST])))
        ff("open", PRAVDA, "--new-tab")
        time.sleep(1)
        select_tab(0)
        pravda_tab = len(s["tabs"])
        n = pravda_tab + 1

        def clean(s: dict, name: str) -> None:
            check(all(r["url"] != JUNK_URL for r in s["rows"]), f"{name}: no Firefox Suggest row", s)
            check(not s["labels"], f"{name}: no group labels", s)
            check(not s["engineButton"], f"{name}: no engine button", s)
            providers = {r["provider"] for r in s["rows"]}
            check("UrlbarProviderTabToSearch" not in providers, f"{name}: no engine chip row", s)

        def pravda_top(s: dict, typed: str) -> None:
            first = s["rows"][0] if s["rows"] else {}
            check(
                first.get("type") == "TAB_SWITCH" and first.get("url") == PRAVDA and first.get("heuristic"),
                f"'{typed}': row 1 switches to the open www.pravda.com.ua tab",
                s,
            )
            check(s["selectedRow"] == 0, f"'{typed}': row 1 is selected", s)
            check(
                s["value"] == "pravda.com.ua" and s["selection"] == [len(typed), 13],
                f"'{typed}': autofills pra|vda.com.ua inline",
                s,
            )
            second = s["rows"][1] if len(s["rows"]) > 1 else {}
            check(
                second.get("type") == "SEARCH"
                and second.get("query") == typed
                and not second.get("suggestion"),
                f"'{typed}': row 2 searches the typed text",
                s,
            )
            urls = [r["url"] for r in s["rows"] if r["type"] == "URL"]
            check(f"{PRAVDA}news/2026/11/04/8061179/" in urls, f"'{typed}': history rows follow", s)
            clean(s, f"'{typed}'")
            check(
                local_icon(s["icon"]) and s["icon"] != SEARCH_ICON and s["icon"] == s["rowIcons"][0],
                f"'{typed}': the input icon is the selected row's favicon",
                s,
            )
            check_row_icons(s, f"'{typed}'")

        s = steps("key Cmd+T", FOCUSED, "type pr", RESULTS, shot("08-pr-open-tab"), "state")
        pravda_top(s, "pr")
        s = steps("key Cmd+T", FOCUSED, "type pra", RESULTS, shot("09-pra-open-tab"), "state")
        pravda_top(s, "pra")
        s = steps("key Cmd+T", FOCUSED, "type pra", RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == PRAVDA and s["tabs"].count(PRAVDA) == 1, "'pra' + Enter switches to the tab", s)
        check(len(s["tabs"]) == n, "'pra' + Enter opens no duplicate tab", s)

        # History only (no open tab), www. host, link visits: the site is the top hit.
        select_tab(0)
        s = steps("key Cmd+T", FOCUSED, "type rus", RESULTS, "state")
        first = s["rows"][0] if s["rows"] else {}
        check(
            first.get("type") == "URL" and first.get("url") == RUST and first.get("heuristic"),
            "'rus': row 1 is the history site www.rust-lang.org",
            s,
        )
        check(
            s["value"] == "rust-lang.org" and s["selection"] == [3, 13], "'rus': autofills rust-lang.org", s
        )
        check(s["rows"][1]["type"] == "SEARCH" and s["rows"][1]["query"] == "rus", "'rus': row 2 searches", s)

        # Phrase with history: search row, history, then at most 3 suggestions.
        s = steps(
            "key Cmd+T",
            FOCUSED,
            "type 'pravda new'",
            RESULTS,
            shot("10-history-then-suggestions"),
            "state",
        )
        rows = s["rows"]
        check(
            rows and rows[0]["type"] == "SEARCH" and rows[0]["heuristic"], "'pravda new': row 1 searches", s
        )
        url_rows = [i for i, r in enumerate(rows) if r["type"] in ("URL", "TAB_SWITCH")]
        sugg_rows = [i for i, r in enumerate(rows) if r["type"] == "SEARCH" and r["suggestion"]]
        check(bool(url_rows), "'pravda new': history rows are shown", s)
        check(0 < len(sugg_rows) <= 3, "'pravda new': 1 to 3 search suggestions", s)
        check(min(sugg_rows) > max(url_rows), "'pravda new': suggestions come after history", s)
        clean(s, "'pravda new'")
        check_row_icons(s, "'pravda new'")
        check(s["rowIcons"][0] == SEARCH_ICON, "'pravda new': the search row has the magnifier", s)
        check(
            s["icon"] == SEARCH_ICON, "'pravda new': search row selected, the input icon is the magnifier", s
        )

        # The normal urlbar keeps the Firefox results: the Suggest stand-in shows, our providers do not run.
        if not arc_layout:
            s = steps("click #urlbar-input", "sleep 0.3", "type pr", RESULTS, "state")
            providers = {r["provider"] for r in s["rows"]}
            check(any(r["url"] == JUNK_URL for r in s["rows"]), "normal urlbar: Firefox results unchanged", s)
            check(not providers & {"ArcTopHit", "ArcOpenTabs"}, "normal urlbar: no floating providers", s)
            steps("key Escape", "state")

        # 12. Cmd+L: the same box for the current tab.
        select_tab(0)
        page = s["tabs"][0]
        n = len(s["tabs"])
        s = steps("key Cmd+L", RESULTS, shot("12-cmd-l-url-selected"), "state")
        check(s["open"] and s["floatingAttr"] and s["mode"] == "current", "Cmd+L opens the floating box", s)
        check(same_url(s["value"], page), "Cmd+L: the box shows the page URL", s)
        check(s["selection"] == [0, len(s["value"])], "Cmd+L: all of the URL is selected", s)
        check(s["rows"] and s["rows"][0]["url"] == page, "Cmd+L: row 1 is the current page", s)
        check(s["rows"][0]["heuristic"] and s["selectedRow"] == 0, "Cmd+L: row 1 is selected", s)
        page_icon = s["tabImage"] if local_icon(s["tabImage"]) else f"page-icon:{page}"
        check(s["icon"] == page_icon, "Cmd+L: the input icon is the page favicon", s)
        s = steps("key Cmd+L", RESULTS, "key Enter", LOADED, "state")
        check(
            s["active"] == page and s["activeIndex"] == 0 and len(s["tabs"]) == n,
            "Cmd+L + Enter on the URL stays on the page",
            s,
        )
        s = steps("key Cmd+L", "sleep 0.3", "key Cmd+L", "sleep 0.3", "state")
        check(not s["open"], "Cmd+L again closes the box", s)

        # Cmd+L before typing on a top site: the page, then the other top sites, no duplicate.
        ff("open", WIKI, "--new-tab")
        time.sleep(1)
        top = json.loads(json.loads(ff("eval-chrome", TOP_SITES_JS)))
        check(host(WIKI) in map(host, top), "Wikipedia is a top site (precondition)", top)
        # Arc layout: a new tab opens at the top of the unpinned tabs, after the 2 pinned base tabs (0008).
        wiki_tab = 2 if arc_layout else n
        s = steps("key Cmd+L", RESULTS, shot("12b-cmd-l-list"), "state")
        rows = s["rows"]
        check(rows and same_url(rows[0]["url"], WIKI), "Cmd+L list: row 1 is the current page", s)
        check(
            rows[0]["heuristic"] and s["selectedRow"] == 0 and rows[0]["provider"] == "ArcCurrentPage",
            "Cmd+L list: row 1 is selected",
            s,
        )
        check(
            same_url(s["value"], WIKI) and s["selection"] == [0, len(s["value"])],
            "Cmd+L list: URL selected",
            s,
        )
        sites = rows[1:]
        expected = [u for u in dict.fromkeys(map(host, top)) if u and u != host(WIKI)][:4]
        check(
            [host(r["url"]) for r in sites] == expected,
            "Cmd+L list: then top sites, in order, max 4",
            [s, top],
        )
        check(
            all(r["type"] == "URL" and r["provider"] == "ArcCurrentPage" for r in sites),
            "Cmd+L list: top sites are plain rows",
            s,
        )
        check(
            host(WIKI) not in [host(r["url"]) for r in sites],
            "Cmd+L list: no duplicate of the current site",
            s,
        )
        check(not s["labels"] and not s["engineButton"], "Cmd+L list: no labels, no engine button", s)
        check_row_icons(s, "Cmd+L list")
        s = steps("key Cmd+L", RESULTS, "key Enter", LOADED, "state")
        check(
            same_url(s["active"], WIKI) and s["activeIndex"] == wiki_tab and len(s["tabs"]) == n + 1,
            "Cmd+L list: Enter on row 1 keeps the same tab",
            s,
        )
        check(not s["open"], "Cmd+L list: the box closes after Enter", s)
        ff("eval-chrome", "gBrowser.removeTab(gBrowser.selectedTab); return true")
        select_tab(0)

        # Same results as Cmd+T. Enter on "Switch to Tab" switches; the page tab does not change.
        s = steps("key Cmd+L", FOCUSED, "type pra", RESULTS, shot("13-cmd-l-pra"), "state")
        pravda_top(s, "pra")
        s = steps("key Cmd+L", FOCUSED, "type pra", RESULTS, "key Enter", LOADED, "state")
        check(
            s["active"] == PRAVDA and s["tabs"].count(PRAVDA) == 1,
            "Cmd+L 'pra' + Enter switches to the tab",
            s,
        )
        check(len(s["tabs"]) == n and s["tabs"][0] == page, "Cmd+L tab switch: no new tab, page unchanged", s)

        # Esc and a click outside put the page URL back.
        select_tab(0)
        s = steps("key Cmd+L", FOCUSED, "type abc", RESULTS, "key Escape", "sleep 0.5", "state")
        check(not s["open"] and not s["focused"], "Cmd+L: Esc closes the box", s)
        check(same_url(s["value"], page), "Cmd+L: Esc puts the page URL back", s)
        s = steps("key Cmd+L", FOCUSED, "type abc", RESULTS, CLICK_OUTSIDE, "sleep 0.5", "state")
        check(
            not s["open"] and same_url(s["value"], page), "Cmd+L: a click outside puts the page URL back", s
        )
        check(s["active"] == page and len(s["tabs"]) == n, "Cmd+L: a click outside loads nothing", s)

        # Alt+Enter keeps the Firefox default: a new tab.
        s = steps("key Cmd+L", FOCUSED, "type rus", RESULTS, "key Alt+Enter", LOADED, "state")
        check(len(s["tabs"]) == n + 1 and is_rust(s["active"]), "Cmd+L + Alt+Enter opens a new tab", s)
        check(s["tabs"][0] == page, "Cmd+L + Alt+Enter: the page tab does not change", s)
        ff("eval-chrome", "gBrowser.removeTab(gBrowser.selectedTab); return true")

        # Enter on a typed site opens it in the current tab.
        select_tab(0)
        s = steps("key Cmd+L", FOCUSED, "type rus", RESULTS, "state")
        check(
            s["value"] == "rust-lang.org" and s["rows"][0]["url"] == RUST,
            "Cmd+L 'rus': autofills rust-lang.org",
            s,
        )
        s = steps(
            "key Cmd+L",
            FOCUSED,
            "type rus",
            RESULTS,
            "key Enter",
            LOADED,
            shot("14-cmd-l-same-tab"),
            "state",
        )
        check(
            is_rust(s["tabs"][0]) and s["activeIndex"] == 0,
            "Cmd+L + Enter opens the site in the current tab",
            s,
        )
        check(len(s["tabs"]) == n and not s["open"], "Cmd+L + Enter opens no tab and closes the box", s)

        # On about:newtab, Cmd+L works like Cmd+T: empty box with the open tabs.
        ff("open", "about:newtab", "--new-tab")
        time.sleep(1)
        s = steps("key Cmd+L", RESULTS, shot("15-cmd-l-newtab"), "state")
        check(s["open"] and s["mode"] == "new" and s["value"] == "", "Cmd+L on about:newtab: empty box", s)
        check(
            s["rows"] and s["rows"][0]["type"] == "TAB_SWITCH",
            "Cmd+L on about:newtab: open tabs are listed first",
            s,
        )
        s = steps("key Cmd+L", FOCUSED, "type example.net", RESULTS, "key Enter", LOADED, "state")
        check(
            s["active"] == "https://example.net/" and len(s["tabs"]) == n + 1,
            "Cmd+L on about:newtab: loads in that tab",
            s,
        )
    finally:
        ff("stop")
        search.stop()
    print(f"PASS  screenshots: {SHOTS}")


if __name__ == "__main__":
    sys.exit(main())
