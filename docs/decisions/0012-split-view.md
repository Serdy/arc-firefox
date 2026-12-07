# 0012 — Split view

Status: accepted
Date: 2026-11-30

## Context

Arc shows two or more tabs side by side in one window (Split View). Public Arc help center pages
("Split View: View Multiple Tabs at Once", "Keyboard Shortcuts"):

- Open: right-click a tab → "Add Split View"; select tabs, then "Open in Split View"; `Ctrl+Shift+=`
  ("Add Split View"); `Ctrl+Shift+-` ("Close Split View"). The command bar has "Add Right Split" and similar commands.
- The sidebar shows a split as one row with the favicons and titles of all its tabs.
- Up to 4 panes, side by side or top and bottom.

Firefox 160 has a native split view (pref `browser.tabs.splitView.enabled`, default true):

| Part | Firefox 160 |
|---|---|
| Model | `<tab-split-view-wrapper>` in the tab strip with **2 tabs** (`chrome://browser/content/tabbrowser/tabsplitview.mjs`). `reverseTabs()` and `resetRightPanelWidth()` take exactly 2 panes. |
| Tab strip | The wrapper is one row: a grid with 2 columns, a favicon and title per tab. In a tab group the row is indented like a tab. |
| Content | `#tabbrowser-tabpanels[splitview]` is a flex row. The panels get `split-view-panel` and `split-view-panel-active`. A `split-view-splitter` between them resizes (attribute `width` on the left panel). **Side by side only**; no top and bottom layout. |
| Focus | A click in a pane selects its tab. The selected pane has an accent outline; the other pane has a small footer (URL and a "⋯" menu). |
| Close | A closed tab leaves the wrapper. With one tab left, the wrapper dissolves (`unsplitTabs("tab_close")`) and the tab stays as a normal tab. |
| Menus | Tab context menu: "Add Split View" (one tab: the new pane is the tab picker `about:opentabs`), "Open in Split View" (two tabs), "Separate Split View", "Reverse". |
| Keys | `key_addTabSplitView` and `key_separateTabSplitView` exist, but have no key (the user can set one in `about:keyboard`). |
| Session | SessionStore saves `splitViewId` per tab and the split list per window. The split view comes back after a restart. |
| Pinned tabs | Not allowed in a split view (`addTabs` skips them). |
| Hide | `hideTab` / `showTab` of one tab hides or shows both tabs and the wrapper. |

Zen (MPL-2.0, read only, nothing copied) turns the native split view off and has its own (`src/zen/split-view/`,
83 KB, patches of `Tabbrowser`, `AsyncTabSwitcher`, `SessionStore`). We do not patch Firefox.

## Decision

**We use the Firefox split view.** Our code adds only what the Arc behaviour needs and fixes the places where our
other features did not know the wrapper.

| Arc behaviour | Firefox | Our code |
|---|---|---|
| "Add Split View", "Open in Split View" in the tab menu | Yes | — |
| `Ctrl+Shift+=` / `Ctrl+Shift+-` | Commands without keys | `arc-split-view.uc.js`: own keyset |
| New pane with the command bar | New pane with the tab picker | The `Cmd+L` box opens on the picker pane |
| One sidebar row with both tabs | Yes | `arc-split-view.uc.css`: Arc row look |
| Rounded panes with a gap, active pane outline | Yes | Card radius, card shadow, 6 px gap |
| Resize with a drag handle | Yes (splitter) | — |
| Both tabs in one space, in one section | No (our values are per tab) | Sync of `arcSpace` and `arcSpacePinned` |
| Close one pane, the other stays | Yes | `Cmd+W` on a pinned pane of a space (below) |
| `Cmd+L`, `Cmd+T`, `Cmd+Shift+C` on the focused pane | Yes (the focused pane is the selected tab) | `about:opentabs` counts as an empty tab for the box |
| Session restore | Yes | — |
| Peek over a split view, Peek "Open in Split View" | No | `arc-peek.uc.js` |
| Drag a tab onto a tab or onto the page | No (a drop on a tab makes a tab group) | Drag to split (below) |
| 3–4 panes, top and bottom | No | **Not done.** See "Not covered". |

