# arc-firefox

An Arc-like Firefox without a fork.

The project uses three layers on top of the stock Firefox release:

1. A WebExtension (command bar).
2. `userChrome.css` (look).
3. `userChrome.js` through autoconfig (Spaces, Peek, layout).

Mozilla keeps the security updates. We write all custom code and read every line.

## New tab box (floating urlbar)

`Cmd+T` opens the Firefox urlbar in the centre of the window, like Arc.
It shows inline URL completion, open tabs, history and Google suggestions.
Enter opens the result in a new tab, or switches to the open tab. Esc or a click outside closes it.
Why chrome JS: [docs/decisions/0002-floating-urlbar.md](docs/decisions/0002-floating-urlbar.md).

It needs autoconfig in the Firefox app bundle. Quit Firefox, then install:

```sh
scripts/install.sh --app /Applications/Firefox.app --profile <your profile dir> --dry-run   # show the plan
scripts/install.sh --app /Applications/Firefox.app --profile <your profile dir>
```

Find the profile directory in `about:profiles` ("Root Directory").
Run the script again after each Firefox update: the update removes `config.js` from the app.
`--uninstall` removes the files. To change the key, edit `SHORTCUT` in `chrome/arc/floating-urlbar.uc.js`.

```sh
uv run harness/ff.py app-copy                 # test copy in .ff-app/ (never the real app)
uv run harness/floating_urlbar_test.py        # end-to-end test on the copy
```

![New tab box: tabs of the space and history](docs/screenshots/urlbar-suggest/01-empty.png)

## Spaces

Groups of tabs, like Arc. The row of space icons is under the tab list (vertical tabs).
Click an icon or press `Ctrl+1`…`Ctrl+9` to switch. `+` creates a space (name, emoji, colour).
Right-click an icon to rename it, change the colour or delete it. Pinned tabs show in all spaces.
The tab context menu has "Move to Space". The colour of the active space tints the window.
It uses the same install as the new tab box. Why and how: [docs/decisions/0004-spaces.md](docs/decisions/0004-spaces.md).

```sh
uv run harness/spaces_test.py                 # end-to-end test on the copy
```

![Spaces: Work space with a purple tint](docs/screenshots/spaces/work-light.png)

### A container per space

Right-click a space icon → "Container" → a Firefox container or "New Container…". New tabs of that space open in
the container, so the space has its own cookies and logins. Example: a work space does not share logins with "Home".
Firefox cannot move an open tab into a container, so the script asks before it reopens the tabs in the new container.
You must log in again in the new container.

A container separates cookies, site storage and the login state of sites. It does **not** separate history,
bookmarks, saved passwords or extensions. For that, use a separate Firefox profile.
Why and how: [docs/decisions/0013-space-containers.md](docs/decisions/0013-space-containers.md).

```sh
uv run harness/space_containers_test.py       # end-to-end test with a local web server
```

### Space rules

A URL that matches a rule opens in the space of the rule, in the container of that space. Example: links to
`*.example.com` from Slack or mail open in "Work", other links stay in the current space.
Right-click a space icon → "Rules…": add host rules (`login.example.com`, `*.example.com` = the domain and its
subdomains), "URL contains" rules or regex rules. The first matching rule wins. The test field shows which space gets a URL.
The tab context menu has "Always Open <host> in This Space".
The rules apply to links from other apps, the Cmd+T box, links in a new tab and the first load of a new tab.
A link in a tab with a page keeps that page and opens the URL in a new tab in the target space
(pref `arc.spaces.rules.sameTab` = `off` turns this off).
Why and how: [docs/decisions/0015-space-rules.md](docs/decisions/0015-space-rules.md).

```sh
uv run harness/space_rules_test.py            # end-to-end test with a local web server
```

### One tab per page

A link to a page that is already open selects that tab. No new tab. This applies to links from other apps
(Slack, mail, a terminal), links in a new tab, target=_blank links and URLs in the Cmd+T box. Only the tabs of the
space where the new tab opens count (in all windows): the current space, or the space of a space rule. A page that is
open only in another space, or only as an Essential, opens a new tab. The `#fragment` and a trailing slash do not count; a new fragment
scrolls the open page. A GitHub pull request or issue is one tab with all its sub-pages: a link to `/pull/5/files`
loads in the `/pull/5` tab. A plain click in a page still navigates that page.
Pref `arc.tabs.dedupe` = `false` turns it off.
Why and how: [docs/decisions/0017-tab-dedup.md](docs/decisions/0017-tab-dedup.md).

```sh
uv run harness/tab_dedup_test.py              # end-to-end test with a local web server
```

## Folders and Live Folders

Folders in the tab list of each space, like Arc. A folder is a Firefox tab group with an Arc look: a folder icon or
an emoji, the name, the tabs under it. Click the row to open or close it. Drag tabs in and out, or use
"Move to Folder" in the tab context menu. Right-click the row to rename it, set an icon, or move it to another space.
The space menu has "New Folder…" and "New Live Folder → GitHub Pull Requests".

