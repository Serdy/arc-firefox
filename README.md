# arc-firefox

**Arc-like Firefox, no fork.** Stock Firefox from Mozilla, with its own updates, plus Arc features in plain scripts.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/hero-dark.gif">
  <img alt="Spaces, the Cmd+T box, Peek and split view in Firefox" src="docs/hero-light.gif">
</picture>

## About this project

This is an opinionated, personal project. I built it for the way I use a browser, so it copies only the Arc parts I use.
It is not a full Arc replica, and some Arc features are not planned.
There is no promise of support, updates or compatibility with each Firefox release. If it helps you, great.
Issues and pull requests are welcome, but I can say no to features that do not fit my workflow.
If you want something different, fork it: it is MIT.

## Features

- **Spaces** with a colour and an icon, `Ctrl+1`…`9`. Each space can have its own Firefox container (own logins).
- **Space rules:** links that match a rule (for example `*.example.com`) open in their space.
- **Essentials:** a grid of site tiles at the top, in all spaces. One grid per container.
- **Pinned tabs of a space:** they remember their URL. Old unpinned tabs close after 12 hours.
- **Folders**, also nested, and a **GitHub live folder** with your open pull requests.
- **Peek:** a link from an Essential or a pinned tab opens in a floating page over the current page.
- **Split view:** two tabs side by side. Drag a tab onto another tab to split.
- **`Cmd+T` box** in the centre of the window: tabs of the space, history, URL completion.
- **One tab per page:** a link to a page that is already open selects its tab.
- **Copy URL:** `Cmd+Shift+C`.
- **New tab toast:** a link that opens in a background tab shows "New Tab Created". Click it to go to the tab.
- **Import from Arc:** spaces, pinned tabs, folders, Favourites, history.

## Quick start

Requirements: macOS, Firefox (release) in `/Applications`, git. Tested with Firefox 161.0.1.

1. Quit Firefox.
2. Get the code and install:

   ```sh
   git clone https://github.com/Serdy/arc-firefox.git && cd arc-firefox
   scripts/install.sh --dry-run   # show the profile and the files, change nothing
   scripts/install.sh             # install; type y to confirm the profile
   scripts/install.sh --check     # show what is installed, change nothing
   ```

3. Start Firefox. Go to Settings → Tabs and browsing → Browser layout and select **Vertical tabs**.

The script finds the default profile of `/Applications/Firefox.app` in `profiles.ini` and asks you to confirm it.
Use `--profile <dir>` for another profile (`about:profiles` shows the "Root Directory"), and `--app` for another Firefox.

## After a Firefox update

An in-app Firefox update keeps arc-firefox. You do not have to do anything.

A new `.dmg` install or a reinstall of Firefox removes the loader. Then run `scripts/install.sh` again and restart
Firefox.

To see the state, run `scripts/install.sh --check`. It reads only. It shows if the loader is in the app and if the
scripts in your profile match this repo.

Why: the loader (`config.js` and `defaults/pref/config-prefs.js`) is in the Firefox app bundle. Firefox reads
autoconfig files only from there. The Firefox updater changes only the files of Firefox, so the loader stays. A new
`.dmg` install replaces the full app, so the loader goes. The scripts in your profile (`<profile>/chrome/arc/`) stay,
but nothing loads them. Firefox then starts as stock Firefox until you install again. Your spaces, pins and folders
come back, because their data is in the profile. Test results: [0019](docs/decisions/0019-firefox-update-keeps-loader.md).

## Coming from Arc

