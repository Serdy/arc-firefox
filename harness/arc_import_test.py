#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of "Import from Arc…" (chrome/arc/arc-import.*).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All Arc data is synthetic: harness/fixtures/arc/StorableSidebar.json and Chromium History SQLite files
that this test makes in a temporary folder. The test never reads the real Arc folder.

Checks:

- the menu items (Tools menu, space icon menu) open the dialog,
- right-click and Ctrl+click on an imported space icon open the space menu,
- the import through the dialog: spaces (name, emoji, colour), tabs in each space (split views flattened,
  unpinned and Little Arc tabs not imported), Arc folders as our folders (a nested folder as a collapsed
  subfolder, an empty folder kept), Favourites as pinned tabs,
- the bookmark copy keeps the folders,
- history: pages, titles, visit dates (ms), transitions; non-http(s), subframe, future and duplicate visits
  skipped; two profiles merged; batches with progress,
- a second import (also after a rename of a space) adds no spaces, folders, tabs, bookmarks or history
  entries,
- a tab of a version 1 import (no folder) moves into its folder at the next import,
- a flat "Parent / Child" folder of an earlier import becomes a subfolder at the next import (same folder,
  no duplicate tabs),
- after "Delete Space" with "Move Tabs" for all spaces, an import moves the imported tabs back into their
  spaces and folders and closes duplicates,
- a bad path gives an error line,
- the Favourites of an Arc profile ("Profile 1") open in its container, in the Essentials grid of its space
  (0014).

Screenshots: shots/arc-import/.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import ff as ffcli
import space_menu

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "arc-import"
APP = ffcli.test_app()
FIXTURE = ROOT / "harness" / "fixtures" / "arc" / "StorableSidebar.json"
EPOCH_OFFSET_MS = 11644473600000
BULK = 1200

# Places transitions.
LINK, TYPED, RELOAD = 1, 2, 9


def ff(*args: str) -> str:
    return ffcli.run(*args)


def chrome(js: str):
    return json.loads(ff("eval-chrome", js))


def chrome_async(body: str):
    """Run an async JS body in the browser UI. The body returns a JSON-able value."""
    return chrome(f"return (async () => {{ {body} }})().then((v) => JSON.stringify(v));")


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def chromium_time(unix_ms: int) -> int:
    # Microseconds since 1601. The sub-millisecond part (456) must not break the dedupe.
    return (unix_ms + EPOCH_OFFSET_MS) * 1000 + 456


NOW = datetime.now(UTC).replace(microsecond=0)
T1 = ms(NOW - timedelta(days=20, hours=3))
T2 = ms(NOW - timedelta(days=10, minutes=7))
T3 = ms(NOW - timedelta(days=2, seconds=11))
T4 = ms(NOW - timedelta(days=5))
T5 = ms(NOW - timedelta(days=1))
T6 = ms(NOW - timedelta(hours=6))
FUTURE = ms(NOW + timedelta(days=10))
BULK_BASE = ms(NOW - timedelta(days=30))

# Chromium transitions: core type in the low byte, qualifiers above.
CH_LINK, CH_TYPED, CH_SUBFRAME, CH_RELOAD = 0x30000000, 0x30000001, 0x00000003, 0x00000008

EXPECTED_HISTORY = {
    "https://history.example/a": ("Page A", [(T1, LINK), (T2, TYPED), (T3, LINK)]),
    "https://history.example/b": ("Page B", [(T4, LINK)]),
    "https://history.example/c": ("Page C", [(T6, RELOAD)]),
}
EXPECTED_VISITS = 5 + BULK


def make_history(path: Path, urls: list[tuple[str, str]], visits: list[tuple[int, int, int]]) -> None:
    """A minimal Chromium History file: tables urls and visits, like Chromium writes them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT, url LONGVARCHAR, title LONGVARCHAR,
          visit_count INTEGER DEFAULT 0 NOT NULL, typed_count INTEGER DEFAULT 0 NOT NULL,
          last_visit_time INTEGER NOT NULL DEFAULT 0, hidden INTEGER DEFAULT 0 NOT NULL);
        CREATE TABLE visits(id INTEGER PRIMARY KEY AUTOINCREMENT, url INTEGER NOT NULL,
          visit_time INTEGER NOT NULL, from_visit INTEGER, transition INTEGER DEFAULT 0 NOT NULL,
          segment_id INTEGER,
          visit_duration INTEGER DEFAULT 0 NOT NULL);
        """
    )
    db.executemany(
        "INSERT INTO urls(id, url, title) VALUES (?, ?, ?)", [(i + 1, u, t) for i, (u, t) in enumerate(urls)]
    )
    db.executemany(
        "INSERT INTO visits(url, visit_time, transition) VALUES (?, ?, ?)",
        [(url_id, chromium_time(t), tr) for url_id, t, tr in visits],
    )
    db.commit()
    db.close()


