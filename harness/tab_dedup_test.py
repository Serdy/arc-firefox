#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of tab dedup (chrome/arc/arc-tab-dedup.uc.js).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process. The test host names (site.example, github.example, …)
resolve to the local machine with the pref network.dns.localDomains. No other network.
github.example is the GitHub host for the test (pref arc.tabs.dedupe.testGithubHost).
Spaces: Home (no container), Work (container "work", rule: host work.example).
Checks:

- the page key: #fragment, trailing slash, host case, query, GitHub pull request and issue sub-pages;
- scope: only the tabs of the target space count (the space of a rule, else the active space);
  the same URL in another space: a new tab in the current space; Essentials never count;
- a link from another app (the Firefox command line handler, like `open URL`): the open tab is selected,
  no new tab; a new #fragment scrolls in the same document; a rule sends the link to Work: the open Work tab;
  a tab of the space in another window: that window gets it; GitHub: the PR tab loads a sub-page;
- Cmd+click on a link (real mouse events), target=_blank (real click), a background link (no select);
- the Cmd+T box with a typed URL (also: the URL open only in another space: a new tab);
  a URL typed in an empty tab (the empty tab closes);
- not deduped: a plain click (same-tab navigation), pref arc.tabs.dedupe = false;
- a space rule navigation (a page in Home to a Work URL) selects the open Work tab.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import async_js, check, chrome, chrome_json, ff, wait_for  # noqa: E402
from peek_test import click_link  # noqa: E402
from space_rules_test import EXTERNAL_JS, Server  # noqa: E402

APP = ffcli.test_app()
HOSTS = ["site.example", "github.example", "work.example", "other.example"]

ALL_TABS = "[...gBrowser.tabs].filter((t) => !t.closing)"


def space_id(name: str) -> str:
    return chrome(f"return arcSpaces.spaces().find((s) => s.name === {json.dumps(name)}).id")


def count(prefix: str) -> int:
    """Tabs in this window whose URL starts with prefix (the URL without #fragment for a full URL)."""
    p = json.dumps(prefix)
    return chrome(f"return {ALL_TABS}.filter((t) => t.linkedBrowser.currentURI.spec.startsWith({p})).length")


def tab_count() -> int:
    return chrome(f"return {ALL_TABS}.length")


SELECTED_JS = """
const t = gBrowser.selectedTab;
return JSON.stringify({
  url: t.linkedBrowser.currentURI.spec,
  space: arcSpaces.spaceOf(t),
  active: arcSpaces.active(),
  inner: t.linkedBrowser.browsingContext?.currentWindowGlobal?.innerWindowId ?? null,
  last: arcTabDedup.last,
});
"""


def selected() -> dict:
    return chrome_json(SELECTED_JS)


def wait_loaded(url: str, what: str) -> None:
    wait_for(
        f"const t = {ALL_TABS}.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)});"
        " return t && !t.hasAttribute('busy') && !t.linkedBrowser.webProgress?.isLoadingDocument"
        " && t.linkedBrowser.contentPrincipal.isContentPrincipal ? 1 : 0",
        what,
    )


def wait_selected(url: str, what: str) -> None:
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)} ? 1 : 0", what)


def open_in(space: str, url: str) -> None:
    """Open a page in a space, selected, with no dedup and no rules (arcSkipRoute), and wait for it."""
    chrome(
        f"arcSpaces.switchTo({json.dumps(space_id(space))});"
        f" const t = gBrowser.addTrustedTab({json.dumps(url)}, {{arcSkipRoute: true}});"
        " gBrowser.selectedTab = t; return 1"
    )
    wait_loaded(url, f"{url} loads in {space}")


def select(url: str) -> None:
    chrome(
        f"const t = {ALL_TABS}.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)});"
        " arcSpaces.switchTo(arcSpaces.spaceOf(t)); gBrowser.selectedTab = t; return 1"
    )


def reset_last() -> None:
    chrome("arcTabDedup.last = null; return 1")


def wait_last(how: str) -> dict:
    js = f"return arcTabDedup.last?.how === {json.dumps(how)} ? arcTabDedup.last : 0"
    return wait_for(js, f"dedup ({how})")


def external(url: str) -> None:
    chrome(EXTERNAL_JS % json.dumps(url))


