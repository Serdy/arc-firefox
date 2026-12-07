# 0017 — One tab per page (tab dedup)

Status: accepted
Date: 2026-12-03

## Context

User request: "If I click or open a link or page that already exists, do not create a new tab, open the tab that
exists. I work with 100 GitHub PRs, and I open PR links from Slack many times. Now one PR can have 10 tabs."

Firefox has "Switch to Tab" results in the urlbar, but a link from another app, a link in a new tab and
target=_blank always make a new tab. Arc and Zen also open a new tab. We add a dedup step before a new tab opens.

## Decision

`chrome/arc/arc-tab-dedup.uc.js`. Small changes in `arc-space-rules.uc.js` (two hooks, see "Space rules").
Pref `arc.tabs.dedupe` (default `true`); `false` = the Firefox behaviour.

### Same page

| Part | Counts |
|---|---|
| Scheme, host (no case), port, path, query | yes |
| `#fragment` | no |
| Trailing slash of the path (`/a/` = `/a`) | no |
| GitHub (`github.com`, `www.github.com`): `/<owner>/<repo>/pull/<N>` and `/issues/<N>` with all sub-pages (`/files`, `/commits`, `/checks`) and queries | one page per number (owner and repo without case) |

Only `http` and `https` URLs. GitHub pull requests and issues share their numbers (`/issues/5` of a pull request goes
to `/pull/5`), so both are one page.

User decisions (2026-12-03):

1. **GitHub sub-pages: one tab per pull request.** The existing tab loads the sub-page of the link
   (a link to `/pull/5/files` and a tab with `/pull/5`: the tab loads `/files`).
2. ~~Dedup before the space rules: an open tab in any space wins.~~ Replaced by 5.
3. **A new `#fragment` (a Slack link to a comment): the tab goes to the fragment** in the same document, no reload.
4. ~~Scope: all spaces.~~ Replaced by 5. All normal windows; a private window looks only in private windows.

User feedback on PR #24 (2026-12-03): "this mapping should work only in current space, so search only in current
space not a whole". Decisions:

5. **Scope: the target space only.** The target space is the space where the new tab opens: the space of a space rule
   (0015) for the URL, else the active space of the window (a target=_blank tab or an empty tab: its own space).
   Dedup never switches to another space to find a tab. A page that is open only in another space: a new tab, as usual.
6. **With a rule: the target space of the rule.** A link from another app that a rule sends to Work looks only in
   Work, also when the window shows Home. A tab with the page in Home does not count.
7. **All windows:** tabs of the target space in all normal windows count. A match in another window brings that
   window to the front.
8. **Essentials never count** (Firefox pinned tabs, all grids). A link to an Essential's page opens a new tab in the
   space. Space pins (0008) are normal tabs of their space and count.
9. **The Cmd+T/Cmd+L top hit (0016) switches only to a tab of the current space**, not to an Essential. Before, a URL
   typed in Cmd+T switched to a tab in another space before dedup could run. Tab rows below the top hit still list
   tabs of all spaces.

### Which tab

Only tabs of the target space (`arcTabDedup.targetSpace(url)`; `arcSpaces.spaceOf(tab)` of the tab). In each window:
the selected tab, then the other tabs (the most recently used first). This window first, then the other windows from
the most recent. Not a candidate: a pinned tab (Essential), a Peek tab, a folder keeper, a closing tab.
A lazy tab (session restore, live folder items) counts with its saved URL (`SessionStore.getLazyTabValue`).

### What happens

1. The window of the tab switches to the target space (`arcSpaces.switchTo`) if it shows another space (a rule), and
   selects the tab. Another window comes to the front.
2. If the link is another page of the same tab (GitHub sub-page or query), the tab loads the link. If only the
   `#fragment` is new, the tab loads its own URL with that fragment (a same-document navigation, the page stays).
   The load uses the principal of the page in the tab (same origin).
3. No new tab.

A **background** open (middle click, Cmd+click with `browser.tabs.loadInBackground` = true) selects nothing. Only
step 2 happens. The user stays on the page with the link.

### Where

| Case | Hook | Result |
|---|---|---|
| **Link from another app** (Slack, a terminal `open URL`) | macOS gives the URL to `BrowserContentHandler`, which calls `browserDOMWindow.openURI(..., OPEN_EXTERNAL)`. The script wraps `win.browserDOMWindow` (like Peek and space rules). | The found tab of the target space; `openURI` returns its browsing context. No tab. No match: the space rule and Firefox open a new tab. |
| **Link in a new tab** (middle click, Cmd+click, context menu), **Cmd+T box with a URL**, bookmarks in a new tab | `gBrowser.addTab` is wrapped. | The found tab is returned in place of a new tab. The Firefox callers (`openLinkIn`, `BrowserDOMWindow`) use only its browser. |
| **target=_blank, window.open** | Firefox makes an empty tab (`openWindowInfo`) before the page gives the URL. A tabs progress listener sees the first load. | The load stops, the found tab is selected, the empty tab closes. |
| **URL typed in an empty tab** (`about:newtab`, `about:home`, no back history) | The same progress listener. | Same: the empty tab closes. |