def make_fixtures(base: Path) -> tuple[Path, Path]:
    """A synthetic Arc folder: StorableSidebar.json and "User Data" with two profiles and a folder without
    History. Returns the sidebar and User Data paths."""
    base.mkdir(parents=True)
    sidebar = base / "StorableSidebar.json"
    shutil.copy(FIXTURE, sidebar)
    user_data = base / "User Data"
    urls = [
        ("https://history.example/a", "Page A"),
        ("https://history.example/b", "Page B"),
        ("chrome://newtab/", "New Tab"),
        ("file:///tmp/local.html", "Local"),
        ("https://history.example/frame", "Frame"),
        ("https://history.example/future", "Future"),
    ] + [(f"https://bulk.example/p{i}", f"Bulk {i}") for i in range(BULK)]
    visits = [
        (1, T1, CH_LINK),
        (1, T1, CH_LINK),  # the same visit twice
        (1, T2, CH_TYPED),
        (1, T3, CH_LINK),
        (2, T4, CH_LINK),
        (3, T5, CH_TYPED),
        (4, T5, CH_LINK),
        (5, T5, CH_SUBFRAME),
        (6, FUTURE, CH_LINK),
    ] + [(7 + i, BULK_BASE + i * 1000, CH_LINK) for i in range(BULK)]
    make_history(user_data / "Default" / "History", urls, visits)
    make_history(
        user_data / "Profile 1" / "History",
        [("https://history.example/a", ""), ("https://history.example/c", "Page C")],
        [(1, T1, CH_LINK), (2, T6, CH_RELOAD)],
    )
    (user_data / "System Profile").mkdir(parents=True)
    return sidebar, user_data


STATE_JS = """
const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
const names = Object.fromEntries(arcSpaces.spaces().map((s) => [s.id, s.name]));
const tree = await PlacesUtils.promiseBookmarksTree(PlacesUtils.bookmarks.unfiledGuid);
const simplify = (node) =>
  node.children ? { [node.title]: node.children.map(simplify) } : node.title + " " + node.uri;
const root = (tree.children ?? []).filter((c) => c.title === "Imported from Arc");
const db = await PlacesUtils.promiseDBConnection();
const rows = await db.execute(
  `SELECT h.url AS url, h.title AS title, v.visit_date AS d, v.visit_type AS t FROM moz_historyvisits v
   JOIN moz_places h ON h.id = v.place_id WHERE h.url LIKE :h ORDER BY h.url, v.visit_date`,
  { h: "https://history.example/%" });
const history = {};
for (const r of rows) {
  const url = r.getResultByName("url");
  history[url] ??= { title: r.getResultByName("title"), visits: [] };
  history[url].visits.push([r.getResultByName("d"), r.getResultByName("t")]);
}
const bulk = await db.execute(
  `SELECT count(*) AS n FROM moz_historyvisits v JOIN moz_places h ON h.id = v.place_id
   WHERE h.url LIKE :b`, { b: "https://bulk.example/%" });
const other = await db.execute(
  `SELECT h.url AS url FROM moz_places h WHERE h.visit_count > 0 AND h.url NOT LIKE :h AND h.url NOT LIKE :b
   AND h.url NOT LIKE :e`,
  { h: "https://history.example/%", b: "https://bulk.example/%", e: "https://example.com/%" });
return {
  spaces: arcSpaces.spaces().map((s) => [s.name, s.icon, s.color]),
  containers: arcSpaces.spaces().map((s) => [s.name, s.container
    ? ContextualIdentityService.getUserContextLabel(s.container) : null]),
  active: names[arcSpaces.active()],
  tabs: gBrowser.tabs.filter((t) => !arcFolders.isKeeper(t)).map((t) => ({
    url: t.linkedBrowser.currentURI.spec,
    label: t.label,
    space: t.pinned ? null : names[arcSpaces.spaceOf(t)],
    pinned: t.pinned,
    hidden: t.hidden,
    arcId: SessionStore.getCustomTabValue(t, "arcImportId") || null,
    essential: SessionStore.getCustomTabValue(t, "arcEssentialUrl") || null,
    spacePinned: SessionStore.getCustomTabValue(t, "arcSpacePinned") || null,
    section: t.pinned ? "essential" : arcSpacePins.isPinned(t) ? "pinned" : "today",
    folder: t.group?.label ?? null,
    container: t.userContextId,
  })),
  folders: arcFolders.folders().map((f) =>
    [names[f.space], f.name, f.tabs.map((t) => t.linkedBrowser.currentURI.spec), f.collapsed,
     f.parent ? arcFolders.getGroup(f.parent).label : null]),
  hiddenRows: arcFolders.folders().filter((f) => f.rowHidden).map((f) => f.name),
  bookmarks: root.map(simplify),
  history,
  bulk: bulk[0].getResultByName("n"),
  otherPlaces: other.map((r) => r.getResultByName("url")),
  map: JSON.parse(Services.prefs.getStringPref("arc.import.spaces", "{}")),
};
"""


