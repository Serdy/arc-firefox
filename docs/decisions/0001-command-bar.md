# 0001 — Command bar layer

Status: accepted. The Arc-like new tab box is the floating urlbar: see 0002.
Date: 2026-11-25

## Context

The command bar is a keyboard palette: fuzzy search over open tabs and history,
switch to a tab, open a history entry, search the web or open a typed URL, close a tab.

Hard requirements:

- It works on every page, also `about:*`, PDF (pdf.js) and the new tab page.
- No `content_scripts`, no `<all_urls>`.
- No third-party network calls. Favicons come from `tab.favIconUrl` only.

Two layers can do this (see `docs/zen-baseline.md`, "Command bar"):

1. **WebExtension action popup**, opened by a `commands` shortcut (`_execute_action`).
2. **Chrome JS palette** (`userChrome.js`), like Zen. Zen reuses the Firefox URL bar
   (`src/zen/urlbar/*`) and patches `UrlbarInputBase` for its floating mode.

## Decision

We use a **WebExtension action popup** (Manifest V3) in `extension/`.

## Reasons

- **Every page.** The popup is browser UI, not page content. It opens on `about:*` pages,
  PDF and the new tab page, where content scripts cannot run. Thus no content scripts and
  no host permissions are necessary.
- **Small permissions.** `tabs` (titles, URLs, `favIconUrl`), `history`, `search`. No host permissions.
- **No autoconfig.** The chrome JS layer needs the autoconfig loader from Phase 3.
  An extension works on stock Firefox and survives Firefox updates.
- **Data is all in the API.** `tabs.query`, `history.search`, `search.query` give all the data and actions.
  Zen needs the urlbar internals because it adds commands to the URL bar. We do not need that for a first version.
- **No third-party calls.** The popup shows `tab.favIconUrl` (only `data:`, `http(s):` and `moz-extension:` URLs)
  and a letter badge for everything else. History rows have no icon API, so they use the letter badge.
  Search goes to the user's default engine through `search.query`, which is the purpose of the feature.

## Costs

- The popup is anchored to the toolbar button, not centred over the page like Arc or Zen.
  A centred look needs the chrome JS layer.
- The popup closes when it loses focus. That is correct for a palette.
- The shortcut is `Cmd+Shift+K` (mac) / `Ctrl+Shift+K`. Users change it in `about:addons` → Manage shortcuts.
  On Windows and Linux, `Ctrl+Shift+K` is also the Web Console key. This clash is not tested yet.

## Open risk

On the development Mac (Firefox 160.0.1), extension pages load empty in the harness:
the parent cannot give the sandboxed extension process file access (see `CLAUDE.md`, "Findings").
The harness tests run with the test-only pref `extensions.webextensions.remote=false`.
Check the popup once in a real profile when the user installs the signed build.
If it also fails there, the chrome JS palette becomes the main option.

## Later option

A `userChrome.js` urlbar provider, as Zen does, after the Phase 3 loader exists.
`ProvidersManager` is reachable from chrome JS without a Firefox patch.
The floating look needs only `userChrome.css` and one attribute.

## References (read only, nothing imported)

- `jagajaga/command-center` (MIT): a palette injected by a content script on `<all_urls>`,
  with favicons from `icons.duckduckgo.com`. We do not use that design: content scripts do not run
  on `about:*`, PDF and the new tab page, and the favicon service is a third-party call.
- Zen `src/zen/urlbar/` (MPL-2.0): urlbar providers and floating urlbar.