def test_keys() -> None:
    cases = {
        "https://Site.Example/a/": "https://site.example/a",
        "https://site.example/a#x": "https://site.example/a",
        "https://site.example/": "https://site.example/",
        "https://site.example": "https://site.example/",
        "https://site.example/a?q=1#top": "https://site.example/a?q=1",
        "http://site.example:8080/a/": "http://site.example:8080/a",
        "https://github.com/Org/Repo/pull/5": "github:org/repo/5",
        "https://github.com/org/repo/pull/5/files?w=1#diff-1": "github:org/repo/5",
        "https://github.com/org/repo/issues/5/": "github:org/repo/5",
        "https://www.github.com/org/repo/pull/5/commits": "github:org/repo/5",
        "https://github.com/org/repo/pull/55": "github:org/repo/55",
        "https://github.com/org/repo/pulls": "https://github.com/org/repo/pulls",
        "https://github.example/org/repo/pull/7/checks": "github:org/repo/7",
        "https://gitlab.example/org/repo/pull/5": "https://gitlab.example/org/repo/pull/5",
        "about:newtab": None,
        "file:///tmp/a.html": None,
    }
    got = chrome(f"return {json.dumps(list(cases))}.map((u) => arcTabDedup.keyOf(u))")
    for (url, want), have in zip(cases.items(), got, strict=True):
        check(have == want, f"key {url} -> {have}")


def test_external(srv: Server, home: str, work: str) -> None:
    page = srv.url("site.example", "/page")
    open_in("Home", page)
    inner = selected()["inner"]
    open_in("Home", srv.url("other.example", "/x"))
    n = tab_count()

    reset_last()
    external(srv.url("site.example", "/page/"))
    last = wait_last("external")
    st = selected()
    check(st["url"] == page and tab_count() == n, f"external, trailing slash: the open tab, no new tab: {st}")
    check(last["loaded"] is None, f"external, same page: no load: {last}")

    reset_last()
    external(f"{page}#comment-3")
    wait_last("external")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(page + '#comment-3')} ? 1 : 0",
        "the tab goes to the fragment",
    )
    st = selected()
    check(
        tab_count() == n and st["inner"] == inner,
        f"external with #fragment: same tab, same document (no reload): {st} inner before {inner}",
    )

    # The tab is in Home, the window shows Work: only Work counts, so a new tab opens in Work.
    open_in("Work", srv.url("other.example", "/in-work"))
    n = tab_count()
    reset_last()
    external(page)
    wait_for(f"return {ALL_TABS}.length === {n + 1} ? 1 : 0", "a new tab in Work")
    wait_loaded(page, "the new tab loads")
    st = selected()
    check(
        st["active"] == work and st["space"] == work and st["url"] == page and count(page) == 2,
        f"external, the page is open only in Home: a new tab in Work, the window stays in Work: {st}",
    )
    check(chrome("return arcTabDedup.last") is None, "external, page in another space: no dedup")

    # A rule sends the link to Work: dedup looks in Work, also when the window shows Home.
    kept = srv.url("work.example", "/kept")
    open_in("Work", kept)
    open_in("Home", srv.url("other.example", "/h2"))
    n = tab_count()
    reset_last()
    external(kept)
    wait_last("external")
    st = selected()
    check(
        st["url"] == kept and st["active"] == work and tab_count() == n and count(kept) == 1,
        f"external, a rule sends it to Work: the open Work tab is selected, no new tab: {st}",
    )
    # The rule page is open only in Home: the Home tab does not count, the rule opens a new tab in Work.
    in_home = srv.url("work.example", "/in-home")
    open_in("Home", in_home)
    n = tab_count()
    reset_last()
    external(in_home)
    wait_for(f"return {ALL_TABS}.length === {n + 1} ? 1 : 0", "a new tab in Work")
    wait_selected(in_home, "the new tab loads")
    st = selected()
    check(
        st["space"] == work and st["active"] == work and count(in_home) == 2,
        f"external, the rule page is open only in Home: a new tab in Work: {st}",
    )
    check(chrome("return arcTabDedup.last") is None, "external, rule page only in Home: no dedup")
    # No open tab: the rule still applies.
    fresh = srv.url("work.example", "/fresh")
    external(fresh)
    wait_loaded(fresh, "the new work.example tab loads")
    st = selected()
    check(
        st["url"] == fresh and st["space"] == work,
        f"external, no open tab: the rule opens it in Work {st}",
    )

    # GitHub: a sub-page of an open pull request.
    pr = srv.url("github.example", "/org/repo/pull/5")
    files = srv.url("github.example", "/org/repo/pull/5/files")
    open_in("Home", pr)
    open_in("Home", srv.url("other.example", "/y"))
    n = tab_count()
    reset_last()
    external(files)
    wait_last("external")
    wait_loaded(files, "the PR tab loads /files")
    st = selected()
    check(
        st["url"] == files and tab_count() == n and count(srv.url("github.example", "/org/repo/pull/5")) == 1,
        f"external, GitHub /files: the PR tab loads it, one PR tab: {st}",
    )
    reset_last()
    external(srv.url("github.example", "/org/repo/issues/5"))
    wait_last("external")
    wait_loaded(srv.url("github.example", "/org/repo/issues/5"), "the PR tab loads /issues/5")
    check(tab_count() == n, "external, GitHub /issues/5 of PR 5: the same tab")
    reset_last()
    other_pr = srv.url("github.example", "/org/repo/pull/6")
    external(other_pr)
    wait_loaded(other_pr, "PR 6 opens")
    check(tab_count() == n + 1, "external, another PR: a new tab")


