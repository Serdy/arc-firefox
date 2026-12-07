# 0004 — Spaces (version 1)

Status: accepted
Date: 2026-11-26

## Context

Arc groups tabs into Spaces. Each space has a name, an icon and a colour. The sidebar shows only the tabs of
the active space. A row of space icons at the bottom of the sidebar switches spaces.

Zen does this with large patches to `Tabbrowser` and `SessionStore` (see `docs/zen-baseline.md`, "Spaces / workspaces").
We do not patch Firefox. We use the userChrome.js loader from 0002 and public chrome APIs only.

Out of scope for version 1: a container per space, swipe between spaces, Essentials, Peek, sync of spaces between windows.

## Decision

One chrome script and one style sheet, loaded by the autoconfig loader:

| File | Does |
|---|---|
| `chrome/arc/arc-spaces.uc.js` | Space list, tab tags, show and hide, the space row, the form, the menus, the shortcuts. |
| `chrome/arc/arc-spaces.uc.css` | The space row, the form, the space colour tint. |

`scripts/install.sh` already installs every `*.uc.js` and `*.uc.css`. No change was needed.

### Data

| What | Where | Why |
|---|---|---|
| Space list: `[{id, name, icon, color}]` | Pref `arc.spaces.list` (JSON string) | One list for all windows. It survives a restart, also without session restore. Each window observes the pref. |
| Space of a tab | `SessionStore.setCustomTabValue(tab, "arcSpace", id)` | Session restore and Undo Close Tab keep it. No Firefox patch. |
| Active space of a window | `SessionStore.setCustomWindowValue(win, "arcActiveSpace", id)` | Each window has its own active space. Session restore keeps it. |

- The first start creates one space: "Home", 🏠, grey (no tint, the default Arc look from 0003).
- A tab with no value or an unknown space id belongs to the first space. A space deleted in another window
  therefore moves its tabs to the first space in this window.
- Colours are a fixed list of ids (`grey`, `blue`, `purple`, `pink`, `red`, `orange`, `yellow`, `green`, `teal`).
  The pref stores the id, not the RGB value.

### Show and hide

- Only tabs of the active space are visible. Others get `gBrowser.hideTab()`. Firefox keeps hidden tabs out of the
  tab strip, Ctrl+Tab, Cmd+1..9 and "Close other tabs".
- Pinned tabs stay visible in all spaces (`hideTab` refuses pinned tabs). They become Essentials later.
  An unpinned tab joins the active space.
- **Switch:** set the active space, select the last used tab of that space (`lastAccessed`), then hide the others.
  A switch to an empty space opens a new tab there. A selected pinned tab stays selected.
- **New tabs** open in the active space: `TabOpen` tags the tab. This covers the Cmd+T box, "+ New Tab", links and
  external URLs. Session restore and Undo Close Tab then put the saved value back (`SSTabRestoring`).
- **A selected tab of another space** (a tab switch result in the Cmd+L box, Undo Close Tab) switches the window to
  that space.
- **Session restore:** Firefox restores the `hidden` state of each tab and our values. On `SSWindowRestored` the script
  reads the active space again and applies it.

### Closing the last visible tab

Firefox 160 closes the window when the last *visible* tab closes, also when hidden tabs exist
(`Tabbrowser#isLastTabInWindow` skips hidden tabs). The tabs of all other spaces would close with the window.
`TabClose` fires after Firefox makes this decision, so it is too late.

The script wraps `gBrowser.removeTab` (all close paths call it, also `removeTabs`). Before the last visible tab closes
and hidden tabs exist, it opens a new tab in the active space. Firefox then selects that tab. A move of the last visible
tab to another window goes through `swapBrowsersAndCloseOther` of the receiving window; each window wraps it and asks
the source window to do the same.

If a pinned tab is visible, Firefox selects it and the space stays empty. That is the Arc behaviour with Essentials.

### UI

- **Space row:** a `<hbox id="arc-spaces-bar">` with `slot="tabstrip"` in `sidebar-main`. It is the second element in
  the slot after `#vertical-tabs`, so it sits under the tab list. In the Arc layout the Firefox tool buttons are hidden
  (0003, "Sidebar tool buttons"), so the row is at the bottom of the sidebar, like Arc.
  One round icon (the emoji) per space; the active one is a light pill with a colour dot. Hidden without vertical tabs or
  with a collapsed sidebar.
- **"+"** opens a panel form: name, icon (emoji input plus 12 choices), colour (9 swatches). Enter creates the space and
  switches to it. The same form edits a space ("Rename…").
- **Space menu:** Rename…, Colour (submenu), Delete Space…. Right-click or Ctrl+click (macOS) on an icon opens it for
  that space. Right-click on the empty row or on "+" opens it for the active space. The menu also has
  "New Folder…", "New Live Folder" and "Import from Arc…" (0005, 0006).
  Update: version 1 had a "⋯" button for the menu, because right-click did not work then. Arc has no "⋯". It is removed.
- **Many spaces:** when the icons do not fit (`spaces × button width > row width`), the row gets `[compact]`. The other
  spaces then show as 12px dots, like Arc; the active space keeps its icon. The tooltip of each icon and dot is the space
  name and its shortcut. If the dots do not fit too, the row scrolls (no scrollbar; the mouse wheel scrolls it), and the
  active icon scrolls into view. "+" is outside the scroll box and stays visible.
