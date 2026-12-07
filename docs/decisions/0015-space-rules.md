# 0015 — Space rules

Status: accepted
Date: 2026-12-01

## Context

User request: "If a URL contains some DNS name or something else, it must go to space X; if it is something else,
to another space." The most important case is a link from another app (Slack, mail, a terminal `open URL`):
it must open in the right space and in the container of that space (0013), not in the space that is open now.

Zen has this feature ("space routing"): `src/zen/space-routing/ZenSpaceRoutingManager.sys.mjs` and
`ZenSpaceRoutingNavigation.sys.mjs`. Zen patches `Tabbrowser.addTab` (callbacks before and after the new tab), the
startup code and the external link code. We do not patch Firefox, so we use the same model with wrappers and
listeners in a window script.

What we take from Zen:

- an ordered rule list, the first match wins; no match = the current space;
- match types "contains" and "regex" (no case);
- external links go to a window that already shows the target space;
- a routed tab gets the container of the target space, but a container that the user chose stays;
- navigation in a tab: the tab keeps its page and the URL opens in a new tab in the target space;
  the first load of a new tab (`about:blank`) moves the tab;
- external links at startup: the first tab of the window moves.

What we do differently:

- a "host" type (exact host, or `*.domain` = the domain and its subdomains) instead of "equal-to": the user asked
  for host rules (`*.example.com`, `login.example.com`), and a host rule cannot match a path or a query by accident;
- the rules are in a pref (JSON), like the space list, not in a file;
- no "little window" route;
- the editor is in the space menu, one space at a time, with a test field.

## Decision

`chrome/arc/arc-space-rules.uc.js` + `.uc.css`. Small changes in `arc-space-containers.uc.js` (option
`arcRouteContainer`), `arc-spaces.uc.js` (space delete), `arc-peek.uc.js` and `arc-folders.uc.js` (option
`arcSkipRoute`).

### Data

| What | Where |
|---|---|
| Rules | Pref `arc.spaces.rules`: JSON list `[{ id, space, type, pattern }]`, in order. All windows share it. |
| Same-tab navigation | Pref `arc.spaces.rules.sameTab`: `newtab` (default) or `off`. |

- `space` is the space id (0004). A rename keeps the rules. "Delete Space" removes the rules of that space.
  A rule of an unknown space never matches.
- The list survives a restart (pref).

### Match types

| Type | Pattern | Matches |
|---|---|---|
| `host` | `login.example.com` | this host only |
| `host` | `*.example.com` | `example.com` and all its subdomains (`a.example.com`, `a.b.example.com`), not `evil-example.com` |
| `contains` | `/studio/` | the full URL contains the text (no case) |
| `regex` | `^https?://jira\.example\.com/browse/EVDM-` | a JavaScript regular expression on the full URL (no case) |

- A host pattern is stored in a normal form: lower case, ASCII (punycode). A pasted URL gives its host
  (`https://Login.Example.com/app` → `login.example.com`). The port does not count.
- A regex that does not compile is refused in the editor (with the error message). In the pref it never matches.
- Only `http` and `https` URLs are routed. `about:`, `file:`, `moz-extension:` and others never move.
- The first rule in the list that matches wins. The order is global (all spaces): a rule
  `docs.example.com → Home` must be before `*.example.com → Work` to win.

### Where the rules apply

| Case | Hook | Result |
|---|---|---|
| **Link from another app** (running Firefox) | macOS gives the URL to `BrowserContentHandler`, which calls `browserDOMWindow.openURI(..., OPEN_EXTERNAL)` of the most recent window. The script wraps `win.browserDOMWindow` (like Peek). | If another window shows the target space, that window gets the link. Then the new tab (`addTab` with `fromExternal`) goes to the target space. |
| **Link from another app at a cold start** | Firefox opens the first window with the URL (`-url URL`, `window.arguments`) before our scripts run. Session restore can put its tabs before that tab. | The script finds the tab by its URL (load start or location change, for 30 s) and moves it. |
| **Cmd+T box, typed URL** in a new tab, bookmarks in a new tab | `gBrowser.addTab` is wrapped. | New tab in the target space. |
| **Link in a new tab** (middle click, Cmd+click, context menu) | `addTab`. | New tab in the target space; a background tab stays in the background, the window does not switch. |
| **target=_blank, window.open** | Firefox makes the tab (`openWindowInfo`), so the opener needs its container. The navigation listener sees the first load. | The tab moves (same container), or the URL opens again in a new tab in the target container and the empty tab closes. |
| **URL typed in an empty tab** (`about:newtab`, Cmd+L on a new tab) | Navigation listener (first load of an empty tab). | Same as target=_blank. |
| **Navigation in a tab with a page** (link click, Cmd+L + URL, script) | Navigation listener (`addTabsProgressListener`, top-level `STATE_START`). | The load stops. The tab keeps its page. The URL opens in a new tab in the target space. Pref `arc.spaces.rules.sameTab` = `off` turns this off. |