TWO_WINDOWS_JS = """
const [url] = %s;
const main = window;
const other = OpenBrowserWindow();
await new Promise((res) => other.addEventListener("load", res, { once: true }));
for (let i = 0; i < 100 && !other.arcTabDedup; i++) await new Promise((res) => setTimeout(res, 50));
const t = other.gBrowser.addTrustedTab(url, { arcSkipRoute: true });
other.gBrowser.selectedTab = other.gBrowser.tabs[0];
for (let i = 0; i < 100 && t.linkedBrowser.currentURI.spec !== url; i++) {
  await new Promise((res) => setTimeout(res, 50));
}
main.focus();
await new Promise((res) => setTimeout(res, 300));
const before = main.gBrowser.tabs.length;
const cmd = Cu.createCommandLine(["-url", url + "#w2"], null, Ci.nsICommandLine.STATE_REMOTE_EXPLICIT);
Cc["@mozilla.org/browser/final-clh;1"].getService(Ci.nsICommandLineHandler).handle(cmd);
for (let i = 0; i < 100 && !(main.arcTabDedup.last || other.arcTabDedup.last); i++) {
  await new Promise((res) => setTimeout(res, 50));
}
const out = {
  mainTabs: main.gBrowser.tabs.length - before,
  otherSelected: other.gBrowser.selectedTab === t,
  how: main.arcTabDedup.last?.how ?? null,
};
other.close();
return JSON.stringify(out);
"""


def test_two_windows(srv: Server) -> None:
    url = srv.url("site.example", "/window2")
    reset_last()
    res = chrome_json(async_js(TWO_WINDOWS_JS % json.dumps([url])))
    check(
        res["mainTabs"] == 0 and res["otherSelected"] and res["how"] == "external",
        f"external, the tab is in another window: that window selects it, no new tab here: {res}",
    )


def test_essentials(srv: Server) -> None:
    url = srv.url("site.example", "/essential")
    open_in("Home", url)
    chrome(
        f"const t = {ALL_TABS}.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)});"
        " gBrowser.pinTab(t); return 1"
    )
    open_in("Home", srv.url("other.example", "/e"))
    n = tab_count()
    reset_last()
    external(url)
    wait_for(f"return {ALL_TABS}.length === {n + 1} ? 1 : 0", "a new tab")
    wait_selected(url, "the new tab loads")
    check(
        not chrome("return gBrowser.selectedTab.pinned") and chrome("return arcTabDedup.last") is None,
        "external, the page is an Essential: Essentials never count, a new tab",
    )


def test_links(srv: Server, home: str) -> None:
    target = srv.url("site.example", "/target")
    open_in("Home", target)
    page = srv.url("other.example", f"/links?blank={target}&same={target}")
    open_in("Home", page)
    n = tab_count()

    # Cmd+click: Firefox opens the link in a new tab (openLinkIn "tab" -> gBrowser.addTab).
    # browser.tabs.loadInBackground is true by default, so this is a background open: nothing is selected.
    reset_last()
    click_link("#same", "meta")
    last = wait_last("addTab")
    check(
        tab_count() == n and selected()["url"] == page and not last["foreground"],
        f"Cmd+click (background): no new tab, the page stays selected: {last}",
    )
    # Cmd+Shift+click: a foreground new tab -> the open tab is selected.
    reset_last()
    click_link("#same", "meta", "shift")
    wait_last("addTab")
    st = selected()
    check(tab_count() == n and st["url"] == target, f"Cmd+Shift+click: the open tab is selected: {st}")

    # target=_blank: Firefox makes an empty tab, the first load gives the URL. That tab closes.
    select(page)
    reset_last()
    click_link("#blank")
    wait_last("firstLoad")
    wait_for(f"return {ALL_TABS}.length === {n} ? 1 : 0", "the target=_blank tab closes")
    st = selected()
    check(st["url"] == target, f"target=_blank: the open tab is selected: {st}")

    # A plain click navigates the tab with the page: no dedup (two tabs with the URL now).
    select(page)
    reset_last()
    click_link("#same")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(target)} ? 1 : 0",
        "the plain click navigates the tab",
    )
    wait_loaded(target, "the navigation ends")
    check(
        count(target) == 2 and chrome("return arcTabDedup.last") is None,
        "plain click (same tab): no dedup, the tab navigates",
    )