### Files

| File | Does |
|---|---|
| `chrome/arc/arc-split-view.uc.js` (new) | Keys, `open()` / `separate()` / `closePane()`, the `Cmd+W` wrap, the value sync, drag to split. API `window.arcSplitView`. |
| `chrome/arc/arc-split-view.uc.css` (new) | Row look in the Arc layout, panes as cards with a gap. |
| `chrome/arc/arc-space-pins.uc.js` | A new tab in a split view stays in its wrapper. A split view is one item; its first tab sets the section. Pin and Unpin act on both tabs. |
| `chrome/arc/arc-spaces.uc.js` | `spaceOf()` of a split tab is the space of the first tab. "Move to Space" moves both tabs. |
| `chrome/arc/arc-peek.uc.js`, `.uc.css` | Both panes stay under a Peek. "Open in Split View" button. |
| `chrome/arc/arc-essentials.uc.js` | `about:opentabs` is no Essential URL. |
| `chrome/arc/floating-urlbar.uc.js` | `about:opentabs` is an empty tab: `Cmd+L` there works like `Cmd+T`, and Enter loads in that pane. |

`scripts/install.sh` installs every `*.uc.js` and `*.uc.css`. No change was needed.

### The bug that the wrapper showed

Before this change, a split view made in the Arc layout dissolved at once. `arc-space-pins.uc.js` moves each new tab
to the top of the unpinned section (`placeNew()`, `gBrowser.moveTabBefore`). The picker tab of "Add Split View" is a
new tab, so it left the wrapper; with one tab left, Firefox dissolved the split view. Now `placeNew()` skips a tab
in a split view. The wrapper stays at the place of its first tab.

### Keys

| Keys (macOS) | Does | Conflicts checked |
|---|---|---|
| `Ctrl+Shift+=` (also `Ctrl+Shift++`) | Two selected tabs: a split view of both. Else: a split view of the current tab and a new pane with the tab picker; the new pane gets the focus and the `Cmd+L` box. In a split view: nothing (2 panes only). | Firefox zoom keys use `Cmd` (`accel`). No Firefox key uses `Ctrl+Shift+=`. Our spaces use `Ctrl+1..9`. |
| `Ctrl+Shift+-` (also `Ctrl+Shift+_`) | Separate the split view of the selected tab. Both tabs stay. | Zoom out is `Cmd+-`. |

With `Shift`, a US keyboard sends `+` and `_`, so each command has two `<key>` elements. On Linux and Windows `accel`
is `Ctrl`, and `Ctrl+Shift+=` is a zoom key there; the keys use `Alt+Shift` on these systems (as Spaces do).
Arc calls `Ctrl+Shift+-` "Close Split View". We separate the tabs and keep both: a closed tab is lost work, and
`Cmd+W` closes one pane.

### The new pane

Firefox "Add Split View" opens the tab picker `about:opentabs` in the new pane. It lists the open tabs and has a search
field. Arc opens its command bar. We keep the Firefox picker and open the `Cmd+L` box over it:

- `floating-urlbar.uc.js` treats `about:opentabs` as an empty tab. The box starts empty, and Enter loads the URL or the
  search in the picker pane (like `Cmd+T` on an empty tab). A tab switch result selects that tab.
- Esc closes the box; the picker stays. A click on a tab in the picker puts that tab into the pane (Firefox).
- The context menu item "Add Split View" opens the picker without the box (Firefox).

### Spaces, pinned section, folders

Our values are per tab: `arcSpace` (0004), `arcSpacePinned` (0008), the Essential URL of a space pin (0007).
A wrapper with two tabs in two spaces would fight: `hideTab` of one tab hides both tabs.

