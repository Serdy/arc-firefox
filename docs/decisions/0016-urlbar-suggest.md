# 0016 — Cmd+T suggestions: empty box and first characters

Status: accepted
Date: 2026-12-01

## Context

User request: "can we update command + T and if i add character or two it immediately suggest for me something".
The user sent two Arc screenshots:

- **Empty box** (Cmd+T): a list of open tabs with "Switch to Tab", row 1 selected.
- **"ar" typed**: the input autofills a **full URL** ("ar|gocd.…/applications?search=&proj=…"). Row 1 is that page
  ("Applications Tiles - Argo CD"), row 2 searches "ar", then history matches.

Before this change (0002):

- The empty box listed all open tabs of the window, also the hidden tabs of other spaces. No history.
- The top hit autofilled only the host ("ar|gocd.example.io"). Enter opened the site root, a page the user
  maybe never visited.

The user chose (asked in the session):

1. **Full URL** autofill, like Arc.
2. Empty box: **tabs of the current space, then history**.

## Decision

Change our providers in `chrome/arc/arc-urlbar-tabs.sys.mjs`. No new file, no new pref, no network.
Zen (`src/zen/urlbar/ZenUBSidebarProvider.sys.mjs`) gave the idea: tab rows only for the active space and its
Essentials, and never the current tab. We wrote our own code.

### Empty box (`ArcOpenTabs`, empty text)

1. The **visible** tabs of the window, most recent first (`lastAccessed`). Hidden tabs are tabs of other spaces,
   Essentials of other container grids (0014) and the Peek tab (0009). The current tab and empty tabs are not listed.
2. Then **history pages** with the highest frecency (recent and frequent visits) until the list has
   `maxResults` rows. Only `http` and `https` pages with a visit, not hidden. Open tab URLs are not repeated.
3. Row 1 is a heuristic, so the view selects it. Enter on a tab switches; Enter on a history row opens it.

The space code needs no change: it hides other spaces' tabs with `gBrowser.hideTab`, and we skip `tab.hidden`.
Typed text still finds tabs of all spaces.

### Typed text (`ArcTopHit`)

The top hit is the same as before (an open tab on a matching host, else the origin with the highest
frecency in `moz_origins`). Now it autofills the **full URL**:

- Open tab: the tab URL ("a" → "a|ws.example.com/console"). Enter switches to the tab.
- History: the page of that origin with the highest frecency (`moz_places.origin_id`, not hidden).
  Enter opens that page. An origin without a visible page uses its root.
- A root path ("/") shows no trailing slash: "pra" → "pra|vda.com.ua", as before.

Update (0017, PR #24 feedback): the top hit switches only to a tab of the **current space**, not to an Essential.
A URL that is open only in another space gives a history top hit; Enter opens a new tab in this space. The window
sets `queryContext.arcTopHitTab` (a `.sys.mjs` module cannot read `window.arcSpaces`). Tab rows below the top hit
still show tabs of all spaces.

The autofill starts at the first character. `ArcTopHit` is a heuristic provider, so the first results wait for it.

## Fix: only our providers (PR #23 feedback)

User report: after Cmd+T, "argo" did not change the list. The tab rows of the empty box stayed, with no autofill.
The harness passed.

Cause: a query calls `isActive()` of **every** registered provider and waits for all of them before it starts
one (`UrlbarProvidersManager`, `Query.start`). Some Firefox 161 providers do slow work there, only for typed
text and only with real data: `UrlbarProviderSemanticHistorySearch` checks the history embeddings,
Firefox Suggest checks its backend. A fresh test profile skips that work. While the query waits, the view keeps
the old rows. We could not read the real profile, so we do not know which provider it was.

Decision: a floating query sets `queryContext.providers = FLOATING_PROVIDERS` (the providers whose rows the box
shows, `ALLOWED_PROVIDERS`). Firefox then calls `isActive()` only on these. Search mode and the normal urlbar
do not change. The test registers a provider whose `isActive()` never ends for typed text, and checks that
"a", "ar", "arg", "argo" each give results within 1 s.

## Fix: an unloaded blank tab (PR #23 feedback, second report)

User report after the fix above: "nothing is happen until i push space". The harness passed again, also with
5,305 places, 604 origins and 33 tabs. The debug logs (pref `arc.urlbar.debug`) from the real browser gave the cause:

```
TypeError: can't access property "opener", this.browsingContext is null
  get hasContentOpener … isEmptyTab arc-urlbar-tabs.sys.mjs … openTabs … startQuery
```

Cause: `tab.isEmpty` throws for an unloaded (lazy) tab on `about:blank`: that tab has no `browsingContext`.
A restored session can have such tabs; test tabs are always loaded. `openTabs()` reads `isEmpty` of every tab.
The muxer calls `openTabs()` for a Firefox autofill row, so `sort()` threw and the view never got the rows of
the typed text. A space turns off autofill, so then the list changed.

Decision:

- `isEmptyTab()` checks the URL first and catches an error of `tab.isEmpty`.
- `ArcFloatingMuxer.sort()` catches an error of our sort and uses the standard order of the allowed rows.
  A bug in our code then gives Firefox rows, not old rows.
- The debug logs stay, off by default: `arc.urlbar.debug` = true, then the Browser Console (Cmd+Shift+J).
- `urlbar_suggest_test.py` adds a lazy blank tab before it types "a", "r", "g", "o". It failed before the fix.

## Native prefs checked (Firefox 161)

| Pref | Default | Why not enough |
|---|---|---|
| `browser.urlbar.autoFill` | `true` | Fills an origin, or a URL up to the next "/". Needs typed visits or a frecency threshold. Never fills a query string. |
| `browser.urlbar.autoFill.adaptiveHistory.enabled` | `false` | Fills full URLs, but only a URL the user picked before with the same typed text (`moz_inputhistory`). Not on first use. |
| `browser.urlbar.autoFill.adaptiveHistory.minCharsThreshold` | `0` | No minimum length problem: our provider has no minimum too. |
| `browser.urlbar.maxRichResults` | `10` | We use it (`queryContext.maxResults`) for the empty box. |
| `browser.urlbar.suggest.openpage` | `true` | Firefox tab rows do not know spaces. The empty box shows no Firefox rows. |

We do not change these prefs. The normal urlbar keeps the Firefox behaviour.

## Costs and risks

- `moz_places.origin_id`, `frecency`, `hidden` and `last_visit_date` are Places internals. A Firefox release can change them.
  `harness/urlbar_suggest_test.py` finds that.
- A full URL can contain a session token or a long query. Arc does the same. The user can press Backspace
  (Firefox then sets `allowAutofill` false for that query).

## Tests

`uv run harness/urlbar_suggest_test.py` (`run_tests.py urlbar_suggest`): Arc layout, two spaces, local HTTP pages,
the mock search engine of `floating_urlbar_test.py`. Real key events. It checks the empty box (space tabs, no tab of
the other space, history after tabs, Enter switches), "a" (open tab, full URL, Enter switches, no new tab) and
"ar" (best history page, full URL with query, search row 2, Enter opens it in a new tab), and typing
"a", "r", "g", "o" with a slow test provider (results within 1 s, filtered, autofilled; Backspace to empty shows the tabs).