User decision (2026-12-01): for navigation in a tab with a page, "open a new tab in the target space" (Zen's model),
not "move the tab". A move would need a reopen in another container (0013), and the back and forward history would go.

**A routed tab** opens in the target space and in its container: `addTab` gets `arcSpace` (the target) and
`arcRouteContainer`. `arc-space-containers.uc.js` then gives the target container to a tab that asks for no container,
for the container of the current space (inherited from the opener) or that comes from another app. A container that the
user chose ("Open Link in New Container Tab") stays. The principals get the new `userContextId` (0013).
After that, the window switches to the target space and selects the tab (not for a background tab).

### Not routed

- The URL has no rule, or the rule points to the space where the tab already is (no loop: a routed tab is in its
  target space, so its first load does nothing).
- Essentials (Firefox pinned tabs): an Essential keeps its page in the grid.
- Peek (`[arc-peek-tab]`, option `arcSkipRoute`): Peek stays over its page.
- Folder keeper tabs, tabs in a split view.
- Session restore, Undo Close Tab (`url` null, `bulkOrderedOpen`, `STATE_RESTORING`), lazy tabs (`createLazyBrowser`),
  tabs in a group (`tabGroup`), and tabs that our code opens with a space (`arcSpace`) or a container
  (`arcKeepContainer`): the import, live folders, the container reopen. These tabs are also not routed at their first
  load. The live folder login opens with `arcSkipRoute` (it must use the container of the folder's space).
- Back, forward and reload (`loadType` history or reload).
- A redirect: only the first URL of a navigation counts.
- A page that already belongs to the target, kept in another space by the user: its navigation stays in place
  (the current URL routes to the same target).

### UI

- **Space menu → "Rules…"** (after "Container"): a panel with the rules of this space, in order.
  Each row: type, pattern, ↑, ↓, ✕. Below: a type menu, a pattern field and "Add" (Enter adds too).
  A wrong pattern shows an error and adds nothing. "Show the rules of all spaces" shows the full list with the space
  of each rule; ↑ and ↓ then move a rule in the full list. Without it, ↑ puts a rule before the previous rule of the
  same space, ↓ after the next one. The rules of other spaces keep their order.
- **Test field**: "Test a URL: which space gets it?". It shows "→ 💼 Work (rule: Host *.example.com)" or
  "→ the current space (no rule)". Text without a scheme gets `https://`.
- **Tab context menu → "Always Open <host> in This Space"** (a checkbox). It adds a host rule for the exact host and
  the space of the tab, first in the list, and removes host rules for the same host of other spaces. Checked = this
  space gets the host now; a click on a checked item removes the rule. Hidden for Essentials, non-http tabs and many
  selected tabs.

### Example rule set

```json
[
  { "id": "r1", "space": "<Work id>", "type": "host", "pattern": "*.example.com" },
  { "id": "r2", "space": "<Work id>", "type": "host", "pattern": "login.example.com" },
  { "id": "r3", "space": "<Work id>", "type": "regex", "pattern": "^https://github\\.com/example-org/" },
  { "id": "r4", "space": "<Studio id>", "type": "contains", "pattern": "studio" },
  { "id": "r5", "space": "<Home id>", "type": "host", "pattern": "*.youtube.com" }
]
```

## Tests

`harness/space_rules_test.py` (fresh profile, `.ff-app` copy, local HTTP server; test host names resolve to the local
machine with `network.dns.localDomains`):

- matching: host, `*.domain` (with the domain itself, without `evil-domain`), contains, regex, case, non-http, order
  (the first rule wins, `moveRule`), the pattern check;
- editor with a real right-click on the space icon: add, a bad regex, ↑, ✕, the test field, all spaces, Done;
- external link with the Firefox command line handler (`Cu.createCommandLine(["-url", url])` +
  `@mozilla.org/browser/final-clh;1`): the target space, its container (`userContextId` and the page principal),
  the window switches; no rule = current space; two windows: the window that shows the target space gets it;
- Cmd+T box with a typed URL; a URL typed in an empty tab: the tab moves (same container) or opens again (other
  container, the empty tab closes);
- target=_blank; a link in a new tab (foreground, background, a container that the user chose);
- navigation in a tab with a page: a new tab in the target space, the page stays; pref `off`; a kept page;
- not routed: an Essential, Peek, a tab already in the target space;
- tab context menu: add, checked, remove;
- rename keeps the rules, delete removes them;
- restart with session restore: the rules stay; a cold start with `ff start --url URL` (new option, like macOS
  `open URL` when Firefox is not running): the tab is in the target space and its container, selected, once.

Screenshots: `shots/space-rules/`. A window screenshot does not show a XUL panel, so the test moves the editor box
into the window for its screenshot.

Update (0017, tab dedup): dedup looks only in the target space of the rule. An open tab with the page in that space
wins over a new tab. `onNavigation` asks `arcTabDedup` first, and a navigation that a rule sends to a new tab selects
the open tab of the target space instead (`lastRoute.how` = `"dedup"`).

## Costs and risks

- **`gBrowser.addTab` is wrapped a third time** (containers, pins, rules). The order is the load order of the files.
  A Firefox change of the `addTab` options can break the skip rules. The test finds it.
- **`window.browserDOMWindow` is replaced by a wrapper object** (its properties are read-only). Peek does the same.
  A new method in `nsIBrowserDOMWindow` must be added to both wrappers.
- **Same-tab navigation stops a load.** A form POST to a URL of another space is sent again as a GET in the new tab
  (the parent process cannot read the method of a remote load). The "kept page" rule makes this rare: a page and its
  forms normally match the same rule.
- **JavaScript navigations** (a single-page app that sets `location`) are routed like clicks. A broad rule
  (`contains google`) can pull pages out of their tab. Use host rules.
- **target=_blank into another container** loses `window.opener` (the new tab is in another cookie jar anyway).
- **The cold start** matches the tab by its URL. A redirect before the script sees the load means no routing for
  that tab.

## References (read only, nothing copied)

- Zen (MPL-2.0): `src/zen/space-routing/ZenSpaceRoutingManager.sys.mjs`, `ZenSpaceRoutingNavigation.sys.mjs`.
- Firefox 161: `BrowserContentHandler.sys.mjs` (`handURIToExistingBrowser`, `openBrowserWindow`),
  `BrowserDOMWindow.sys.mjs` (`openURI`, `fromExternal`), `browser-init.js` (`_handleURIToLoad`),
  `Tabbrowser.sys.mjs` (`addTab`), `URILoadingHelper.sys.mjs` (`openLinkIn`).
