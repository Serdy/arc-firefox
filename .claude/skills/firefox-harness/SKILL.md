---
name: firefox-harness
description: Drive Firefox (the test copy in .ff-app/, else /Applications/Firefox.app) for tests in arc-firefox — start it with a throwaway profile, open pages, run JS in page or browser UI, take full-window screenshots, install extensions, send key combos. Use for any test, check or screenshot of the extension, userChrome.css or userChrome.js.
---

# Firefox harness

`harness/ff.py` is a stateless CLI. `start` launches one long-lived Firefox, **headless by default**.
Each other command opens a short WebDriver session (geckodriver `--connect-existing`) and ends it.
The browser stays open between commands. Run all commands from the repo root.

## Run the tests

```sh
uv run harness/run_tests.py --changed   # during work: tests for the changed files, plus smoke
uv run harness/run_tests.py             # once before the PR: all tests, 6 parallel slots
uv run harness/run_tests.py spaces peek # some tests by name (--list shows the names)
```

- Each slot has its own profile (`.ff-profiles/w<N>/`), Firefox.app clone (`.ff-app/w<N>/`) and port (2850+).
- **Invisible by default.** Firefox runs headless: no window, no Dock icon, it never takes the focus from the user.
  The user works on this Mac. Do not use `--visible` unless you must see the window.
- `--visible` (old name `--headed`) shows the windows; use it with one test only:
  parallel visible windows take the OS focus from each other, and macOS closes the open menus.
- A focus guard fails the run when a test Firefox becomes the frontmost app or is not a `BackgroundOnly` app.
  The report prints `focus guard: ok (...)`. See `docs/decisions/0011-invisible-tests.md`.
- The runner prints a timing table and exits with 1 when a test fails. Logs: `.ff-profiles/logs/<test>.log`.
- `--changed` compares with `origin/main` (merge base), the work tree and new files. Map: `CHANGE_MAP` in `run_tests.py`.
- A test calls `ff.run("eval-chrome", js)` (in-process, ~20 ms per call). Wait for conditions, not fixed times.

## Rules

- `start` runs `.ff-app/Firefox.app` when it exists, else `/Applications/Firefox.app`. `--app` or `FF_APP` overrides.
- Autoconfig and `userChrome.js` go only into the copy: `ff app-copy`, then `ff install-chrome`.
  Never install into `/Applications/Firefox.app`; the user's real browser uses it.
- Only the throwaway profile in `.ff-profile/`. Never point the harness at a real profile.
- One manual harness Firefox at a time (Marionette port 2829, override with `FF_MARIONETTE_PORT`).
  `FF_PROFILE` (a folder in `.ff-profiles/`) and `FF_APP` select another instance; `run_tests.py` sets them.
- `start` is headless. `--visible` or `FF_VISIBLE=1` shows the window (debugging only).
  The headless window is 1280x1017 with a pixel ratio of 1. A direct test run (`uv run harness/x_test.py`) is headless too.
- Stop the browser at the end of a task: `uv run harness/ff.py stop`.
- Put screenshots in `shots/` (gitignored). Copy a screenshot to `docs/screenshots/` only for a PR.

## Commands

| Command | Does |
|---|---|
| `start [--visible] [--fresh] [--in-process-extensions] [--restore-session] [--url URL]` | Launch Firefox, headless unless `--visible`. `--fresh` deletes `.ff-profile/` first. `--restore-session`: restore the last windows and tabs (`browser.startup.page=3`). `--url URL` (repeatable): open the URL like a link from another app at a cold start (`-url URL`). Restores the Firefox defaults of `browser.urlbar.*` prefs that Marionette changes. `--in-process-extensions`: test-only, makes extension popups render (see CLAUDE.md "Findings"). |
| `stop` / `status` | Stop the browser / show pid and port. |
| `open <url> [--new-tab]` | Load a URL. Prints the URL and title. |
| `eval-content '<js>'` | Run JS in the page. Prints the result as JSON. |
| `eval-chrome '<js>'` | Run JS in the browser UI (`gBrowser`, `Services`, `document` = browser.xhtml). |
| `shot <file> [--content]` | Screenshot. Default: full window with tabs, toolbar and open extension popups. `--content`: page only. |
| `app-copy [--source APP] [--force]` | Copy Firefox.app to `.ff-app/Firefox.app` and remove the quarantine flag. |
| `install-chrome [--uninstall]` | Run `scripts/install.sh` for the copy and `.ff-profile/`. Refuses an app outside the repo. Restart Firefox after it. |
| `click <css> [--content] [--offset DX DY]` | Click the centre of an element, or a point DX, DY pixels from it. Default: browser UI. |
| `move <x> <y>` | Move the mouse to a window point (CSS pixels from the top left), with real pointer events. Example: `move 1 400` for the left edge. |
| `sleep <seconds>` | Wait. Useful inside `steps`. |
| `steps '<cmd>' '<cmd>' ...` | Run many of `open`, `eval-*`, `shot`, `key`, `type`, `click`, `move`, `sleep` in one WebDriver session. |
| `install-ext <dir or .xpi>` | Temporary add-on install. Prints the add-on id. Lost on `stop`. |
| `key <combo> [--content \| --popup]` | Send keys, e.g. `Cmd+Shift+K`, `Alt+Shift+Y`, `Escape`. Default: chrome context. `--popup`: into the open extension popup. |
| `type <text> [--content \| --popup]` | Type text. `--popup`: into the open extension popup. |
| `ext-command <id> <name>` | Fire an extension command without keys (fallback only). |

