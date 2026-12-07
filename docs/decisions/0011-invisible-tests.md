# 0011 — Invisible test runs (headless Firefox, focus guard)

Status: accepted
Date: 2026-11-30

## Context

The user works on the same Mac while the tests run. A visible harness Firefox takes the focus:
the keyboard and the mouse go to the test window. With parallel runs (`run_tests.py`, 6 slots),
many windows open. The user asked for test runs that do not change their work.

PR #15 made `run_tests.py` start Firefox headless. But `ff start` and a direct test run
(`uv run harness/peek_test.py`) still started a visible window.

## Options, in order of preference

1. **Firefox headless on macOS** (`--headless`) with Marionette.
2. **Background mode**: a visible Firefox that never activates (`open -g`, off-screen window, `widget.macos.*` prefs).
3. **Linux container** (Docker, Firefox 160 + Xvfb). Other keys (Ctrl, not Cmd), other look, no macOS behavior.

## Measurements (Firefox 160.0.1, macOS, 6 slots)

- **All tests pass headless.** Chrome-context screenshots, synthesized mouse and key events
  (`synthesizeMouseEvent`, `nsITextInputProcessor`, WebDriver actions), XUL menus and context menus,
  extension popups (`--in-process-extensions`) and the urlbar work. Full run: 11 tests, 89-94 s wall time
  (sum of tests about 490 s). Three runs, all PASS.
- **The window size is set.** `MOZ_HEADLESS_WIDTH=1280`, `MOZ_HEADLESS_HEIGHT=1017`. A chrome screenshot is
  1280x1017 px: the device pixel ratio is 1, not 2 as on a Retina screen.
- **A headless Firefox is a `BackgroundOnly` app** (`lsappinfo info <pid>`): no Dock icon, it cannot become
  the active app. It checks in with LaunchServices as `Foreground` (Info.plist default). After about 50 ms it
  changes to `BackgroundOnly`. Usually this is before it connects to the window server (`!cgsConnection`).
  Sometimes it connects some ms before the change (seen on 160.0.1 and 161.0), but the process is not
  ready yet (`!signalled`) and cannot become active. The focus guard reads the type only after both flags are gone.
- **The frontmost app does not change.** A poll of `lsappinfo front` during full runs did not show a test
  Firefox one time.

Option 1 works for all tests. Options 2 and 3 are not necessary.

## Decision

- `ff start` is **headless by default**. `ff start --visible` or `FF_VISIBLE=1` shows the window, for debugging.
  A direct test run (`uv run harness/<name>_test.py`) is headless too. `--headless` stays as a no-op flag.
- `run_tests.py` is headless by default. `--visible` (old name `--headed`) shows the windows; use it with one test.
- **Focus guard** in `run_tests.py` (headless runs only). A thread polls every 0.1 s:
  - the frontmost app (`lsappinfo front`) must not be a test Firefox (a `firefox` binary inside this repo's `.ff-app/`);
  - each test Firefox with a window-server connection must be `BackgroundOnly`.

  A violation fails the run (`FAIL: focus guard`). The report prints `focus guard: ok (<samples>, <processes>)`.

## Limits

- **Start-up states.** `lsappinfo` shows a new Firefox as `!cgsConnection !signalled type="Foreground"`, then for a few ms
  as `!signalled type="Foreground"`, then `!signalled type="BackgroundOnly"`, then `type="BackgroundOnly"`.
  The guard reads the type only when neither `!cgsConnection` nor `!signalled` shows. Before this fix (2026-11-30),
  the guard sometimes read the short second state and failed a run that had no focus change.

- The guard polls. It can miss an activation that is shorter than one poll (about 0.2 s with the `lsappinfo` calls).
  The `BackgroundOnly` check does not depend on timing: a test Firefox that is not `BackgroundOnly` fails each time.
- The guard looks only at Firefox from this repo (`<repo>/.ff-app/`). A test run in another worktree has its own guard.
- Headless screenshots have a device pixel ratio of 1. For a Retina screenshot in a PR, use `ff start --visible`.
- A test that needs real OS focus behavior (two visible windows, OS popups) needs `--visible`. No current test does.
