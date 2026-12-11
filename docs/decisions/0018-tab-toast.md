# 0018 — New tab toast

Status: accepted
Date: 2026-12-11

## Context

User request: "When I open a link in a new tab with the right-click menu, I want a popup like in Arc.
Not for Cmd+T: Cmd+T already opens the page itself."

Arc shows a small pill "New Tab Created" with a "square with a plus" icon at the top of the page area.
It shows for a short time and fades out. A background tab gives no other feedback: the user stays on the page.

## Decision

`chrome/arc/arc-tab-toast.uc.js` + `arc-tab-toast.uc.css`. The pill style moves to `arc-toast.uc.css`
(class `.arc-toast`), shared with the Copy URL toast (0010). Pref `arc.toast.newTab` (default `true`).

### When

The toast shows when a link of a page opens in a new **background** tab:

- the context menu "Open Link in New Tab" (also "in New Container Tab"),
- Cmd+click, middle click (with `browser.tabs.loadInBackground` = true, the Firefox default).

Firefox opens all of these with `openLinkIn(url, "tab")` → `gBrowser.addTab(url, { inBackground: true,
originPrincipal, ... })`. The script wraps `gBrowser.addTab`. `originPrincipal` is the principal of the page with
the link (`nsContextMenu`, `ClickHandlerParent`). Cmd+T, bookmarks and history items do not set it.

No toast:

| Case | Why |
|---|---|
| Cmd+T, the Cmd+T box with a URL | A foreground tab, no `originPrincipal`. |
| Cmd+Shift+click, target=_blank, `window.open` | A foreground tab (target=_blank: `openWindowInfo`). |
| A plain click | The tab navigates, no new tab. |
| Bookmark or history item in a background tab | No `originPrincipal`: not a link of a page. |
| Peek (0009) | Peek opens its tab with `arcSkipRoute`. |
| Session restore, Undo Close Tab, lazy tabs, pinned tabs | `bulkOrderedOpen`, `createLazyBrowser`, `pinned`, `skipLoad`. |
| Tabs that our code opens (import, live folders, Essentials, container reopen) | An option that starts with `arc`. |

### Tab dedup (0017)

A background link to a page that is open in the target space opens no tab: dedup uses the open tab and selects
nothing. Without a toast the click gives no feedback. User decision (2026-12-11): **the toast says "Tab Already Open"**
(a square with a check mark). The script sees this when `arcTabDedup.last` changes during the `addTab` call and its
`how` is `"addTab"`.

### Look

- Place: **the top right corner of the content area**, 12 px from the edges (user decision, 2026-12-11).
  The script sets `left`/`top` to the corner of `#tabbrowser-tabpanels` at each show, so it follows the Arc layout
  and the window size.
- The same pill as the Copy URL toast: dark in the light theme, light in the dark theme (the browser theme,
  `prefers-color-scheme` of the chrome).
- It slides down 8 px and fades in (160 ms), stays 3.5 s, then fades out. With reduced motion: no transition.
- A chrome element (`#arc-tab-toast`, `position: fixed`, `role="status"`). It gets mouse events only while it shows.
- The icons are inline SVG masks in the CSS (`currentColor`).

### Click and hover

User feedback (2026-12-11): "The popup shows, but when I click it, nothing happens. It must stay a couple of
seconds longer."

- **A click selects the tab of the toast**, like Arc: the new tab, or the open tab for "Tab Already Open".
  The script keeps the tab of the last toast (`arcTabToast.target`) and sets `gBrowser.selectedTab`.
  A tab in another window (dedup scope): that window gets the focus.
- **A closed tab:** the click only hides the toast.
- **Folders (0006):** a tab in a collapsed folder: the folder and its parent folders expand (the top folder first).
- **Spaces, Peek, split view:** the script only selects the tab. The `TabSelect` listeners do the rest: a tab of
  another space switches the space, an open Peek closes, a tab in a split view shows both panes.
- **Time:** 3.5 s (was 1.5 s). The timer does not hide the toast while the mouse is on it (`:hover`).
  `mouseleave` starts the full timer again.
- **Look:** pointer cursor, a lighter or darker background on hover, a small press scale.
- **Focus:** the toast is not focusable and cancels `mousedown`, so the page keeps the focus.
  There is no keyboard access: a toast that takes the focus would stop typing in the page.

### Load order

`arc-tab-toast.uc.js` loads after `arc-tab-dedup.uc.js` (name order). Its `addTab` wrapper is the outermost, so it
sees the options of the Firefox caller and the result of the dedup wrapper.

## Tests

`uv run harness/tab_toast_test.py` (local HTTP server, test host names via `network.dns.localDomains`, no other network):

- real mouse events: Cmd+click, middle click (button 1), right-click + "Open Link in New Tab" (`activateItem`):
  "New Tab Created" at the top right of the content area, the page stays selected; the toast goes after ~3.5 s;
- real mouse events on the toast: a click selects the new tab, and the open tab for "Tab Already Open";
  a closed tab: the click hides the toast, the focus stays; a tab in a collapsed subfolder of a collapsed folder:
  both expand; an open Peek closes; a tab in a split view: both panes show;
- hover: pointer cursor, other background; the timer fires and the toast stays; mouse leave: a new timer hides it;
- dedup: Cmd+click to a page that is open: no new tab, "Tab Already Open";
- no toast: Cmd+Shift+click, target=_blank, Undo Close Tab, a plain click, the Cmd+T box with a URL (real keys),
  `arcSkipRoute` and lazy tabs, `openTrustedLinkIn` in the background (bookmark path), pref `false`;
- the Arc layout, light and dark theme (screenshots), reduced motion (`ui.prefersReducedMotion`: no transition).

`copy_url_test.py` checks the Copy URL toast after the move of the pill style.

## Costs and risks

- **`gBrowser.addTab` has a fifth wrapper.** It only reads the options and the result.
- A Firefox change to `openLinkIn` (no `originPrincipal`, or no `inBackground` option) stops the toast. The test
  catches it.
- A background link that a space rule (0015) sends to another space shows "New Tab Created" too. The tab is in the
  other space.