def test_typed(srv: Server, work: str) -> None:
    url = srv.url("site.example", "/typed")
    open_in("Home", url)
    open_in("Home", srv.url("other.example", "/z"))
    n = tab_count()

    # The Cmd+T box with a typed URL (real keys).
    reset_last()
    ff("steps", "key Cmd+T", f"type {url}/", "key Enter")
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)} ? 1 : 0", "Cmd+T")
    check(tab_count() == n and count(url) == 1, f"Cmd+T + typed URL: one tab ({tab_count()})")

    # The Cmd+T box in Work: the URL is open only in Home, so a new tab opens in Work.
    open_in("Work", srv.url("other.example", "/z2"))
    n = tab_count()
    reset_last()
    ff("steps", "key Cmd+T", f"type {url}", "key Enter")
    wait_for(f"return {ALL_TABS}.length === {n + 1} ? 1 : 0", "Cmd+T in Work: a new tab")
    wait_selected(url, "the new tab loads")
    st = selected()
    check(
        st["space"] == work and st["active"] == work and chrome("return arcTabDedup.last") is None,
        f"Cmd+T in Work, the URL is open only in Home: a new tab in Work: {st}",
    )
    open_in("Home", srv.url("other.example", "/z3"))
    n = tab_count()

    # A URL typed in an empty tab (about:newtab): the empty tab closes.
    chrome("gBrowser.selectedTab = gBrowser.addTrustedTab('about:newtab', {arcSkipRoute: true}); return 1")
    wait_for("return gBrowser.selectedBrowser.currentURI.spec === 'about:newtab' ? 1 : 0", "an empty tab")
    reset_last()
    chrome(
        f"gBrowser.selectedBrowser.fixupAndLoadURIString({json.dumps(url + '#typed')},"
        " {triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()}); return 1"
    )
    wait_last("firstLoad")
    wait_for(f"return {ALL_TABS}.length === {n} ? 1 : 0", "the empty tab closes")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url + '#typed')} ? 1 : 0",
        "a URL typed in an empty tab: the open tab is selected and goes to the fragment",
    )


def test_rule_navigation(srv: Server, home: str, work: str) -> None:
    dest = srv.url("work.example", "/dest")
    open_in("Work", dest)
    page = srv.url("other.example", f"/nav?same={dest}")
    open_in("Home", page)
    n = tab_count()
    reset_last()
    click_link("#same")
    wait_last("rule")
    st = selected()
    check(
        st["url"] == dest and st["active"] == work and tab_count() == n and count(dest) == 1,
        f"rule navigation (Home -> Work): the open Work tab is selected, no new tab: {st}",
    )
    src = chrome(
        f"return {ALL_TABS}.find((t) => t.linkedBrowser.currentURI.spec === {json.dumps(page)}) ? 1 : 0"
    )
    check(src == 1, "the page in Home keeps its URL")


def test_pref_off(srv: Server) -> None:
    url = srv.url("site.example", "/off")
    open_in("Home", url)
    chrome('Services.prefs.setBoolPref("arc.tabs.dedupe", false); return 1')
    try:
        reset_last()
        external(url)
        same = f"{ALL_TABS}.filter((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)})"
        wait_for(f"return {same}.length === 2 ? 1 : 0", "pref off: a second tab")
        check(chrome("return arcTabDedup.last") is None, "pref off: no dedup")
    finally:
        chrome('Services.prefs.clearUserPref("arc.tabs.dedupe"); return 1')


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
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
            ' Services.prefs.setStringPref("arc.tabs.dedupe.testGithubHost", "github.example");'
            " return 1"
        )
        wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-tab-dedup.uc.js" in loaded, f"loader: {loaded}")
        check(chrome("return Services.prefs.getBoolPref('arc.tabs.dedupe', true)"), "pref default: on")
        chrome(
            'const w = arcSpaces.createSpace({name: "Work", icon: "💼", color: "blue"}).id;'
            ' const c = arcSpaceContainers.newContainer(w, "work");'
            " arcSpaceContainers.setContainer(w, c, {reopenTabs: false});"
            " arcSpaceRules.addRule(w, 'host', 'work.example');"
            " return 1"
        )
        home, work = space_id("Home"), space_id("Work")
        test_keys()
        test_external(srv, home, work)
        test_two_windows(srv)
        test_essentials(srv)
        test_links(srv, home)
        test_typed(srv, work)
        test_rule_navigation(srv, home, work)
        test_pref_off(srv)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