- **The first tab (left pane) decides.** `sync()` copies `arcSpace` and `arcSpacePinned` from the first tab to the
  other tab. A pinned tab gets its pinned URL (`arcEssentials.adopt`), an unpinned tab loses it (`forget`).
  It runs on `SplitViewCreated`, `SplitViewTabChange` and `SSWindowRestored`.
- `spaceOf()` (0004) and `isPinned()` (0008) read the first tab of a split view, so the order of events does not matter.
- "Move to Space" of one tab moves both tabs (a split in a folder leaves the folder: `ungroupSplitView`).
- "Pin Tab" and "Unpin Tab" of one tab change both tabs. The row moves above or below the divider (`normalize()`
  already moves the wrapper as one item).
- Folders (0006) are tab groups. Firefox keeps a split view in a group as one row. "Move to Folder" of a split tab
  moves the wrapper (`moveTabToExistingGroup`). Firefox fires `TabGrouped` per tab, so both tabs become pins.
- Essentials (Firefox pinned tabs) cannot be in a split view. "Add Split View" is disabled for them (Firefox).

### Cmd+W

`BrowserCommands.closeTabOrWindow` is wrapped (after Essentials and Peek, so it runs first):

| Selected tab | Cmd+W |
|---|---|
| A pane of a split view, no other selected tabs, no Peek | `closePane()`: the other pane gets the focus. An unpinned tab closes. Firefox dissolves the split view; the other tab stays as a normal tab in its place. |
| A pinned pane (space pin, 0008) | The tab leaves the split view (`unsplitTabs`), the other pane gets the focus, then the Essentials rule runs: back to the pinned URL, unloaded (0007). Both tabs stay in the pinned section. |
| A Peek over a pane | The Peek closes (0009). |
| More than one selected tab | Firefox. |

### Peek (0009)

- **Peek over a split view.** A Peek selects its own tab. The split view then suspends its panels (`TabSelect` removes
  `split-view-panel-active`), and the Peek showed a black backdrop. `adopt()` now keeps all panes of the parent's
  split view: it sets the class again after the select, and the tab switcher keeps all their browsers active.
  `unstyle()` does not remove the class from the panels of the active split view (Firefox shows them again when the
  parent is selected).
- `#tabbrowser-tabpanels[splitview]` is a flex row. The Peek panel gets `position: absolute; inset: 0` there, so it
  covers both panes. This also applies when a split view of another tab is suspended.
- **"Open in Split View"** (fourth button, Firefox icon `split-view-right-16.svg`): the Peek tab becomes a normal tab
  (like "Open as Tab") and goes into a split view with its parent; the Peek page gets the focus. Not shown when the
  parent cannot split: an Essential (Firefox pinned tab), or a tab that is already in a split view (2 panes).
  For a Peek from an Essential, use "Open as Tab".

### Look

| Part | Value |
|---|---|
| Row | Our tab row look (0003): 8 px radius, hover tint, the selected look for the whole row when a pane is selected (also under a Peek). The focused pane is a lighter half. A thin line between the halves. |
| Panes | `--arc-card-radius` (10 px), `--arc-card-shadow`, a 6 px gap (the splitter). The focused pane keeps the Firefox accent outline. |
| Footer | The Firefox footer (URL and "⋯") of the other pane stays. |

Only in the Arc layout (`:root[arc-sidebar]`). Elsewhere Firefox keeps its look. Variables at the top of the CSS.

### Auto-hide (0003)

The panes fill the card area. The sidebar overlay slides in over them. No code was needed.

## Drag to split

Date: 2026-11-30. User request: "split must work when I drag a tab onto a tab". Arc and Zen also split when a tab is
dropped on the page.

### What Firefox does

