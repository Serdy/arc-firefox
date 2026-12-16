# 0002 — Floating urlbar (new tab box)

Status: accepted
Date: 2026-11-25

## Context

User feedback on the command bar (0001): "Cmd+Shift+K works only on history, which is not what I want."

The user wants the Arc new tab box:

- A shortcut opens a box in the centre of the window, over a dimmed page.
- Typing shows inline URL completion ("pra" → "pravda.com.ua"), open tabs, history and search suggestions.
- Enter on a result opens it. Enter with no match searches Google.

The shortcut is **Cmd+T** (the user chose it; Arc uses it). Cmd+Shift+T stays "reopen closed tab".

Later the user asked for **Cmd+L** in the same box, like Arc: it edits the URL of the current tab.

## Decision

We reuse the **Firefox urlbar** in a floating mode, like Zen. We do not build a new palette.
The code is chrome JS and CSS, loaded through **autoconfig**:

| File | Installed to | Does |
|---|---|---|
| `autoconfig/config-prefs.js` | `Firefox.app/Contents/Resources/defaults/pref/` | Turns on autoconfig (`general.config.filename`, no sandbox). |
| `autoconfig/config.js` | `Firefox.app/Contents/Resources/` | Our loader. Loads `<profile>/chrome/arc/*.uc.css` and `*.uc.js` into each normal browser window. Repairs the start size of windows. |
| `chrome/arc/floating-urlbar.uc.js` | `<profile>/chrome/arc/` | Shortcuts, floating state, new-tab or current-tab behaviour, Esc and blur. |
| `chrome/arc/floating-urlbar.uc.css` | `<profile>/chrome/arc/` | Centred box, dimmed page. |
| `chrome/arc/arc-urlbar-tabs.sys.mjs` | `<profile>/chrome/arc/` | Results of the box: two urlbar providers and a muxer. One module per process. |

`scripts/install.sh --app <Firefox.app> --profile <dir> [--dry-run] [--uninstall]` installs these files.
The install is atomic per file: copy to a temp name in the target folder, then rename. Order: `config.js`,
then `config-prefs.js`, then the profile files. On any error it rolls back to the old files. `--uninstall`
removes `config-prefs.js` first. Reason: `config-prefs.js` without `config.js` stops Firefox at launch
("Failed to read the configuration file"). Test: `harness/install_test.py`.

## Why chrome JS and not the extension

- **The shortcut.** An extension cannot bind Cmd+T or Cmd+Shift+T. Firefox reserves them.
- **The results.** Arc-like results are the Firefox urlbar results: autofill, switch-to-tab, history,
  bookmarks, Google suggestions. The extension API has no autofill and no search suggestions.
  To copy them in an extension, we would write a second, weaker urlbar.
- **The look.** An extension popup is anchored to its toolbar button. It cannot sit in the centre of the window
  or dim the page.
- **No Firefox patch.** Zen patches `UrlbarInputBase` (pref `zen.urlbar.behavior`). We need no patch:
  - `gURLBar.controller.whereToOpen()` is a public method. We wrap it on the instance: while the Cmd+T box is
    open, "current tab" becomes "new tab". An empty tab (`about:newtab`, `about:blank`) is reused.
    The Cmd+L box keeps the Firefox value. Tab-switch results do not use it; Firefox switches to the open tab.
  - The results view (`.urlbarView`) is a popover anchored to the input box with CSS anchor positioning.
    When CSS moves `#urlbar`, the results move with it.
  - The shortcuts: we point `key_newNavigatorTab` (Cmd+T) and `focusURLBar` (Cmd+L) at our own `<command>`s.
    If no key has the combo, the script adds one. The combos are two constants at the top of the script:
    `SHORTCUT` (Cmd+T) and `SHORTCUT_CURRENT_TAB` (Cmd+L).

## Behaviour

- Cmd+T opens the box with an empty input. Cmd+T again closes it.
- The empty box lists the visible tabs of the window (the current space), most recent first, as "Switch to Tab"
  rows, then frecent history pages (0016). The current tab and empty tabs are not in the list. Row 1 is selected:
  Enter switches to it.