1. Install arc-firefox (see [Quick start](#quick-start)).
2. Quit Arc. The importer reads the Arc files on this Mac (`~/Library/Application Support/Arc/`).
3. In Firefox, select Tools → **Import from Arc…** (also in the context menu of a space icon).
4. Select the parts: "Spaces and pinned tabs", "Also save them as bookmarks", "History". Click **Import**.

You get one space per Arc space (name, emoji, nearest colour), the pinned tabs and folders of each space, Arc
Favourites as Essentials, the history of all Arc profiles, and an optional bookmark copy. Each Arc profile other than
the default gets a Firefox container. A second import adds only what is missing. The import reads no passwords and no
cookies, and makes no network calls. Details: [Import from Arc](#import-from-arc).

## Security

**What autoconfig does.** `scripts/install.sh` puts two files into the app bundle:
`Contents/Resources/defaults/pref/config-prefs.js` turns on Firefox autoconfig, and `Contents/Resources/config.js` is
the loader. Firefox runs the loader at start with full browser (chrome) privileges, without a sandbox. The loader loads
only `*.uc.css` and `*.uc.js` from `<profile>/chrome/arc/`. These scripts can do all that Firefox can do. Anyone who can
write to your profile can already change Firefox, so this adds no new access. But read the code before you install it.

**What the code does not do:**

- No telemetry, no analytics, no update check, no remote code. The scripts load only local files.
- One network call: the GitHub live folder reads `https://github.com/pulls` with your own Firefox GitHub login.
  It stores no token, calls no other host and refuses a redirect to another host. No live folder, no call.
- Import from Arc reads local Arc files only.
- Firefox features keep their Firefox settings (search suggestions, Firefox telemetry, updates).

**How to review.** The code is small and has no dependencies:

- `autoconfig/config.js` (loader) and `autoconfig/config-prefs.js` (3 prefs).
- `chrome/arc/*.uc.js`, `*.uc.css`, `*.sys.mjs`: one file set per feature. Each feature has a decision record in
  `docs/decisions/`.
- `grep -rn "fetch(" chrome/arc` shows the network code (`arc-live-folders.sys.mjs`).
- `scripts/install.sh --dry-run` lists each file before it changes anything.

**How to uninstall.**

1. In Firefox, delete all spaces but one: right-click a space icon → Delete Space… → **Move Tabs**.
   Without this step, the tabs of the other spaces stay hidden after the uninstall.
2. Quit Firefox.
3. Run `scripts/install.sh --uninstall`. It removes `config.js`, `config-prefs.js` and `<profile>/chrome/arc/`.

The `arc.*` prefs stay in the profile. Firefox ignores them.

## Known issues and limits

- **macOS only.** The installer and all tests are for macOS. Windows and Linux are not tested.
- **A new Firefox install removes the loader.** An in-app update keeps it. A new `.dmg` install or a reinstall
  removes it: run `scripts/install.sh` again. `scripts/install.sh --check` shows the state
  (see [After a Firefox update](#after-a-firefox-update)).
- **Firefox internals.** The scripts use Firefox internal code, not a stable API. A Firefox release can break a
  feature. The end-to-end tests find it; a fix can take some days.
- **A container is not a profile.** A space with a container has its own cookies and logins. History, bookmarks,
  saved passwords and extensions are shared. For full separation, use a separate Firefox profile.
- **Auto-hide sidebar and a fast mouse.** When the window is not at the screen edge, a fast mouse move can go past
  the edge strip. The sidebar then shows only after the mouse comes back into the window.
- **Uninstall hides tabs** of other spaces. Move them first (see [Security](#security)).
- **Unpinned tabs need a Firefox setting.** Essentials, pinned tabs and folders always come back. To keep the other
  tabs after a quit, turn on Settings → Home and startup → **Open previous windows and tabs**.
- **Essentials belong to one window.** They are Firefox pinned tabs, so each window has its own grid.
- **Split view:** two panes only, side by side. The pane size resets after a restart.
- **Peek** does not survive a restart. A page that handles its own link clicks can lose that click in an Essential
  or a pinned tab (pref `arc.peek.auto` = `false` turns auto Peek off).
- **One tab per page** can break a site that opens a tab with `window.open` and talks to it (some logins). Pref
  `arc.tabs.dedupe` = `false` turns it off.
- **GitHub live folder:** github.com only (no GitHub Enterprise), first result page only (25 per filter).
- **Other extensions that hide tabs** (Simple Tab Groups, Sidebery) fight with Spaces.
- **The app bundle changes.** The extra files break the code signature seal of `Firefox.app`. Firefox still starts.

Each decision record in `docs/decisions/` has a "Costs and risks" part with more detail.

## Feature details

### New tab box (floating urlbar)

`Cmd+T` opens the Firefox urlbar in the centre of the window, like Arc.
It shows inline URL completion, open tabs, history and Google suggestions.
Enter opens the result in a new tab, or switches to the open tab. Esc or a click outside closes it.
Why chrome JS: [docs/decisions/0002-floating-urlbar.md](docs/decisions/0002-floating-urlbar.md).

To change the key, edit `SHORTCUT` in `chrome/arc/floating-urlbar.uc.js`.

```sh
uv run harness/ff.py app-copy                 # test copy in .ff-app/ (never the real app)
uv run harness/floating_urlbar_test.py        # end-to-end test on the copy
```

![New tab box: tabs of the space and history](docs/screenshots/urlbar-suggest/01-empty.png)

### Spaces

Groups of tabs, like Arc. The row of space icons is under the tab list (vertical tabs).
Click an icon or press `Ctrl+1`…`Ctrl+9` to switch. `+` creates a space (name, emoji, colour).
Right-click an icon to rename it, change the colour or delete it. Pinned tabs show in all spaces.
The tab context menu has "Move to Space". The colour of the active space tints the window.
It uses the same install as the new tab box. Why and how: [docs/decisions/0004-spaces.md](docs/decisions/0004-spaces.md).

```sh
uv run harness/spaces_test.py                 # end-to-end test on the copy
```

![Spaces: Work space with a purple tint](docs/screenshots/spaces/work-light.png)

#### A container per space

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

#### Space rules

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

#### One tab per page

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

### Folders and Live Folders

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

### Essentials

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

### Pinned tabs of a space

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

### Peek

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

### Copy URL

`Cmd+Shift+C` copies the URL of the current tab, like Arc, and shows a "Copied URL" toast.
It works in all tabs (also `about:` pages and PDFs), with the `Cmd+T` / `Cmd+L` box open, and in a Peek.
Firefox uses `Cmd+Shift+C` for the DevTools element picker. Use `Cmd+Opt+C` for the Inspector and its picker.
Why and how: [docs/decisions/0010-copy-url.md](docs/decisions/0010-copy-url.md).

```sh
uv run harness/copy_url_test.py               # end-to-end test with a local web server
```

![Copied URL toast](docs/screenshots/copy-url/toast-light.png)

### New tab toast

A link that opens in a new background tab (right-click "Open Link in New Tab", `Cmd`+click, middle click) shows a
"New Tab Created" toast at the top right of the page, like Arc. If the page is already open in the space
(see [One tab per page](#one-tab-per-page)), the toast says "Tab Already Open". `Cmd+T` and foreground tabs show no toast.
Click the toast to go to the tab. The toast stays while the mouse is on it.
Turn it off: set `arc.toast.newTab` to `false` in `about:config`.
Why and how: [docs/decisions/0018-tab-toast.md](docs/decisions/0018-tab-toast.md).

```sh
uv run harness/tab_toast_test.py              # end-to-end test with a local web server
```

![New Tab Created toast](docs/screenshots/tab-toast/new-tab-light.png)
![Tab Already Open toast](docs/screenshots/tab-toast/already-open-dark.png)

### Split view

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

### Import from Arc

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

### Command bar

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

## Development

### Requirements

- macOS with Firefox in `/Applications/Firefox.app` (tested with 161.0.1).
  Chrome-layer tests use a copy in `.ff-app/Firefox.app` (`ff app-copy`).
- [uv](https://docs.astral.sh/uv/) for all Python. Scripts declare their deps inline (PEP 723).
- geckodriver: `brew install geckodriver`.
- Node.js and npm for the extension tooling (`web-ext` is a dev dependency).

### Test harness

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

Make the README hero GIF again (synthetic pages from a local proxy, no other network):

```sh
uv run harness/hero_demo.py
```

Playwright is not used. Its Firefox is a patched build, it cannot load extensions,
and it cannot see the browser UI.

## License

MIT. See [LICENSE](LICENSE).

Zen Browser (MPL-2.0) is a reference only. We read its code, but we copied no Zen code.
See [docs/zen-baseline.md](docs/zen-baseline.md).
