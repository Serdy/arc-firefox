# 0007 — Essentials (Arc Favourites)

Status: accepted
Date: 2026-11-27

## Context

In Arc, Favourites are a grid of large site icons at the top of the sidebar, above the tabs of the space.
They show in all spaces. A click opens or selects the site, and the tab keeps its state. Zen calls them Essentials.

Before this change:

- Spaces (0004) keep Firefox pinned tabs visible in all spaces.
- The Arc import (0005) makes each Arc Favourite a Firefox pinned tab.
- Firefox 160 shows pinned tabs in expanded vertical tabs as a small icon grid (`#pinned-tabs-container`,
  `grid-template-columns: repeat(auto-fit, …)`). Its drag code pins a tab dropped on the grid, unpins a pinned
  tab dropped on the tab list, and reorders tiles in the grid.

Zen (MPL-2.0, read only, nothing copied): `src/zen/tabs/ZenPinnedTabManager.mjs` (reset to the pinned URL,
replace the pinned URL, close shortcut behaviour), `src/zen/tabs/zen-tabs/vertical-tabs.css`
(`.zen-essentials-container`). Zen patches `Tabbrowser` and `SessionStore` for a separate essentials section.

## Decision: an Essential is a Firefox pinned tab

| Need | Firefox pinned tab | Own Essentials list |
|---|---|---|
| Visible in all spaces | Yes (`hideTab` refuses pinned tabs, 0004) | Own show and hide code |
| Drag a tab into the grid, out of it, reorder | Firefox drag code | Own drag code next to the Firefox code |
| Survives a restart | Yes. Firefox restores pinned tabs also without "Open previous windows and tabs". | Own state |
| Arc import | Already pinned tabs (0005) | Migration |
| Extensions (`tabs.update({pinned})`) | Work | Do not see Essentials |

We use pinned tabs. "Pin Tab" and "Add to Essentials" are the same action. Since 0014 each container has its own
grid (pref `arc.essentials.perContainer`, default true): a space shows the Essentials of its container.

## Files

| File | Does |
|---|---|
| `chrome/arc/arc-essentials.uc.js` | Essential URL, the dot, the tab context menu, Cmd+W, icons of unloaded tiles, the column count. |
| `chrome/arc/arc-essentials.uc.css` | The tile grid. |
| `chrome/arc/arc-import.uc.js` | Favourites become Essentials with their Essential URL; a re-import adds none twice. |

`scripts/install.sh` installs every `*.uc.js` and `*.uc.css`. No change was needed.

## The grid

Only in the Arc layout (`:root[arc-sidebar]`, expanded vertical tabs, 0003). Elsewhere Firefox keeps its own look.

| Part | Decision |
|---|---|
| Place | The Firefox pinned container: at the top of the sidebar, under the toolbox and the URL pill, above the tab list. The auto-hide overlay (0003) shows it, because it is inside the sidebar. |
| Columns | `--arc-essentials-columns`: 4, or 3 when the grid is narrower than 196 px. The script sets it with a `ResizeObserver`. |
| Tile | 44 px high, the width of a column, 10 px radius. Favicon 20 px, no title, no close button. |
| Colours | Light: `rgb(255 255 255 / 0.32)`, hover 0.5, selected 0.85 with a small shadow. Dark: 0.07, 0.12, 0.2. All values are variables at the top of the CSS. |
| Gap | 6 px, as padding inside each tile, not a grid gap. The Firefox drag code moves tiles by one tile width; with a grid gap the tiles in the drag animation are off by the gap. |
| Unloaded tile | The icon at 70 % opacity, in colour. Firefox makes an unloaded icon grey (`browser.tabs.fadeOutExplicitlyUnloadedTabs`); the grid turns that filter off, like Arc. |
| Audio | The Firefox speaker overlay (`.tab-icon-overlay[soundplaying]`) at the top right of the tile. A click on it mutes the tab (Firefox). |
| Divider | `#vertical-pinned-tabs-splitter` is hidden. Arc has no line between Favourites and tabs. |

