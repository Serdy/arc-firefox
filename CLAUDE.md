# arc-firefox — project rules

An Arc-like Firefox without a fork. All repo text is in English.

## Layers

1. WebExtension — command bar and other features that the WebExtension API can do.
2. `userChrome.css` — the look (native vertical tabs, Arc style).
3. `userChrome.js` through autoconfig — Spaces, Peek, layout. Later phase.

We do not patch or build Firefox. Mozilla keeps the security updates.
We write all custom code. Other projects (Zen, command-center) are reference only.

## Safety rules

- Use only the throwaway profiles (`.ff-profile/`, `.ff-profiles/`) and the app copies in `.ff-app/` (all gitignored).
- Never write to or launch the user's real Firefox profile. Never read it without a clear OK from the user.
- Never run `scripts/install.sh` on the real Firefox. The user runs it in their own terminal.
- Tests use synthetic data and local servers only. No third-party network calls.

## Public repo

- Never commit personal data: real emails, employer names, real names, profile paths or ids, screenshots of real use.
  This includes commit messages, PR texts and test fixtures.
- Commit author: `Serdy <5277448+Serdy@users.noreply.github.com>`.

## Workflow

- One worktree and one branch per task: `../arc-firefox-<name>`, from `origin/main`. Each worktree needs its own
  `.ff-app/` copy (`uv run harness/ff.py app-copy`).
- The user tests the branch in the real Firefox before the merge. Then squash-merge the PR.

## Tooling

- All Python runs through uv. Scripts declare deps inline (PEP 723) and run with `uv run`.
- CLI tools run with `uvx` (for example `uvx ruff check harness/`). No venv, no `pip install`.
- geckodriver comes from Homebrew.
- GitHub: public repo `Serdy/arc-firefox` (MIT). Use the default `gh` account for PRs.
  Owner commands (settings, rename, archive) need `GH_TOKEN=$(gh auth token -u <repo owner>)`.
  Do not change the active `gh` account. The repo-local git credential helper already uses the owner token.
- The old history is in the archived private repo `Serdy/arc-firefox-private`. Do not push to it.

## Test harness

Use the `firefox-harness` skill (`.claude/skills/firefox-harness/SKILL.md`).
Short form: `uv run harness/ff.py start`, then `open`, `eval-chrome`, `shot`, `install-ext`, `key`, `stop`.
Run `uv run harness/smoke_test.py` after harness changes.

**Run the tests with `harness/run_tests.py`.**
- During work: `uv run harness/run_tests.py --changed` (tests for the changed files, plus smoke; about 1-2 min).
- Once before the PR: `uv run harness/run_tests.py` (all tests in parallel, about 2 min). Put its table in the PR.
- One test: `uv run harness/run_tests.py folders`. `--list` shows the names.
- A new test file: add it to `TESTS` and `CHANGE_MAP` in `run_tests.py`.
- The runner gives each slot its own profile (`.ff-profiles/w<N>/`), app clone (`.ff-app/w<N>/`) and port (2850+).
  So it does not touch `.ff-profile/` or port 2829. Logs: `.ff-profiles/logs/<test>.log`.
- **Tests are invisible by default.** `ff start` and the runner start Firefox headless: a `BackgroundOnly` app, no window,
  no Dock icon, no focus change. The user works on this Mac: do not start a visible Firefox without a reason.
  Decision: `docs/decisions/0011-invisible-tests.md`.
- `--visible` (runner, `ff start`) or `FF_VISIBLE=1` shows the window. Use it only for debugging, with one test.
  Visible parallel windows take the OS focus from each other, and macOS then closes open menus ("Popup is not open").
- The runner has a focus guard (headless runs): it fails the run when a test Firefox becomes the frontmost app
  or is not `BackgroundOnly` (`lsappinfo`). The report prints `focus guard: ok`.
- Tests call `ff.run(...)` in-process (one geckodriver, a new session per call: ~20 ms instead of ~230 ms).
- Do not add a fixed `sleep` to a test. Wait for a condition (`wait_for` in `essentials_test.py`,
  `RESULTS`/`LOADED` in `floating_urlbar_test.py`).
- A WebDriver session fails when it starts in a window that opens or closes. Use a new session for each try
  (`poll` in `pin_restore_test.py`).