- Typed text, rows in this order (like Arc):
  1. **Top hit**, selected. An open tab whose host starts with the text ("pra" → www.pravda.com.ua), as
     "Switch to Tab". Else the site from history or bookmarks with the highest frecency. The host matches with
     or without "www.". The input autofills the full URL of the tab or of the best page of the site (0016):
     "pra" → "pra|vda.com.ua", "ar" → "ar|gocd.example.io/applications?x=1".
  2. **One search row** for the typed text ("pra — Search with Google").
  3. **Open tabs, then history and bookmarks** that match.
  4. **Search suggestions**, at most 3. When no tab or history matches, suggestions fill the list.
- No group labels, no engine chip row ("Press tab to select"), no engine button, no Firefox Suggest rows.
- Text with a space, a "/" or a scheme has no top hit from us. Firefox gives the first row (search or URL autofill).
  When Firefox autofills the URL of an open tab ("iana.org/help"), the "Switch to Tab" row is row 1.
- Enter on the top hit switches to the tab and opens no duplicate.
- Enter opens the result in a new tab, or switches to the open tab. On `about:newtab` it uses that tab.
- Esc or a click on the page closes the box and puts the page URL back.
- **Cmd+L** opens the same box with the page URL, all text selected. Typed text replaces it.
  - Before you type, like Arc: row 1 is the current page (favicon and title), selected. Enter on it loads the
    page again in the current tab. Then at most 4 top sites of the new tab page (pinned, then frecent), as
    "Title — domain". The current site is not in the top sites. Firefox prefs for urlbar top sites do not change this list.
  - Same results and rows as Cmd+T.
  - Enter on a URL, history row or search opens it in the **current tab**. Enter on "Switch to Tab" switches.
  - Alt+Enter and Cmd+Enter keep the Firefox defaults (Alt+Enter: new tab).
  - Esc or a click on the page closes the box and puts the page URL back. Cmd+L again closes it.
  - On an empty tab (`about:newtab`, `about:blank`), Cmd+L works like Cmd+T: empty box, open tabs.
- **Look, like Arc.** Input text 22px, row text 16px (medium weight), rows 48px high, 20px icons.
  Rows show "Title — domain" in grey, with no source badge on the icon and no bold match text.
  No "Visit" or "Search with Google" text. Search suggestions show a magnifier, not an entity image.
  "Switch to Tab →" is grey text at the end of the row. A thin line separates the input and the rows.
  No focus ring and no accent glow; a dark drop shadow. Values are CSS variables in
  `floating-urlbar.uc.css` (`--arc-floating-input-font-size`, `--arc-floating-row-font-size`, `--arc-floating-icon-size`).
- **Input icon** (in place of the site identity and trust icons): the page favicon on Cmd+L, a magnifier in the
  empty box, else the icon of the selected row (a magnifier for search rows). Rows already have favicons in Firefox.
  Icons come only from local sources: the favicon cache (`page-icon:`), tab images (`data:`) and `chrome:` icons.
- A click on the normal urlbar (top toolbar, Firefox layout) does not change: it loads in the current tab and does not float.
  F6 also focuses the normal urlbar.
- Cmd+T no longer opens an empty tab. The File menu still does. In the Arc layout (0003), the sidebar
  "+ New Tab" row opens the Cmd+T box, and the normal urlbar shows only as the floating box.
- A click on browser UI outside the box (the sidebar, a toolbar) closes the box, like a click on the page.

## Prefs

The box must not depend on user prefs of the normal urlbar. Our code sets the row order and the filter in the
muxer, only for floating queries. So these prefs do **not** change the box, and we do not change them:

| Pref | Firefox 160 default | Why the box ignores it |
|---|---|---|
| `browser.urlbar.showSearchSuggestionsFirst` | `true` | The muxer puts suggestions after history. |
| `browser.urlbar.groupLabels.enabled` | `true` | The CSS hides row labels in the box. |
| `browser.urlbar.suggest.quicksuggest.*`, `browser.urlbar.merino.*` | region | The muxer drops results of providers not in `ALLOWED_PROVIDERS` (Firefox Suggest, Wikipedia "Recommended"). |
| `browser.urlbar.suggest.engines` (tab-to-search) | `true` | `UrlbarProviderTabToSearch` is not allowed. |
| Engine button in the input (`.searchmode-switcher`) | shown | The CSS hides it in the box. |
| `browser.urlbar.autoFill`, `browser.urlbar.autoFill.*` thresholds | `true` / frecency | `ArcTopHit` autofills from open tabs and `moz_origins`, with no typed-visit or frecency threshold. |