### Not deduped

- Navigation in a tab with a page (a plain link click, Cmd+L + URL in a tab with a page): the user wants this tab.
- Peek (0009): the Peek tab opens with `arcSkipRoute`. A Peek tab is never a found tab.
- Split view (0012): a tab in a split view does not close at its first load. A tab in a split view can be a found
  tab; Firefox then shows the split view.
- Tabs that our code opens (an option that starts with `arc`: `arcSpace`, `arcKeepContainer`, `arcSkipRoute`):
  the container reopen copies a tab with the same URL, the import, live folders, Essentials.
- Session restore, Undo Close Tab, lazy tabs, pinned and grouped new tabs (`bulkOrderedOpen`, `createLazyBrowser`,
  `pinned`, `tabGroup`, `skipLoad`), and loads during a window restore.
- Back, forward and reload.
- A cold start with a URL (`firefox -url URL` when Firefox does not run): session restore and the new tab can both
  show the page. The next link to it selects one of them.

### Space rules (0015)

The dedup script loads after `arc-space-rules.uc.js` (name order), so its `addTab` and `browserDOMWindow` wrappers
run first. They ask `arcSpaceRules.route(url)` for the target space and look only there. Two cases need a hook in the
rules script:

- **First load of a new tab:** the rules listener was added first, so it sees the load first. It asks
  `arcTabDedup.duplicateFor(...)` (target space: the rule space, else the space of the new tab) and does nothing when
  dedup takes the load.
- **A navigation that a rule sends to a new tab** (a page in Home to a Work URL): before it opens the new tab, the
  rules script calls `arcTabDedup.open(url, { space: target })`. An open tab with the page in the target space wins
  (`lastRoute.how` = `"dedup"`).

### API (window)

`arcTabDedup`: `enabled()`, `keyOf(url)`, `targetSpace(url, space)`, `findTab(url, { exclude, space })`,
`open(url, { foreground, exclude, space })`, `duplicateFor(...)`,
`last` (the last dedup: URL, hook, loaded URL; tests read it).

## Tests

`harness/tab_dedup_test.py` (fresh profile, `.ff-app` copy, local HTTP server; test host names resolve to the local
machine with `network.dns.localDomains`; `github.example` is a GitHub host for the test, pref
`arc.tabs.dedupe.testGithubHost`, accepted only for `*.example`, `*.test` and `localhost`. No real github.com.):

- the page key: fragment, trailing slash, host case, query, GitHub sub-pages, `/issues/N` = `/pull/N`, non-http;
- link from another app with the Firefox command line handler (`-url URL`, `STATE_REMOTE_EXPLICIT`, the same path
  as a macOS URL open): no new tab; a new `#fragment`: the same document (same inner window id); the same URL open only
  in another space: a new tab in the current space; a rule sends the link to Work: the open Work tab, the window
  switches from Home; the rule page open only in Home: a new tab in Work; no open tab: the rule applies; GitHub
  `/files` and `/issues/5` load in the PR tab; another PR opens a new tab; a tab of the space in another window;
- an Essential with the page: a new tab (Essentials never count);
- real mouse events: Cmd+click (background: nothing selected), Cmd+Shift+click (the tab is selected),
  target=_blank (the empty tab closes), a plain click (no dedup, the tab navigates);
- the Cmd+T box with a typed URL (real keys); the URL open only in another space: a new tab here; a URL typed in an
  empty tab;
- `urlbar_suggest_test.py`: a tab of the other space is not the Cmd+T top hit;
- a rule navigation (Home page to a Work URL) selects the open Work tab;
- pref `false`: a second tab.

Peek, split view and space rules keep their own tests (`peek`, `split_view`, `space_rules`).

## Costs and risks

- **`gBrowser.addTab` is wrapped a fourth time** and can return an existing tab. A Firefox caller that changes the
  returned tab (moves it, sets its owner) would change the existing tab. Firefox 161 callers do not.
- **`window.browserDOMWindow` has a third wrapper.** A new method in `nsIBrowserDOMWindow` must be added to all three.
- **target=_blank and window.open lose the new tab.** A page that opens a tab with `window.open` and talks to it
  (`window.opener`, `postMessage`, an OAuth login) does not get its tab when the page is already open. Turn the pref off
  if a site needs it.
- **A GitHub sub-page link changes the page of the PR tab** (for example from `/files` back to the conversation).
- The match does not follow redirects: a short link (`bit.ly/…`) opens a new tab; only its first URL counts.

## References (read only, nothing copied)

- Firefox 161: `BrowserDOMWindow.sys.mjs` (`openURI`, `#openURIInNewTab`), `URILoadingHelper.sys.mjs` (`openLinkIn`),
  `Tabbrowser` (`addTab`, `addAdjacentTab`).