- **A flaky test can be a real race in the product.** Do not only add a retry. Write a fixture that always makes the
  race happen (example: `harness/fixtures/slow-window.uc.js`). Run the test many times before and after the fix.
- **Tests can pass while the real browser fails.** Use the real code path (keys, clicks, a real quit) and data like in
  a real profile: unloaded tabs, many tabs, restored sessions, slow Firefox providers.
- When the user reports a bug that the tests do not show, do not guess. Add debug logs behind a pref (example:
  `arc.urlbar.debug`) and ask the user for the output from the real browser.

Playwright is not used for Firefox. It cannot load extensions or see the browser UI.

## Findings (Firefox 160.0.1 to 162.0.1, geckodriver 0.37.1)

- **Firefox updates.** Firefox in `/Applications` updates itself; `.ff-app/Firefox.app` does not. `ff start` and
  `run_tests.py` warn when the versions differ. Refresh: `uv run harness/ff.py app-copy --force` (reads `/Applications` only).
  Then run the full suite. Firefox 161 changes: `docs/decisions/0002-floating-urlbar.md`, "Firefox 161".
- **An in-app update keeps the autoconfig loader. A new `.dmg` install removes it** (0019).
  The user runs `scripts/install.sh --check` to see if a reinstall is necessary. Exit 1: files are missing or older than the repo.
- Session restore setting in Firefox 162: Settings → Home and startup → "Open previous windows and tabs"
  (pref `browser.startup.page` = 3).
- **Extension shortcuts via `ff key`: they work.** `ff key <combo>` sends keys in the chrome
  context, and the extension command fires. Tested with `harness/fixtures/command-probe` (Alt+Shift+Y).
  Firefox did not need OS focus.
- **Content-context keys do not fire extension shortcuts.** `ff key --content <combo>` reaches
  the page only. Use it for page input, not for extension commands.
- **Fallback:** `ff ext-command <addon-id> <command>` calls the extension's command handler directly
  (`WebExtensionPolicy.getByID(id).extension.shortcuts.onCommand(name)`). It works, but it skips the
  key binding. Use it only when a key test is not possible.
- Chrome context needs `MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1` in the Firefox environment. `ff start` sets it.
- Firefox can apply a staged app update at launch and relaunch itself under a new pid.
  `ff start` finds the process by its profile path. The first launch updated 160.0 to 160.0.1.
- Extension background pages run out of process. Chrome JS cannot read their globals.
  Test extensions through visible effects (tabs, UI, storage) instead.
- **Extension pages load empty on this host.** Popups and `moz-extension:` tabs get an empty document
  (`<html><head></head><body></body></html>`, popup stays 16x8 px). The log shows
  `sandbox_extension_issue_file_to_process failed ... (Operation not permitted)`: the parent cannot give
  the sandboxed extension process file access. Background scripts and `fetch()` still work.
  It also happens outside the Claude sandbox and with a LaunchServices launch.
- **Workaround (test only):** `ff start --in-process-extensions` sets `extensions.webextensions.remote=false`
  in the throwaway profile. Extension pages then run in the parent process and render.
  Web content stays sandboxed. Never set this pref in a real profile.
- **Popups need `--popup` keys.** Chrome-context keys do not reach a popup panel, and Firefox is not the
  active app in tests. `ff key --popup` / `ff type --popup` focus the popup input and send real key
  events with `nsITextInputProcessor`. This needs `--in-process-extensions`.
- **Screenshots include extension popups.** A chrome screenshot misses popup panels (own OS widget).
  `ff shot` draws open extension popups onto the window image with `drawSnapshot`.

- **Each WebDriver session moves focus to the page.** Marionette `newSession` calls `contentBrowser.focus()`.
  A urlbar opened by one `ff` call blurs at the next call. Use `ff steps` for multi-step urlbar flows.
- **A visible Firefox closes its menus when another Firefox takes the OS focus.** `newSession` also calls
  `window.focus()`, so two visible harness instances close each other's menus. Parallel runs are headless.
- **Headless Firefox on macOS:** all tests pass. It checks in with LaunchServices as `Foreground` and changes to
  `BackgroundOnly` after ~50 ms, before it connects to the window server. Headless screenshots have a pixel ratio of 1.
