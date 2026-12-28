# 0020 — The pin store

Status: accepted
Date: 2026-12-16

## Context

User report: "I only opened Firefox and closed it, and the pinned tabs disappeared." The Essentials stayed.
The user closed the window with the red button after a site opened a photo in a popup window.

Space pins (0008) and folders (0006) are normal tabs for Firefox. Firefox does not bring normal tabs back in these cases:

| Case | "Open previous windows and tabs" | Space pins and folders | Essentials |
|---|---|---|---|
| Quit (Cmd+Q), start | off (the Firefox default) | lost | stay |
| Quit (Cmd+Q), start | on | stay | stay |
| Close the last window, open a new one (macOS) | off or on | lost | stay |
| Close the last window, quit, start | off or on | lost | lost |

Measured on Firefox 162.0.1 before the fix. The second row was the only case in our tests.

The macOS case is in `SessionStore.sys.mjs`, `#initializeWindow`: with `AppConstants.platform == "macosx"`, Firefox
splits the last closed window. Only the Firefox pinned tabs go into the new window. The other tabs stay in
History → Recently Closed Windows. The startup setting does not change this.

The cause is not the 162 update. The old scripts on 161 have the same result.

## Decision

Pins do not depend on Firefox session restore. Each window saves its kept tabs (Essentials, space pins, folders) in a
file. A new window takes back the saved tabs that are not open in any window.

| Option | Result |
|---|---|
| Set `browser.startup.page` = 3 as a default | Fixes one row. The macOS window case stays. It also changes the unpinned tabs. |
| Open the last closed window again in the new window | All tabs come back, also the ones the user wanted to close. No help after a quit. |
| **Own file** | All rows. The unpinned tabs keep the Firefox behaviour. |

| File | Does |
|---|---|
| `chrome/arc/arc-pin-store.sys.mjs` | The file `<profile>/arc-pins.jsonlz4` (and `.bak`), one copy for all windows. |
| `chrome/arc/arc-pin-restore.uc.js` | Saves the tabs of a window, takes missing tabs back, closes double tabs. |

### Rules

- **Entry:** each window has a random key and one entry `{ tabs, groups }`. An entry with no open window is an orphan.
- **Take back:** a window that opens (and each window after a Firefox restore) takes the orphan tabs that are not open.
  It uses `SessionStore.setWindowState(win, state, false)`, so containers, folders, icons and tab values come back.
  The tabs are not loaded until the user clicks them. An orphan goes only when all its tabs are open.
- **Id:** each kept tab has the tab value `arcPinId`. A pin is open one time in all windows.
  "Restore Previous Session" and "Undo Close Window" bring the unpinned tabs; the double pins close.
  Duplicate Tab gives the copy a new id.
- **A window that starts later:** Firefox restores the tabs of a window before our scripts load there (after its first
  paint). A window that takes pins also counts the tabs of these windows, through SessionStore. Before, it took their
  pins: a pin moved to the wrong window or came two times. We do not wait for these windows: a window that does not
  paint would block the store.
- **Two windows that start at the same time:** a window tells the others which saved pins it has as the same pin, so
  they do not restore them again. A second copy of a folder keeps its keeper tab while it keeps a real tab.
- **The same pin in two windows** (same section, folder, space, container and pinned URL, other ids): a window that
  takes the pins of closed windows takes it one time. A pin that is two times in one window stays two times.
- **"Close Double Pins…"** in the space menu closes double pins of the window after a question. It shows only when there
  are doubles. The closed tabs go to "Recently Closed Tabs".
- **Remove:** a pin that the user closes or unpins leaves the entry, so it does not come back.
- **A closed second window:** its pins go to the next window that opens.
- **First start with this version:** no file exists. The pins come from the last Firefox session. If that session has no
  space pins, the last closed window with space pins gives them.
- **Damaged file:** the `.bak` file is used.

### Not changed

- Unpinned tabs follow the Firefox setting. Turn on "Open previous windows and tabs" to keep them after a quit.
- Private windows and popup windows do not save or take pins.

### Data

The file has the URL, title, icon and tab values of each kept tab. It has no history entries, form data, cookies or session
storage. "Clear history when Firefox closes" does not delete it, like bookmarks. The file stays after an uninstall.

## Tests

`uv run harness/pin_restore_test.py` (fresh profile, `.ff-app` copy, local HTTP server, no other network). It quits
with `Services.startup.quit(eAttemptQuit)` (the Cmd+Q path) and closes windows with `tryToCloseWindow()`:

- all rows of the table, with two spaces, a container, a folder with a subfolder and an Essential;
- the main window closes before a page popup; the popup has no pins;
- "Restore Previous Session" and "Undo Close Window": no double pins or folders;
- first start without a file: session restore off, on, and pins only in a closed window;
- two windows with the same pins, and two windows with different pins, also when our scripts load late in the second
  window (`harness/fixtures/slow-window.uc.js` holds its delayed startup); "Close Double Pins…";
- closed and unpinned pins stay away; Duplicate Tab; a private window; a damaged file.

By hand: a profile of Firefox 161.0 with the scripts of the version before this one, then 162.0.1 with this version.

## Costs and risks

- **Firefox internals:** `SessionStore.setWindowState`, `SessionStartup.state`, `SSWindowRestoring`, `SSWindowRestored`.
- A change in the last 1.3 s before a crash or a kill is not in the file: a pin closed then comes back.
  A normal window close and a quit save it.
- `chromehidden` on the root does not mark a popup in Firefox 161 and 162. The loader checks the window type (0002).
