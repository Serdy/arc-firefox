# 0013 — A container per space

Status: accepted
Date: 2026-11-30

## Context

User report: "Looks like our spaces have the same profile. But 'Work' should be independent from 'Studio' and 'Home'."

In Arc, each space can use its own **profile**. A profile has its own cookies and logins. All our spaces (0004) use the
default Firefox cookie jar, so a login in one space is a login in all spaces. The user's work space must not share
logins with the other spaces.

Zen links a space to a Firefox container: `space.containerTabId` = `userContextId` (`docs/zen-baseline.md`, "Spaces").
New tabs of that space open in the container.

Firefox 161 has containers built in (`ContextualIdentityService`, pref `privacy.userContext.enabled`, default true).
No extension is necessary.

### What a container separates

| Separate per container | Shared by all containers |
|---|---|
| Cookies, so the login state of each site | History |
| Site storage: localStorage, IndexedDB, Cache API, service workers | Bookmarks |
| HTTP cache, permissions given to a site in that container | Saved passwords (the password manager fills them in all containers) |
| | Extensions and their data, settings, add-ons, downloads |

**A container is not an Arc profile.** It separates the login state of sites, not the browser data.
A fully separate profile is a separate Firefox profile with its own window (`firefox -P`). That is out of scope
unless the user asks for it.

## Decision

`chrome/arc/arc-space-containers.uc.js` + `.uc.css`. Small changes in `arc-spaces.uc.js`, `arc-folders.uc.js`,
`arc-live-folders.sys.mjs` and the Arc import.

### Data

| What | Where |
|---|---|
| Container of a space | Field `container` (userContextId, 0 = no container) in the pref `arc.spaces.list` (0004). |
| Container of a tab | Firefox: `tab.userContextId`. Session restore keeps it (native). |
| Answer for a move to a space with another container | Pref `arc.spaces.containerOnMove`: `ask` (default), `reopen`, `keep`. |
| Arc profile → container (import) | Pref `arc.import.profiles`: Arc profile folder name → userContextId. |

A container that the user removes in Firefox settings counts as "no container". The space keeps its other settings.

### New tabs

The script wraps `gBrowser.addTab`. All Firefox paths that open a tab call it (`addTrustedTab`, `addWebTab`, `openLinkIn`).

| A new tab asks for | Result |
|---|---|
| No container, and the space has a container | The container of the space. The script also gives the triggering, origin and storage principals the new `userContextId` (like `openLinkIn` does). |
| Another container (for example "Open Link in New Container Tab") | That container. The user chose it. |
| Anything, and the space has no container | Firefox decides (normally the container of the tab that opened it). |

The script does not change these tabs:

- session restore, Undo Close Tab, Duplicate Tab (`url` null or `bulkOrderedOpen`): the tab keeps its saved container;
- a tab that a page opens (`openWindowInfo`, for example `window.open`): it has the container of the page;
- Essentials (`pinned`) and the reopen code (`arcKeepContainer`).

The space of a new tab is the active space. A caller can give another space with the option `arcSpace` (live folders do
this: a live folder of another space can refresh in the background). This covers "+ New Tab", the Cmd+T box,
Cmd+T of Firefox, "New Tab Below", links in a new tab (also from an Essential), Peek, a new split view pane,
the first tab of an empty space and live folder tabs.

**Live folders** read github.com with the cookies of the folder's space container (`fetchPulls(..., { userContextId })`).
A user who logs in to GitHub in the work space gets the work pull requests in a live folder of that space.

### Essentials

Essentials (Firefox pinned tabs, 0007) keep their own container (normally none).
A link from an Essential that opens in a new tab goes into the active space and its container.