- A Firefox started by `ff.run("start")` is a child of the test process. `pid_alive` reaps it (`waitpid`), else
  the zombie looks alive and `stop` waits 10 s.
- **A search engine URL with an IP address breaks Firefox engine code** (`NS_ERROR_HOST_IS_IP_ADDRESS`).
  The mock engine uses `arc-search.example` and the pref `network.dns.localDomains`.
- **Safe-mode prompt hangs `ff start`.** After 3 killed runs Firefox asks for safe mode before Marionette starts.
  `ff start` sets `MOZ_DISABLE_AUTO_SAFE_MODE=1`.
- **Autoconfig scope:** `Services`, `Ci`, `ChromeUtils` exist; `console` does not. `loadSubScript` refuses
  `file:` URLs, so the loader maps `<profile>/chrome/arc/` to `resource://arc-firefox/`.
- **Autofill needs typed visits** and an up-to-date frecency. Tests insert typed visits and run the
  frecency recalculator (`@mozilla.org/places/frecency-recalculator;1`).
- **Marionette changes urlbar defaults.** Its "recommended prefs" set `browser.urlbar.suggest.searches=false` and empty
  `browser.urlbar.merino.*` on the default branch. `ff start` restores the Firefox defaults of `browser.urlbar.*`.
  Do not set urlbar prefs in the harness: tests must see Firefox defaults, like a real profile.
- **Synthetic mouse events:** `windowUtils.sendMouseEvent` is gone in 160; use `window.synthesizeMouseEvent(type, x, y, {}, {isDOMEventSynthesized: false})`.
  `windowUtils.sendNativeMouseEvent` does not reach Firefox on this host. A window exit cannot be synthesized; dispatch the `mouseout` (relatedTarget null) yourself.
- **Firefox 160 closes the window when the last *visible* tab closes**, also when hidden tabs exist
  (`Tabbrowser#isLastTabInWindow`). `TabClose` fires too late. Spaces wraps `gBrowser.removeTab` and opens a tab first.
- In a loader script, `tab.ownerGlobal !== window` can be true for a tab of the same window (other wrapper). Compare with `gBrowser.tabs.includes(tab)`.
- `menupopup.openPopup(anchor)` without an event leaves `triggerNode` null. Read `triggerNode ?? anchorNode`.
- Session state of a tab is collected lazily. Before `ff stop` (SIGTERM), flush it: `TabStateFlusher.flushWindow(window)`, then `SessionSaver.run()`.
  Session modules are at `moz-src:///browser/components/sessionstore/`.
- `Services.search` is gone in 160. Use `SearchService` from `moz-src:///toolkit/components/search/SearchService.sys.mjs`.
  `UrlbarUtils` is not a window global; result types are in `chrome://browser/content/urlbar/UrlbarShared.mjs`.

## Windows and startup

- **`chromehidden` does not mark a popup window in Firefox 161 and 162.** `isNormalWindow` in `autoconfig/config.js` keeps
  our UI out of popups and mini windows. The scripts need no check of their own. Test: `uv run harness/popup_windows_test.py`.
- **Session restore puts a popup into the first normal window when the main window closed first**, with the popup size
  (599x223). `autoconfig/config.js` repairs the saved sizes (0002, "Start size"). Test: `uv run harness/startup_size_test.py`.
- **`SessionStore.promiseAllWindowsRestored` means only that the tabs are back.** Our scripts load later, at the delayed
  startup of each window. A window has no `arc*` objects before that. A popup never gets them.
- Code that looks at all windows must also count the windows that still start: `gBrowserInit.delayedStartupFinished` is
  false (`startingTabs()` in `arc-pin-restore.uc.js`). Do not wait for them: a window that does not paint blocks you.
- Two windows can start at the same time. Share what each window took, else both restore the same data (`merged` in
  `arc-pin-restore.uc.js`).

## Floating urlbar (new tab box)

- Chrome layer: `autoconfig/` (loader, goes into the app bundle) and `chrome/arc/` (goes into the profile).
  Decision: `docs/decisions/0002-floating-urlbar.md`.
- **Never install into `/Applications/Firefox.app`.** Tests use `.ff-app/Firefox.app` (`ff app-copy`, `ff install-chrome`).
  The user runs `scripts/install.sh` on the real browser.