- A tab drag in the tab strip is a "move": Firefox moves the dragged row with the pointer and moves the other rows out
  of the way (`drag-and-drop.js`, `_animateTabMove`). A row moves when the dragged row covers more than
  `browser.tabs.dragDrop.moveOverThresholdPercent` (80 %) of it.
- **Firefox already has a "drop on a tab" gesture: a new tab group.** The dragged row covers more than 20 %
  (100 % − 80 %) of a tab that is not in a group, the pointer stops for `browser.tabs.dragDrop.createGroup.delayMS`
  (240 ms), and the row gets `dragover-groupTarget`. A drop makes a tab group of both tabs.
- Firefox selects a tab on mousedown. During the drag, the page shows the dragged tab.
- A tab dropped on the page is not accepted. Far from the tab strip, Firefox moves the tab to a new window.

### Decision

| Part | Decision |
|---|---|
| Gesture | In the Arc layout, "hold a tab over a tab" opens a split view, not a tab group. A folder in Arc comes from the folder menu, not from a drop. |
| Zone | Like Zen (`ZenDragAndDrop.js`, `_handle_tabDragOverToSplit`): the row under the **pointer**. The pointer in the middle 50 % of the row: split. The top and bottom 25 % (`EDGE`): a normal reorder. |
| Rows stay | Firefox moves a row away when the dragged row covers 80 % of it, and that is in the middle of the row. So while the pointer is in the middle of a row, `_animateTabMove` (wrapped on the instance) moves only the dragged row; the other rows keep their place. At the edges the Firefox move goes on. At the first `dragover`, the dragged row is centred on the pointer (`_dragData.screenY`), so the Firefox move point is the same for each grab point (30 % into the next row, inside its middle). |
| Hold | 300 ms (`HOLD_MS`, the Zen default) from the time the pointer comes to the middle of a row. Pointer moves in the same middle do not start the time again (a hand is never still). A drag that only passes a row does not split. A drop before the mark shows is the Firefox drop: the tab goes to the gap that the list shows. |
| Mark | The target row gets `arc-split-target="split"`: accent outline, light accent fill, the Firefox split icon in the middle. The dragged row (over the target row) gets `arc-split-source="split"` and shrinks to the right half: the split view that the drop makes. |
| Drop | The target tab left, the dragged tab right, at the place of the target tab. The dragged tab gets the focus. The target tab decides the space and the section (the first tab, as before). |
| Targets | Tabs of the tab list, also in an open folder (the split view stays in the folder). Not: folder rows (a drop there goes into the folder, Firefox), Essentials, the Essentials grid, the divider of the pinned section. |
| Dragged item | One tab that can split. Not: several selected tabs, a split view row, an Essential, a copy drag (`Alt`), a tab from another window. These keep the Firefox behaviour (also the tab group). |
| Split view as target | Firefox split views have 2 panes (`reverseTabs`, `resetRightPanelWidth`). **Refuse.** The row gets `arc-split-target="full"` (red dashed outline); the dragged row is transparent. A drop there does nothing: the dragged tab stays in its place. Replace was not chosen: it puts a tab out of the split view that the user did not touch. |
| Page | A drop zone (`#arc-split-drop`) covers the page while a tab drag that can split is active. Over the page, the page shows the tab of before the mouse press again, and the half under the pointer gets an accent outline. Drop: the dragged tab goes to that half. The current tab keeps its place, its space and its section (`open(..., { at, lead })`). |
| Page, refused | The current tab is in a split view, or is an Essential: the zone shows a note ("Split View has 2 tabs. Drop on a tab instead.") and a red dashed outline. The drop does nothing (no new window). The current tab is the dragged tab: no zone, Firefox behaviour. |
| Auto-hide | The same code. The sidebar overlay stays while a drag is active (0003); the page zone is under the overlay. |
| Off | Pref `arc.splitview.dragToSplit` = `false` gives back the Firefox behaviour (tab group). Only in the Arc layout. |