- **No XUL `context` attribute on the icons.** `sidebar-main` listens for `contextmenu` on `#sidebar-container` and
  calls `preventDefault()` for each target it does not know. The XUL `context` menu then does not open.
  The icon row has its own `contextmenu` listener: it stops the event and opens the menu at the mouse
  (`openPopupAtScreen`). The context menu key opens it at the icon.
- **Tab context menu:** "Move to Space" with all spaces. It moves the tab (or the selected tabs).
- **Colour:** the script sets `--arc-space-color` and `[arc-space-colored]` on the root. The CSS mixes the colour into
  `--arc-bg` of 0003 (30% light, 24% dark). Sidebar, toolbar and the frame around the page card get the tint.
- **Auto-hide (0003):** the row is inside the sidebar, so the edge overlay shows it. The context menu and the form are
  a `menupopup` and a `panel`; they keep the overlay open.

### Delete

The user decided: ask each time. "Delete Space…" shows a prompt:

| Space has tabs | Prompt | Buttons |
|---|---|---|
| No | "Delete the space "X"?" | OK, Cancel |
| Yes | "The space "X" has N tabs. Move them to "First" or close them?" | Move Tabs (default), Cancel, Close Tabs |

Cancel is button 1, because closing the dialog also returns 1. Delete of the active space first switches to the first
other space. The last space cannot be deleted (the menu item is disabled).

### Shortcuts

| Keys (macOS) | Does | Conflicts checked |
|---|---|---|
| Ctrl+1 … Ctrl+9 | Switch to space 1 … 9 | Firefox has no Ctrl+digit key on macOS (`key_selectTab1..8`, `key_selectLastTab` are Cmd). macOS "Switch to Desktop N" uses Ctrl+digit, but it is off by default; if the user turns it on, macOS takes the key first. |
| Cmd+1 … Cmd+9 | Firefox tab select, unchanged | Selects among visible tabs, so only in the active space. |

On Linux and Windows Ctrl is the accel key (Ctrl+1..9 is tab select), so the script uses Alt+Shift+1..9 there.
The keys are in a new `<keyset>` (a key added to an existing keyset does not fire, see 0002).

### Windows

- Each window has its own active space and its own row. The list is shared through the pref.
- Popup windows (no toolbar) get no spaces: all tabs stay visible.
- Tabs dragged to another window join the active space of that window (`TabOpen`).

## Tests

`harness/spaces_test.py` (fresh profile, `.ff-app` copy):

- first start: one space, the row under the tab list;
- "+" and the form create a space (name typed, colour and icon set), it becomes active with a new tab, Home tabs are hidden, the window gets the tint;
- the Cmd+T box and "+ New Tab" open tabs in the active space;
- an icon click, Ctrl+2, Ctrl+1 switch; the last used tab gets the focus; Ctrl+9 with 2 spaces does nothing; Cmd+1 stays tab select;
- a pinned tab shows in all spaces; a switch to an empty space opens a tab; closing the last tab keeps the window and the other spaces;
- "Move to Space", the colour submenu, rename through the form;
- the space menu with real mouse events (`harness/space_menu.py`): right-click and Ctrl+click on an icon, on the empty
  row and on "+", docked and in the auto-hide overlay. The overlay stays while the menu is open and hides after it closes. A direct `menu.openPopup()`
  does not find the `sidebar-main` problem, so the tests do not use it for this menu;
- auto-hide: the overlay shows the row, an icon click in it switches;
- a second window has the spaces and its own active space;
- restart with session restore (`ff start --restore-session`): spaces, active space, the space and hidden state of each tab;
- delete: the prompt gets the name and the tab count; move, cancel, close; the last space stays;
- no "⋯" button; each icon has the space name as tooltip;
- 12 spaces: 11 dots and the active icon, "+" visible, the first and the last space active; 30 spaces: the row scrolls,
  the active icon and "+" stay visible, the mouse wheel scrolls the row.

`ff start --restore-session` is new: it sets `browser.startup.page=3` in the throwaway profile, like a user with
"Open previous windows and tabs". Before `ff stop` (SIGTERM) the test flushes and saves the session, like a normal quit.

Screenshots: `shots/spaces/`.

## Costs and risks

- **Firefox internals.** `sidebar-main` slot `tabstrip`, `gBrowser.removeTab` and `swapBrowsersAndCloseOther` (wrapped),
  `SSTabRestoring`, `SSWindowRestored`, `TabContextMenu.contextTab`. The harness test finds a change.
- **Hidden tabs and other features.** Firefox Tab groups with tabs in more than one space, and extensions that hide tabs
  (Simple Tab Groups, Sidebery) are not handled. Two tools that hide tabs fight.
- **No containers per space** in version 1. Update: a space can have a container now (0013).
- **Screenshots** do not show the form and the menus: panels are own OS widgets (see CLAUDE.md "Findings").
- **The row is above the Firefox tool buttons** without the Arc layout. In the Arc layout the tool buttons are hidden
  (0003), so the row is at the bottom, like Arc.

## References (read only, nothing copied)

- Zen (MPL-2.0): `src/zen/spaces/ZenSpaceManager.mjs`, `ZenSpace.mjs`, `ZenSpaceCreation.mjs`. Zen moves tabs into one DOM
  section per space and patches `Tabbrowser`. We keep the tab strip and use `hideTab`/`showTab`.