## The Essential URL

Arc and Zen remember the URL of a Favourite. We do the same.

| Part | Decision |
|---|---|
| Storage | SessionStore tab value `arcEssentialUrl`. Session restore and the restore of pinned tabs keep it. |
| Set | When the tab becomes an Essential (`TabPinned`): its current URL. A pinned empty tab (`about:newtab`) gets the first real page it loads. The importer sets the Arc URL. |
| Removed | "Remove from Essentials" (unpin): the value goes. The tab joins the active space (0004). |
| Changed | A top-level location that is not the Essential URL gives `[arc-essential-changed]`. CSS draws a 4 px dot under the icon. The fragment (`#…`) does not count. |
| Redirect | A load that starts at the Essential URL and ends on another URL (http → https, `example.com` → `www.example.com`, a short link) stores that URL as `arcEssentialLanding`. It also counts as the Essential page. Only a channel whose `originalURI` is the Essential URL does this, so a later link is still a change. |
| Icon | SessionStore tab value `arcEssentialIcon`: the favicon (a `data:` URI, up to 64 KB) of the tab while it is on its Essential page. |

### Tab context menu

| Item | Shows for | Does |
|---|---|---|
| Add to Essentials | A tab that is no Essential | `gBrowser.pinTab` |
| Remove from Essentials | An Essential | `gBrowser.unpinTab` |
| Reset to Essential URL | A changed Essential | A loaded tab loads the Essential URL. An unloaded tab gets the URL in its saved state and stays unloaded. |
| Replace Essential URL with Current | A changed Essential | The current URL becomes the Essential URL. |

In vertical tabs the Firefox items "Pin Tab", "Unpin Tab", "Pin Selected Tabs" and "Unpin Selected Tabs" are hidden:
they do the same as our items. With horizontal tabs Firefox keeps its items. Multi-selected tabs: the items act on all
selected tabs.

## Cmd+W on an Essential (decision)

| Option | Result |
|---|---|
| Firefox 160 | Cmd+W on a selected pinned tab selects the first unpinned tab. The page stays loaded at its last URL. |
| Close | The Essential is gone. An Arc user loses a Favourite with one key. |
| **Reset, unload, switch (Arc, Zen option `reset-unload-switch`)** | The Essential stays. It goes back to its Essential URL and frees its memory. |

We use reset, unload, switch. `BrowserCommands.closeTabOrWindow` (the `cmd_close` command: Cmd+W and File → Close Tab)
is wrapped. When the selected tab is an Essential and no tabs are multi-selected:

1. The last used visible tab that is no Essential gets the focus (the active space only: other spaces are hidden).
   No such tab: a new tab opens in the active space.
2. `gBrowser.explicitUnloadTabs([tab])` unloads it (Firefox runs `beforeunload` first; a page can stop it).
3. If the tab left its Essential URL: its saved state gets one history entry, the Essential URL
   (`SessionStore.setTabState`; scroll, form data and session storage go). The dot goes, and the tile gets the
   Essential icon again.

The next click on the tile loads the Essential URL. A test checks that the unloaded tab makes no request.
Other close paths stay Firefox's: "Close Tab" in the context menu and a middle click close the tab. With more than one
tab selected, Cmd+W keeps the Firefox action (it does not close pinned tabs).

## Favicons

Only the Firefox cache, no favicon service. A loaded tile shows the icon that Firefox loads with the page. An unloaded
tile with no icon (for example an Arc import) gets, in this order:

1. `arcEssentialIcon` (the icon of an earlier visit),
2. `PlacesUtils.favicons.getFaviconForPage(essentialUrl)`: the Places favicon database,
3. nothing: the Firefox default icon.

Steps 1 and 2 read local data only. Places does not keep every favicon (for example one sent with
`Cache-Control: no-store`); step 1 covers that.