- End-to-end: `uv run harness/floating_urlbar_test.py`. The search engine is a local mock (no Google).
- `install.sh` without `--profile` reads `~/Library/Application Support/Firefox/profiles.ini` (Install default,
  `compatibility.ini` when there are more installs) and asks to confirm (`--yes`). Test: `harness/install_profile_test.py`
  (temp HOME, fake profiles.ini). Never run it against the real HOME.
- README hero GIF: `uv run harness/hero_demo.py` (synthetic `*.example.com` pages from a local proxy; it refuses HTTPS).
- `chrome/arc/*.sys.mjs` are shared modules (`resource://arc-firefox/<file>`). Firefox loads each once per process.
  Restart Firefox after a change; a new window does not reload them.

- Cmd+T suggestions (0016): empty box = visible tabs (current space), then frecent history. The top hit autofills
  the full URL (tab URL, or the page of the origin with the highest frecency). `uv run harness/urlbar_suggest_test.py`.
- **`tab.isEmpty` throws for an unloaded blank tab** (no `browsingContext`). Check the URL first. A throw in our muxer
  `sort()` stops the view update. Debug logs: pref `arc.urlbar.debug`, Browser Console.
- **A query waits for `isActive()` of every provider.** One slow Firefox provider (semantic history, Suggest; only
  with real data) keeps the old rows. Floating queries set `queryContext.providers` to our list (`FLOATING_PROVIDERS`).

## Arc sidebar (window look)

- `chrome/arc/arc-sidebar.uc.css` + `arc-sidebar.uc.js`. Decision: `docs/decisions/0003-arc-sidebar.md`.
- Needs native vertical tabs. The user turns them on in Settings. Do not set `sidebar.verticalTabs` with
  `defaultPref`: on a new profile, Firefox 160 then saves a broken toolbar order (see 0003, "Prefs").
- The layout (`:root[arc-sidebar]`) applies only with an expanded sidebar. The toolbox is `position: fixed` on the sidebar top.
- Auto-hide: pref `arc.sidebar.autohide`. The sidebar button, Ctrl+Z and Cmd+S toggle it; `ff move 1 400` shows the overlay.
  The hot zone is the 10px strip plus all points left of it; a `mouseout` to outside the window on the left also shows it.
  Move the overlay with `inset-inline-start`, never `transform`/`translate`: the floating urlbar is `position: fixed` in the toolbox.
- The Firefox tool buttons and the gear are in the `sidebar-main` shadow DOM. Author sheets do not apply there; the
  script adds a `<style>` to the shadow root, scoped to `:host([arc-hide-tools])`.
- An open menu gets all mouse events: after it closes, `:hover` stays on the old element until the next mouse move.
  Tests move the mouse once after the menu closes.
- The normal urlbar is off screen in this layout. `floating_urlbar_test.py` turns vertical tabs off;
  `--arc-layout` runs it in the Arc layout (`run_tests.py floating_urlbar_arc`, part of the full run).
- `floating_urlbar_test.py` clicks at fixed offsets (`CLICK_OUTSIDE`). It needs the default 1280x1017 headless window.
- End-to-end: `uv run harness/arc_sidebar_test.py`. Installer rollback: `uv run harness/install_test.py`.

## Spaces

- `chrome/arc/arc-spaces.uc.js` + `arc-spaces.uc.css`. Decision: `docs/decisions/0004-spaces.md`.
- Space list: pref `arc.spaces.list` (JSON). Tab space: SessionStore tab value `arcSpace`. Active space: window value `arcActiveSpace`.
- Other spaces' tabs are hidden with `gBrowser.hideTab`. Pinned tabs show in all spaces.
- Ctrl+1..9 (macOS) switch spaces. Cmd+1..9 stays tab select.
- No "⋯" button. Right-click on an icon, the empty row or "+" opens the space menu. Many spaces: dots (`[compact]`), then scroll.
- **`sidebar-main` cancels unknown `contextmenu` events** (`preventDefault()` on `#sidebar-container`). A XUL `context`
  attribute on our elements in the sidebar does nothing. Listen for `contextmenu`, stop it, open the menu yourself.