def state() -> dict:
    return json.loads(chrome_async(STATE_JS))


def imported_tabs(st: dict) -> list[dict]:
    return [t for t in st["tabs"] if t["arcId"]]


def wait_result(timeout: float = 60) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        res = chrome("return JSON.stringify(arcImport.lastResult)")
        if res != "null":
            return json.loads(res)
        time.sleep(0.5)
    raise SystemExit("FAIL: import did not finish")


def run_import(**opts) -> dict:
    return json.loads(chrome_async(f"return await arcImport.run({json.dumps(opts)});"))


EXPECTED_FOLDERS = [
    ["Work", "Docs", ["https://example.com/work/handbook"], True, None],
    ["Work", "Deep", ["https://example.com/work/deep"], True, "Docs"],
    ["Personal", "Empty folder", [], True, None],
]


def check_first_import(st: dict, result: dict) -> None:
    check(
        st["spaces"]
        == [
            ["Home", "🏠", "grey"],
            ["Work", "💼", "blue"],
            ["Personal", "🏠", "pink"],
            ["Space 3", "📚", "grey"],
        ],
        f"spaces: names, emoji, nearest colours; untitled space named, default icon: {st['spaces']}",
    )
    check(st["active"] == "Home", f"the active space stays: {st['active']}")
    tabs = imported_tabs(st)
    by_space = {}
    for t in tabs:
        by_space.setdefault(t["space"], []).append(t)
    work = by_space.get("Work", [])
    check(
        [t["url"] for t in work]
        == [f"https://example.com/work/{p}" for p in ("board", "handbook", "deep", "left", "right")],
        f"Work: pinned tab, nested folder, split view, in order; chrome: URL, unpinned tab skipped: {work}",
    )
    check(
        [t["label"] for t in work] == ["Team board", "Handbook (renamed)", "Deep page", "Left", "Right"],
        f"tab titles: custom title first: {[t['label'] for t in work]}",
    )
    check(
        [t["url"] for t in by_space.get("Personal", [])] == ["https://example.com/personal/recipes"],
        "Personal tabs",
    )
    check(
        [t["url"] for t in by_space.get("Space 3", [])] == ["https://example.com/untitled/one"],
        "untitled space tabs",
    )
    pinned = [t for t in st["tabs"] if t["pinned"]]
    check(
        [t["url"] for t in pinned] == [f"https://example.com/fav/{p}" for p in ("mail", "calendar", "music")],
        f"Favourites are pinned tabs, folders flattened, duplicate URL once: {pinned}",
    )
    check(all(not t["hidden"] for t in pinned), "pinned tabs are visible")
    check(
        [t["essential"] for t in pinned] == [t["url"] for t in pinned],
        f"Favourites are Essentials with their Essential URL, in Arc order: {pinned}",
    )
    check(all(t["hidden"] for t in tabs if not t["pinned"]), "tabs of other spaces are hidden")
    check(
        not any("little" in t["url"] or "unpinned" in t["url"] for t in st["tabs"]),
        "no Little Arc or unpinned tabs",
    )
    check(len(tabs) == 10, f"10 imported tabs: {len(tabs)}")
    check(
        st["containers"] == [["Home", None], ["Work", None], ["Personal", "Personal"], ["Space 3", None]],
        f"Arc profiles: 'Profile 1' gets a container, the default profile none: {st['containers']}",
    )
    personal = {t["container"] for t in by_space.get("Personal", [])}
    others = {t["container"] for t in tabs if t["space"] != "Personal"}
    check(
        len(personal) == 1 and 0 not in personal and others == {0},
        f"Personal tabs open in its container; other tabs and Favourites in none: {personal}, {others}",
    )
    space_tabs = [t for t in tabs if not t["pinned"]]
    check(
        all(t["section"] == "pinned" and t["spacePinned"] == "1" for t in space_tabs),
        f"Arc pinned tabs and folder tabs are space pins: {[(t['url'], t['section']) for t in space_tabs]}",
    )
    check(
        all(t["essential"] == t["url"] for t in space_tabs),
        "space pins have their Arc URL as pinned URL",
    )
    check(
        st["folders"] == EXPECTED_FOLDERS,
        f"Arc folders are folders; a nested folder is a subfolder; collapsed; empty kept: {st['folders']}",
    )
    check(
        st["hiddenRows"] == ["Deep"], f"the subfolder row hides in its collapsed parent: {st['hiddenRows']}"
    )
    check(
        [t["folder"] for t in work] == [None, "Docs", "Deep", None, None],
        f"Work tabs in their folders: {[t['folder'] for t in work]}",
    )
    expected_bookmarks = [
        {
            "Imported from Arc": [
                {
                    "Favourites": [
                        "Mail https://example.com/fav/mail",
                        "Calendar https://example.com/fav/calendar",
                        "Music https://example.com/fav/music",
                    ]
                },
                {
                    "💼 Work": [
                        "Team board https://example.com/work/board",
                        {
                            "Docs": [
                                "Handbook (renamed) https://example.com/work/handbook",
                                {"Deep": ["Deep page https://example.com/work/deep"]},
                            ]
                        },
                        "Left https://example.com/work/left",
                        "Right https://example.com/work/right",
                    ]
                },
                {"🏠 Personal": ["Recipes https://example.com/personal/recipes"]},
                {"Space 3": ["Untitled space tab https://example.com/untitled/one"]},
            ]
        }
    ]
    check(st["bookmarks"] == expected_bookmarks, f"bookmark copy keeps the folders: {st['bookmarks']}")
    expected = {
        url: {"title": title, "visits": [[t * 1000, tr] for t, tr in visits]}
        for url, (title, visits) in EXPECTED_HISTORY.items()
    }
    check(st["history"] == expected, f"history: titles, dates, transitions, profiles merged: {st['history']}")
    check(st["bulk"] == BULK, f"history: {BULK} bulk visits in batches: {st['bulk']}")
    check(
        st["otherPlaces"] == [], f"no chrome:, file:, subframe or future URLs in history: {st['otherPlaces']}"
    )
    spaces = result["spaces"]
    check(
        spaces
        == {
            "spaces": 3,
            "spacesNew": 3,
            "tabs": 7,
            "pinned": 3,
            "tabsSkipped": 0,
            "tabsMoved": 0,
            "tabsBack": 0,
            "tabsClosed": 0,
            "folders": 3,
            "foldersNested": 0,
            "containers": 1,
            "tabsPinned": 0,
        },
        f"spaces result: {spaces}",
    )
    check(result["bookmarks"] == 10, f"10 bookmarks: {result['bookmarks']}")
    hist = result["history"]
    check(
        hist["visits"] == EXPECTED_VISITS and hist["pages"] == 3 + BULK and hist["skipped"] == 0,
        f"history result: {hist}",
    )
    check(
        result["summary"]
        == "Imported: 3 spaces, 3 folders, 7 tabs, 3 pinned tabs, 1 container, 10 bookmarks, "
        f"{EXPECTED_VISITS:,} history entries.",
        f"summary: {result['summary']!r}",
    )