A GitHub live folder has a tab for each open pull request (created by you, review requested, assigned to you).
It refreshes every 15 minutes (5–60) and on "Refresh Now". A closed pull request loses its tab, a new one gets a tab.
It reads `github.com/pulls` with your Firefox GitHub login. It stores no token and calls no other host.
Logged out: the folder shows a warning triangle; click it to log in.
Why and how: [docs/decisions/0006-folders.md](docs/decisions/0006-folders.md).

```sh
uv run harness/folders_test.py                # end-to-end test with a local GitHub mock
```

![Folders and a GitHub live folder](docs/screenshots/folders/live-folder.png)

## Essentials

Arc Favourites: a grid of site tiles at the top of the sidebar, in all spaces. An Essential is a Firefox pinned tab.
Drag a tab onto the grid, or use "Add to Essentials" in the tab context menu. Drag tiles to reorder them.
An Essential remembers its URL. A tile that left its page shows a small dot; "Reset to Essential URL" brings it back.
`Cmd+W` on an Essential does not close it: it goes back to its URL and unloads.
Each container has its own grid: a space with a container shows its own Essentials, like Arc Favourites per profile.
Space menu → Container → "Copy Essentials from No Container" fills a new grid.
Why and how: [docs/decisions/0007-essentials.md](docs/decisions/0007-essentials.md),
[0014-essentials-per-container.md](docs/decisions/0014-essentials-per-container.md).

```sh
uv run harness/essentials_test.py             # end-to-end test with a local web server
```

![Essentials grid](docs/screenshots/essentials/grid-light.png)

## Pinned tabs of a space

Like Arc, each space has two sections: the space name, its pinned tabs and folders, a divider with "↓ Clear",
"+ New Tab", then the unpinned tabs. Use "Pin Tab" / "Unpin Tab" in the tab context menu, or drag a tab across the
divider. New tabs open at the top of the unpinned tabs. A pinned tab remembers its URL like an Essential: a dot when
it left the URL, "Reset to Pinned URL", and `Cmd+W` or its "–" button unloads it instead of closing it.
"Clear" closes the unpinned tabs. Unpinned tabs not used for 12 hours close automatically
(pref `arc.spaces.archiveHours`, 0 = off); find them in History → Recently Closed Tabs.
Why and how: [docs/decisions/0008-space-pins.md](docs/decisions/0008-space-pins.md).

```sh
uv run harness/space_pins_test.py             # end-to-end test with a local web server
```

![Pinned tabs of a space](docs/screenshots/space-pins/folder-light.png)

## Peek

A link to another site from an Essential or a pinned tab of a space opens in Peek: a floating page over the current
page, like Arc. Shift+click opens any link in Peek. Esc, a click outside, `Cmd+W` or × closes it; the tab under it
stays as it was. "Open as Tab" keeps the page (with its history) as a normal tab. "Copy Link" copies the URL.
`Cmd+L` in Peek shows the Peek URL. Prefs: `arc.peek.auto` (true) and `arc.peek.modifier` (`shift`; `none` gives
Shift+click back to Firefox "new window"). A Peek does not survive a restart.
Why and how: [docs/decisions/0009-peek.md](docs/decisions/0009-peek.md).

```sh
uv run harness/peek_test.py                   # end-to-end test with two local sites
```

![Peek over an Essential](docs/screenshots/peek/essential-light.png)

## Copy URL

`Cmd+Shift+C` copies the URL of the current tab, like Arc, and shows a "Copied URL" toast.
It works in all tabs (also `about:` pages and PDFs), with the `Cmd+T` / `Cmd+L` box open, and in a Peek.
Firefox uses `Cmd+Shift+C` for the DevTools element picker. Use `Cmd+Opt+C` for the Inspector and its picker.
Why and how: [docs/decisions/0010-copy-url.md](docs/decisions/0010-copy-url.md).

```sh
uv run harness/copy_url_test.py               # end-to-end test with a local web server
```

![Copied URL toast](docs/screenshots/copy-url/toast-light.png)

## Split view

Two tabs side by side in one window, like Arc. It uses the Firefox split view and adds the Arc parts.

- Open: right-click a tab → "Add Split View", or select two tabs → "Open in Split View", or `Ctrl+Shift+=`.
  `Ctrl+Shift+=` opens a new pane with the tab picker and the `Cmd+L` box: type a URL or pick a tab.
- Drag to split: drag a tab onto the middle of another tab and keep it there (0.3 s). The row shows a split mark
  and the dragged tab takes its right half; drop to open both tabs side by side. Or drag a tab onto the left or
  right half of the page.
  The edges of a row still reorder. Pref `arc.splitview.dragToSplit` (default `true`).
