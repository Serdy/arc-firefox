# 0006 — Folders and Live Folders

Status: accepted
Date: 2026-11-26

## Context

Arc has folders in the tab list of each space. A folder has a name and an icon, it opens and closes, and tabs move
into and out of it. Arc also has Live Folders: a "GitHub Pull Requests" folder follows the user's open pull requests.
A new pull request gets a tab, and the tab of a closed pull request goes.

Our Spaces (0004) and the Arc import (0005) had no folders. The importer flattened Arc folders into the space.
0005 also said that 0004 does not handle Firefox tab groups together with hidden tabs.

Arc behaviour, from public sources only:

- The Arc help center ("Live Folders") describes GitHub Live Folders: they collect the user's pull requests from
  github.com. GitHub Enterprise on another host does not work.
- Launch coverage (TechCrunch, April 2024): the folder shows pull requests that the user created, is assigned to,
  or has a review request for. Guides show the filters "Created by Me" and "Review Requests".

Zen (MPL-2.0, read only, nothing copied) has live folders in `src/zen/live-folders/`. Its GitHub provider reads
`https://github.com/pulls?q=…` with the cookies of the user's github.com session, parses the page, and keeps a list
of closed ("dismissed") items. We used the same idea and wrote our own code.

## Decision 1: a folder is a Firefox tab group

Firefox 160 has native tab groups. In vertical tabs a group is a label row with its tabs under it, and it collapses.

| Need | Native tab group | Own folder element |
|---|---|---|
| Collapse, expand | Firefox (`group.collapsed`, click on the label) | Own code |
| Drag a tab in and out | Firefox drag and drop (drop on a tab in the group, on a collapsed label, out of the group) | Own drag code next to the Firefox drag code of the tab strip. The two fight. |
| Session restore | Firefox keeps the group id, name, colour, collapsed state and the tabs | Own state, own restore order |
| Move to another window | Firefox (`adoptTabGroup`), same group id | Own code |
| Extensions, `browser.tabGroups` | Work | Do not see our folders |

We use native tab groups. Our code adds only what Firefox does not have.

### What Firefox does not handle, and how we fix it

| Problem | Fix |
|---|---|
| A group with all tabs hidden (another space) still shows its label. | `arc-spaces.uc.js` gives a group of another space the attribute `[arc-other-space]`. CSS hides it. |
| The drag code counts the label of every group as a drop target, also a hidden one. | `arc-spaces.uc.js` wraps the getters `dragAndDropElements` and `ariaFocusableItems` of the tab container on the instance. They skip labels of hidden groups and number the elements again (the drop code uses `elementIndex`). |
| Firefox removes a group when its last tab leaves. An Arc folder can be empty. | Each folder has one hidden "keeper" tab: a lazy `about:blank` tab with the SessionStore value `arcFolderKeeper`. It is always hidden, never selected, and not in `spaceTabs()`. Session restore keeps it. "Remove Folder" closes it. A keeper outside a group closes itself. |
| A group has no space. | The space of a group is the space of its keeper tab (else its first tab). A tab that joins a group (drag, "Add Tab to Group", "Move to Folder") gets the space of the group (`TabGrouped`). Not during session restore: the saved values are right and arrive later. "Move to Space" of a tab in a folder takes the tab out of the folder first. |
| The "+N" badge of a collapsed group counts the keeper. | CSS hides the badge for folders. |
| A group has no icon. | Pref `arc.folders`: `{groupId: {icon, live, arcImportId}}`. Firefox keeps the group id through restore and adoption. A group that is really removed (not adopted, not saved by "Save and Close Group") loses its entry. |
| Right-click on the label opens the Firefox group editor (name, colour). | A capture listener on the tab container opens our folder menu for a right-click on the label row. |

A group made with the Firefox UI ("Add Tab to New Group") gets a keeper and becomes a folder too.

### UI