def check_delete_spaces_and_import(sidebar: Path) -> None:
    """User report: tabs of a version 1 import (no folders), then "Delete Space" with "Move Tabs" for all
    spaces. The tabs collect flat in the first space, which cannot be deleted. A new import takes them back
    into their new spaces and folders, and closes duplicates."""
    chrome(
        "for (const f of arcFolders.folders()) arcFolders.ungroupFolder(arcFolders.getGroup(f.id)); return 1"
    )
    chrome(
        'arcSpaces.ask = () => "move"; arcSpaces.switchToIndex(0);'
        " for (const s of arcSpaces.spaces().slice(1)) arcSpaces.deleteWithPrompt(s.id); return 1"
    )
    ff("sleep", "0.3")
    before = state()
    first = before["spaces"][0][0]
    check(
        len(before["spaces"]) == 1 and before["folders"] == [] and len(imported_tabs(before)) == 10,
        f"all spaces deleted, the imported tabs are flat in {first!r}: {before['spaces']}",
    )
    res = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
    after = state()
    tabs = imported_tabs(after)
    check(
        (res["spaces"]["spacesNew"], res["spaces"]["tabs"], res["spaces"]["tabsBack"]) == (3, 0, 7),
        f"after delete: new spaces, no new tabs, 7 tabs moved back: {res['spaces']}",
    )
    check(
        sorted((f[0], f[1], tuple(f[2])) for f in after["folders"])
        == sorted((f[0], f[1], tuple(f[2])) for f in EXPECTED_FOLDERS),
        f"after delete: the folders are in their spaces: {after['folders']}",
    )
    check(
        len(tabs) == 10 and not [t for t in tabs if not t["pinned"] and t["space"] == first],
        f"after delete: no imported tab stays flat in {first!r}: {[(t['space'], t['folder']) for t in tabs]}",
    )
    check("7 tabs moved back to their space" in res["summary"], f"summary: {res['summary']!r}")

    # A stale copy (same Arc id, no folder) in another space is a duplicate. The next import closes it.
    chrome(
        'const t = gBrowser.tabs.find((x) => x.group?.label === "Docs");'
        " const copy = gBrowser.addTrustedTab(t.linkedBrowser.currentURI.spec,"
        " {createLazyBrowser: true, inBackground: true, skipAnimation: true});"
        ' const arcId = SessionStore.getCustomTabValue(t, "arcImportId");'
        ' SessionStore.setCustomTabValue(copy, "arcImportId", arcId);'
        " arcSpaces.moveTab(copy, arcSpaces.spaces()[0].id); return 1"
    )
    res = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
    final = state()
    check(
        res["spaces"]["tabsClosed"] == 1 and len(imported_tabs(final)) == 10,
        f"duplicate in another space closed: {res['spaces']}",
    )
    check("1 duplicate tab closed" in res["summary"], f"summary: {res['summary']!r}")


