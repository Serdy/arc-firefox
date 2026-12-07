# 0005 — Import from Arc

Status: accepted
Date: 2026-11-26

## Context

Firefox 160 has no Arc importer. Mozilla added one on 2026-11-17 (Bug 1869367, `ArcMigrationUtils.sys.mjs`), but it is
not in a release yet. It also makes bookmarks only: Firefox has no spaces.

Users who move from Arc want their spaces, pinned tabs, Favourites and history in our Spaces (0004).

Arc data on macOS:

| File | Has |
|---|---|
| `~/Library/Application Support/Arc/StorableSidebar.json` | Spaces (name, icon, theme), pinned and unpinned tabs, folders, split views, Favourites ("top apps"). |
| `~/Library/Application Support/Arc/User Data/<Profile>/History` | Chromium SQLite: tables `urls` and `visits`. Time: microseconds since 1601-01-01 UTC. |

We learned the format from public code only (read only, nothing copied): Firefox `ArcMigrationUtils.sys.mjs` (MPL-2.0)
and Zen `ZenMigrationUtils.sys.mjs` (MPL-2.0). The test data is synthetic. We never read real Arc data.

## Decision

Three files, loaded by the autoconfig loader:

| File | Does |
|---|---|
| `chrome/arc/arc-import.sys.mjs` | Shared module. Parses the sidebar, reads and inserts history, writes the bookmark copy. |
| `chrome/arc/arc-import.uc.js` | Menu items, the dialog, spaces and tabs in the window. |
| `chrome/arc/arc-import.uc.css` | The dialog. |

`arc-spaces.uc.js` gets one new API function: `arcSpaces.refresh()` (show and hide the tabs again).

### Entry points and dialog

- "Import from Arc…" in the Tools menu (before Browser Tools) and in the context menu of a space icon.
- A modal HTML `<dialog>` in the browser window. It is in screenshots (a XUL panel is not).
- Checkboxes: "Spaces and pinned tabs" (with "Also save them as bookmarks"), "History". All on by default.
- Paths: the sidebar file (default `…/Arc/StorableSidebar.json`) and the history source (default `…/Arc/User Data`).
  "Choose…" opens a file picker (a file for the sidebar, a folder for history). A typed path also works.
  A history folder means all profiles in it (`<folder>/*/History`). A history file means that one file.
- A status line shows the progress and, at the end, the summary:
  "Imported: 3 spaces, 7 tabs, 3 pinned tabs, 10 bookmarks, 1,205 history entries." A second line lists what was
  already in Firefox. Errors (for example "Not found: <path>") go on more lines. The rest of the import continues.

### Spaces: tabs and a bookmark copy

We use both: tabs are the main result, and bookmarks keep the folders.

| Arc | Firefox |
|---|---|
| Space | One of our spaces. Same name, same emoji. An untitled space becomes "Space N". No emoji: the default icon of 0004. |
| Space colour | Nearest hue in our palette (0004). Grey for no colour, low saturation (< 18 %), near white or near black. Gradient: the first colour. |
| Pinned tab of a space | A tab in that space. It is not loaded (`createLazyBrowser`) until the user selects it. |
| Folder, split view | Flattened: its tabs open in the space, in sidebar order. |
| Favourite (top app) | A Firefox pinned tab in the current window. Pinned tabs show in all spaces (0004). Folders flattened, a duplicate URL once. |
| Unpinned tabs, Little Arc | Not imported. Arc archives unpinned tabs itself; they are not a saved set. |
| Non-web URLs (`chrome:`, `arc:`) | Skipped. Tabs keep `http:`, `https:` and `file:`. |

Why tabs: in our Spaces a space *is* its tabs. Unloaded tabs cost almost no memory, and session restore keeps them.
Why also bookmarks: our tab list has no folders, and a tab is lost when the user closes it. The copy is in
"Other Bookmarks / Imported from Arc": "Favourites", then one folder per space ("💼 Work") with the Arc folders inside.
The user can turn the copy off.