The drop of a split is our own: a capture `drop` listener on the window runs before the Firefox drop code and before
the section rule of 0008. It does the Firefox clean-up (`_resetTabsAfterDrop`, `finishAnimateTabMove`), then
`addTabSplitView`. Firefox's own group trigger (`_triggerDragOverGrouping`) is wrapped on the instance: during a drag
that can split, it does nothing for tab rows. Folder rows (collapsed group labels) keep it.

### Fix 1: the dragged row was a toolbox height above the pointer

Date: 2026-11-30. User report on Firefox 161: "Nope, this does not work. If I move one tab on top of another, it
should combine both and create a split." The split worked only at one place.

Cause: at dragstart, Firefox makes the dragged row `position: absolute` with `top` = row top − tab list top
(`startTabDrag`). Firefox expects the containing block to start at the tab list top. In the Arc layout the toolbox
is on the sidebar top and the tab list starts under it, but the containing block (`#browser`, or the fixed
`#sidebar-container` with auto-hide) starts at the window top. So Firefox drew the dragged row and computed its row
moves 76 px (the toolbox height) above the pointer. The old zone came from the pointer and the grab point; the rows
moved by the Firefox place. The two matched only in a small band.

Fix: `arc-sidebar.uc.css` makes `#tabbrowser-tabs` the containing block (`position: relative`) in the Arc layout.
The dragged row is now under the pointer, and a normal reorder in the Arc layout is right too. The zone now follows
Zen (the row under the pointer, see the table above). The old tests used scripted events that hid the bug: the
Firefox row moves were wrong and looked like "no row animation in scripted drags".

## Not covered

- **3 or 4 panes.** Firefox 160 supports 2 tabs per split view. More panes need an own layout tree, own splitters and
  own session data (what Zen does in 83 KB with Firefox patches). Not cheap; not done.
- **Top and bottom layout.** The Firefox layout is a flex row. A column layout needs a vertical splitter that Firefox
  does not have (its splitter code reads widths only). Not done.
- **Pane size after a restart.** Firefox does not save the splitter position. The panes start at 50 % again.
- **A third pane by drag.** A drop on a split view is refused (2 panes, see "Drag to split").
- **The footer of a restored, unloaded pane** can show `about:blank` until the pane loads (Firefox).

## Tests

`harness/split_view_test.py` (fresh profile, `.ff-app` copy, a local HTTP server, no other network). Real mouse events
(`window.synthesizeMouseEvent`) and real key events (WebDriver in the chrome context).

- right-click a tab: "Add Split View" makes a split view with the picker; `Cmd+W` on the picker pane leaves the first
  tab as a normal tab; two selected tabs: "Open in Split View"; "Separate Split View" keeps both tabs;
- `Ctrl+Shift+=`: split view, picker pane focused, empty `Cmd+L` box; a typed URL loads in that pane; a second
  `Ctrl+Shift+=` adds nothing; `Ctrl+Shift+-` separates; the 4 keys exist;
- one sidebar row (both tabs on one line, both favicons), two panes side by side, both rendered;
- a splitter drag of 200 px resizes the panes;
- a click in each pane focuses it; `Cmd+L` shows its URL; `Cmd+Shift+C` copies its URL;
- `Cmd+W` closes the focused pane only;
- space pins: "Pin Tab" on one pane pins both, the row is in the pinned section; `Cmd+W` on a pinned pane keeps and
  unloads the tab; a pinned tab and an unpinned tab: the section of the first tab;
- folders: "Move to Folder" moves the split view as one row;
- spaces: a space switch hides and shows the row; "Move to Space" moves both tabs;
- Peek over a split view: both panes stay shown and active, the card covers both, Esc gives the split view back;
  a Peek from a normal tab: "Open in Split View";
- auto-hide: the panes fill the window;
- restart with session restore: all split views, the active one, the pinned section, the spaces, the folder.

Screenshots: `shots/split-view/` (dark and light).