SECTIONS_JS = """
const s = arcSpacePins.sections();
const label = (el) => el.tagName === "tab-group" ? "folder:" + el.label : el.linkedBrowser.currentURI.spec;
const all = [...gBrowser.tabContainer.arrowScrollbox.children];
return JSON.stringify({
  pinned: s.pinned.map(label),
  today: s.today.map(label),
  ordered: s.pinned.every((p) => s.today.every((t) => all.indexOf(p) < all.indexOf(t))),
});
"""


def check_space_pins_migration(sidebar: Path) -> None:
    """Tabs of an import before space pins (0008) have no section value: they are flat, unpinned tabs.
    The next import (and each start) puts them into the pinned section. A tab that the user unpinned stays."""
    chrome("arcSpaces.switchToIndex(1); return 1")
    ff("sleep", "0.5")
    chrome('gBrowser.selectedTab = gBrowser.addTrustedTab("about:robots"); return 1')
    ff("sleep", "0.5")
    chrome(
        "const space = arcSpaces.active();"
        " const tabs = gBrowser.tabs.filter((t) => !t.pinned"
        " && SessionStore.getCustomTabValue(t, 'arcImportId')"
        " && arcSpaces.spaceOf(t) === space);"
        " const left = tabs.find((t) => t.linkedBrowser.currentURI.spec.endsWith('/work/left'));"
        " arcSpacePins.unpin([left]);"
        " for (const t of tabs) if (t !== left) { SessionStore.deleteCustomTabValue(t, 'arcSpacePinned');"
        " SessionStore.deleteCustomTabValue(t, 'arcEssentialUrl'); }"
        " for (const t of tabs) if (!t.group) gBrowser.moveTabTo(t, { tabIndex: gBrowser.tabs.length - 1 });"
        " arcSpacePins.refreshNow(); return 1"
    )
    before = json.loads(chrome(SECTIONS_JS))
    check(
        not any("example.com/work/board" in u for u in before["pinned"]),
        f"older import: the tabs are unpinned tabs: {before}",
    )
    res = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
    after = json.loads(chrome(SECTIONS_JS))
    st = state()
    work = [t for t in imported_tabs(st) if t["space"] == "Job"]
    check(res["spaces"]["tabs"] == 0, f"migration: no new tabs: {res['spaces']}")
    check(
        res["spaces"]["tabsPinned"] >= 2, f"migration: older tabs move to the pinned section: {res['spaces']}"
    )
    check("moved to the pinned section" in res["summary"], f"summary: {res['summary']!r}")
    check(
        all(
            t["section"] == "pinned" and t["essential"] == t["url"]
            for t in work
            if not t["url"].endswith("/left")
        ),
        f"migration: Job tabs are space pins with their URL: {[(t['url'], t['section']) for t in work]}",
    )
    left = [t for t in work if t["url"].endswith("/left")]
    check(left and left[0]["section"] == "today", "a tab that the user unpinned stays unpinned")
    check(after["ordered"], f"migration: the pinned section is above the unpinned tabs: {after}")
    check("about:robots" in after["today"], "the user's tab stays unpinned")
    ff("shot", str(SHOTS / "space-pins.png"))
    again = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
    check(
        again["spaces"]["tabsPinned"] == 0 and again["spaces"]["tabs"] == 0,
        f"re-import: no change: {again['spaces']}",
    )
    chrome(
        "const t = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === 'about:robots');"
        " gBrowser.removeTab(t); arcSpaces.switchToIndex(0); return 1"
    )
    ff("sleep", "0.5")


