# 0014 — Essentials per container

Status: accepted
Date: 2026-11-30

## Context

User report: in the "Work" space (its own container, 0013) the Gmail and Calendar Essentials use the default
container. So they have the same Google login as "Home". The user wants Essentials per profile, like Arc
(Favourites per profile).

Before this change, Essentials (0007) were one global grid: Firefox pinned tabs, visible in all spaces.
Each pinned tab has its own container (`tab.userContextId`), normally none.

### Zen (MPL-2.0, read only, nothing copied)

Zen has the pref `zen.workspaces.separate-essentials` (`containerSpecificEssentials`):

- `ZenSpaceManager.mjs` `getEssentialsSection(container)`: one essentials section (`.zen-essentials-container`)
  per `userContextId`. The section of the active space container shows, the others get `hidden`.
- The section of an Essential is its `usercontextid`. Session restore puts an Essential into the section of its
  `userContextId`.
- A space with a container shows the Essentials of that container. A space with no container shows the
  Essentials with no container **and** the Essentials of a container that no space uses.
- A selected Essential of another section switches to a space of that container (`ZenSpaceManager.mjs`, tab select).
- `ZenPinnedTabManager.mjs` `canEssentialBeAdded`: with the pref on, only a tab in the container of the active
  space can become an Essential.

Zen patches `Tabbrowser` to have more than one pinned container. We do not patch Firefox.

## Decision

The Zen model, without a second pinned container:

| Part | Decision |
|---|---|
| Grid | One grid per container. The grid of an Essential is its `userContextId`, if a space uses that container. Else grid 0 (the default grid). |
| Space | A space shows the grid of its container. Spaces with the same container share a grid. Spaces with no container share grid 0. |
| Pref | `arc.essentials.perContainer`, default **true** (Zen: false). False = the old global grid (0007). |
| Data | None new. `userContextId` is native, and session restore keeps it. The Essential URL values (0007) do not change. |
| Existing Essentials | No container, so grid 0: "Home" and "Studio" keep their tiles. The "Work" grid starts empty. |

### Hide the other grids

`gBrowser.hideTab` refuses pinned tabs (Firefox 161 `Tabbrowser.hideTab`: `aTab.pinned` returns). So
`arc-spaces.uc.js` (`applyGrid`, called by `apply`) does what `hideTab` does, for the Essentials of other grids:

1. sets the `hidden` attribute and `[arc-other-grid]`,
2. calls `tabContainer._invalidateCachedVisibleTabs()`, and takes the tab out of the tab successor lines,
3. moves the hidden Essentials to the end of the pinned tabs, in their order. The order in each grid stays the same.

Only a `hidden` attribute with `[arc-other-grid]` is removed again. A selected Essential stays visible until
another tab is selected (like `hideTab`, which refuses a selected tab).

The effect: `gBrowser.visibleTabs` skips them, so Ctrl+Tab, Cmd+1…8 and "All Tabs" see only the active grid.
`TabState` saves `hidden`, but session restore calls `hideTab`, which refuses a pinned tab. Then `apply` hides
the tab again.

### The drag code (Firefox internals)

The Firefox drag code (`drag-and-drop.js`) mixes two kinds of index:

- indexes in the visible tab strip: `dragAndDropElements`, `visibleTabs`, `elementIndex`;
- `gBrowser.pinnedTabCount`, which counts **all** pinned tabs, also hidden ones.

For example `_animateTabMove` uses `dragAndDropElements.slice(numPinned)` for the unpinned tabs. With 2 hidden
Essentials, the first 2 visible tabs were not drop targets: a drag of a tab to the top of the list did nothing
(seen in the test before the fix).

`dragAndDropElements` cannot contain the hidden tabs: `tab.elementIndex` throws for a tab that is not visible.
So: the hidden Essentials are the last pinned tabs (step 3 above), and while a drag handler runs
(`handle_dragstart`, `handle_dragover`, `handle_drop`, `handle_dragend`, `handle_dragleave`),
`gBrowser.pinnedTabCount` gives only the pinned tabs without `[arc-other-grid]`. The visible Essentials are the
first pinned tabs, so the two kinds of index agree again. `pinTab` and `unpinTab` move by DOM, not by count.
The test checks that a drag reorder gives the same result with and without hidden Essentials.

### Add, remove, select