| Where | What |
|---|---|
| Folder row | Folder icon (`chrome://global/skin/icons/folder.svg`), an emoji if the user set one, or the GitHub mark for a live folder. Name in the text colour, no pill, no group colour line, tabs indented 14 px. Only in the expanded vertical tab list. Click: collapse or expand (Firefox). |
| Folder menu (right-click on the row) | Rename…, Change Icon…, Collapse/Expand, New Subfolder…, (live folder:) Refresh Now, Log in to GitHub, Show (filters), Refresh Every, (other folders:) Make Live Folder → GitHub Pull Requests, Move Folder to Folder (Top Level, other folders of the space), Move Folder to Space, Remove Folder (Keep Tabs), Delete Folder and Tabs… |
| Tab context menu | "Move to Folder" after "Move to Space": the folders of the tab's space (subfolders indented), "New Folder…", "Remove from Folder". |
| Space menu | "New Folder…" and "New Live Folder → GitHub Pull Requests" for that space. |

Rename and icon use a prompt. The GitHub mark is Primer Octicons `mark-github-16` (MIT License, Copyright (c) GitHub
Inc.), inline in the CSS as a mask over the text colour.

## Decision 1a: subfolders

User request: "these should be subfolders". In Arc, a folder can be in a folder. Firefox tab groups do not nest:
a group cannot contain a group.

| Option | Result |
|---|---|
| One tab group per top folder; subfolders are our own rows between its tabs | Own collapse, own drag code, own session state for the inner rows. The problems of "own folder element" (Decision 1) come back. |
| **Each subfolder is a tab group of its own, with a parent id** | Firefox keeps collapse, drag, session restore and the keeper for each folder. We add the tree: order, indent, hide. |

We use a tab group per folder, with a parent id.

| Part | Decision |
|---|---|
| Tree | `arc.folders[groupId].parent` is the group id of the parent. A parent that is missing or in another space makes the folder a top-level folder. No cycles: "Move Folder to Folder" does not show the folder and its subfolders. Any depth. |
| Order | `arrange()` puts each subfolder right after its parent, after the parent's tabs and the subfolders before it. It runs after a create, a move, session restore, and `TabGroupMoved` (a user drag). A drag of a parent takes its subfolders with it. A subfolder dragged away comes back to its parent; the drag changes only its order among its siblings. |
| Look | `--arc-folder-depth` on the group. The row is indented 14 px per level, the tabs one level more. |
| Collapse | A collapsed folder collapses all its subfolders (Firefox collapse: the tabs hide, also for keyboard and drag). Their rows get `[arc-folder-hidden]` (CSS hides the row, the drag targets skip it). A subfolder that was open gets `reopen` in `arc.folders`. Expand opens it again; a subfolder that the user collapsed stays collapsed. Firefox shows the selected tab of a collapsed folder; this also applies to a subfolder. |
| Session restore | Firefox keeps the group ids, the order and the collapsed state. `arc.folders` keeps the parent ids. |
| Spaces | Each folder has its own keeper with the space. "Move Folder to Space" moves the subfolders too, and the folder leaves its parent. |
| Remove a parent | "Remove Folder (Keep Tabs)" and a folder that Firefox removes: the subfolders move up one level. "Delete Folder and Tabs…" with subfolders asks: "Delete All" (the subfolders and their tabs too), "Keep Subfolders" (they move up one level), or Cancel. |

## Decision 2: Live Folder "GitHub Pull Requests"