def check_essentials_reimport(sidebar: Path) -> None:
    """A re-import adds no Essential again: also when an Essential left its page or the user removed it."""
    chrome(
        'const { E10SUtils } = ChromeUtils.importESModule("resource://gre/modules/E10SUtils.sys.mjs");'
        " const pins = gBrowser.tabs.filter((t) => t.pinned);"
        # The first Essential left its page (the user navigated); it is unloaded with the other URL.
        " const st = JSON.parse(SessionStore.getTabState(pins[0]));"
        ' st.entries = [{ url: "https://example.com/fav/other",'
        " triggeringPrincipal_base64: E10SUtils.SERIALIZED_SYSTEMPRINCIPAL }]; st.index = 1;"
        " SessionStore.setTabState(pins[0], st);"
        # The user removed the third one from Essentials. It stays a normal tab.
        " arcEssentials.remove([pins[2]]); return 1"
    )
    before = state()
    res = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
    after = state()
    pinned = [t for t in after["tabs"] if t["pinned"]]
    check(res["spaces"]["pinned"] == 0, f"re-import: no new Essential: {res['spaces']}")
    check(
        [t["essential"] for t in pinned]
        == ["https://example.com/fav/mail", "https://example.com/fav/calendar"]
        and pinned[0]["label"] == "example.com/fav/other",
        f"re-import: a changed Essential matches its Essential URL, a removed one stays removed: {pinned}",
    )
    check(len(after["tabs"]) == len(before["tabs"]), "re-import: no duplicate tabs")
    chrome(
        "const pins = gBrowser.tabs.filter((t) => t.pinned);"
        " arcEssentials.reset(pins[0]);"
        ' const music = gBrowser.tabs.find((t) => SessionStore.getCustomTabValue(t, "arcImportId")'
        ' && t.linkedBrowser.currentURI.spec === "https://example.com/fav/music");'
        " arcEssentials.add([music]); return 1"
    )
    restored = [t for t in state()["tabs"] if t["pinned"]]
    check(
        [t["essential"] for t in restored]
        == [f"https://example.com/fav/{p}" for p in ("mail", "calendar", "music")],
        f"Essentials restored for the next checks: {restored}",
    )


