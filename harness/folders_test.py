#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of Folders and Live Folders (chrome/arc/arc-folders.uc.js, arc-live-folders.sys.mjs).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
GitHub is a local mock (harness/github_mock.py). The test never calls the real github.com.
Checks:

- "New Folder…" in the space menu makes an empty folder in that space (a Firefox tab group with a hidden
  keeper tab),
- "Move to Folder" in the tab context menu: a new folder with the tab, an existing folder,
  "Remove from Folder",
- a click on the folder row collapses and expands it; the folder row looks like an Arc folder (icon, name),
- a right-click on the folder row (real mouse events) opens the folder menu, not the Firefox group editor,
- rename, icon, "Move Folder to Space", "Remove Folder (Keep Tabs)", "Delete Folder and Tabs…",
- spaces: a folder of another space is hidden with its tabs; the drag and drop targets skip it;
  a tab that joins a folder (the Firefox drop path) joins its space; "Move to Space" takes a tab out of
  its folder,
- live folder "GitHub Pull Requests" (space menu): logged out -> warning and "Log in to GitHub";
  logged in -> tabs
  for the open pull requests; a refresh removes closed ones and adds new ones; a closed tab stays dismissed;
  the filters change the searches; the refresh interval; an error answer keeps the tabs; "Make Live Folder",
- subfolders: "New Subfolder…", indent and order; a collapsed parent hides its subfolders; expand restores
  them; "Move Folder to Folder"; a moved parent takes its subfolders; space switch; delete of a parent asks,
- restart with session restore: folders, their spaces, tabs, collapsed state, icons, live folders and
  subfolders stay.

Screenshots: shots/folders/.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import ff as ffcli
import space_menu

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "folders"
APP = ffcli.test_app()


def ff(*args: str) -> str:
    return ffcli.run(*args)


def chrome(js: str):
    return json.loads(ff("eval-chrome", js))


def chrome_async(body: str):
    return json.loads(chrome(f"return (async () => {{ {body} }})().then((v) => JSON.stringify(v ?? null));"))


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


