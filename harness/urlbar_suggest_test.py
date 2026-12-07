#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the Cmd+T suggestions (0016): the empty box and the first typed characters.

Runs on the Firefox copy in .ff-app/Firefox.app and the throwaway profile, in the Arc layout with two spaces.
Pages come from a local HTTP server (test host names via `network.dns.localDomains`). The search engine is
the local mock of floating_urlbar_test.py. No other network.

Checks:
- Empty Cmd+T box: the tabs of the current space first (most recent first), no tab of the other space,
  then history pages. Row 1 is selected. Enter switches to that tab.
- "a": the open tab on aws.test is the top hit. The input autofills its full URL. Enter switches, no new tab.
- "o": the other.test tab is in the other space, so it is not the top hit (0017).
- "ar": the argocd.test page with the highest frecency is the top hit. The input autofills its full URL
  (path and query). Then one search row and the other matches. Enter opens that page in a new tab.
- Typing with a slow provider (a test provider whose isActive() never ends) and an unloaded blank tab
  (its `tab.isEmpty` throws): "a", "r", "g", "o" one by one.
  Each key gives results within 1 s: the Argo page with its full URL autofilled, then the search row, no tab
  that does not match. Backspace to an empty box shows the space tabs again.

All keys are real key events (`ff steps` "key" and "type"), in one WebDriver session per flow.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ff as ffcli
import floating_urlbar_test as fu
from floating_urlbar_test import FOCUSED, LOADED, RESULTS, check

SHOTS = fu.ROOT / "shots" / "urlbar-suggest"
HOSTS = ["aws.test", "github.test", "news.test", "argocd.test", "other.test"]


class Pages:
    """A page per host and path. The title is "<host> <path>"."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                host = (self.headers["Host"] or "").split(":")[0]
                body = f"<!doctype html><title>{host} {self.path}</title>".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, host: str, path: str = "/") -> str:
        return f"http://{host}:{self.port}{path}"

    def stop(self) -> None:
        self.httpd.shutdown()


# Link visits (not typed) with a frecency now: `arguments[0]` is [[url, title, visits], ...].
VISITS_JS = """
return (async () => {
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  const link = PlacesUtils.history.TRANSITIONS.LINK;
  for (const [url, title, n] of arguments[0]) {
    const visits = Array.from({ length: n }, (_, i) =>
      ({ transition: link, date: new Date(Date.now() - (i + 1) * 3600000) }));
    await PlacesUtils.history.insert({ url, title, visits });
  }
  const r = Cc["@mozilla.org/places/frecency-recalculator;1"].getService().wrappedJSObject;
  await r.recalculateAnyOutdatedFrecencies();
  return true;
})();
"""


def ff(*args: str) -> str:
    return ffcli.run(*args)


def chrome(js: str):
    return json.loads(ff("eval-chrome", js))


def steps(*items: str) -> dict:
    return fu.steps(*items)


def tab_js(url: str) -> str:
    return f"gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)})"


def shot(name: str) -> str:
    return f"shot {SHOTS / (name + '.png')}"


def stripped(url: str) -> str:
    return url.removeprefix("http://").removeprefix("https://")


# A provider whose isActive() never ends for typed text, like a slow Firefox provider of a real
# profile (semantic history, Firefox Suggest). Firefox waits for all isActive() calls of a query.
STALL_JS = """
const { UrlbarProvider } = ChromeUtils.importESModule("moz-src:///browser/components/urlbar/UrlbarUtils.sys.mjs");
const { UrlbarShared } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarShared.mjs");
class TestStall extends UrlbarProvider {
  get name() { return "TestStall"; }
  get type() { return UrlbarShared.PROVIDER_TYPE.PROFILE; }
  async isActive(context) {
    if (context.searchString) await new Promise(() => {});
    return false;
  }
  async startQuery() {}
}
const manager = gURLBar.controller.parentController.manager;
if (!manager.getProvider("TestStall")) manager.registerProvider(new TestStall());
return 1;
"""

# Adds an unloaded blank tab in the background. Returns the error of `tab.isEmpty`, or "".
LAZY_BLANK_JS = """
const selected = gBrowser.selectedTab;
const tab = gBrowser.addTrustedTab("about:blank", { createLazyBrowser: true, inBackground: true });
gBrowser.selectedTab = selected;
try { tab.isEmpty; return ""; } catch (e) { return String(e); }
"""

# The last query ends within 1 s. Returns its time in ms, or -1.
QUICK_JS = (
    fu.WAIT_LIB
    + """