`harness/split_drag_test.py`: drag to split. Trusted drag events through the pres shell
(`startDragSessionForTests`, `windowUtils.dispatchDOMEventViaPresShellForTesting`, the DataTransfer of the drag
session), as `EventUtils.sendDragEvent` in the Firefox browser tests. The Firefox tab drag code runs as for a mouse
drag: the dragged row follows the pointer and the other rows move. The `dragend` gets the drop result as from the
platform (`move` when a drop handler took the drop, else `none`). Each step takes the target place of now.

- zone logic (direct calls): the pointer in the middle or at an edge of a row, page half;
- a tab held over the middle of a tab, with the pointer moving 3 px up and down: the dragged row is under the
  pointer; the split mark and the half row; no Firefox group mark (its trigger is called directly);
  the drop: target left, dragged tab right, focused, one row, no tab group;
- the near edge of a row: no mark, no tab group, the order stays; the far edge: the Firefox reorder (after the row);
  the middle without a hold: no mark, the tab goes back to its gap;
- a split view as target: the "full" mark; the drop changes nothing;
- a tab in an open folder: the split view stays in the folder; a collapsed folder row: no mark, no split view;
- the divider of the pinned section: no mark, the drop pins the tab (0008); the Essentials grid: no mark, the drop
  makes an Essential (0007);
- page: left half and right half, the current tab shown during the drag, its place and its section kept;
  refused (current tab in a split view): note, no new pane, no new window; the dragged tab is the current tab: no zone;
- auto-hide sidebar: the same split;
- pref off: no marks, no zone, the Firefox group trigger works again.

Screenshots: `shots/split-drag/` (dark and light).

## Costs and risks

- **Firefox internals.** `tab-split-view-wrapper` and its events (`SplitViewCreated`, `SplitViewTabChange`),
  `gBrowser.addTabSplitView`, `splitViews`, `activeSplitView`, `unsplitTabs`, `ungroupSplitView`, the panel classes
  `split-view-panel` / `split-view-panel-active`, `#tabbrowser-tabpanels[splitview]`, `.split-view-splitter`,
  `about:opentabs`. Split view is new in Firefox; Mozilla can change it. The harness test finds a change.
- **The first tab decides** the space and the section. A user who puts a pinned tab into the right pane of an unpinned
  tab gets an unpinned split view. Pin it again to pin both.
- **Telemetry.** Firefox records split view use (Glean) like for all Firefox users. We call `addTabSplitView` with the
  Firefox trigger names. A drag split uses the trigger `drag_and_drop`.
- **Drag internals.** `tabContainer.tabDragAndDrop` (`_animateTabMove`, `_triggerDragOverGrouping`,
  `_clearDragOverGroupingTimer`, `_resetTabsAfterDrop`, `_tabDropIndicator`, `finishAnimateTabMove`,
  `finishMoveTogetherSelectedTabs`), `tab._dragData` (`screenY`, `animLastScreenPos`, `translatePos`,
  `shouldCreateGroupOnDrop`, `fromTabList`), `dragAndDropElements`, `#pinned-drop-indicator`, and the `top` rule of
  `startTabDrag` (fix 1).
  `split_drag_test.py` finds a change.
- **No more "drop on a tab = new tab group"** in the Arc layout for one dragged tab. The pref turns it back on.

## References (read only, nothing copied)

- Arc help center: "Split View: View Multiple Tabs at Once", "Keyboard Shortcuts" (resources.arc.net).
- Firefox 160: `tabsplitview.mjs`, `Tabbrowser.sys.mjs` (`addTabSplitView`, `showSplitViewPanels`), `tabbox.js`
  (splitter), `content-area.css`, `tabs.css`, `browser-commands.js` (`addTabSplitView`).
- Zen (MPL-2.0): `src/zen/split-view/ZenViewSplitter.mjs`. Zen turns the native split view off; we use it.