Arc keeps Favourites per profile. Since 0014 we do the same (Zen's model): each container has its own Essentials grid,
and a space shows the grid of its container. Pref `arc.essentials.perContainer` (default true); off = one global grid.

### Change the container of a space

Firefox cannot change the container of a live tab. So:

1. Space menu → "Container" → "No Container", a Firefox container, or "New Container…".
   "New Container…" asks for a name (default: the space name). The colour comes from the space colour
   (teal → cyan, grey → gray), the icon from the space emoji (💼 → briefcase, 🛒 → cart, ✈️ → vacation, else fingerprint).
2. New tabs of the space open in the new container immediately.
3. If tabs of the space (in all windows) are in another container, the script asks:
   "Reopen Tabs" or "Not Now". It never reopens tabs silently.
4. "Reopen Tabs in Container…" in the same submenu does it later. It is disabled when all tabs are in the space container.

**Reopen** opens each tab again with the same URL in the new container, after the old tab, and closes the old tab:

- the tab values (`arcSpace`, `arcSpacePinned`, the Essential URL of a space pin, live folder ids …) are copied;
- order, folder (tab group) and split view stay the same; the selected tab stays selected;
- an unloaded tab stays unloaded (lazy tab with its title);
- the old tab does not go to "Undo Close Tab" (`skipSessionStore`), because it is in the old container;
- the back and forward history of the tab is lost: the history entries have principals of the old container;
- the page gets new cookies: **the user must log in again in the new container**. The question says this.

### Move a tab to a space with another container

"Move to Space" (one tab or the selected tabs) asks once for all tabs: "Reopen" or "Keep Container",
with the checkbox "Always do this" (saves `arc.spaces.containerOnMove`). A move to a space without a container is the
same: the tab reopens in no container. A kept tab shows the Firefox container line (see "Look").

The import moves its own tabs back to their space with "reopen" and asks nothing.
"Delete Space…" with "Move Tabs" keeps the containers of the tabs. "Reopen Tabs in Container…" fixes them.

### Look

- The space colour stays the main colour (0004).
- A space icon with a container gets a thin ring in the container colour. Its tooltip ends with "· Container: <name>".
- Arc layout: all tabs of a space share its container, so the Firefox container line of each tab is noise. It is hidden.
  A tab in another container than its space keeps the line (`[arc-container-other]`).

### Arc import

Arc stores the profile of each space in `StorableSidebar.json`:

```json
"profile": { "default": {} }
"profile": { "custom": { "_0": { "directoryBasename": "Profile 1" } } }
```

Source: the public `arc2zen` project (`sync_arc_to_zen.py`, `arc_profile_key`): the key `default` means the default
profile, else `custom._0.directoryBasename` is the profile folder. The display name of the profile is not in this file
(it is in Chromium `Local State`). We do not read it.

The import makes one container per Arc profile other than the default profile. Its name is the name of the first space
of that profile. The default profile gets no container. A second import reuses the container (`arc.import.profiles`).
A space that already has a container keeps it.

Passwords and cookies are not imported (0005). The user logs in again in each container.

### Turned off containers

`privacy.userContext.enabled` is true by default in Firefox 161, so the script does not set a default pref.
If the user turned it off and then picks a container for a space, the script turns it on (an explicit user request).

## Tests

`harness/space_containers_test.py` (fresh profile, `.ff-app` copy, local HTTP server, GitHub mock):

- the space menu with real right-click: "Container" submenu, "New Container…" (name, colour, icon), the ring and tooltip;
- new tabs in the container: empty space, Cmd+T box, "+ New Tab", Firefox new tab, "New Tab Below", a target=_blank link,
  a link from an Essential, Peek, a split view pane, a live folder (with the container cookie); Home stays without;
- cookies: a cookie set in "Work" is not in "Home" or "Studio"; spaces without a container share cookies;
- container change: "Not Now" keeps 5 tabs (space pin, folder, split view, selected tab); "Reopen Tabs in Container…"
  reopens them with the same order and values; the old tabs are not in Undo Close Tab;
- "Move to Space": one question for two tabs, Reopen, Keep Container, Always do this, a move to a space without container;
- restart with session restore: space containers, tab containers and cookies.

`harness/arc_import_test.py`: the space of "Profile 1" gets a container, its tabs open in it, the other spaces and the
Favourites get none.

Screenshots: `shots/space-containers/`.

## Costs and risks

- **`gBrowser.addTab` is wrapped** (also by `arc-space-pins.uc.js`). A Firefox change of its options can break the
  rules above. The test finds it.
- **Explicit "No Container"** from Firefox ("Open Link in New Container Tab" → "No Container") in a space with a
  container opens in the space container: Firefox sends `userContextId: 0` for normal link opens too, so the two cases
  look the same.
- **Reopen loses the back and forward history** of a tab and the state of the page (forms, scroll position).
- **Not an Arc profile.** History, bookmarks, saved passwords and extensions are shared. See "What a container separates".

## References (read only, nothing copied)

- Zen (MPL-2.0): `src/zen/spaces/ZenSpaceManager.mjs` (`containerTabId`).
- Firefox 161: `Tabbrowser.sys.mjs` (`addTab`, `#createTab`), `URILoadingHelper.sys.mjs` (`updatePrincipals`),
  `ContextualIdentityService.sys.mjs`.
- arc2zen: `sync_arc_to_zen.py` (profile shape in `StorableSidebar.json`).