return (async () => {
  const start = Date.now();
  const results = gURLBar.lastQueryContextPromise.then(() => true);
  const done = await Promise.race([results, sleep(1000).then(() => false)]);
  await sleep(50);
  return "quick:" + (done ? Date.now() - start : -1);
})();
"""
)
QUICK = f"eval-chrome {fu.q(QUICK_JS)}"
STATE = f"eval-chrome {fu.q(fu.STATE_JS)}"


def step_strings(*items: str) -> list[str]:
    """Run steps in one session. Returns the string results ("state" = STATE)."""
    out = ff("steps", *[STATE if i == "state" else i for i in items])
    return [json.loads(line) for line in out.splitlines() if line.startswith('"')]


def typing_check(pages: Pages, argo_apps: str) -> None:
    """Many space tabs that do not match "argo". Type a, r, g, o one by one, then Backspace to empty."""
    for i in range(6):
        ff("open", pages.url("github.test", f"/pull/{i}"), "--new-tab")
    chrome(STALL_JS)
    # An unloaded (lazy) blank tab, like a restored session can have. Its `tab.isEmpty` throws.
    err = chrome(LAZY_BLANK_JS)
    check(err.startswith("TypeError"), "a lazy blank tab: tab.isEmpty throws", err)
    seq = ["key Cmd+T", FOCUSED, RESULTS, "state"]
    for ch in "argo":
        seq += [f"type {ch}", QUICK, "state"]
    # Backspace: first the autofilled part, then the typed text. Same session: a new one blurs the box.
    seq += ["key Backspace"] * 5 + [RESULTS, "state"]
    out = step_strings(*seq)
    states = [json.loads(o) for o in out if o.startswith("{")]
    times = [int(o.removeprefix("quick:")) for o in out if o.startswith("quick:")]
    check(len(states) == 6 and len(times) == 4, "typing: one state per key", out)
    empty_tabs = [r["url"] for r in states[0]["rows"] if r["type"] == "TAB_SWITCH"]
    check(len(empty_tabs) >= 6, "typing: the empty box lists the space tabs", states[0])
    for typed, s, ms in zip(["a", "ar", "arg", "argo"], states[1:5], times, strict=True):
        check(ms >= 0, f"'{typed}': the results come at once ({ms} ms)", s)
        rows = s["rows"]
        check(
            rows and rows[0]["url"] == argo_apps and rows[0]["autofill"],
            f"'{typed}': row 1 is the Argo page",
            s,
        )
        check(s["value"] == stripped(argo_apps), f"'{typed}': the full URL is autofilled", s)
        check(
            s["selection"] == [len(typed), len(s["value"])], f"'{typed}': the rest of the URL is selected", s
        )
        check(rows[1]["type"] == "SEARCH" and rows[1]["query"] == typed, f"'{typed}': row 2 searches", s)
        stale = [r["url"] for r in rows if r["type"] == "TAB_SWITCH" and "github.test" in (r["url"] or "")]
        check(not stale, f"'{typed}': no tab that does not match", s)

    s = states[5]
    check(s["value"] == "", "Backspace empties the box", s)
    tabs = [r["url"] for r in s["rows"] if r["type"] == "TAB_SWITCH"]
    check(tabs[:6] == empty_tabs[:6], "Backspace to empty: the space tabs show again", s)
    ff("key", "Escape")


def main() -> None:
    if not fu.APP.exists():
        raise SystemExit("FAIL: no .ff-app/Firefox.app; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    search = fu.SearchMock()
    pages = Pages()
    ff("stop")
    ff("start", "--fresh", "--app", str(fu.APP))
    ff("stop")
    ff("install-chrome")
    ff("start", "--app", str(fu.APP))
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        engine_js = fu.ENGINE_JS.replace(
            "arguments_engine", json.dumps([fu.ENGINE, search.base, fu.SEARCH_HOST])
        )
        check(chrome(engine_js) == fu.ENGINE, "the mock engine is the default engine")
        domains = ",".join([fu.SEARCH_HOST, *HOSTS])
        chrome(f'Services.prefs.setStringPref("network.dns.localDomains", {json.dumps(domains)}); return 1')

        argo_apps = pages.url("argocd.test", "/applications?search=&proj=&sync=")
        argo_app = pages.url("argocd.test", "/applications/app1?view=tree")
        news_old = pages.url("news.test", "/article/1")
        history = [
            [argo_apps, "Applications Tiles - Argo CD", 8],
            [argo_app, "app1 - Application Details Tree - Argo CD", 2],
            [news_old, "Old article", 3],
        ]
        check(chrome(VISITS_JS.replace("arguments[0]", json.dumps(history))), "history is in Places")

        # Space 1: aws, github, news (news is selected). Space 2: other.test.
        aws, github, news = (
            pages.url("aws.test", "/console"),
            pages.url("github.test", "/org/repo"),
            pages.url("news.test"),
        )
        ff("open", aws)
        ff("open", github, "--new-tab")
        chrome(
            "return (async () => {"
            " const s = arcSpaces.createSpace({ name: 'Two', icon: '🧪', color: 'green' });"
            " await arcSpaces.switchTo(s.id ?? s); return 1; })()"
        )
        other = pages.url("other.test", "/x")
        ff("open", other, "--new-tab")
        chrome("return (async () => { await arcSpaces.switchTo(arcSpaces.spaces()[0].id); return 1; })()")
        ff("open", news, "--new-tab")
        ids = chrome("return arcSpaces.spaces().map((s) => s.id)")
        check(len(ids) == 2, "two spaces", ids)
        hidden = chrome(f"return {tab_js(other)}?.hidden")
        check(hidden is True, "the other.test tab is in the other space (hidden)", hidden)

        # 1. Empty box: space tabs, then history.
        s = steps("key Cmd+T", FOCUSED, RESULTS, shot("01-empty"), "state")
        rows = s["rows"]
        tabs = [r["url"] for r in rows if r["type"] == "TAB_SWITCH"]
        check(tabs == [github, aws], "empty box: the space tabs, most recent first", s)
        check(other not in [r["url"] for r in rows], "empty box: no tab of the other space", s)
        kinds = [r["type"] for r in rows]
        check(kinds[: len(tabs)] == ["TAB_SWITCH"] * len(tabs), "empty box: tabs come first", s)
        hist = [r["url"] for r in rows if r["type"] == "URL"]
        check(
            argo_apps in hist and news not in hist, "empty box: history rows after the tabs, no open tab", s
        )
        check(s["selectedRow"] == 0, "empty box: row 1 is selected", s)
        s = steps("key Cmd+T", FOCUSED, RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == github, "empty box: Enter switches to row 1", s)

        # 2. One character: the open tab is the top hit, with its full URL autofilled.
        chrome(f"gBrowser.selectedTab = {tab_js(news)}; return 1")
        s = steps("key Cmd+T", FOCUSED, "type a", RESULTS, shot("02-a"), "state")
        top = s["rows"][0] if s["rows"] else {}
        check(top.get("type") == "TAB_SWITCH" and top.get("url") == aws, "'a': the aws tab is the top hit", s)
        check(s["value"] == stripped(aws), "'a': the full tab URL is autofilled", s)
        check(s["selection"] == [1, len(s["value"])], "'a': the autofilled part is selected", s)
        count = len(s["tabs"])
        s = steps("key Cmd+T", FOCUSED, "type a", RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == aws and len(s["tabs"]) == count, "'a': Enter switches to the tab, no new tab", s)

        # 2b. A tab of the other space is never the top hit (0017): "o" (other.test) does not switch spaces.
        chrome(f"gBrowser.selectedTab = {tab_js(news)}; return 1")
        s = steps("key Cmd+T", FOCUSED, "type o", RESULTS, "state")
        top = s["rows"][0] if s["rows"] else {}
        check(top.get("type") != "TAB_SWITCH", "'o': a tab of the other space is not the top hit", s)

        # 3. Two characters: the best history page is the top hit, with its full URL autofilled.
        chrome(f"gBrowser.selectedTab = {tab_js(news)}; return 1")
        s = steps("key Cmd+T", FOCUSED, "type ar", RESULTS, shot("03-ar"), "state")
        rows = s["rows"]
        top = rows[0] if rows else {}
        check(
            top.get("type") == "URL" and top.get("url") == argo_apps,
            "'ar': the top Argo page is the top hit",
            s,
        )
        check(top.get("autofill") and top.get("heuristic"), "'ar': the top hit autofills", s)
        check(s["value"] == stripped(argo_apps), "'ar': the full URL with path and query is autofilled", s)
        check(s["selection"] == [2, len(s["value"])], "'ar': the autofilled part is selected", s)
        check(
            len(rows) > 1 and rows[1]["type"] == "SEARCH" and rows[1]["query"] == "ar",
            "'ar': row 2 searches",
            s,
        )
        check(argo_app in [r["url"] for r in rows], "'ar': other history matches show", s)
        count = len(s["tabs"])
        s = steps("key Cmd+T", FOCUSED, "type ar", RESULTS, "key Enter", LOADED, "state")
        check(s["active"] == argo_apps, "'ar': Enter opens the autofilled page", s)
        check(len(s["tabs"]) == count + 1 and news in s["tabs"], "'ar': the page opens in a new tab", s)

        # 4. Typing filters at once, also with a slow Firefox provider (user report on PR #23).
        typing_check(pages, argo_apps)
        print("PASS")
    finally:
        ff("stop")
        pages.stop()
        search.stop()


if __name__ == "__main__":
    main()