- Test menus with real events (`harness/space_menu.py`), not `menu.openPopup()`. macOS Ctrl+click is button 2 with Ctrl
  for mousedown, contextmenu and mouseup. A button 0 `contextmenu` is the menu key: Firefox sends it to the focused element.
- End-to-end: `uv run harness/spaces_test.py`. It restarts with `ff start --restore-session`.

## Folders and Live Folders

- `chrome/arc/arc-folders.uc.js` + `.uc.css`, network in `arc-live-folders.sys.mjs`. Decision: `docs/decisions/0006-folders.md`.
- A folder is a Firefox tab group. Each folder has one hidden keeper tab (tab value `arcFolderKeeper`); Firefox
  removes an empty group. Icon and live settings: pref `arc.folders` by group id.
- Subfolders: each is its own tab group with `parent` in `arc.folders`. `arrange()` keeps it after its parent.
  A collapsed parent collapses its subfolders and hides their rows (`[arc-folder-hidden]`). See 0006, Decision 1a.
- `arc-spaces.uc.js` hides groups of other spaces (`[arc-other-space]`) and removes their labels from the
  drag and drop targets. Group space = space of its keeper tab.
- The tab context menu opened with `menu.openPopup(tab)` has no trigger node: Firefox takes the selected tab as context tab.
- A synthetic drag (`startDragSessionForTests`) does not reach the Firefox "drop into group" branch. Test the drop
  path with `group.addTabs()`.
- Live folder requests go only to github.com. Tests set `arc.livefolders.github.testBase` to the local mock
  (`harness/github_mock.py`); the module accepts only 127.0.0.1 or localhost there. Never call the real github.com in tests.
- End-to-end: `uv run harness/folders_test.py`.

## Essentials

- `chrome/arc/arc-essentials.uc.js` + `.uc.css`. Decision: `docs/decisions/0007-essentials.md`.
- An Essential is a Firefox pinned tab. The grid is the Firefox pinned container with our CSS (Arc layout only).
- Tab values: `arcEssentialUrl`, `arcEssentialLanding` (redirect target), `arcEssentialIcon` (data: favicon).
- Cmd+W on an Essential: reset to the Essential URL, unload, select the last used tab. `BrowserCommands.closeTabOrWindow` is wrapped.
- `SessionStore.setTabState` replaces the custom tab values too. Start from `getTabState(tab)` and change `entries`.
- Scripted drag events pin a tab dropped on the grid (Firefox drop code). A scripted reorder in the grid gets a wrong
  drop position; tests reorder with `gBrowser.moveTabTo`.
- Firefox converts page favicons to `data:` URIs. Places does not keep a favicon sent with `no-store`.
- End-to-end: `uv run harness/essentials_test.py` (local HTTP server, no other network).
- **Per container** (0014, pref `arc.essentials.perContainer`, default true): grid = `tab.userContextId` if a space uses
  it, else 0. `arc-spaces.uc.js` `applyGrid` hides other grids: `hideTab` refuses pinned tabs, so it sets `hidden` +
  `[arc-other-grid]` and moves them to the end of the pinned tabs.
- **The Firefox drag code mixes visible indexes with `pinnedTabCount`** (counts hidden pinned tabs too). In drag
  handlers `gBrowser.pinnedTabCount` gives the visible count. `tab.elementIndex` throws for a hidden tab.
- End-to-end: `uv run harness/essentials_containers_test.py`.

## Space pins (pinned section of a space)

- `chrome/arc/arc-space-pins.uc.js` + `.uc.css`. Decision: `docs/decisions/0008-space-pins.md`.
- A space pin is a normal tab with tab value `arcSpacePinned` = "1" ("0" = the user unpinned it). Tabs in folders
  are pinned too. Firefox pinned tabs stay Essentials.
- Order rule: in each space, pinned items come before unpinned tabs (`normalize()`). The divider
  `#arc-pins-divider` is our element in `#tabbrowser-arrowscrollbox`; `allTabs` is redefined to skip it.
- The pinned URL, the dot, Reset/Replace and Cmd+W are the Essentials code (`arcEssentials.kept(tab)`).
- Drop section = pointer above or below the divider line (capture `drop` listener). Tests use scripted drag events.
- Auto-archive: pref `arc.spaces.archiveHours` (default 12), `arc.spaces.archiveSince` (first check).
- End-to-end: `uv run harness/space_pins_test.py` (local HTTP server, no other network).