| Action | Result |
|---|---|
| "Add to Essentials", a drag onto the grid, `pinTab` | The tab keeps its container, so it goes into the grid of that container. Normally that is the grid of the active space (new tabs of a space open in its container, 0013). |
| Add a tab of another container (a "Keep Container" tab, 0013) | It goes into the grid of its container. It stays visible while it is selected. Zen refuses this; we keep the user's command. |
| "Remove from Essentials" | A normal tab of the active space, in its container (0007). |
| Select an Essential of another grid (Cmd+L tab switch, "All Tabs") | The window switches to a space that shows its grid: the active space, else the first such space. |
| Switch space with a selected Essential of another grid | The last used tab of the new space gets the focus, as for a normal tab. |
| Cmd+W, Reset, Replace (0007) | No change. The reset state gets a principal with the container of the tab. |

### Copy Essentials from No Container

Space menu → Container → "Copy Essentials from No Container". It shows for a space with a container. It opens each
Essential of grid 0 again in the space container: unloaded, with the same Essential URL and icon, at the end of the
pinned tabs. A URL that the grid already has is skipped. Then the item is disabled.
**Sites in the container do not have the logins of the default container. The user must log in again.**
Nothing copies automatically.

### Arc import

Arc keeps one Favourites list per profile. `StorableSidebar.json` (public format, `arc2zen`):

```json
"topAppsContainerIDs": [{ "default": {} }, "TOP-APPS", { "custom": { "_0": { "directoryBasename": "Profile 1" } } }, "TOP-APPS-2"]
```

The parser gives each Favourite its profile (`spaceProfile({ profile: key })`, the same rule as spaces, 0013).
With the pref on, the Favourites of a profile open in the container of that profile (`arc.import.profiles`), so they
are in the grid of its spaces. A URL can be in each grid once. A profile with no space has no container: its
Favourites go into grid 0. With the pref off, all Favourites open with no container (the old behaviour).

### Look

The Firefox container line of a tile is hidden when the tile has the container of the active space (0013 hides it
for tabs). With the pref off, a tile of another container keeps the line.

## Files

| File | Change |
|---|---|
| `chrome/arc/arc-spaces.uc.js` | `spaceGrid`, `gridOf`, `applyGrid`, the space switch and tab select rules, `pinnedTabCount` in drag handlers, the pref observer. |
| `chrome/arc/arc-essentials.uc.js` | `copyGrid`; the reset principal has the tab container. |
| `chrome/arc/arc-space-containers.uc.js` + `.uc.css` | "Copy Essentials from No Container"; the container line rule for tiles. |
| `chrome/arc/arc-import.sys.mjs`, `arc-import.uc.js` | Favourites per profile. |

## Tests

`harness/essentials_containers_test.py` (fresh profile, `.ff-app` copy, local HTTP server). Spaces: Home and
Studio (no container), Work (container A), Lab (container B).

- Home and Studio share grid 0; Work and Lab have their own grids; the hidden tiles have no size, are not in
  `visibleTabs`, and are after the visible tiles;
- "Add to Essentials" and "Remove from Essentials" with real right-click;
- a selected Essential of another grid switches the space; a space switch away from it selects a space tab;
- cookies: the same Essential URL in Work and in Home sends the cookie of its container;
- Cmd+W on an Essential in Work: reset and unload; the next load sends the Work cookie;
- "Copy Essentials from No Container" (real right-click on the space icon): copies, unloaded; then disabled;
  hidden for a space with no container;
- a drag onto the grid pins into the container grid; a drag reorder gives the same result as with the pref off;
- restart with and without session restore: the same grid in each space;
- pref off: all tiles in all spaces; pref on again: grids.

`harness/arc_import_test.py`: the Favourites of "Profile 1" are Essentials in its container, visible in its space;
the same URL is also in grid 0; a re-import adds none.

`harness/space_containers_test.py`: "a link from an Essential with no container in Work" runs with the pref off.

Screenshots: `shots/essentials-containers/`.

## Costs and risks

- **Firefox internals:** the `hidden` attribute on a pinned tab, `_invalidateCachedVisibleTabs`,
  `replaceInSuccession`, `tabDragAndDrop.handle_*`, `pinnedTabCount` (an own property on `gBrowser`). The tests find
  a change.
- **Hidden Essentials move to the end of the pinned tabs** at each space switch to another grid. Extensions see
  tab moves (`tabs.onMoved`). The order in each grid stays the same.
- **Spaces that all have a container** do not show grid 0. Essentials with no container are then reachable only by
  selection (Cmd+L tab switch). Zen has the same rule.
- **A container is not a profile** (0013): history, bookmarks and saved passwords are shared.
- Pinned tabs still belong to a window (0007).
