# 0008 — Pinned tabs of a space (space pins)

Status: accepted
Date: 2026-11-27

## Context

In Arc, the sidebar of one space has this order, from the top:

1. Favourites (our Essentials, 0007): a grid, the same in all spaces.
2. The space name with its emoji.
3. The pinned tabs and folders of the space. They stay. Closing one only unloads it and takes it back to its
   pinned URL.
4. A divider line with "↓ Clear".
5. "+ New Tab".
6. The unpinned ("today") tabs. "Clear" closes them. Arc archives an unpinned tab after 12 hours without use.

Before this change, all tabs of a space were one flat list. "+ New Tab" was at the end, there was no divider, and
the tab context menu had "Add to Essentials" only. The Arc import (0005) opened the Arc pinned tabs as normal tabs.

Zen (MPL-2.0, read only, nothing copied): `src/zen/tabs/ZenPinnedTabManager.mjs` and
`src/zen/spaces/ZenSpace.mjs`. Zen moves the pinned tabs of a space into an own DOM section and patches `Tabbrowser`.
We do not patch Firefox.

## Decision 1: a space pin is a normal tab with a SessionStore value

| Option | Result |
|---|---|
| Firefox pinned tab | Taken: Firefox pinned tabs are the Essentials (0007). They show in all spaces and in a grid. |
| Own list of pinned URLs (pref) | The tab and the list can differ; own restore code; extensions do not see it. |
| **Normal tab + SessionStore tab value** | Session restore, Undo Close Tab and the move to another window keep it. The tab stays a normal Firefox tab in the tab list of its space. |

| Value | Where | Meaning |
|---|---|---|
| `arcSpacePinned` = `"1"` | SessionStore tab value | The tab is in the pinned section of its space. |
| `arcSpacePinned` = `"0"` | SessionStore tab value | The user unpinned it. The migration does not pin it again. |
| no value | | An unpinned tab. |

- A tab in a folder (a tab group, 0006) is always in the pinned section. Folders live in the pinned section.
  A tab that joins a folder gets `"1"`.
- "Pin Tab" (space pin) and "Add to Essentials" (Firefox pin) are two items. A tab that becomes an Essential loses
  its `arcSpacePinned` value.

## Decision 2: the order of the tab list is the section

Firefox has one tab list (`#tabbrowser-arrowscrollbox`) for all spaces. Tabs of other spaces are hidden (0004).
The rule: **in each space, all pinned items come before all unpinned tabs.** An item is a tab, a folder or a split
view. `normalize()` keeps the rule after each change: an unpinned tab above the last pinned item of its space moves
to just after that item (the top of the unpinned section). Both sections keep their order. A tab that becomes pinned
therefore goes to the end of the pinned section, and an unpinned tab goes to the top of the unpinned tabs.

## Decision 3: the divider is our element in the Firefox tab list

| Option | Result |
|---|---|
| CSS on the first unpinned tab (`::before`) | No real buttons for "Clear" and "+ New Tab"; no place when the unpinned section is empty. |
| An element outside the tab list | It cannot be between two tabs, and it does not scroll with them. |
| **A `vbox#arc-pins-divider` in `#tabbrowser-arrowscrollbox`** | Real buttons, scrolls with the tabs, works with an empty section. |