## Pin store

- `chrome/arc/arc-pin-restore.uc.js` + `arc-pin-store.sys.mjs`. Decision: `docs/decisions/0020-pin-store.md`.
- Essentials, space pins and folders are saved in `<profile>/arc-pins.jsonlz4`. A new window takes the missing ones back.
  Firefox restores only its own pinned tabs when session restore is off, and on macOS after the last window closed.
- Tab value `arcPinId`: a pin is open one time in all windows. Code that copies tab values is safe: a copy gets a new id.
- The same pin in two windows can have two ids. `signature()` finds it. Test first starts with two windows too.
- `ff stop` is SIGTERM: it does not save the store. Use `FLUSH_JS` (`essentials_test.py`) before it, or a real quit.
- Test a restart with a real quit: `Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit)` from a sandbox with its own
  timers, not only `ff stop`. Test with session restore off too.
- End-to-end: `uv run harness/pin_restore_test.py` (local HTTP server, no other network).

## Peek

- `chrome/arc/arc-peek.uc.js` + `.uc.css`, actor `arc-peek-child.sys.mjs` / `arc-peek-parent.sys.mjs`. Decision: `docs/decisions/0009-peek.md`.
- The Peek page is a real tab: hidden, selected while open, `[arc-peek-tab]`. Firefox shows a selected tab (`updateCurrentBrowser`),
  so the script sets `hidden` again. Space code must skip `[arc-peek-tab]` tabs.
- The tab under it stays rendered: panel class `split-view-panel-active` and a wrapped `gBrowser._getSwitcher`
  (`shouldDeactivateDocShell`). Our author sheets cannot set `-moz-subtree-hidden-only-visually`.
- **Actors in web content need `safeForUntrustedWebProcess: true`**, else `getActor` says "doesn't match remote type".
- **A link click is `defaultPrevented` before a bubble listener runs**, also in the system group. Use a capture listener.
- **A uc.js `window.foo` is not visible to a `.sys.mjs` module** (wrapper expando). Register windows in the module
  (by `window.browsingContext.id`). `element.ownerGlobal` is undefined there; use `ownerDocument.defaultView`.
- The child decides from `Services.cpmm.sharedData` ("arc-peek": kept browser ids). Prefs: `arc.peek.auto`, `arc.peek.modifier`.
- `window.synthesizeMouseEvent(..., { modifiers })` takes `nsIDOMWindowUtils.MODIFIER_*` bits (alt 1, ctrl 2, shift 4, meta 8).
- A Shift+click new window can become Marionette's window. Mark the test window before, close the others after.
- End-to-end: `uv run harness/peek_test.py` (two local sites: 127.0.0.1 and localhost, same port).

## Copy URL

- `chrome/arc/arc-copy-url.uc.js` + `.uc.css`. Decision: `docs/decisions/0010-copy-url.md`.
- Cmd+Shift+C is a reserved XUL key. The script removes the DevTools key `key_inspectorMac` (same combination).
  Cmd+Opt+C stays the Inspector.
- Chrome-context `ff key` does not reach the page. To test a key with the page focused, send it with
  `nsITextInputProcessor` in chrome (`harness/copy_url_test.py`, `PAGE_KEY_JS`).
- Marionette can switch to a window that a test opens. Mark the first window; do not compare with `document`.
- The test writes the macOS clipboard and puts the old text back.
- End-to-end: `uv run harness/copy_url_test.py` (local HTTP server, no other network).

## New tab toast

- `chrome/arc/arc-tab-toast.uc.js` + `.uc.css`; the pill is `.arc-toast` in `arc-toast.uc.css` (shared with Copy URL).
  Decision: `docs/decisions/0018-tab-toast.md`. Pref `arc.toast.newTab` (default true).
- Shows for `gBrowser.addTab` with `inBackground: true` and `originPrincipal` (a link of a page: context menu, Cmd+click,
  middle click). Not for arc* options, lazy, pinned or bulk tabs. A dedup hit (`arcTabDedup.last.how` "addTab"): "Tab Already Open".