def check_profile_favourites(sidebar: Path) -> None:
    """Arc keeps Favourites per profile (topAppsContainerIDs: profile key, container id, ...).
    With Essentials per container (0014) the Favourites of "Profile 1" open in its container and show in
    the grid of its space ("Personal"). The same URL can be in the default grid and in the Profile 1 grid."""
    data = json.loads(sidebar.read_text())
    arc = next(
        c
        for c in data["sidebar"]["containers"]
        if isinstance(c, dict) and "topAppsContainerIDs" in c and c["topAppsContainerIDs"]
    )
    tab = {"title": None, "parentID": "TOP-APPS-P1", "childrenIds": []}
    arc["items"] += [
        "TOP-APPS-P1",
        {
            "id": "TOP-APPS-P1",
            "title": None,
            "parentID": None,
            "childrenIds": ["FP1", "FP2"],
            "data": {"itemContainer": {"containerType": {"topApps": {"_0": {"custom": {}}}}}},
        },
        "FP1",
        {
            **tab,
            "id": "FP1",
            "data": {"tab": {"savedURL": "https://example.com/fav/mail", "savedTitle": "Mail"}},
        },
        "FP2",
        {
            **tab,
            "id": "FP2",
            "data": {"tab": {"savedURL": "https://example.com/p1/notes", "savedTitle": "Notes"}},
        },
    ]
    arc["topAppsContainerIDs"] += [{"custom": {"_0": {"directoryBasename": "Profile 1"}}}, "TOP-APPS-P1"]
    path = sidebar.with_name("StorableSidebar-profiles.json")
    path.write_text(json.dumps(data))
    res = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(path))
    check(res["spaces"]["pinned"] == 2, f"profile Favourites: 2 new Essentials: {res['spaces']}")
    chrome('arcSpaces.switchTo(arcSpaces.spaces().find((s) => s.name === "Personal").id); return 1')
    ff("sleep", "0.5")
    st = state()
    personal = {t["container"] for t in st["tabs"] if not t["pinned"] and t["space"] == "Personal"}
    check(len(personal) == 1 and 0 not in personal, f"Personal has a container: {personal}")
    (c,) = personal
    pinned = [(t["essential"], t["container"], t["hidden"]) for t in st["tabs"] if t["pinned"]]
    check(
        [p for p in pinned if p[1] == c]
        == [("https://example.com/fav/mail", c, False), ("https://example.com/p1/notes", c, False)],
        f"the Profile 1 Favourites are Essentials in its container, visible in Personal: {pinned}",
    )
    check(
        all(p[1] == 0 and p[2] for p in pinned if p[1] != c),
        f"the default Favourites are in the default grid, hidden in Personal: {pinned}",
    )
    ff("shot", str(SHOTS / "profile-favourites.png"))
    again = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(path))
    check(again["spaces"]["pinned"] == 0, f"profile Favourites: a re-import adds none: {again['spaces']}")
    chrome("arcSpaces.switchToIndex(0); return 1")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="arc-import-test-"))
    sidebar, user_data = make_fixtures(tmp / "Arc")
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        loaded = chrome("window.arcLoaderFiles")
        check("arc-import.uc.js" in loaded and "arc-import.uc.css" in loaded, f"loader: {loaded}")

        # The menu items open the dialog with the Arc folder as the default.
        opened = chrome(
            'document.getElementById("menu_arcImport").doCommand();'
            ' const arc = "/Library/Application Support/Arc/";'
            " const value = (id) => document.getElementById(id).value;"
            " const d = arcImport.dialog; const r = [d.open,"
            ' value("arc-import-sidebar-path").endsWith(arc + "StorableSidebar.json"),'
            ' value("arc-import-history-path").endsWith(arc + "User Data"),'
            ' document.getElementById("menu_arcImport").parentNode.id]; d.close(); return r'
        )
        check(
            opened == [True, True, True, "menu_ToolsPopup"],
            f"Tools menu item opens the dialog, default paths: {opened}",
        )
        opened = chrome(
            'const item = document.getElementById("arc-space-menu-import"); item.doCommand();'
            " const r = [item.parentNode.id, arcImport.dialog.open]; return r"
        )
        check(opened == ["arc-space-menu", True], f"space icon menu item opens the dialog: {opened}")

        # The import through the dialog, with the synthetic files.
        set_paths = (
            f'document.getElementById("arc-import-sidebar-path").value = {json.dumps(str(sidebar))};'
            f' document.getElementById("arc-import-history-path").value = {json.dumps(str(user_data))};'
            " return 1"
        )
        chrome(set_paths)
        ff("shot", str(SHOTS / "dialog.png"))
        ff("click", "#arc-import-start")
        result = wait_result()
        ff("sleep", "0.3")
        ff("shot", str(SHOTS / "summary.png"))
        status = chrome('document.getElementById("arc-import-status").textContent')
        check(status == result["summary"], f"the dialog shows the summary: {status!r}")
        check(result["errors"] == [], f"no errors: {result['errors']}")
        first = state()
        check_first_import(first, result)
        chrome('document.getElementById("arc-import-close").click(); return 1')

        # The user renames a space. A second import reuses it and adds nothing.
        chrome(
            'const s = arcSpaces.spaces().find((x) => x.name === "Work");'
            ' arcSpaces.updateSpace(s.id, {name: "Job"}); return 1'
        )
        again = run_import(
            spaces=True, bookmarks=True, history=True, sidebarPath=str(sidebar), historyPath=str(user_data)
        )
        second = state()
        check(
            again["spaces"]["spacesNew"] == 0
            and again["spaces"]["tabs"] == 0
            and again["spaces"]["pinned"] == 0
            and again["spaces"]["folders"] == 0,
            f"second import: no new spaces or tabs: {again['spaces']}",
        )
        check(again["spaces"]["tabsSkipped"] == 10, f"second import: 10 tabs exist: {again['spaces']}")
        check(again["bookmarks"] == 0, f"second import: no new bookmarks: {again['bookmarks']}")
        check(
            again["history"]["visits"] == 0 and again["history"]["skipped"] == EXPECTED_VISITS,
            f"second import: no new history entries: {again['history']}",
        )
        check(
            len(second["spaces"]) == 4 and second["spaces"][1][0] == "Job",
            f"spaces unchanged: {second['spaces']}",
        )
        check(
            len(imported_tabs(second)) == 10 and len(second["tabs"]) == len(first["tabs"]), "tabs unchanged"
        )
        check(second["bookmarks"] == first["bookmarks"], "bookmarks unchanged")
        check(
            [f[1:] for f in second["folders"]] == [f[1:] for f in first["folders"]],
            f"folders unchanged: {second['folders']}",
        )
        check(second["history"] == first["history"] and second["bulk"] == BULK, "history unchanged")
        check(
            again["summary"]
            == "Imported: 3 spaces (0 new), 0 folders, 0 tabs, 0 pinned tabs, 0 history entries.\n"
            f"Already in Firefox: 10 tabs, {EXPECTED_VISITS:,} history entries.",
            f"second summary: {again['summary']!r}",
        )

        # Migration: the import before subfolders made a flat folder "Docs / Deep" after "Docs".
        # The next import makes it a subfolder again: same folder, same tab, no duplicates.
        chrome(
            'const g = arcFolders.getGroup(arcFolders.folders().find((f) => f.name === "Deep").id);'
            ' arcFolders.setParent(g, null); g.label = "Docs / Deep"; g.collapsed = false;'
            " arcFolders.setMeta(g.id, { arcImportId: null }); return g.id"
        )
        flat = state()
        check(
            ["Job", "Docs / Deep", ["https://example.com/work/deep"], False, None] in flat["folders"]
            and flat["hiddenRows"] == [],
            f"flat folder of an earlier import: {flat['folders']}",
        )
        flat_id = chrome('return arcFolders.folders().find((f) => f.name === "Docs / Deep").id')
        migrated = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
        nested = state()
        check(
            (migrated["spaces"]["foldersNested"], migrated["spaces"]["folders"], migrated["spaces"]["tabs"])
            == (1, 0, 0),
            f"re-import: the flat folder becomes a subfolder, nothing new: {migrated['spaces']}",
        )
        check(
            [f[1:] for f in nested["folders"]] == [f[1:] for f in first["folders"]],
            f"folders as after the first import: {nested['folders']}",
        )
        check(
            chrome('return arcFolders.folders().find((f) => f.name === "Deep").id') == flat_id,
            "the same folder (no copy)",
        )
        check(
            len(imported_tabs(nested)) == 10 and len(nested["tabs"]) == len(first["tabs"]),
            "no duplicate or lost tabs",
        )
        check(
            nested["hiddenRows"] == ["Deep"],
            f"the subfolder is in its collapsed parent: {nested['hiddenRows']}",
        )
        check("1 folder made subfolders" in migrated["summary"], f"summary: {migrated['summary']!r}")

        # A tab of a version 1 import (no folders) moves into its folder at the next import.
        chrome(
            'const g = arcFolders.folders().find((f) => f.name === "Docs");'
            " arcFolders.ungroupFolder(arcFolders.getGroup(g.id)); return 1"
        )
        ff("sleep", "0.3")
        loose = state()
        check(
            [f[1] for f in loose["folders"]] == ["Deep", "Empty folder"],
            f"the Docs folder is gone, its tab stays: {loose['folders']}",
        )
        moved = run_import(spaces=True, bookmarks=False, history=False, sidebarPath=str(sidebar))
        third = state()
        check(
            (moved["spaces"]["folders"], moved["spaces"]["tabsMoved"], moved["spaces"]["tabs"]) == (1, 1, 0),
            f"re-import: the folder comes back, the loose tab moves into it: {moved['spaces']}",
        )
        check(
            sorted((f[1], tuple(f[2]), f[4]) for f in third["folders"])
            == sorted((f[1], tuple(f[2]), f[4]) for f in first["folders"]),
            f"folders as after the first import: {third['folders']}",
        )
        check(len(imported_tabs(third)) == 10, "no duplicate tabs")
        check("1 tab moved into folders" in moved["summary"], f"summary: {moved['summary']!r}")

        # A bad path.
        bad = run_import(
            spaces=True,
            bookmarks=False,
            history=True,
            sidebarPath=str(tmp / "missing.json"),
            historyPath=str(tmp / "nothing"),
        )
        check(
            len(bad["errors"]) == 2 and all("Not found" in e for e in bad["errors"]),
            f"bad paths: {bad['errors']}",
        )
        check(len(state()["spaces"]) == 4, "bad path: no change")

        # The Work (now "Job") space after the import: its tabs and the Favourites as pinned tabs.
        chrome("arcSpaces.switchToIndex(1); return 1")
        ff("sleep", "1")
        ff("shot", str(SHOTS / "space-tabs.png"))
        st = state()
        visible = [t["label"] for t in st["tabs"] if not t["hidden"] and not t["pinned"]]
        check(st["active"] == "Job" and len(visible) == 5, f"the space has its 5 imported tabs: {visible}")
        chrome(
            "for (const f of arcFolders.folders(arcSpaces.active()))"
            " arcFolders.getGroup(f.id).collapsed = false; return 1"
        )
        ff("sleep", "0.5")
        ff("shot", str(SHOTS / "space-folders.png"))

        # Imported spaces get the space menu with real mouse events too (right-click and Ctrl+click).
        ids = [s["id"] for s in json.loads(chrome("JSON.stringify(arcSpaces.spaces())"))]
        for kind, index in (("right", 2), ("ctrl", 3)):
            res = space_menu.open_menu(
                chrome, f"#arc-spaces-icons .arc-space-button:nth-child({index + 1})", kind
            )
            space_menu.close_menu(chrome)
            check(
                res["opened"] and res["space"] == ids[index] and "Import from Arc…" in res["items"],
                f"imported space {index}: {kind} opens the space menu: {res}",
            )

        check_space_pins_migration(sidebar)
        check_essentials_reimport(sidebar)
        check_delete_spaces_and_import(sidebar)
        check_profile_favourites(sidebar)
        print("PASS")
    finally:
        ff("stop")
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
