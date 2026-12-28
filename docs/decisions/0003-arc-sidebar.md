# 0003 — Arc look for the window (sidebar toolbar, URL pill, page card)

Status: accepted
Date: 2026-11-26

## Context

Phase 3 of the plan: the Arc window look. The user already uses Firefox 160 native vertical tabs and the
floating urlbar (0002). Arc and the current Firefox differ:

| Arc (wanted) | Firefox 160 with vertical tabs (before) |
|---|---|
| No top toolbar row. Window buttons, sidebar button, back, forward, reload at the top of the sidebar. | A full-width toolbar row on top: buttons, urlbar, account, extensions, menu. |
| A "Search or Enter URL…" pill in the sidebar with the host. A click opens the box. | The urlbar is in the top row. |
| Tab rows: favicon, title, close x on hover, selected row as a light rounded pill. | Selected tab with an accent outline, close x on the selected tab. |
| "+ New Tab" row opens the new tab box. | "+ New Tab" opens an empty tab. |
| The page is a rounded card with a small margin. Sidebar and window in one tinted colour. | Page flush with the toolbar, Firefox theme colours. |

Out of scope (later tasks): Spaces switcher, Essentials tiles, pinned folders, Peek.

## Decision

CSS plus a small chrome script, loaded by the autoconfig loader from 0002. One file per feature:

| File | Does |
|---|---|
| `chrome/arc/arc-sidebar.uc.css` | Colours, tab rows, page card, the toolbox on top of the sidebar, the pill look. |
| `chrome/arc/arc-sidebar.uc.js` | Sets `[arc-sidebar]` on the root while the layout applies, keeps two size variables, adds the URL pill, points "+ New Tab" at the floating box. |

`scripts/install.sh` installs every `chrome/arc/*.uc.js`, `*.uc.css` and `*.sys.mjs`. No change was needed for the new files.

### Layout: the toolbox moves onto the sidebar, no DOM move

Zen moves `#navigator-toolbox` into its own sidebar DOM (it patches `browser.xhtml` and CustomizableUI).
We do not move nodes. CustomizableUI keeps its areas, so user toolbar customization and Firefox updates stay safe.

- `#navigator-toolbox` gets `position: fixed` at the top left, with the width of the sidebar
  (`--arc-sidebar-width`). It leaves the page flow, so the page starts at the top of the window.
- `sidebar-main` gets `padding-top: var(--arc-toolbox-height)`. The tab list starts under the toolbox.
- The script updates both variables with a `ResizeObserver` (sidebar resize, toolbox height).
- The nav-bar row keeps: window buttons (`.titlebar-buttonbox-container`, macOS traffic lights), the sidebar
  button, then back, forward and reload at the end of the row.
- Hidden in the layout: account button, all-tabs button, springs, the overflow button, other toolbar items
  (for example pinned extension buttons; the extensions panel still lists them), and the bookmarks toolbar.
- **The extensions button and the menu button stay**, small, at the end of the pill row (CSS `position: absolute`).
  They are still in the nav-bar DOM, so their panels anchor correctly. The menu button keeps update badges.

### The urlbar

The urlbar shows only as the floating box (0002). Outside the box, `#urlbar-container` is off screen
(`position: fixed; left: -10000px`), not `display: none`. Firefox still focuses it: F6, a new window,
and a search typed into the new tab page ("handoff"). The script listens for `focus` on the input and then opens
the floating box (`arcFloatingUrlbar.open("current")`; on an empty tab that is the Cmd+T box).

### URL pill

A `<hbox id="arc-url-pill">` after `#nav-bar`, inside the toolbox. It shows the host without "www."
(`https`/`http`), the full URL for other schemes, and the placeholder "Search or Enter URL…" on an empty tab.
It updates on `onLocationChange` (top level) and `TabSelect`. A left click opens the Cmd+L box.

### "+ New Tab" row

Firefox already shows "+ New Tab" (`#tabs-newtab-button`) at the end of the vertical tab list.
The script sets its `command` attribute to our `cmd_arcSidebarNewTab`, which opens the Cmd+T box.
Middle click (paste and go) and the context menu stay Firefox's.

### Closing the box on a sidebar click

A click on browser UI that takes no focus (the sidebar background, a toolbar) does not blur the urlbar input.
`floating-urlbar.uc.js` now also closes the box on a `mousedown` outside the urlbar. A click in a menu or panel
(for example the input context menu) keeps it open.

### When the layout applies

`[arc-sidebar]` is set only when all are true: vertical tabs (`#tabbrowser-tabs[orient=vertical]`), the sidebar
is expanded and not hidden, no DOM fullscreen, not in customize mode, and the window shows its toolbar (not a popup).
Otherwise Firefox keeps its own layout with the top toolbar and urlbar. Colours and tab rows still apply with vertical tabs.