The box needs these sources. `autoconfig/config.js` sets them with `defaultPref`. The values are the Firefox
defaults, so the normal urlbar does not change. A value the user set in `about:config` still wins:

| Pref | Default we set | Needed for |
|---|---|---|
| `browser.search.suggest.enabled` | `true` | Search suggestions. |
| `browser.urlbar.suggest.searches` | `true` | Search suggestions. |
| `browser.urlbar.suggest.history` | `true` | History rows. |
| `browser.urlbar.suggest.bookmark` | `true` | Bookmark rows. |
| `browser.urlbar.suggest.openpage` | `true` | Firefox "Switch to Tab" rows (our tab rows do not need it). |
| `keyword.enabled` | `true` | The search row for typed text. |

Default engine: the Firefox default engine (Settings → Search). The harness test sets Google with `SearchService.setDefault`.

**Test profile.** Marionette sets "recommended prefs" on the default branch: `browser.urlbar.suggest.searches=false`
and empty `browser.urlbar.merino.*` URLs. A test profile then has no suggestions and no Firefox Suggest, unlike a
real profile. `ff start` puts back the Firefox defaults of every `browser.urlbar.*` pref that Marionette changed.
The harness sets no urlbar pref itself.

## Window types

The loader (`isNormalWindow` in `autoconfig/config.js`) gives our UI only to normal browser windows. These windows keep
the plain Firefox UI: popups of a page, extension popup windows, mini windows (Firefox 162), taskbar tabs, document
picture-in-picture and login windows of other apps.

Before, 12 scripts each checked the root attribute `chromehidden`. Firefox 161 and 162 do not set it, so the scripts
ran in popups. Test: `harness/popup_windows_test.py`.

## Start size

User report: empty dark panels show for a moment when Firefox starts. Each panel was a normal window, 599x223 px,
with our page frame and no page yet. The cause is in Firefox (162.0.1, also without our code):

1. The main window closes while a popup of a page stays open. Then Firefox quits.
2. Session restore puts the first saved window into the first normal window. That is now the popup, with its size.
   Firefox raises the width to its minimum (599 px with vertical tabs).
3. The user maximizes the window. The small size stays as the size under the maximized state.
4. Each later start shows the small size first, then the maximized window.

The loader repairs the saved sizes before a window uses them:

- `sessionstore-state-read` (Firefox lets an observer change the session here): a popup that is the first saved window
  loses its size and position. A normal window lower than 400 px loses its size.
- `final-ui-startup`: a first-window height below 400 px in `xulstore.json` is removed.

The windows then use the Firefox default size. Tabs do not change. Cost: a normal window that the user made lower than
400 px starts with the default size. Test: `harness/startup_size_test.py`.

## Costs and risks

- **Autoconfig lives in the app bundle.** An in-app Firefox update keeps `config.js`; a new `.dmg` install
  removes it (0019). Then run `scripts/install.sh` again. The profile files stay.
- **Autoconfig scripts run with full chrome privileges.** The loader runs only files in `<profile>/chrome/arc/`.
  Anyone who can write to the profile can already change Firefox; this adds no new access.
- **The app signature.** Extra files in `Contents/Resources` break the bundle seal. Firefox still starts from
  a non-quarantined bundle. `ff app-copy` removes the quarantine flag on the test copy. Not tested yet on
  `/Applications/Firefox.app`; the user does that install.
- **Firefox internals.** `whereToOpen`, `key_newNavigatorTab`, `#urlbar`, `.urlbarView` and
  `#tabbrowser-tabbox` are not a stable API. A Firefox release can break them. The harness test
  (`harness/floating_urlbar_test.py`) finds that.
- **Urlbar internals for results.** `arc-urlbar-tabs.sys.mjs` uses `UrlbarProvider`, `UrlbarMuxer`,
  `UrlbarResult`, `UrlbarSearchUtils`, the `moz_origins` table, provider names in `ALLOWED_PROVIDERS` and the
  `ProvidersManager` of the window's parent controller (`gURLBar.controller.parentController.manager`).
  These are internal and can change in a release. A new Firefox provider does not show in the box until we
  add it to `ALLOWED_PROVIDERS`.