Update (0006): Arc folders now become our folders (Firefox tab groups). The table above is the version 1 behaviour.

Update (0007): Favourites become Essentials. The importer sets their Essential URL. A re-import also matches an
Essential by its Essential URL, and any tab of the window by its Arc id.

### History

- Each History file is copied (with `-journal`, `-wal`, `-shm` if they exist) to a new temporary folder, read with
  `Sqlite.sys.mjs`, and the folder is deleted. Arc can lock the original while it runs. A copy taken while Arc writes
  can miss the last visits, so the dialog tells the user to quit Arc first.
- The SQL query converts the time to milliseconds since 1970 (`visit_time / 1000 - 11644473600000`). The raw value is
  above 2^53 and loses precision as a JS number.
- Skipped: non-`http(s)` URLs, subframe visits (core transition 3 and 4), visits in the future, the same visit twice.
- Pages of all profiles merge by URL.
- Update (0013): each Arc profile other than the default gets one Firefox container. Its spaces use it.
- Transitions: typed, generated, keyword → `TRANSITION_TYPED`; auto bookmark → `BOOKMARK`; reload → `RELOAD`;
  others → `LINK`.
- `PlacesUtils.history.insertMany` in batches of 500 pages. The status line shows "History: N of M pages".

### Re-run safe

| What | How a second import finds it |
|---|---|
| Space | Pref `arc.import.spaces`: Arc space id → our space id. A renamed space still matches. If the mapped space is gone, a space with the same name matches; else a new space. A matched space keeps the user's name, icon and colour. |
| Tab in a space | SessionStore tab value `arcImportId` (Arc item id) or the same URL, in that space, in any window. |
| Pinned tab | Same `arcImportId` or URL among the pinned tabs of the window. |
| Bookmark | A folder with the same title and a bookmark with the same URL in that folder. Only missing ones are added. |
| History visit | Before each batch, a query reads the visit dates of these URLs from `moz_historyvisits`. A visit with the same URL and the same millisecond is skipped. `insertMany` does not do this itself: a test showed that it stores the same visit twice. |

### Security

- No passwords, cookies, Keychain or other Arc files. Only the two files above, and only after the user clicks Import.
- No network calls. Imported tabs are not loaded until the user selects them.
- The temporary History copy is deleted after the read, also on errors.

## Tests

`harness/arc_import_test.py` (fresh profile, `.ff-app` copy). It makes a synthetic Arc folder in a temporary folder:
`harness/fixtures/arc/StorableSidebar.json` and two Chromium History files (two profiles, 1,200 bulk pages for batches).

- the Tools menu item and the space menu item open the dialog; the default paths point to the Arc folder;
- the import through the dialog (Import button): spaces with names, emoji and colours, tabs per space in order
  (nested folder, split view), titles, Favourites as pinned tabs, no unpinned or Little Arc tabs, hidden state;
- the bookmark tree;
- history: titles, visit dates in ms, transitions, merged profiles, skipped URLs and visits, 1,200 bulk visits;
- the summary in the dialog;
- after a rename of a space, a second import adds nothing (spaces, tabs, bookmarks, history) and the summary says so;
- bad paths give "Not found" errors and change nothing.

Screenshots: `shots/arc-import/` (`dialog.png`, `summary.png`, `space-tabs.png`).

## Costs and risks

- **Arc format.** Arc has no public format. A change in Arc can break the parser. The parser skips what it does not
  know, so the worst case is an import with fewer items.
- **Pinned tabs per window.** Favourites go to the window where the user runs the import.
- **Tabs and session restore.** Without "Open previous windows and tabs", Firefox closes the imported tabs at quit.
  The bookmark copy keeps them.
- **History size.** Chromium keeps about 90 days. 100,000 visits take some seconds; the UI stays usable.
- **Our palette has 9 colours.** Arc colours are free. The nearest hue can differ from the Arc look.