- A split view is one row in the sidebar with both tabs. It moves as one: pinned section, folders, spaces.
- Drag the line between the panes to resize. Click a pane to focus it; `Cmd+L`, `Cmd+T`, `Cmd+Shift+C` use it.
- `Cmd+W` closes the focused pane; the other tab stays. `Ctrl+Shift+-` separates the split view.
- In a Peek, "Open in Split View" puts the page next to its tab. A Peek over a split view keeps both panes.
- Split views come back after a restart. Two panes, side by side (the Firefox limits).

Why and how: [docs/decisions/0012-split-view.md](docs/decisions/0012-split-view.md).

```sh
uv run harness/split_view_test.py             # end-to-end test with a local web server
uv run harness/split_drag_test.py             # drag to split
```

![Split view](docs/screenshots/split-view/split-light.png)

## Import from Arc

Tools → "Import from Arc…" (also in the context menu of a space icon). It reads the Arc files on this Mac and makes:

- one space per Arc space, with the same name, emoji and the nearest colour;
- the pinned tabs of each space in its pinned section (not loaded until you select them);
- the folders of each space as folders (a folder in a folder becomes "Parent / Child");
- Arc Favourites as Essentials (Firefox pinned tabs);
- a bookmark copy with the folders in "Other Bookmarks / Imported from Arc" (optional);
- the history of all Arc profiles.
- one Firefox container per Arc profile other than the default; the spaces of that profile use it (0013).

Quit Arc first. A second import adds only what is missing. No passwords, cookies or network calls.
It uses the same install as the new tab box. Why and how: [docs/decisions/0005-arc-import.md](docs/decisions/0005-arc-import.md).

```sh
uv run harness/arc_import_test.py             # end-to-end test with synthetic Arc data
```

![Import from Arc: the summary](docs/screenshots/arc-import/summary.png)

## Command bar

A keyboard palette for tabs and history, as a WebExtension (`extension/`).
Why an extension: [docs/decisions/0001-command-bar.md](docs/decisions/0001-command-bar.md).

| Key | Action |
|---|---|
| `Cmd+Shift+K` (mac) / `Ctrl+Shift+K` | Open the command bar. Change it in `about:addons` → Manage shortcuts. |
| type | Fuzzy search over open tabs, then history. |
| `Enter` | Switch to the selected tab, or open the history entry. |
| `Cmd+Enter` / `Ctrl+Enter` | Open the typed text as a URL, or search it with the default engine. |
| `Cmd+Backspace` / `Ctrl+Backspace` | Close the selected tab. |
| `Up` / `Down`, `Ctrl+N` / `Ctrl+P` | Move the selection. |

It works on every page, also `about:*`, PDF and the new tab page.
It has no content scripts and no host permissions. It makes no network calls of its own.

```sh
npm install
npm run lint     # web-ext lint
npm test         # unit tests for the fuzzy search
npm run build    # dist/arc-command-bar-<version>.xpi
uv run harness/command_bar_test.py   # end-to-end test in the harness Firefox
```

Release Firefox installs only signed add-ons. `npm run sign` signs an unlisted build with AMO API keys
(`WEB_EXT_API_KEY`, `WEB_EXT_API_SECRET`).

![Command bar on example.com](docs/screenshots/command-bar/01-open-example.png)

## Requirements

- macOS with Firefox in `/Applications/Firefox.app` (tested with 160.0.1).
  Chrome-layer tests use a copy in `.ff-app/Firefox.app` (`ff app-copy`).
- [uv](https://docs.astral.sh/uv/) for all Python. Scripts declare their deps inline (PEP 723).
- geckodriver: `brew install geckodriver`.
- Node.js and npm for the extension tooling (`web-ext` is a dev dependency).

## Test harness

`harness/ff.py` drives the real Firefox through geckodriver and Marionette.
It uses a throwaway profile in `.ff-profile/` and never touches your own profile.

```sh
uv run harness/ff.py start                   # launch Firefox (add --headless or --fresh)
uv run harness/ff.py open https://example.com
uv run harness/ff.py eval-content 'document.title'
uv run harness/ff.py eval-chrome 'gBrowser.tabs.length'
uv run harness/ff.py shot shots/window.png   # full window, browser UI included
uv run harness/ff.py install-ext path/to/extension
uv run harness/ff.py key Alt+Shift+Y         # key combo in the browser UI
uv run harness/ff.py ext-command <addon-id> <command-name>
uv run harness/ff.py steps 'key Cmd+T' 'type pra' 'shot shots/box.png'   # many steps, one session
uv run harness/ff.py stop
```

Run the smoke test:

```sh
uv run harness/smoke_test.py
```

Run all end-to-end tests in parallel (headless, about 2 minutes), or only the tests for your changes:

```sh
uv run harness/run_tests.py
uv run harness/run_tests.py --changed
```

![Harness screenshot](docs/screenshots/harness-smoke.png)

Playwright is not used. Its Firefox is a patched build, it cannot load extensions,
and it cannot see the browser UI.

## License

MIT. See [LICENSE](LICENSE).

Zen Browser (MPL-2.0) is a reference only. We read its code, but we copied no Zen code.
See [docs/zen-baseline.md](docs/zen-baseline.md).