class Mock:
    def __init__(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            ["uv", "run", "-q", str(ROOT / "harness" / "github_mock.py"), str(self.port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(100):
            try:
                urllib.request.urlopen(self.base + "/__log", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit("FAIL: the GitHub mock did not start")

    def state(self, pulls: dict, status: int = 200) -> None:
        req = urllib.request.Request(
            self.base + "/__state",
            data=json.dumps({"pulls": pulls, "status": status}).encode(),
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()

    def log(self) -> list[dict]:
        return json.loads(urllib.request.urlopen(self.base + "/__log", timeout=5).read())

    def stop(self) -> None:
        os.killpg(self.proc.pid, signal.SIGTERM)
        self.proc.wait(5)


STATE_JS = """
const names = Object.fromEntries(arcSpaces.spaces().map((s) => [s.id, s.name]));
const rect = (el) => {
  const r = el?.getBoundingClientRect();
  return r ? [Math.round(r.height), Math.round(r.width)] : null;
};
return JSON.stringify({
  active: names[arcSpaces.active()],
  folders: arcFolders.folders().map((f) => {
    const g = arcFolders.getGroup(f.id);
    return {
      name: f.name,
      space: names[f.space],
      collapsed: f.collapsed,
      hidden: f.hidden,
      parent: f.parent ? arcFolders.getGroup(f.parent).label : null,
      depth: f.depth,
      rowHidden: f.rowHidden,
      rowX: Math.round(g.querySelector(".arc-folder-icon")?.getBoundingClientRect().x ?? -1),
      icon: f.icon,
      live: f.live ? { status: f.live.status, options: f.live.options, interval: f.live.interval,
                       dismissed: f.live.dismissed } : null,
      tabs: f.tabs.map((t) => t.linkedBrowser.currentURI.spec),
      items: f.tabs.map((t) => SessionStore.getCustomTabValue(t, "arcLiveItem") || null),
      tabsHidden: f.tabs.map((t) => t.hidden),
      tabsShown: f.tabs.map((t) => (rect(t)?.[0] ?? 0) > 0),
      tabSpaces: f.tabs.map((t) => names[arcSpaces.spaceOf(t)]),
      keepers: g.tabs.filter(arcFolders.isKeeper).map((t) => [t.hidden, names[arcSpaces.spaceOf(t)]]),
      row: rect(g.querySelector(".tab-group-label-container")),
      warning: !g.querySelector(".arc-folder-warning")?.hidden,
      iconText: g.querySelector(".arc-folder-icon")?.textContent ?? null,
      iconImage: getComputedStyle(g.querySelector(".arc-folder-icon")).backgroundImage !== "none"
        || getComputedStyle(g.querySelector(".arc-folder-icon")).maskImage !== "none",
    };
  }),
  loose: gBrowser.tabs.filter((t) => !t.group && !t.pinned && !arcFolders.isKeeper(t))
    .map((t) => [t.linkedBrowser.currentURI.spec, names[arcSpaces.spaceOf(t)], t.hidden]),
  order: arcFolders.folders().map((f) => f.name),
  strayKeepers: gBrowser.tabs.filter((t) => arcFolders.isKeeper(t) && !t.group).length,
});
"""


def state() -> dict:
    return json.loads(chrome(STATE_JS))


def folder(st: dict, name: str) -> dict:
    found = [f for f in st["folders"] if f["name"] == name]
    if len(found) != 1:
        raise SystemExit(f"FAIL: folder {name!r}: {st['folders']}")
    return found[0]


def group_js(name: str) -> str:
    return f"arcFolders.getGroup(arcFolders.folders().find((f) => f.name === {json.dumps(name)}).id)"


# Opens the tab context menu for a tab, runs an item, closes the menu.
TAB_MENU_JS = """
const [url, itemSelector, answer] = %s;
const tab = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === url);
arcFolders.prompt = () => answer;
// Without a trigger node, Firefox takes the selected tab as the context tab.
gBrowser.selectedTab = tab;
const menu = document.getElementById("tabContextMenu");
TabContextMenu.contextTab = tab;
return new Promise((r) => {
  menu.addEventListener("popupshown", () => {
    const popup = document.querySelector("#arc-move-to-folder menupopup");
    popup.openPopup();
    const items = [...popup.children].filter((c) => c.localName === "menuitem" && !c.hidden)
      .map((c) => [c.label, c.disabled]);
    const item = popup.querySelector(itemSelector);
    const res = { menu: !document.getElementById("arc-move-to-folder").hidden, items,
                  after: document.getElementById("arc-move-to-folder").previousElementSibling?.id };
    item?.doCommand();
    popup.hidePopup();
    menu.hidePopup();
    setTimeout(() => r(JSON.stringify(res)), 300);
  }, { once: true });
  menu.openPopup(tab, "after_start");
});
"""


def tab_menu(url: str, selector: str, answer: str | None = None) -> dict:
    return json.loads(chrome(TAB_MENU_JS % json.dumps([url, selector, answer])))


# A right-click on the folder row with real mouse events. Returns which menu opened.
FOLDER_MENU_JS = """
const [name] = %s;
const group = arcFolders.getGroup(arcFolders.folders().find((f) => f.name === name).id);
const target = group.labelElement;
// A long tab list scrolls. The click must hit the row.
target.scrollIntoView({ block: "center" });
await new Promise((res) => setTimeout(res, 200));
const r = target.getBoundingClientRect();
const x = r.x + r.width / 2, y = r.y + r.height / 2;
const menu = document.getElementById("arc-folder-menu");
const editor = document.getElementById("tab-group-editor");
const shown = new Promise((res) => {
  menu.addEventListener("popupshown", () => res(true), { once: true });
  setTimeout(() => res(false), 1500);
});
const send = (type) =>
  window.synthesizeMouseEvent(type, x, y, { button: 2 }, { isDOMEventSynthesized: false });
send("mousedown"); send("contextmenu"); send("mouseup");
const opened = await shown;
await new Promise((res) => setTimeout(res, 300));
return JSON.stringify({
  opened,
  editor: editor?.state ?? "none",
  group: menu.state === "open",
  items: [...menu.children].filter((c) => !c.hidden && c.getAttribute("label"))
    .map((c) => c.getAttribute("label")),
});
"""


def open_folder_menu(name: str) -> dict:
    return json.loads(chrome("return (async () => {" + FOLDER_MENU_JS % json.dumps([name]) + "})()"))


def menu_command(
    item_id: str, answer: str | None = None, confirm: bool = True, subfolders: str | None = None
) -> None:
    chrome(
        f"arcFolders.prompt = () => {json.dumps(answer)}; arcFolders.confirm = () => {json.dumps(confirm)};"
        f" arcFolders.askSubfolders = () => {json.dumps(subfolders)};"
        f" document.getElementById({json.dumps(item_id)}).doCommand();"
        ' document.getElementById("arc-folder-menu").hidePopup(); return 1'
    )
    ff("sleep", "0.3")


# A click on a folder row. A popup that still closes takes the mousedown (rollup), so wait until all popups
# are closed first. Then wait until the folder changes its collapsed state.
CLICK_ROW_JS = """
const g = %s;
const until = async (fn, ms) => {
  for (const end = Date.now() + ms; Date.now() < end; ) {
    if (fn()) return true;
    await new Promise((res) => setTimeout(res, 50));
  }
  return fn();
};
const popupOpen = () => [...document.querySelectorAll("menupopup, panel")].some((p) => p.state !== "closed");
await until(() => !popupOpen(), 3000);
g.labelElement.scrollIntoView({ block: "center" });
const r = g.labelElement.getBoundingClientRect();
const x = r.x + r.width / 2, y = r.y + r.height / 2;
const before = g.collapsed;
for (const t of ["mousedown", "mouseup"])
  window.synthesizeMouseEvent(t, x, y, { button: 0 }, { isDOMEventSynthesized: false });
return await until(() => g.collapsed !== before, 3000);
"""


def click_row(name: str) -> None:
    changed = chrome("return (async () => {" + CLICK_ROW_JS % group_js(name) + "})()")
    check(changed, f"a click on the {name} row changes its collapsed state")
    ff("sleep", "0.2")


def open_tab(url: str) -> None:
    chrome(f"gBrowser.selectedTab = gBrowser.addTrustedTab({json.dumps(url)}); return 1")
    ff("sleep", "0.5")


def test_folders() -> None:
    open_tab("https://example.com/one")
    open_tab("https://example.com/two")
    open_tab("https://example.com/three")

    # "New Folder…" in the space menu: an empty folder.
    res = space_menu.open_menu(chrome, "#arc-spaces-icons .arc-space-button:nth-child(1)", "right")
    check(
        res["opened"] and "New Folder…" in res["items"] and "New Live Folder" in res["items"],
        f"space menu has New Folder… and New Live Folder: {res['items']}",
    )
    chrome(
        'arcFolders.prompt = () => "Ideas"; document.getElementById("arc-space-menu-new-folder").doCommand();'
        ' document.getElementById("arc-space-menu").hidePopup(); return 1'
    )
    ff("sleep", "0.3")
    st = state()
    ideas = folder(st, "Ideas")
    check(ideas["space"] == "Home" and ideas["tabs"] == [], f"New Folder…: an empty folder in Home: {ideas}")
    check(ideas["keepers"] == [[True, "Home"]], f"one hidden keeper tab in Home: {ideas['keepers']}")
    check(ideas["row"] and ideas["row"][0] >= 28, f"the folder row is visible: {ideas['row']}")
    check(ideas["iconText"] == "" and ideas["iconImage"], "the folder row has the folder icon")

    # Tab context menu: a new folder with the tab, then an existing folder, then out again.
    res = tab_menu("https://example.com/one", "#arc-move-to-folder-new", "Work stuff")
    check(
        res["menu"] and res["after"] == "arc-move-to-space",
        f"tab menu has Move to Folder after Move to Space: {res}",
    )
    check(["Ideas", False] in res["items"], f"Move to Folder lists the folders of the space: {res['items']}")
    res = tab_menu("https://example.com/two", '[label="Work stuff"]')
    st = state()
    work = folder(st, "Work stuff")
    check(
        work["tabs"] == ["https://example.com/one", "https://example.com/two"],
        f"Move to Folder: a new folder with the tab, then a tab into it: {work['tabs']}",
    )
    check(all(work["tabsShown"]), "the tabs of an open folder show")
    tab_menu("https://example.com/three", '[label="Ideas"]')
    res = tab_menu("https://example.com/three", "#arc-move-to-folder-remove")
    st = state()
    check(folder(st, "Ideas")["tabs"] == [], "Remove from Folder: the folder is empty again")
    check(folder(st, "Ideas")["keepers"] == [[True, "Home"]], "the empty folder still exists (keeper)")
    check(
        ["https://example.com/three", "Home", False] in st["loose"],
        f"the tab is out of the folder: {st['loose']}",
    )
    ff("shot", str(SHOTS / "folders.png"))

    # Collapse and expand with a click on the row.
    click_row("Work stuff")
    work = folder(state(), "Work stuff")
    check(work["collapsed"] and work["tabsShown"] == [False, False], f"a click collapses the folder: {work}")
    ff("shot", str(SHOTS / "collapsed.png"))
    click_row("Work stuff")
    work = folder(state(), "Work stuff")
    check(not work["collapsed"] and all(work["tabsShown"]), "a second click expands it")

    # The folder menu with a real right-click.
    res = open_folder_menu("Work stuff")
    check(
        res["opened"] and res["editor"] != "open",
        f"right-click opens the folder menu, not the group editor: {res}",
    )
    check(
        res["items"][:3] == ["Rename…", "Change Icon…", "Collapse"]
        and "Make Live Folder" in res["items"]
        and "Refresh Now" not in res["items"],
        f"folder menu items: {res['items']}",
    )
    menu_command("arc-folder-menu-rename", "Work")
    open_folder_menu("Work")
    menu_command("arc-folder-menu-icon", "💼 extra")
    st = state()
    work = folder(st, "Work")
    check(
        work["icon"] == "💼" and work["iconText"] == "💼",
        f"rename and icon (first emoji only): {work['icon']}",
    )


def test_spaces() -> None:
    chrome('arcSpaces.createSpace({name: "Side", icon: "🎨", color: "purple"}); return 1')
    side = chrome('return arcSpaces.spaces().find((s) => s.name === "Side").id')
    # A folder in Side.
    chrome(f"arcSpaces.switchTo({json.dumps(side)}); return 1")
    ff("sleep", "0.3")
    open_tab("https://example.org/side")
    tab_menu("https://example.org/side", "#arc-move-to-folder-new", "Side folder")
    st = state()
    check(st["active"] == "Side", "Side is active")
    check(folder(st, "Side folder")["space"] == "Side", "a folder made in Side belongs to Side")
    for name in ("Work", "Ideas"):
        f = folder(st, name)
        check(
            f["hidden"] and f["row"][0] == 0 and all(f["tabsHidden"]) and not any(f["tabsShown"]),
            f"{name} (Home) is hidden in Side with its tabs: {f}",
        )
    check(not folder(st, "Side folder")["hidden"], "the folder of Side shows")
    dnd = chrome(
        "const els = gBrowser.tabContainer.dragAndDropElements;"
        " return JSON.stringify({ hiddenLabels: els.filter((e) => e.classList?.contains('tab-group-label')"
        " && e.group.hasAttribute('arc-other-space')).length,"
        " labels: els.filter((e) => e.classList?.contains('tab-group-label')).map((e) => e.group.label),"
        " indexes: els.map((e) => e.elementIndex) })"
    )
    dnd = json.loads(dnd)
    check(
        dnd["hiddenLabels"] == 0
        and dnd["labels"] == ["Side folder"]
        and dnd["indexes"] == list(range(len(dnd["indexes"]))),
        f"drag and drop targets: only folders of this space, indexes in order: {dnd}",
    )
    ff("shot", str(SHOTS / "other-space.png"))

    # A Home tab that joins the Side folder (Firefox drop path: group.addTabs) joins Side.
    chrome(
        "const t = gBrowser.tabs.find((x) => x.linkedBrowser.currentURI.spec === 'https://example.com/three');"
        f" {group_js('Side folder')}.addTabs([t]); return 1"
    )
    ff("sleep", "0.5")
    st = state()
    side_f = folder(st, "Side folder")
    check(
        "https://example.com/three" in side_f["tabs"] and set(side_f["tabSpaces"]) == {"Side"},
        f"a tab that joins a folder joins its space: {side_f}",
    )
    # "Move to Space" takes a tab out of its folder.
    chrome(
        "const t = gBrowser.tabs.find((x) => x.linkedBrowser.currentURI.spec === 'https://example.com/three');"
        " arcSpaces.moveTab(t, arcSpaces.spaces()[0].id); return 1"
    )
    ff("sleep", "0.3")
    st = state()
    check(
        "https://example.com/three" not in folder(st, "Side folder")["tabs"]
        and ["https://example.com/three", "Home", True] in st["loose"],
        f"Move to Space takes the tab out of the folder: {st['loose']}",
    )

    # "Move Folder to Space": Ideas goes from Home to Side.
    chrome("arcSpaces.switchToIndex(0); return 1")
    ff("sleep", "0.3")
    open_folder_menu("Ideas")
    menu_command(f"arc-folder-menu-move-space-{side}")
    st = state()
    ideas = folder(st, "Ideas")
    check(ideas["space"] == "Side" and ideas["hidden"], f"Move Folder to Space: Ideas is in Side: {ideas}")
    check(ideas["keepers"] == [[True, "Side"]], "the keeper moved too")


def test_live(mock: Mock) -> None:
    mock.state(
        {
            "author:@me": [{"repo": "acme/api", "number": 12, "title": "Fix login"}],
            "review-requested:@me": [
                {"repo": "acme/web", "number": 7, "title": "New header"},
                {"repo": "acme/api", "number": 12, "title": "Fix login"},
            ],
            "assignee:@me": [{"repo": "acme/cli", "number": 3, "title": "Add --json"}],
        }
    )
    chrome(
        f'Services.prefs.setStringPref("arc.livefolders.github.testBase", {json.dumps(mock.base)}); return 1'
    )
    # Logged out: no github session cookie.
    chrome('document.getElementById("arc-space-menu-new-live-github").doCommand(); return 1')
    pr = "Pull Requests"
    for _ in range(50):
        live = folder(state(), pr)["live"]
        if live["status"]:
            break
        ff("sleep", "0.2")
    st = state()
    f = folder(st, pr)
    check(
        f["live"]["status"] == "logged-out" and f["tabs"] == [] and f["warning"],
        f"logged out: warning on the folder, no tabs: {f}",
    )
    check(f["iconImage"] and f["space"] == "Home", "the live folder has the GitHub icon and is in Home")
    ff("shot", str(SHOTS / "live-logged-out.png"))
    res = open_folder_menu(pr)
    check("Log in to GitHub" in res["items"], f"the folder menu has Log in to GitHub: {res['items']}")
    menu_command("arc-folder-menu-login")
    login = chrome("return gBrowser.selectedTab.linkedBrowser.currentURI.spec")
    check(login == mock.base + "/login", f"Log in to GitHub opens the login page: {login}")
    chrome("gBrowser.removeTab(gBrowser.selectedTab); return 1")
    log = mock.log()
    check(all(not e["cookie"] for e in log), "no cookie was sent while logged out")

    # The user logs in (the github.com session cookie).
    chrome(
        "Services.cookies.add('127.0.0.1', '/', 'user_session', 'ok', false, true, true,"
        " Date.now() + 3600000,"
        " {}, Ci.nsICookie.SAMESITE_LAX, Ci.nsICookie.SCHEME_HTTP); return 1"
    )
    open_folder_menu(pr)
    menu_command("arc-folder-menu-refresh")
    ff("sleep", "1")
    f = folder(state(), pr)
    check(
        f["live"]["status"] == "ok"
        and not f["warning"]
        and f["items"] == ["acme/api#12", "acme/web#7", "acme/cli#3"]
        and f["tabs"]
        == [mock.base + "/acme/api/pull/12", mock.base + "/acme/web/pull/7", mock.base + "/acme/cli/pull/3"],
        f"logged in: one tab per open pull request, no duplicates: {f}",
    )
    queries = [e["q"] for e in mock.log() if e["path"] == "/pulls" and e["cookie"]]
    check(
        any("author:@me" in q for q in queries)
        and any("review-requested:@me" in q for q in queries)
        and any("assignee:@me" in q for q in queries)
        and all("is:open" in q and "is:pr" in q for q in queries),
        f"searches for open pull requests, three filters: {queries}",
    )
    paths = {e["path"] for e in mock.log()}
    check(
        paths <= {"/pulls", "/login", "/favicon.ico"}, f"requests only to /pulls (and the login tab): {paths}"
    )
    ff("shot", str(SHOTS / "live-folder.png"))

    # #12 closes, #20 opens. The user closes #3 (dismiss).
    chrome(
        f"const t = {group_js(pr)}.tabs.find("
        "(x) => SessionStore.getCustomTabValue(x, 'arcLiveItem') === 'acme/cli#3');"
        " gBrowser.removeTab(t); return 1"
    )
    mock.state(
        {
            "author:@me": [{"repo": "acme/api", "number": 20, "title": "Retry on 502"}],
            "review-requested:@me": [{"repo": "acme/web", "number": 7, "title": "New header"}],
            "assignee:@me": [{"repo": "acme/cli", "number": 3, "title": "Add --json"}],
        }
    )
    chrome_async(f"return await arcFolders.refresh({group_js(pr)}.id);")
    f = folder(state(), pr)
    check(
        f["items"] == ["acme/web#7", "acme/api#20"],
        f"refresh: closed #12 removed, new #20 added, dismissed #3 not added again: {f['items']}",
    )
    check(f["live"]["dismissed"] == ["acme/cli#3"], f"#3 is dismissed: {f['live']['dismissed']}")

    # Filters: only "Created by Me".
    before = len(mock.log())
    open_folder_menu(pr)
    menu_command("arc-folder-menu-show-reviewRequested")
    open_folder_menu(pr)
    menu_command("arc-folder-menu-show-assigned")
    ff("sleep", "0.5")
    chrome_async(f"return await arcFolders.refresh({group_js(pr)}.id);")
    f = folder(state(), pr)
    check(
        f["live"]["options"] == {"authored": True, "reviewRequested": False, "assigned": False}
        and f["items"] == ["acme/api#20"],
        f"filters: only Created by Me: {f['live']['options']}, {f['items']}",
    )
    last = [e["q"] for e in mock.log()[before:]][-1]
    check("author:@me" in last, f"the last search is author:@me: {last}")

    # Interval: 5 minutes. A due folder refreshes on the timer tick, a fresh one does not.
    open_folder_menu(pr)
    menu_command("arc-folder-menu-interval-5")
    n = len(mock.log())
    chrome_async("return await arcFolders.tick(Date.now() + 60 * 1000);")
    check(len(mock.log()) == n, "tick: not due after 1 minute")
    chrome_async("return await arcFolders.tick(Date.now() + 5 * 60 * 1000 + 1000);")
    check(len(mock.log()) == n + 1, "tick: due after 5 minutes, one search")
    check(folder(state(), pr)["live"]["interval"] == 5, "interval is 5 minutes")

    # A server error keeps the tabs and shows the warning.
    mock.state({}, status=500)
    chrome_async(f"return await arcFolders.refresh({group_js(pr)}.id);")
    f = folder(state(), pr)
    check(
        f["live"]["status"] == "error" and f["warning"] and f["items"] == ["acme/api#20"],
        f"error answer: tabs stay, warning: {f['live']['status']}",
    )
    mock.state({"author:@me": [{"repo": "acme/api", "number": 20, "title": "Retry on 502"}]})
    chrome_async(f"return await arcFolders.refresh({group_js(pr)}.id);")
    f = folder(state(), pr)
    check(
        not f["warning"] and f["items"] == ["acme/api#20"],
        f"the warning goes after a good refresh: {f['items']}",
    )

    # "Make Live Folder" on a normal folder: its pull request tabs become items, closed ones go.
    # A query string keeps the URL unique: the live folder above has a tab for /acme/api/pull/20 too.
    open_tab(mock.base + "/acme/api/pull/20?imported=1")
    open_tab(mock.base + "/acme/old/pull/1")
    tab_menu(mock.base + "/acme/api/pull/20?imported=1", "#arc-move-to-folder-new", "Imported PRs")
    tab_menu(mock.base + "/acme/old/pull/1", '[label="Imported PRs"]')
    open_folder_menu("Imported PRs")
    menu_command("arc-folder-menu-make-live-github")
    ff("sleep", "1.5")
    f = folder(state(), "Imported PRs")
    check(
        f["live"] and f["items"] == ["acme/api#20", "acme/old#1"],
        f"Make Live Folder: PR tabs become items; the selected closed one stays for now: {f['items']}",
    )
    chrome("gBrowser.selectedTab = gBrowser.visibleTabs.find((t) => !t.group); return 1")
    chrome_async(f"return await arcFolders.refresh({group_js('Imported PRs')}.id);")
    f = folder(state(), "Imported PRs")
    check(f["items"] == ["acme/api#20"], f"the next refresh closes it when it is not selected: {f['items']}")
    check(folder(state(), pr)["items"] == ["acme/api#20"], "the other live folder keeps its tab")


def test_delete() -> None:
    open_folder_menu("Imported PRs")
    menu_command("arc-folder-menu-ungroup")
    st = state()
    check(
        not any(f["name"] == "Imported PRs" for f in st["folders"]) and st["strayKeepers"] == 0,
        "Remove Folder (Keep Tabs): the folder goes, no keeper stays",
    )
    check(any("/acme/api/pull/20" in t[0] for t in st["loose"]), "its tab stays")
    open_tab("https://example.com/delete-me")
    tab_menu("https://example.com/delete-me", "#arc-move-to-folder-new", "Trash")
    open_folder_menu("Trash")
    menu_command("arc-folder-menu-delete", confirm=False)
    check(any(f["name"] == "Trash" for f in state()["folders"]), "Delete: Cancel keeps the folder")
    open_folder_menu("Trash")
    menu_command("arc-folder-menu-delete", confirm=True)
    ff("sleep", "0.5")
    st = state()
    check(
        not any(f["name"] == "Trash" for f in st["folders"])
        and not any("delete-me" in t[0] for t in st["loose"])
        and st["strayKeepers"] == 0,
        "Delete Folder and Tabs: the folder and its tab are closed",
    )


def group_id(name: str) -> str:
    return chrome(f"return {group_js(name)}.id")


def new_folder(name: str) -> None:
    chrome(
        f"arcFolders.prompt = () => {json.dumps(name)};"
        ' document.getElementById("arc-space-menu-new-folder").doCommand(); return 1'
    )
    ff("sleep", "0.3")


def new_subfolder(parent: str, name: str) -> None:
    res = open_folder_menu(parent)
    check(
        res["group"] and "New Subfolder…" in res["items"], f"the menu of {parent} has New Subfolder…: {res}"
    )
    menu_command("arc-folder-menu-new-subfolder", name)


# A visible tab in no folder.
LOOSE = "(t) => !t.pinned && !t.hidden && !t.group"


def test_subfolders() -> None:
    chrome("arcSpaces.switchToIndex(0); return 1")
    ff("sleep", "0.3")
    # Three levels: Projects > Sets > Deep, each with a tab.
    new_folder("Projects")
    new_subfolder("Projects", "Sets")
    new_subfolder("Sets", "Deep")
    for url, name in (
        ("https://example.com/projects", "Projects"),
        ("https://example.com/sets", "Sets"),
        ("https://example.com/deep", "Deep"),
    ):
        open_tab(url)
        res = tab_menu(url, f"#arc-move-to-folder-{group_id(name)}")
    labels = [label for label, _ in res["items"]]
    check(
        "Projects" in labels and "\u2003Sets" in labels and "\u2003\u2003Deep" in labels,
        f"Move to Folder shows the subfolders indented: {labels}",
    )
    st = state()
    p, s1, d = folder(st, "Projects"), folder(st, "Sets"), folder(st, "Deep")
    check(
        (p["parent"], s1["parent"], d["parent"]) == (None, "Projects", "Sets")
        and (p["depth"], s1["depth"], d["depth"]) == (0, 1, 2),
        f"New Subfolder…: nested folders: {[(f['name'], f['parent'], f['depth']) for f in (p, s1, d)]}",
    )
    check(
        (p["tabs"], s1["tabs"], d["tabs"])
        == (["https://example.com/projects"], ["https://example.com/sets"], ["https://example.com/deep"]),
        "each folder has its tab",
    )
    i = st["order"].index("Projects")
    check(
        st["order"][i : i + 3] == ["Projects", "Sets", "Deep"],
        f"a subfolder is after its parent: {st['order']}",
    )
    check(
        p["rowX"] < s1["rowX"] < d["rowX"],
        f"subfolder rows are indented: {[p['rowX'], s1['rowX'], d['rowX']]}",
    )
    check(
        all(f["row"][0] >= 28 and not f["rowHidden"] for f in (p, s1, d)) and all(d["tabsShown"]),
        "all rows and tabs show",
    )
    ff("shot", str(SHOTS / "subfolders-open.png"))

    # Collapse the parent: its tabs and all its subfolders hide. Firefox shows the selected tab of a collapsed
    # folder, so another tab is selected first.
    chrome("gBrowser.selectedTab = gBrowser.tabs.find((t) => !t.pinned && !t.hidden && !t.group); return 1")
    click_row("Projects")
    st = state()
    p, s1, d = folder(st, "Projects"), folder(st, "Sets"), folder(st, "Deep")
    check(p["collapsed"] and p["row"][0] >= 28 and not any(p["tabsShown"]), f"Projects collapses: {p}")
    check(
        all(f["rowHidden"] and f["row"][0] == 0 and not any(f["tabsShown"]) for f in (s1, d)),
        f"collapse hides the subfolders and their tabs: {[(f['row'], f['tabsShown']) for f in (s1, d)]}",
    )
    dnd = json.loads(
        chrome(
            "return JSON.stringify(gBrowser.tabContainer.dragAndDropElements"
            ".filter((e) => e.classList?.contains('tab-group-label')).map((e) => e.group.label))"
        )
    )
    check(
        "Sets" not in dnd and "Deep" not in dnd and "Projects" in dnd,
        f"hidden rows are no drop targets: {dnd}",
    )
    ff("shot", str(SHOTS / "subfolders-collapsed.png"))
    # Expand: the subfolders come back as they were (open).
    click_row("Projects")
    st = state()
    check(
        all(
            not folder(st, n)["collapsed"] and not folder(st, n)["rowHidden"]
            for n in ("Projects", "Sets", "Deep")
        )
        and all(folder(st, "Deep")["tabsShown"]),
        "expand restores the open subfolders",
    )
    # A collapsed subfolder stays collapsed after the parent opens again.
    click_row("Sets")
    click_row("Projects")
    click_row("Projects")
    st = state()
    s1, d = folder(st, "Sets"), folder(st, "Deep")
    check(
        s1["collapsed"] and not s1["rowHidden"] and d["rowHidden"],
        f"Sets stays collapsed, Deep stays in it: {s1['collapsed']}, {d['rowHidden']}",
    )
    click_row("Sets")
    check(all(folder(state(), "Deep")["tabsShown"]), "Sets opens, Deep opens again")

    # "Move Folder to Folder", then "Top Level".
    new_folder("Maps")
    res = open_folder_menu("Projects")
    targets = chrome(
        "return [...document.querySelectorAll('#arc-folder-menu-move-folder menupopup menuitem')]"
        ".map((e) => e.label)"
    )
    check(
        "\u2003Sets" not in targets and "\u2003\u2003Deep" not in targets and "Maps" in targets,
        f"Move Folder to Folder: no own subfolders: {targets}",
    )
    chrome('document.getElementById("arc-folder-menu").hidePopup(); return 1')
    open_folder_menu("Maps")
    menu_command(f"arc-folder-menu-move-folder-{group_id('Projects')}")
    st = state()
    i = st["order"].index("Projects")
    check(
        folder(st, "Maps")["parent"] == "Projects"
        and st["order"][i : i + 4] == ["Projects", "Sets", "Deep", "Maps"],
        f"Maps is a subfolder of Projects, after Sets: {st['order']}",
    )
    open_folder_menu("Maps")
    menu_command("arc-folder-menu-move-folder-top")
    check(folder(state(), "Maps")["parent"] is None, "Top Level: Maps is a top-level folder")
    open_folder_menu("Maps")
    menu_command(f"arc-folder-menu-move-folder-{group_id('Projects')}")

    # A drag of the parent (Firefox moves the group): the subfolders follow it.
    chrome(f"gBrowser.moveTabBefore({group_js('Projects')}, gBrowser.tabs.find({LOOSE})); return 1")
    ff("sleep", "0.3")
    st = state()
    i = st["order"].index("Projects")
    check(
        st["order"][i : i + 4] == ["Projects", "Sets", "Deep", "Maps"],
        f"subfolders follow a moved parent: {st['order']}",
    )
    # A drag of a subfolder away from its parent: it goes back.
    chrome(f"gBrowser.moveTabAfter({group_js('Sets')}, gBrowser.tabs.findLast({LOOSE})); return 1")
    ff("sleep", "0.3")
    # The drag changes the order of the siblings, not the parent.
    st = state()
    check(
        st["order"][i : i + 4] == ["Projects", "Maps", "Sets", "Deep"],
        f"a subfolder stays with its parent: {st['order']}",
    )

    # Space switch: the subfolders hide with the space and come back as they were.
    chrome('arcSpaces.switchTo(arcSpaces.spaces().find((s) => s.name === "Side").id); return 1')
    ff("sleep", "0.3")
    st = state()
    check(
        all(
            folder(st, n)["hidden"] and folder(st, n)["row"][0] == 0
            for n in ("Projects", "Sets", "Deep", "Maps")
        ),
        "another space: the folder and its subfolders hide",
    )
    chrome("arcSpaces.switchToIndex(0); return 1")
    ff("sleep", "0.3")
    st = state()
    check(
        all(
            not folder(st, n)["hidden"] and folder(st, n)["row"][0] >= 28
            for n in ("Projects", "Sets", "Deep", "Maps")
        ),
        "back in Home: the folder and its subfolders show",
    )

    # "Move Folder to Space" takes the subfolders too.
    open_folder_menu("Projects")
    side = chrome('return arcSpaces.spaces().find((s) => s.name === "Side").id')
    menu_command(f"arc-folder-menu-move-space-{side}")
    st = state()
    check(
        all(folder(st, n)["space"] == "Side" for n in ("Projects", "Sets", "Deep", "Maps"))
        and folder(st, "Deep")["tabSpaces"] == ["Side"]
        and folder(st, "Sets")["parent"] == "Projects",
        "Move Folder to Space moves the subfolders and keeps the tree",
    )
    open_folder_menu("Projects")
    menu_command(f"arc-folder-menu-move-space-{chrome('return arcSpaces.spaces()[0].id')}")
    chrome("arcSpaces.switchToIndex(0); return 1")
    ff("sleep", "0.3")

    # Delete a parent: the user chooses what happens to the subfolders.
    for name, sub, url in (
        ("Old", "Old sub", "https://example.com/old-sub"),
        ("Gone", "Gone sub", "https://example.com/gone-sub"),
    ):
        new_folder(name)
        new_subfolder(name, sub)
        open_tab(url)
        tab_menu(url, f"#arc-move-to-folder-{group_id(sub)}")
    open_folder_menu("Old")
    menu_command("arc-folder-menu-delete", subfolders=None)
    check(folder(state(), "Old")["name"] == "Old", "Delete with subfolders: Cancel keeps the folder")
    open_folder_menu("Old")
    menu_command("arc-folder-menu-delete", subfolders="keep")
    ff("sleep", "0.3")
    st = state()
    sub = folder(st, "Old sub")
    check(
        not any(f["name"] == "Old" for f in st["folders"])
        and sub["parent"] is None
        and sub["depth"] == 0
        and sub["tabs"] == ["https://example.com/old-sub"],
        f"Keep Subfolders: the subfolder moves up with its tab: {sub}",
    )
    open_folder_menu("Gone")
    menu_command("arc-folder-menu-delete", subfolders="delete")
    ff("sleep", "0.5")
    st = state()
    check(
        not any(f["name"] in ("Gone", "Gone sub") for f in st["folders"])
        and not any("gone-sub" in t[0] for t in st["loose"])
        and st["strayKeepers"] == 0,
        "Delete All: the folder, its subfolder and the tabs are closed",
    )
    open_folder_menu("Old sub")
    menu_command("arc-folder-menu-delete")
    # Restart with Projects collapsed: test_restart checks the tree and the hidden rows.
    click_row("Projects")


def test_restart() -> None:
    chrome(f"{group_js('Work')}.collapsed = true; return 1")
    before = state()
    chrome(
        "const dir = 'moz-src:///browser/components/sessionstore/';"
        " const { TabStateFlusher } = ChromeUtils.importESModule(dir + 'TabStateFlusher.sys.mjs');"
        " const { SessionSaver } = ChromeUtils.importESModule(dir + 'SessionSaver.sys.mjs');"
        " return TabStateFlusher.flushWindow(window).then(() => SessionSaver.run()).then(() => 1)"
    )
    ff("stop")
    ff("start", "--restore-session")
    ff("sleep", "3")
    after = state()

    def summary(st: dict) -> list:
        return sorted(
            (
                f["name"],
                f["space"],
                f["collapsed"],
                f["hidden"],
                f["icon"],
                f["parent"] or "",
                f["depth"],
                f["rowHidden"],
                tuple(f["tabs"]),
                tuple(f["items"]),
                tuple(map(tuple, f["keepers"])),
                json.dumps(f["live"] and {k: f["live"][k] for k in ("options", "interval")}),
            )
            for f in st["folders"]
        )

    check(
        summary(after) == summary(before), f"restart keeps the folders:\n{summary(before)}\n{summary(after)}"
    )
    check(after["active"] == before["active"], "restart keeps the active space")
    check(after["order"] == before["order"], f"restart keeps the folder order: {after['order']}")
    check(
        folder(after, "Sets")["parent"] == "Projects" and folder(after, "Sets")["rowHidden"],
        "restart keeps the subfolders in their collapsed parent",
    )
    click_row("Projects")
    st = state()
    check(
        not folder(st, "Sets")["rowHidden"] and folder(st, "Deep")["depth"] == 2,
        "after restart: expand shows the subfolders",
    )
    check(after["strayKeepers"] == 0, "no keeper outside a folder")
    ff("shot", str(SHOTS / "after-restart.png"))


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    mock = Mock()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-folders.uc.js" in loaded and "arc-folders.uc.css" in loaded, f"loader: {loaded}")
        chrome('Services.prefs.setIntPref("ui.systemUsesDarkTheme", 1); return 1')
        test_folders()
        test_spaces()
        chrome("arcSpaces.switchToIndex(0); return 1")
        test_live(mock)
        test_delete()
        test_subfolders()
        test_restart()
        chrome('Services.prefs.setIntPref("ui.systemUsesDarkTheme", 0); return 1')
        ff("sleep", "0.5")
        ff("shot", str(SHOTS / "light.png"))
        print("PASS")
    finally:
        try:
            chrome(
                'Services.prefs.clearUserPref("ui.systemUsesDarkTheme");'
                ' Services.prefs.clearUserPref("arc.livefolders.github.testBase"); return 1'
            )
        except SystemExit:
            pass
        ff("stop")
        mock.stop()


if __name__ == "__main__":
    sys.exit(main())