- Place: top right of `#tabbrowser-tabpanels`. Tests read `arcTabToast.shown` and `arcTabToast.last`.
- A click selects the tab (`arcTabToast.target`; space, Peek and split view code react to `TabSelect`) and expands
  its collapsed folders. Shown for 3.5 s; the timer does not hide a `:hover` toast, `mouseleave` starts it again.
- Find the window of a tab with `Services.wm` + `gBrowser.tabs.includes(tab)`: `tab.ownerGlobal.gBrowser` can fail.
- A content context menu opens with real events: `synthesizeMouseEvent` mousedown, contextmenu, mouseup (button 2) on
  the browser, then `menu.activateItem(item)`. Middle click: button 1 events.
- End-to-end: `uv run harness/tab_toast_test.py` (local HTTP server, no other network).

## Split view

- Native Firefox split view (`tab-split-view-wrapper`, 2 tabs, side by side) + `chrome/arc/arc-split-view.uc.js` / `.uc.css`.
  Decision: `docs/decisions/0012-split-view.md`.
- Ctrl+Shift+= opens a split view (new pane: `about:opentabs` + the Cmd+L box), Ctrl+Shift+- separates. Cmd+W closes the focused pane.
- **Code that moves new tabs must skip `tab.splitview`.** `moveTabBefore` on a tab in a wrapper takes it out, and Firefox
  dissolves a split view with one tab. Move the wrapper (`moveTabBefore(wrapper, ...)`) instead.
- Both tabs share `arcSpace` and `arcSpacePinned`: the first tab decides (`arcSplitView.sync`, `spaceOf`, `isPinned`).
- `hideTab`/`showTab` of one split tab hides or shows both. Pinned tabs (Essentials) cannot be in a split view.
- Selecting a tab outside the split suspends its panels (removes `split-view-panel-active`). Peek sets the class again after its select.
- `#tabbrowser-tabpanels[splitview]` is a flex row, also while a split view is suspended. An overlay panel needs `position: absolute`.
- End-to-end: `uv run harness/split_view_test.py` (local HTTP server, no other network).
- **Drag to split** (0012, "Drag to split"): like Zen, the row under the pointer; the pointer 300 ms in its middle 50 %,
  or a drop on a page half. It replaces the Firefox "hold a tab over a tab = new tab group" (`_triggerDragOverGrouping`
  is wrapped). In the middle of a row, the wrapped `_animateTabMove` moves only the dragged row. Pref `arc.splitview.dragToSplit`.
- **The dragged row is `position: absolute` with `top` relative to `#tabbrowser-tabs`.** In the Arc layout the toolbox
  is above the tab list, so `#tabbrowser-tabs` must be the containing block (`arc-sidebar.uc.css`), else Firefox draws
  the dragged row a toolbox height above the pointer and moves the wrong rows.
- Test drags with trusted events: `windowUtils.dispatchDOMEventViaPresShellForTesting` and the drag session
  DataTransfer (`split_drag_test.py`). Give `dragend` the drop result (`dropEffect` "move"/"none"), else Firefox
  moves the tab to a new window.

## Space containers

- `chrome/arc/arc-space-containers.uc.js` + `.uc.css`. Decision: `docs/decisions/0013-space-containers.md`.
- Space field `container` (userContextId, 0 = none) in `arc.spaces.list`. New tabs: `gBrowser.addTab` is wrapped.
  A tab with no container gets the space container; session restore (`url` null, `bulkOrderedOpen`), `openWindowInfo`,
  pinned tabs and `arcKeepContainer` stay. Option `arcSpace` gives another space than the active one.
- A changed container also needs the principals with the new `userContextId` (`principalWithOA`), like `openLinkIn`.
- Firefox cannot change the container of a live tab. Reopen = a copy with the same URL and tab values, then close the old.
- SessionStore collects the state of a loaded page later: `getTabState` can have no entries. Read the browser URL first.
- Cookies are per host, not per port: the local mocks on 127.0.0.1 share cookies. Compare one cookie name.
- Live folders fetch with the container of the folder's space (`fetchPulls(..., { userContextId })`).
- End-to-end: `uv run harness/space_containers_test.py` (local HTTP server, GitHub mock, no other network).

## Space rules