JS: an expression without `return` gets `return (...)` added. For many lines, write `return` yourself.

## Recipes

```sh
uv run harness/ff.py start
uv run harness/ff.py install-ext extension/
uv run harness/ff.py open https://example.com
uv run harness/ff.py key Cmd+Shift+K          # extension shortcut: chrome context
uv run harness/ff.py shot shots/palette.png
uv run harness/ff.py eval-chrome 'gBrowser.tabs.map(t => t.label)'
uv run harness/ff.py stop
```

- Test a `userChrome.css`: copy it to `.ff-profile/chrome/userChrome.css`, then `stop` and `start`.
  The pref `toolkit.legacyUserProfileCustomizations.stylesheets` is already true.
- Open `about:` pages with `open about:newtab` (works in the current tab).
- Extension background globals are out of process. Check visible effects instead (tabs, UI, storage).

## Chrome layer (autoconfig, floating urlbar)

```sh
uv run harness/ff.py app-copy                 # once per worktree; add --force after a Firefox update
uv run harness/ff.py stop
uv run harness/ff.py install-chrome           # autoconfig into the copy, chrome/arc into .ff-profile
uv run harness/ff.py start
uv run harness/ff.py eval-chrome 'window.arcLoaderFiles'    # what the loader loaded
uv run harness/ff.py steps 'key Cmd+T' 'type pra' 'sleep 1' 'shot shots/box.png' 'key Escape'
uv run harness/ff.py steps 'key Cmd+L' 'type pra' 'sleep 1' 'shot shots/box-l.png' 'key Escape'
uv run harness/floating_urlbar_test.py        # full end-to-end test
```

**Use `steps` for urlbar flows.** Each new WebDriver session focuses the page (Marionette `newSession`).
The urlbar then blurs, and the floating box closes. Separate `ff key` and `ff type` calls do not work for it.

## Extension popups

```sh
uv run harness/ff.py start --in-process-extensions
uv run harness/ff.py install-ext dist/arc-command-bar-0.1.0.xpi
uv run harness/ff.py key Cmd+Shift+K          # opens the popup (chrome context)
uv run harness/ff.py type --popup "mdn"       # types into the popup input
uv run harness/ff.py key --popup Enter
uv run harness/ff.py shot shots/popup.png     # the popup is drawn onto the window image
```

With `--in-process-extensions`, chrome JS can read the popup DOM:
`document.querySelector("browser.webextension-popup-browser").contentDocument`.

## Known behavior

- Extension shortcuts fire only from chrome-context keys (`key` without `--content`). See CLAUDE.md "Findings".
- Without `--in-process-extensions`, extension popups and `moz-extension:` tabs load empty on this host.
- The first `start` after a Firefox update can take longer: Firefox applies the update and relaunches.
- A WARNING about different Firefox versions: run `app-copy --force`, `install-chrome`, then the full suite.
- A session starts in the newest window. It fails while that window opens or closes ("contentBrowser is null").
  Try again with a new session (`poll` in `pin_restore_test.py`).
- On failure, read `.ff-profile/firefox.log` and `.ff-profile/geckodriver.log`.
- Killed runs count as startup crashes. `ff start` sets `MOZ_DISABLE_AUTO_SAFE_MODE=1`, else Firefox shows a
  safe-mode prompt after 3 and Marionette never starts.

## Check the harness

`uv run harness/smoke_test.py` — must print `PASS`. Then `uv run harness/run_tests.py` for all tests.