The layout never shows the collapsed icon strip. With `sidebar.visibility` = `always-show`, a collapse from any path
(session restore, a Firefox code path) turns on auto-hide, and the script expands the sidebar again.
With `expand-on-hover` (Firefox's own auto-hide), we do not change Firefox's behaviour.

### Auto-hide (Arc "hide sidebar", Zen compact mode)

User test in Firefox 160: the sidebar button collapsed the sidebar to the icon strip, and the top toolbar came back.
Wanted: the button hides the sidebar fully, and the mouse at the left edge shows it over the page.

| Part | How |
|---|---|
| State | Pref `arc.sidebar.autohide` (bool, default false). One state for all windows. It survives a restart. Each window observes the pref. |
| Toggle | The sidebar button and Ctrl+Z (`toggleSidebarKb`) both call `SidebarController.handleToolbarButtonClick()`. The script wraps that function per window: in the Arc layout it toggles the pref, elsewhere Firefox's action runs. Cmd+S: `key_savePage` now points at `cmd_arcSidebarToggle`. In the Arc layout it toggles the pref; elsewhere it runs `Browser:SavePage`. Save Page stays in the File menu. |
| Hidden | `:root[arc-autohide]`: `#sidebar-container` and `#navigator-toolbox` are `position: fixed`, off screen to the left, `visibility: hidden`. The launcher splitter is gone. The page card gets the 8px gap on the left too and fills the window. The sidebar stays `expanded` inside, so the overlay is the full sidebar. |
| Edge | `#arc-sidebar-edge`: a 10px `position: fixed` strip at the left window edge (`--arc-edge-width`). It fills the 8px gap and covers 2px of the page card. The hot zone is the strip and all points to the left of it, also outside the window (`clientX < 0`). A `mouseover`, a chrome `mousemove`, or a `mouseout` to outside the window (relatedTarget null) in the hot zone sets `[arc-sidebar-peek]`. `dragenter` on the strip does too. Pure CSS/JS works; no native mouse tracker. |
| Overlay | `[arc-sidebar-peek]` slides both in (150ms) over the page with a shadow. The page does not resize. The toolbox (traffic lights, sidebar button, back, forward, reload, URL pill) is on top of it, like Arc. |
| Slide out | A document `mouseover` outside the overlay starts a 300ms timer. Then the overlay hides if nothing keeps it. A `mouseout` to outside the window does not count: when the mouse leaves the window over the sidebar, the sidebar stays until the mouse comes back elsewhere. |
| Keeps it open | The mouse on the overlay (`:hover` is checked again when the timer fires), a drag that started in it, a `menupopup` or `panel` opened while it shows (tab context menu, extensions panel, app menu), the floating box (`:root[arc-floating-urlbar]`), urlbar focus. The pill has no own focus: a click opens the floating box, which keeps it open. |
| Window drag | In hidden mode `#browser` has `-moz-window-dragging: drag`, so the gap around the card drags the window. The property is not inherited, but children of a drag area also drag, so the card and the sidebar have `no-drag`. |

**Offset, not `translate`.** The first version moved the overlay with `translate`. Then the Cmd+T box was not visible:
the box is `#urlbar`, `position: fixed` inside the toolbox, and a transform on the toolbox makes the toolbox its
containing block. The overlay now moves with `inset-inline-start`. `#urlbar[arc-floating]` sets `visibility: visible`,
so the box shows while the toolbox is hidden.

**z-index.** `floating-urlbar.uc.css` sets the toolbox to `z-index: 3 !important` while the box is open.
The overlay sidebar is 3 too, so the toolbox in auto-hide uses `4 !important`.

Not verified in the harness: the macOS traffic lights and window dragging are native. Chrome screenshots do not show
them, and WebDriver cannot drag a window. The user checks them in the real browser.

### Sidebar tool buttons

Arc has no tool buttons at the bottom of the sidebar. In the Arc layout we hide the Firefox tool buttons (Bookmarks,
History, AI Chatbot, Synced Tabs, Passwords, extension sidebars), the "Customize sidebar" gear and the splitter above them.

- They are in the shadow DOM of `sidebar-main` (`.buttons-wrapper`, `#sidebar-tools-and-extensions-splitter`). Our author
  sheets do not apply there. The script puts one `<style>` into the shadow root:
  `:host([arc-hide-tools]) :is(.buttons-wrapper, #sidebar-tools-and-extensions-splitter) { display: none }`.
- The script sets `[arc-hide-tools]` on `sidebar-main` while `[arc-sidebar]` is on the root. Without the layout, Firefox
  shows the buttons.
- The panels stay available: Cmd+B (Bookmarks), Cmd+Shift+H (History), View → Sidebar, and the extension's own button.
  The sidebar settings stay in Settings → Tabs and browsing → Browser layout.

### Look

- One tinted colour for frame, toolbar, sidebar and the area around the page: `--arc-bg`.
  Light `#c6d3e0` (blue grey, like Arc's default), dark `#3d414c`. `prefers-color-scheme` in browser chrome
  follows the Firefox theme (System, Light or Dark).
- Not applied with an image theme (`:root[lwtheme-image]`), so an image theme stays readable.
- Tab rows: 8px radius, no outline, hover tint, selected row `--arc-row-selected` with a small shadow.
  The close x shows on hover only.
- Page card: `#tabbrowser-tabbox` with 8px margin (none on the sidebar side), 10px radius, a thin shadow.
- All values are CSS variables at the top of `arc-sidebar.uc.css`.

## Prefs

| Pref | Value | How it is set | Why |
|---|---|---|---|
| `sidebar.verticalTabs` | `true` | The user: Settings → Tabs and browsing → Browser layout → Vertical tabs. The tests set it at runtime. | The tab list in the sidebar. Without it, the Arc layout is off and Firefox keeps its normal toolbar. |
| `sidebar.revamp` | `true` | Firefox 160 default. We do not set it. | The new sidebar, needed for vertical tabs. |
| `sidebar.visibility` | `always-show` | Firefox default. We do not set it. | The sidebar button expands and collapses the sidebar. |
| `toolkit.legacyUserProfileCustomizations.stylesheets` | not needed | — | The loader adds author sheets with `windowUtils.loadSheetUsingURIString`. No `userChrome.css`. |

**Why autoconfig does not set `sidebar.verticalTabs`.** We tried `defaultPref("sidebar.verticalTabs", true)`.
On a new profile, vertical tabs are then on from the first start. Firefox 160 then saves a broken nav-bar order
(`browser.uiCustomization.state`): back and forward are reversed, and reload and the account button are gone.
When the user turns vertical tabs on in Settings, CustomizableUI moves the widgets correctly. So we leave the pref to the user.

The CSS also sets the row order with `order` (sidebar button, back, forward, reload). A user toolbar order
does not change the Arc row.

## Tests

- `harness/arc_sidebar_test.py`: vertical tabs on at runtime, toolbar row order, layout geometry (toolbox on the sidebar, page at the top,
  urlbar off screen, hidden buttons, extensions button in the sidebar, card radius), pill text, pill click → Cmd+L box,
  "+ New Tab" → Cmd+T box with no new tab, the toolbar row stays while the box is open, F6 → box, back and forward.
- Auto-hide in the same test: the sidebar button, Cmd+S and Ctrl+Z hide fully (sidebar and toolbox off screen, page card fills
  the window); `ff move 1 400` shows the overlay and the page does not resize; one jump from the page middle to x=0, x=5 or x=-10
  and a window exit on the left show it, a jump to x=40 and an exit on the right do not; it is still shown 100ms after the mouse leaves
  and hidden after 600ms; it stays while the Cmd+T box or the tab context menu is open; the Cmd+T box is centred with the
  sidebar hidden; the button in the overlay docks it again; a native collapse turns into auto-hide; the state survives a restart.
  Screenshots in dark and light, on a page and on `about:newtab`: `shots/arc-sidebar/`.
- `harness/floating_urlbar_test.py` runs in both layouts: default turns vertical tabs off (the normal-urlbar
  cases need the top urlbar); `--arc-layout` keeps the Arc layout and skips the normal-urlbar cases.

- `test_sidebar_tools` in the same test: the tool buttons, the gear and the splitter are hidden, the space row is at the
  sidebar bottom, Cmd+B and Cmd+Shift+H open their panels, and without vertical tabs the buttons show again.

## Costs and risks

- **Firefox internals.** `#navigator-toolbox`, `#nav-bar`, `sidebar-main[expanded]`, `#tabs-newtab-button`,
  `#tabbrowser-tabbox`, `.tab-background`, the Firefox CSS variables for colours. A Firefox release can change them.
  The harness test finds that.
- **Window dragging.** Docked: only the nav-bar row (and the space around the pill) drags the window. Arc also drags from the
  empty sidebar. Later, if needed. Hidden: the 8px gap around the page card.
- **Cmd+S** is no longer Save Page in the Arc layout (Arc does the same). Save Page stays in the File menu.
- **Mouse outside the window.** Zen uses a native mouse tracker to hide the sidebar when the mouse leaves the window.
  We keep the overlay until the mouse comes back. A window that is not at the screen edge can leave it open.
- **Window not at the screen edge.** User test: a slow move to the left edge showed the sidebar, a fast move did not.
  The window had a gap to the screen edge. A fast move put the pointer outside the window in one step, so the strip got
  no `mouseover`; the window got only a `mouseout` with relatedTarget null and a negative `clientX`. That `mouseout`
  now shows the sidebar. A real window exit cannot be synthesized on this host (`sendNativeMouseEvent` does not reach
  Firefox), so the test dispatches that `mouseout` itself.
- **The traffic lights** are drawn by macOS, not by Firefox. Chrome screenshots do not show them. Their place does not
  change: the top left of the window, in the nav-bar row.
- **Bookmarks toolbar** is hidden in the Arc layout. Bookmarks stay in the sidebar, the menu and the floating box.

## References (read only, nothing copied)

- Zen (MPL-2.0): `src/zen/tabs/zen-tabs/vertical-tabs.css`, `src/zen/common/styles/zen-browser-container.css`,
  `src/zen/compact-mode/`, `src/zen/common/sys/ZenCustomizableUI.sys.mjs`. Zen moves the toolbox in the DOM;
  we keep the DOM and move it with CSS.