- `chrome/arc/arc-space-rules.uc.js` + `.uc.css`. Decision: `docs/decisions/0015-space-rules.md`.
- Rules: pref `arc.spaces.rules` (JSON, one ordered list, first match wins): `{ id, space, type, pattern }`,
  type `host` (`a.b.com` or `*.b.com`), `contains` or `regex`. Only http and https URLs. Same-tab pref: `arc.spaces.rules.sameTab`.
- Hooks: `gBrowser.addTab` (new tabs), `win.browserDOMWindow` (external links: a window that shows the target space),
  a tabs progress listener (first load of an empty tab, same-tab navigation), `window.arguments` at a cold start.
- **`window.browserDOMWindow` properties are read-only** ("openURI is read-only"). Replace the whole object with a
  wrapper (Peek does the same). Keep both wrappers complete.
- A routed tab: `addTab` with `arcSpace` + `arcRouteContainer`; `arc-space-containers.uc.js` gives it the target container
  unless the user chose a container. Code that opens a tab in its own space or container: pass `arcSpace`,
  `arcKeepContainer` or `arcSkipRoute`, else a rule can move the tab (also at its first load).
- **Cold start:** session restore puts its tabs before the tab of the `-url` URL. Find that tab by its URL, not its index.
- External link test: `Cu.createCommandLine(["-url", url], null, Ci.nsICommandLine.STATE_REMOTE_EXPLICIT)` +
  `Cc["@mozilla.org/browser/final-clh;1"].getService(Ci.nsICommandLineHandler).handle(cmd)`. Cold start: `ff start --url URL`.
- A window screenshot does not show a XUL panel. `space_rules_test.py` moves the editor box into the window for the shot.
- End-to-end: `uv run harness/space_rules_test.py` (local HTTP server, test host names via `network.dns.localDomains`).

## Tab dedup (one tab per page)

- `chrome/arc/arc-tab-dedup.uc.js`. Decision: `docs/decisions/0017-tab-dedup.md`. Pref `arc.tabs.dedupe` (default true).
- Same page = scheme, host, port, path, query; no `#fragment`, no trailing slash. GitHub `/pull/N`, `/issues/N` and
  their sub-pages are one page. Scope: the target space only (rule space, else the active space; a target=_blank tab:
  its own space), all windows (same private mode). Essentials never count. `arcTabDedup.targetSpace(url)`.
- The Cmd+T/Cmd+L top hit switches only to a tab of the current space (`queryContext.arcTopHitTab`, set in
  `floating-urlbar.uc.js`; a `.sys.mjs` module cannot read `window.arcSpaces`).
- Hooks: `browserDOMWindow.openURI` (OPEN_EXTERNAL), `gBrowser.addTab` (returns the found tab), a progress listener
  (first load of a target=_blank tab or of an empty new tab page: the new tab closes).
- It loads after `arc-space-rules.uc.js`, so its wrappers run first. They ask `arcSpaceRules.route(url)` for the target
  space. The rules listener runs first and asks `arcTabDedup.duplicateFor()`. Code that opens a tab with an `arc*`
  option is never deduped.
- Test GitHub host: pref `arc.tabs.dedupe.testGithubHost` (only `*.example`, `*.test`, `localhost`).
- End-to-end: `uv run harness/tab_dedup_test.py` (local HTTP server, no other network).

## Import from Arc

- `chrome/arc/arc-import.sys.mjs` (parser, history, bookmarks) + `arc-import.uc.js` (menu, dialog, tabs) + `.uc.css`.
  Decision: `docs/decisions/0005-arc-import.md`.
- **Never read the user's real Arc data** (`~/Library/Application Support/Arc/`). Tests use synthetic data:
  `harness/fixtures/arc/StorableSidebar.json` and History files that the test makes in a temp folder.
- `PlacesUtils.history.insertMany` stores the same visit twice. The importer checks `moz_historyvisits` first.
- `Sqlite.sys.mjs` refuses a `LIKE` with a literal; use a bound parameter.
- End-to-end: `uv run harness/arc_import_test.py`.

## Command bar

- Extension in `extension/`. Decision: `docs/decisions/0001-command-bar.md`.
- `npm install`, then `npm run lint`, `npm test`, `npm run build` (→ `dist/arc-command-bar-<version>.xpi`).
- End-to-end: `uv run harness/command_bar_test.py` (after `npm run build`).