## Results (providers and muxer)

Firefox shows top sites or nothing on an empty urlbar, autofill wins over "Switch to Tab", and the row order
follows user prefs. We change only the floating queries. We patch nothing:

- The window wraps `parentController.startQuery()`. While the box is open, it sets
  `queryContext.muxer = "ArcFloating"` and `queryContext.arcMode` (`"new"` or `"current"`). `ProvidersManager` picks the muxer by this name.
  Our providers are active only for such queries.
- **Provider `ArcOpenTabs`.** Empty input: its priority (100) is above every Firefox provider, so only it runs.
  It adds a `TAB_SWITCH` result per visible tab of the window, by `lastAccessed`, then frecent history pages (0016). Row 1 is a heuristic, so the view
  selects it. Typed text: priority 0 (all providers run). It adds the tabs of all windows whose URL or title
  contains the text.
- **Provider `ArcCurrentPage`.** The Cmd+L box with an empty search string. Priority 100, so only it runs.
  Row 1: a heuristic `URL` result for the current page, so the view selects it. Then the top sites from
  `TopSites.getSites()` or `AboutNewTab.getTopSites()` (the source of Firefox's top sites provider), without
  sponsored sites and the current host, at most 4. The muxer keeps this order.
- **Provider `ArcTopHit`** (type `HEURISTIC`, so the first results wait for it). For one word with no "/" or
  scheme, it returns a heuristic result with `autofill` data: a `TAB_SWITCH` for the most recent open tab on a
  matching host, else a `URL` for the matching origin in `moz_origins` with the highest frecency.
  The input applies `autofill` for any heuristic result, so a "Switch to Tab" row can autofill too.
  It respects `queryContext.allowAutofill` (no autofill after Backspace or paste).
- **Muxer `ArcFloating`.** It keeps results from `ALLOWED_PROVIDERS` only. The standard muxer picks the Firefox
  heuristic. `ArcTopHit` wins over it. A Firefox URL autofill of an open tab becomes a `TAB_SWITCH` with the
  same autofill. Then: one search row, tabs, history, suggestions (max 3). Rows are deduplicated by URL
  without scheme and "www.".
- Firefox switches with `switchToTabHavingURI`. Two tabs with the same URL: Firefox picks the first.

### Firefox 161

Firefox 161 added `queryContext.maxResultsActual`. The standard muxer sets it after its first pass
(`maxResults`, or a larger value for temporal suggestions). `UrlbarView` shows a new row only when
the row count is not more than `maxResultsActual`. Other new rows start hidden until stale rows go away.

The Cmd+L list (`ArcCurrentPage`) does not call the standard muxer, so `maxResultsActual` stayed undefined.
Then `newSpanCount <= undefined` is false: the new rows started hidden, and the view did not select row 1.
Enter then did not load the current page. Fix: our muxer sets `context.maxResultsActual = context.maxResults`
on this path. Firefox 160 does not read the value, so the fix does nothing there.
The other paths call the standard muxer, which sets the value.

Rule: a muxer path that does not call the standard muxer must set `context.maxResultsActual`.

## The extension from PR #3

It **stays** in `extension/`, as a fallback for a Firefox without autoconfig (for example, when an update
removed `config.js`). It has features the urlbar does not have: fuzzy search and closing tabs from the list.
Cmd+T and Cmd+Shift+K do not clash. The floating urlbar is the main new tab box.
We can remove the extension later if nobody uses it.

## Test isolation

- Autoconfig files go only into a Firefox copy: `.ff-app/Firefox.app` (gitignored), made by `uv run harness/ff.py app-copy`.
- `ff install-chrome` refuses an app outside the repo. It installs into the copy and `.ff-profile/`.
- `ff start` uses the copy when it exists.
- `/Applications/Firefox.app` is not changed by the harness or the tests.

## References (read only, nothing imported)

- Zen (MPL-2.0): `src/zen/urlbar/ZenUrlbarController.mjs`, `src/browser/components/urlbar/content/UrlbarInputBase-mjs.patch`,
  `src/zen/common/styles/zen-omnibox.css`.
- The loader is written from the Firefox autoconfig documentation. We did not copy fx-autoconfig.