## Spaces and auto-hide

- Pinned tabs are not in any space. A click on a tile selects the tab and keeps the active space. Arc does the same.
- Essentials per container (0014): a space shows the grid of its container. Spaces with no container share the
  default grid. The Essentials of other grids are hidden.
- Closing the last visible tab of a space with an Essential visible: Firefox selects the Essential (0004).
- The overlay (0003) shows the grid. A click on a tile in the overlay selects the tab.

## Import

| Case | Result |
|---|---|
| First import | The Favourites become Essentials at the end of the grid, in Arc order, with `arcEssentialUrl` = the Arc URL. |
| Re-import | A Favourite matches an Essential with the same URL, the same Essential URL, or a tab with the same Arc id (`arcImportId`). It is skipped. |
| Essential left its page | It still matches its Essential URL. |
| User removed the Favourite from Essentials | The tab keeps its Arc id, so the import does not add it again. |

## Tests

`harness/essentials_test.py` (fresh profile, `.ff-app` copy). A local HTTP server in the test gives pages with
favicons, a redirect and an audio page. The test makes no other network calls.

- grid: tiles, size, 4 columns, 3 in a narrow sidebar, no title, favicons, above the tab list, selected tile, a second row;
- audio: a real audio page; the speaker overlay is inside the tile;
- tab context menu with real right-click events: "Add to Essentials", "Remove from Essentials", the Firefox pin items hidden;
- drag a tab onto the grid: scripted drag events (`startDragSessionForTests`, `dragstart`, `dragover`, `drop`) go
  through the Firefox drop code and pin the tab;
- reorder with `gBrowser.moveTabTo` (the call the Firefox drop code makes); the order stays after a restart;
- a click on a tile (real mouse events) keeps the page state (a JS value in the page);
- spaces: the same tiles in a second space, a tile click keeps the space, Ctrl+1;
- auto-hide: the grid is off screen, the overlay (`ff move 1 400`) shows it, a click in the overlay selects;
- the dot, a fragment, "Reset to Essential URL", "Replace Essential URL with Current", a redirect;
- Cmd+W: the tab stays, unloads, is back on its Essential URL and icon, no request, the last used tab gets the focus;
  a click loads it once;
- an unloaded Essential gets its icon from Places; one with no cached icon keeps the default icon; no requests;
- restart with and without session restore: tiles, order, Essential URLs, the dot.

`harness/arc_import_test.py`: Favourites are Essentials with their Essential URL in Arc order; a re-import after the
user changed one Essential and removed another adds nothing.

**Not automated: a real mouse drag in the grid.** Scripted drag events reach the Firefox grid code, but its drop
position comes from screen positions of the drag animation. In the test the dragged tile got a vertical offset of
about 72 px, also without our CSS (the Firefox grid alone). So the test reorders with `moveTabTo`. Reorder is Firefox code.

Screenshots: `shots/essentials/` (dark and light).

## Costs and risks

- **Firefox internals.** `#pinned-tabs-container`, `::part(items-wrapper)`, `.tab-icon-overlay`,
  `#vertical-pinned-tabs-splitter`, `BrowserCommands.closeTabOrWindow`, `explicitUnloadTabs`,
  `SessionStore.setTabState`, `TabContextMenu.contextTab`. The harness tests find a change.
- **Pinned tabs belong to a window.** Each window has its own Essentials, like Firefox pinned tabs. Arc syncs
  Favourites between windows. Later, if needed.
- **The icon value** adds up to 64 KB per Essential to the session file. Most favicons are less than 5 KB.
- **Cmd+W on an Essential no longer selects the first tab** (Firefox 160). It unloads the Essential and selects the last
  used tab.
- **"Pin Tab" items are hidden** in vertical tabs. Extensions and the keyboard can still pin.

The pinned URL code also serves the pinned tabs of a space: see 0008.
Essentials per container (one grid per container): see 0014.