- The script puts the divider after the last pinned item of the active space, else before its first unpinned tab,
  else at the end (before Firefox's `#tabbrowser-arrowscrollbox-periphery`).
- **`gBrowser.tabs` must not include it.** Firefox makes `allTabs` from the children of the tab list (it removes only
  the last child, the periphery). The script defines `allTabs` on the tab container: the Firefox getter, without
  the divider (the result is cached while the Firefox array is the same). `dragAndDropElements`,
  `ariaFocusableItems`, `allGroups` and `allSplitViews` already skip elements that are no tab, group or split view.
- The divider has a line, "↓ Clear" (hidden with no unpinned tabs) and "+ New Tab". "+ New Tab" uses the command of
  the Arc layout (`cmd_arcSidebarNewTab`, 0003): it opens the Cmd+T box. The Firefox "+ New Tab" buttons are hidden
  in the Arc layout.
- The space header (`hbox#arc-space-header`: emoji and name) is before the tab list, under the Essentials grid.
  Right-click on it opens the space menu (0004).
- Only in the Arc layout (`:root[arc-sidebar]`). With horizontal tabs or a collapsed sidebar, header and divider are
  hidden; the values and the order stay.

## Decision 4: new tabs

| Case | Place |
|---|---|
| Cmd+T box, "+ New Tab", an external link, an unrelated tab | The top of the unpinned section (Arc). Firefox puts them at the end; the script moves them. |
| A link or "New Tab Below" from an unpinned tab | Where Firefox puts it: after that tab. |
| A link from a pinned tab | The top of the unpinned section. A new tab is never pinned. |
| A link from a tab in a folder | Firefox puts it into the folder. The script takes it out to the top of the unpinned section, like Arc. |
| "New Tab Below" on a tab in a folder, code that makes a folder with tabs | In the folder (pinned). |
| Session restore, Undo Close Tab | The saved value and place. |

Only in the Arc layout. With horizontal tabs or a collapsed sidebar, a new tab keeps the Firefox place.

The script decides after the code that opened the tab has run (a microtask after `TabOpen`): the import, folders and
live folders set their values right after `addTrustedTab`. It wraps `gBrowser.addTab` to know which tabs Firefox
opened at a given place (an index, a related tab).

## Decision 5: drag and drop

The pointer position at the drop sets the section: above the middle of the divider line is pinned, below is
unpinned. A capture listener for `drop` on the tab container reads it before the Firefox drop code runs.
The Firefox drop code then moves the tab.

Firefox finds the drop place from the sizes of the tabs. It does not know the divider rows, so near the divider its
place can be one row off. **A tab that changes its section goes where the pointer was**, among the other items of
that section. The script reads their places at the drop, without the Firefox drag animation (the `translate` on each
tab). In the same section the Firefox place stays.

- A drop on the Essentials grid makes an Essential (Firefox code, 0007).
- An Essential dropped on the tab list becomes a normal tab (Firefox). Above the line it is a space pin.
- A drop into a folder: the tab joins the folder and is pinned.

## Decision 6: a space pin remembers its URL (code of 0007)

`arc-essentials.uc.js` now works on "kept" tabs: an Essential or a space pin. The same code and the same tab values
(`arcEssentialUrl`, `arcEssentialLanding`, `arcEssentialIcon`) give:

- the URL when the tab becomes a pin (its current page; the Arc URL for an import),
- the dot (`[arc-essential-changed]`): for a pinned row a 4 px dot before the icon,
- "Reset to Pinned URL" and "Replace Pinned URL with Current" (the labels say "Essential" for Essentials),
- **Cmd+W**: the tab goes back to its pinned URL, unloads, and the last used visible tab that is no Essential gets
  the focus. The tab stays in its section.
- **The close button of a pinned row does the same as Cmd+W.** It shows a minus, like Arc. A capture listener for
  `click` on the tab container stops the Firefox close for a space pin. "Close Tab" in the context menu and a middle
  click still close the tab.

"Unpin Tab" removes the URL values.

## Decision 7: Clear and auto-archive

The user decided: auto-archive is on, 12 hours.

| Part | Decision |
|---|---|
| Clear | Closes the unpinned tabs of the active space (also unloaded ones). Pinned tabs, folders and Essentials stay. Undo Close Tab brings a tab back. |
| Auto-archive | Every 10 minutes (and 1 minute after the window opens) each window closes its unpinned tabs that were not used for `arc.spaces.archiveHours` hours. Pref default 12; 0 turns it off. |
| Not archived | The selected tab, multi-selected tabs, a tab that plays sound, pinned tabs, tabs in folders, Essentials. |
| First start | Pref `arc.spaces.archiveSince` is the time of the first check. The age of a tab counts from this time at the earliest. An update does not close old tabs at once. |
| Where they go | Firefox "Recently Closed Tabs" (History menu, Cmd+Shift+T). Firefox keeps 25 (`browser.sessionstore.max_tabs_undo`). Arc keeps an own archive; we do not. |
| `beforeunload` | Skipped for archive (`skipPermitUnload`): a prompt at a random time is worse. The session keeps form data of the closed tab. |

## Decision 8: Arc import and migration

| Case | Result |
|---|---|
| Import | Arc pinned tabs and folders of a space go into the pinned section. Each tab gets `"1"` and its Arc URL as pinned URL. |
| Re-import | The import finds the tabs (0005); it adds nothing. |
| Tabs of an earlier import (flat, no value) | They get `"1"` and their URL (`migrate()`): at each window start and after each import. |
| Tabs in folders with no value | The same. |
| A tab that the user unpinned (`"0"`) | Stays unpinned. |

The import summary says "N tabs moved to the pinned section".

## Spaces, restart, auto-hide

- Each space has its own sections. The header shows the active space. A space switch places the divider again.
- Restart: session restore keeps the values and the order. Update: space pins and folders come back also without
  "Open previous windows and tabs" and after the last window closed (0020). Unpinned tabs need that setting.
- The auto-hide overlay (0003) shows the header, the sections and the divider: they are inside the sidebar.

## Files

| File | Does |
|---|---|
| `chrome/arc/arc-space-pins.uc.js` | Values, order, header, divider, Clear, New Tab place, drag rule, close button, menu, archive, migration. |
| `chrome/arc/arc-space-pins.uc.css` | Header, divider, "+ New Tab", the minus and the dot of pinned rows. |
| `chrome/arc/arc-essentials.uc.js` | The pinned URL code works on space pins too. |
| `chrome/arc/arc-spaces.uc.js` | Calls `arcSpacePins.refresh()` after each space change. |
| `chrome/arc/arc-import.uc.js` | Imported tabs are space pins; the migration after the import. |

## Tests

`harness/space_pins_test.py` (fresh profile, `.ff-app` copy, local HTTP server, no other network):

- layout: header, pinned rows, divider, "+ New Tab", unpinned rows, top to bottom; `gBrowser.tabs` has only tabs;
- tab context menu with real right-click events: "Pin Tab", "Unpin Tab" next to "Add to Essentials";
- drag across the divider (scripted drag events through the Firefox drop code): pin, unpin, a drop just above the line;
- "+ New Tab" (real click) opens the Cmd+T box; the new tab is the first unpinned tab; "New Tab Below"; a link of a pin;
- the dot, "Reset to Pinned URL", "Replace Pinned URL with Current";
- Cmd+W and the close button (real click): the pin stays, unloads, is back on its URL, no request;
- folders in the pinned section; "Move to Folder" pins the tab;
- spaces: own sections and header; Ctrl+1;
- auto-hide overlay: the sections show, "+ New Tab" works in the overlay;
- Clear (real click), Undo Close Tab;
- auto-archive: 12 hours, the first 12 hours after an update, pref 0, pins stay, Recently Closed Tabs;
- restart with session restore: sections, order, URLs, the dot; migration of tabs of an older import.

`harness/arc_import_test.py`: imported tabs are space pins with their Arc URL; the migration of flat tabs; an
unpinned tab stays unpinned; re-import changes nothing.

**Drag is scripted.** Real OS drag sessions are not possible in the harness (see 0007). The drop goes through the
Firefox drop code with `startDragSessionForTests`.

Screenshots: `shots/space-pins/` (dark and light).

## Costs and risks

- **Firefox internals.** `allTabs` (redefined on the tab container), `#tabbrowser-arrowscrollbox-periphery`,
  `gBrowser.addTab` (wrapped), `moveTabBefore`/`moveTabAfter`, `tab._dragData.movingTabs`, the tab drop data type
  `application/x-moz-tabbrowser-tab`, `.tab-close-button`. The harness tests find a change.
- **A foreign element in the tab list.** Firefox code that walks `arrowScrollbox.children` and expects only tabs can
  break. Firefox 160 has one such place (`allTabs`); the script filters it.
- **Drag animation.** During a drag, Firefox moves the tab rows by one row height; the divider does not move.
  The drop result is right; the animation near the divider is a little off.
- **Auto-archive closes tabs.** They are in "Recently Closed Tabs" (25 at most). The pref turns it off.