| Part | Decision |
|---|---|
| Data | `https://github.com/pulls?q=is:open is:pr archived:false sort:updated-desc <filter>`. One request per filter: `author:@me` ("Created by Me"), `review-requested:@me` ("Review Requested"), `assignee:@me` ("Assigned to Me"). All three are on by default (the Arc description). Results merge by `owner/repo#number`. |
| Parser | HTML: links to `/<owner>/<repo>/pull/<n>` (the title links of the rows; links to files, commits or comments do not match). JSON (if GitHub sends it): objects with a pull request `permalink` or `url` and a `title`. The parser does not depend on CSS class names. |
| Logged out | GitHub redirects `/pulls` to `/login`, or the page has an empty `user-login` meta tag, or the answer is 401/403/404. The folder gets a warning triangle. A click on it, or "Log in to GitHub" in the folder menu, opens `https://github.com/login` in a tab. The tabs do not change. |
| Error | Another status or a network error: the warning (click: try again). The tabs do not change. |
| Sync | A pull request that is not in the result: its tab closes. The selected tab stays until the next refresh. A new pull request: a new unloaded tab in the folder, with the pull request title. |
| Dismiss | The user closes an item tab, or drags it out of the folder: the id goes into `dismissed`. A refresh does not add it again. An id leaves `dismissed` when the pull request is no longer open. A dragged-out tab becomes a normal tab. |
| Interval | 5, 15 (default), 30 or 60 minutes. A timer each minute refreshes the live folders of the window that are due. Also 5 seconds after session restore. "Refresh Now" in the folder menu. |
| Make Live Folder | Converts a normal folder (for example an imported Arc folder). Its tabs with a pull request URL become items. |
| State | Pref `arc.folders`, entry `live`: provider, filters, interval, last refresh, status, dismissed ids. |

### Network and privacy

- Requests go **only to `https://github.com`**. A redirect to another host is cancelled.
- The request uses the **user's existing Firefox github.com session**: the cookies of the normal (not private, no
  container) context, through a channel with a github.com content principal and `SEC_COOKIES_INCLUDE`.
- **No token, no password, no cookie value is read or stored.** The module stores only the pull request ids
  (`owner/repo#n`) and the folder settings.
- At most 5 MB per answer, 30 s timeout, no cache.
- Tests set the pref `arc.livefolders.github.testBase` to a local mock server. The module accepts there only
  `http(s)://127.0.0.1` or `http(s)://localhost`. Without the pref the host is always github.com.

## Decision 3: the importer makes folders

| Arc | Before (0005) | Now |
|---|---|---|
| Folder in a space | Flattened | One of our folders, collapsed, in sidebar order |
| Folder in a folder | Flattened | A subfolder (Decision 1a), collapsed. The first version of this import made a flat folder "Parent / Child". |
| Empty folder | Skipped | An empty folder |
| Live folder | Flattened | A normal folder. See below. |
| Split view | Flattened | Flattened (no change) |
| Favourites folders | Flattened | Flattened (pinned tabs cannot be in a group) |

**Arc live folders.** No public source shows how `StorableSidebar.json` marks a live folder or its GitHub settings
(the Firefox and Zen Arc importers read only `data.tab`, `data.list` and `data.splitView`). So the importer makes a
normal folder with the saved tabs. The user converts it with "Make Live Folder → GitHub Pull Requests"; the pull
request tabs in it become items. The doc and the PR say so.

**Re-run safe.** A folder of an earlier import is found by its Arc id (`arcImportId` in `arc.folders`), else by the
same name and parent in the same space, else by the flat name "Parent / Child". Missing tabs go into it. A tab that exists in the space and is in no folder (an import
with version 0005) moves into its folder. A tab in a folder of the user stays where it is.

**Flat folders become subfolders.** A flat "Parent / Child" folder of the earlier import gets the name "Child" and
goes into "Parent", collapsed. It is the same tab group, so its tabs stay. An imported folder without a parent
(for example, the user removed the parent) goes back into the parent at the next import.

**After "Delete Space".** "Delete Space" with "Move Tabs" moves the tabs into the first space. That space cannot be
deleted. Before this fix, an import after a delete of all spaces opened new tabs in new spaces and folders, and the
old tabs stayed flat in the first space (user report: "I don't see PR folders"). Now the import finds an imported
tab in no folder by its Arc id, also in another space of the window. It moves the tab back into its space and folder.
A second copy of the same Arc tab in no folder is a duplicate: the import closes it, except the selected tab.

The bookmark copy (0005) does not change: it keeps the Arc folder tree. Empty folders are not added to it.

## Tests

`harness/folders_test.py` (fresh profile, `.ff-app` copy) and `harness/github_mock.py` (local mock of
`github.com/pulls` and `/login`; a cookie `user_session=ok` means logged in).

- "New Folder…" in the space menu: an empty folder with one hidden keeper;
- "Move to Folder": a new folder with the tab, into an existing folder, "Remove from Folder";
- collapse and expand with a click on the row (real mouse events);
- right-click on the row (real mouse events) opens our menu, not the Firefox group editor; rename, icon;
- spaces: folders of another space and their tabs are hidden; the drag and drop targets skip them and keep
  `elementIndex` in order; a tab that joins a folder with `group.addTabs` (the Firefox drop path for a collapsed
  folder) joins its space; "Move to Space" takes a tab out; "Move Folder to Space" moves the keeper too;
- live folder: logged out (warning, "Log in to GitHub" opens the login page, no cookie sent); logged in (one tab per
  pull request, three filters, duplicates once, only `/pulls` requests); refresh removes a closed pull request and
  adds a new one; a closed tab stays dismissed; filters change the searches; the interval and the timer; an error
  keeps the tabs; "Make Live Folder";
- "Remove Folder (Keep Tabs)", "Delete Folder and Tabs…" (cancel and OK);
- subfolders: "New Subfolder…" (three levels), indent, order, "Move to Folder" shows the tree; a click on the parent
  row hides its subfolders and their tabs, and the drag targets skip them; expand restores the open and the
  collapsed subfolders; "Move Folder to Folder" and "Top Level"; a moved parent takes its subfolders; a subfolder
  dragged away comes back; a space switch hides and shows the tree; "Move Folder to Space" moves the tree;
  "Delete Folder and Tabs…" of a parent: Cancel, "Keep Subfolders", "Delete All";
- restart with session restore: folders, spaces, tabs, collapsed state, icons, keepers, live folder settings,
  parents, order, hidden subfolder rows.

`harness/arc_import_test.py`: Arc folders become folders (a nested folder is a collapsed subfolder, empty folders
stay), a second import adds nothing, a flat "Parent / Child" folder becomes a subfolder (same folder, no duplicate
tabs), a tab of an 0005 import moves into its folder.

**Not automated: a real mouse drag.** A synthetic drag session reaches the Firefox drag code, but the drop position
comes from its animation code, and the synthetic events do not reach the "drop into group" branch (also without our
getter wrap). Drag and drop is Firefox code. The tests check our part of it: the drop targets, and the space of a tab
that joins a folder.

Screenshots: `shots/folders/`.

## Costs and risks

- **Firefox internals.** `tab-group` markup (`.tab-group-label-container`, `.tab-group-label-hover-highlight`),
  the getters `dragAndDropElements` and `ariaFocusableItems`, `TabGrouped`/`TabUngrouped` with the tab in
  `event.detail`, `SSWindowRestoring`. The harness tests find a change.
- **Subfolders are separate groups.** Extensions (`browser.tabGroups`) and Firefox UI (tab group list, "Move tab to
  group") see a flat list. A drag in Firefox can put a tab in no folder between a parent and its subfolder. It then shows
  between them, not indented.
- **Keeper tabs are real tabs.** Extensions and `about:` pages that list all tabs see a hidden `about:blank` tab per
  folder.
- **GitHub page format.** GitHub can change `/pulls`. The parser needs only pull request links. If GitHub moves the
  list to a script-rendered page without links, the folder gets no items; the error stays visible only if the status
  is not 200. Only the first result page (25 per filter) is read.
- **Pull request tabs are unloaded** until the user selects them. A refresh opens no page.
- **One window.** A live folder refreshes in the window that has it. A folder moved to another window keeps its
  settings (same group id).
