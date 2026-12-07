# Zen baseline study

This document records how Zen Browser builds each Arc-like feature.
For each feature, it also gives the layer that arc-firefox uses.

- Reference: `zen-browser/desktop`, commit `e5f757066ce0ae3da582d167113fc1c29be6502a` (2026-11-25).
- Zen base: Firefox 161.0 (`surfer.json`). Our target: release Firefox 160.0.
- Local read-only clone: `~/git/pet_projects/zen-desktop`. We do not build it.
- All paths below are relative to the root of the Zen repo.

## Licence

Zen is MPL-2.0. MPL-2.0 is a file-level copyleft licence.

- We read Zen as reference only. We write our own code.
- We do not copy Zen files or large code blocks into this repo.
- If we must copy a file, that file keeps its MPL-2.0 header and stays MPL-2.0.
- Firefox internals that we patch at runtime (userChrome.js) are also MPL-2.0. Runtime calls to them do not copy code.

## Layers

| Layer | What it can do | Lifetime |
| --- | --- | --- |
| Extension (WebExtension) | Tabs, history, `tabs.hide`, sessions, popup, commands. No access to browser UI DOM. | Survives Firefox updates. Release Firefox needs a Mozilla signature. |
| `userChrome.css` | Style and hide browser UI. No logic. | Stable. Selectors can break when Firefox changes its UI. |
| `userChrome.js` (autoconfig) | Full chrome JS: `gBrowser`, `SessionStore`, urlbar providers, `ChromeUtils.registerWindowActor`. | Needs a reinstall after some Firefox updates. Internal APIs can change. |
| Needs a fork | Firefox source patches or C++. | Out of scope. |

## How Zen loads its code

Zen patches `browser/base/content/browser-xhtml.patch` and related `*-inc-xhtml.patch` files to add its UI elements.
`src/zen/common/ZenPreloadedScripts.js` loads the feature scripts into each browser window:
`ZenSpaceManager.mjs`, `ZenCompactMode.mjs`, `ZenGlanceManager.mjs`, `ZenPinnedTabManager.mjs`, `ZenViewSplitter.mjs`, and more.
`src/zen/common/sys/ZenActorsManager.sys.mjs` registers the JSWindowActors (content-process helpers).

Our equivalent: a `userChrome.js` loader. It runs scripts on each browser window after `browser-delayed-startup-finished`.
It can register actors with `ChromeUtils.registerWindowActor`. It can create UI elements at runtime instead of XHTML patches.

## Firefox 160 native features

We checked `/Applications/Firefox.app` (Firefox 160.0), `omni.ja` default prefs:

```
pref("browser.tabs.groups.enabled", true);
pref("sidebar.revamp", true);
pref("sidebar.verticalTabs", false);
pref("browser.tabs.splitView.enabled", true);
```

Zen turns off Firefox native split view (`prefs/firefox/browser.yaml`, `browser.tabs.splitView.enabled: false`, locked).
Zen uses its own split view. We can use the native features: vertical tabs, tab groups, split view.

## Feature summary

| Feature | Zen layer | Zen size (main file) | Our target layer |
| --- | --- | --- | --- |
| Command bar | Chrome JS + Firefox patches (urlbar) | ~85 KB in `src/zen/urlbar/` | Extension (first). `userChrome.js` urlbar provider later, optional. |
| Spaces | Chrome JS + Firefox patches (tabbrowser, SessionStore) + small C++ (swipe) | `ZenSpaceManager.mjs` 121 KB | `userChrome.js` + `userChrome.css`. Fallback: extension with `tabs.hide`. |
| Essentials | Chrome JS + CSS + Firefox patches | `ZenPinnedTabManager.mjs` 39 KB | `userChrome.css` on native pinned tabs, then `userChrome.js`. |
| Compact mode | CSS + chrome JS + small C++ (mouse tracker) | `ZenCompactMode.mjs` 34 KB | `userChrome.css` + small `userChrome.js`. Skip the C++ part. |
| Split view | Chrome JS + CSS + Firefox patches | `ZenViewSplitter.mjs` 83 KB | Native Firefox split view + `userChrome.css`. |
| Glance / Peek | Chrome JS + JSWindowActor + Firefox patches | `ZenGlanceManager.mjs` 63 KB | `userChrome.js` (actor + `gBrowser`). |
| Boosts | C++ (render) + Firefox patches + chrome JS + actor | ~56 KB C++ in `src/zen/boosts/` | Partial: extension for CSS, font and zap. Colour filter needs a fork. |

## Command bar

**Zen files**

- `src/zen/urlbar/ZenUrlbarController.mjs` — Zen behaviour on top of the Firefox URL bar. It opens the floating URL bar instead of a new tab, and it switches to a "commands" search mode.
- `src/zen/urlbar/ZenUBProvider.sys.mjs` — registers Zen providers with `ProvidersManager.getInstanceForSap("urlbar").registerProvider(...)`.
- `src/zen/urlbar/ZenUBActionsProvider.sys.mjs` — `ZenUrlbarProviderGlobalActions extends UrlbarProvider`. It shows commands as urlbar results.
- `src/zen/urlbar/ZenUBGlobalActions.sys.mjs` — the command list (for example `cmd_toggleCompactModeIgnoreHover`, `cmd_zenNewEmptySplit`, `cmd_zenOpenWorkspaceCreation`, `cmd_zenTogglePinTab`).
- `src/zen/urlbar/ZenUBResultsLearner.sys.mjs` — ranks commands by use.
- `src/zen/urlbar/ZenUBSidebarProvider.sys.mjs` — sidebar results.
- `src/zen/common/styles/zen-omnibox.css` — floating URL bar look (`#urlbar[zen-floating-urlbar="true"]`).
- Patches: `src/browser/components/urlbar/content/UrlbarInputBase-mjs.patch` (642 lines, 21 KB), `UrlbarView-mjs.patch`, `UrlbarProvidersManager-sys-mjs.patch`, `UrlbarMuxerStandard-sys-mjs.patch`, `UrlbarPrefs-sys-mjs.patch`, `src/browser/themes/shared/urlbar-css.patch`.

**Layer:** chrome JS and CSS, plus Firefox patches to the urlbar.

**Main mechanism:** Zen does not build a new palette. It reuses the Firefox URL bar.
The `UrlbarInputBase` patch adds the pref `zen.urlbar.behavior` (`default`, `float`, `floating-on-type`).
In float mode, the urlbar gets the `zen-floating-urlbar` attribute. CSS then centres it over the page like a dialog.
Zen adds its own `UrlbarProvider` classes for commands. Firefox already gives tab switch, history and bookmarks results.

**Our target: extension** (Phase 2b, as the plan says).
Update: the new tab box now reuses the urlbar in a floating mode, like Zen. See `docs/decisions/0002-floating-urlbar.md`.

- Reason: an extension survives Firefox updates and needs no autoconfig. `tabs` and `history` APIs give all the data.
- The popup opens from a `commands` shortcut. It uses no content scripts. Phase 2b must test it on `about:` pages, PDF and the new tab page.
- Later option: a `userChrome.js` urlbar provider, as Zen does. `ProvidersManager` is reachable from chrome JS without a patch. The floating look needs only `userChrome.css` and one attribute. We do not need the `UrlbarInputBase` patch for a first version.

## Spaces / workspaces

**Zen files**

- `src/zen/spaces/ZenSpaceManager.mjs` (121 KB) — `gZenWorkspaces`. Create, switch, reorder, delete spaces. Tab selection per space.
- `src/zen/spaces/ZenSpace.mjs` — custom elements `zen-workspace` and `zen-workspace-collapsible-pins`. One DOM section per space in the tab strip.
- `src/zen/spaces/ZenSpaceCreation.mjs`, `ZenSpaceIcons.mjs`, `create-workspace-form.css` — creation form and icons.
- `src/zen/spaces/ZenGradientGenerator.mjs` (82 KB), `zen-gradient-generator.css` — per-space theme colour.
- `src/zen/spaces/ZenSpacesSwipe.mjs`, `ZenSpaceAddSwipe.mjs`, `nsZenSwipeOverrides.cpp` — trackpad swipe between spaces.
- `src/zen/spaces/ZenSpaceBookmarksStorage.js` — bookmarks per space.
- `src/zen/space-routing/ZenSpaceRoutingManager.sys.mjs` — opens external links in the correct space.
- `src/zen/sessionstore/ZenSessionManager.sys.mjs`, `ZenWindowSync.sys.mjs` — persist spaces, sync between windows.
- `src/zen/spaces/zen-workspaces.css` — look.
- Patches: `src/browser/components/tabbrowser/Tabbrowser-sys-mjs.patch` (51 KB, about 40 `gZenWorkspaces` calls), `content/tabs-mjs.patch`, `content/tab-mjs.patch`, `content/tabgroup-mjs.patch`, `content/drag-and-drop-js.patch`, `src/browser/components/sessionstore/SessionStore-sys-mjs.patch` (stores `zenWorkspace`, `zenEssential`, `zenDefaultUserContextId`, and more).

**Layer:** chrome JS and CSS, plus large tabbrowser and SessionStore patches. One small C++ file for swipe.

**Main mechanism:**

1. Each tab has the attribute `zen-workspace-id="<uuid>"`.
2. Each space is a `<zen-workspace>` element in the tab strip. Zen moves each tab into the section of its space.
3. Only the active space section is visible. A switch animates between sections.
4. A space can link to a container (`containerTabId` = `userContextId`). New tabs in that space use that container.
5. The `tabs-mjs.patch` changes `allTabs` and visible-tab logic. It reads tabs from the active space section and the essentials section.
6. The SessionStore patch saves the space id per tab and the space list per window.

**Our target: `userChrome.js` + `userChrome.css`.**

- Reason: Arc-like spaces need control of the vertical tab strip DOM. An extension cannot change the tab strip.
- We avoid the tabbrowser patches. We tag tabs with `SessionStore.setCustomTabValue(tab, "arcSpace", id)` and hide other tabs with `gBrowser.hideTab()` / `showTab()`. Firefox already keeps hidden tabs out of the tab strip and the Ctrl+Tab list.
- Space colour: set CSS variables on `:root` from `userChrome.js`. No gradient generator for version 1.
- Fallback: an extension with `browser.tabs.hide()` and `browser.sessions.setTabValue()`. This is how Simple Tab Groups and Sidebery work. It has no custom UI in the tab strip.
- Swipe between spaces (C++ in Zen): out of scope. Keyboard shortcuts and the command bar replace it.

## Essentials

**Zen files**

- `src/zen/tabs/ZenPinnedTabManager.mjs` (39 KB) — `addToEssentials()`, `removeEssentials()`, `resetPinnedTab()`, `replacePinnedUrlWithCurrent()`, `editPinnedUrl()`.
- `src/zen/spaces/ZenSpaceManager.mjs` — `getEssentialsSection(container)` gives one essentials section per container (`userContextId`).
- `src/zen/tabs/zen-tabs/vertical-tabs.css` — grid of icons for `.zen-essentials-container`.
- `src/zen/tabs/ZenEssentialsPromo.mjs`, `zen-essentials-promo.css` — first-use promo.
- Patches: `Tabbrowser-sys-mjs.patch` (`zen-essential`), `content/tabs-mjs.patch`, `SessionStore-sys-mjs.patch` (`zenEssential`).

**Layer:** chrome JS and CSS, plus tabbrowser and SessionStore patches.

**Main mechanism:**

1. An essential is a pinned tab with the attribute `zen-essential="true"`.
2. `addToEssentials()` removes `zen-workspace-id`, pins the tab (`gBrowser.pinTab`), and moves it into the essentials section.
3. The essentials section is shared by all spaces with the same container. A space with a different container hides it.
4. Zen stores the pinned URL. `resetPinnedTab()` goes back to that URL. `replacePinnedUrlWithCurrent()` saves the current URL.
5. Zen also has per-space pinned tabs (`pinnedTabsContainer`). These are separate from essentials.

**Our target: `userChrome.css` first, then `userChrome.js`.**

- Reason: Firefox native pinned tabs are global to the window. That is the same as essentials without containers.
- Step 1, CSS: show native pinned tabs as an icon grid at the top of the vertical tab strip.
- Step 2, JS: "reset to pinned URL" with `SessionStore.setCustomTabValue`. Keep pinned tabs visible in every space when we hide tabs per space.
- Per-container essentials: not in version 1.
- Done: `docs/decisions/0007-essentials.md` (grid, Essential URL, reset, Cmd+W unload).

## Compact mode

**Zen files**

- `src/zen/compact-mode/ZenCompactMode.mjs` (34 KB) — `gZenCompactModeManager`. Toggle, hover state, flash on tab switch.
- `src/zen/compact-mode/sidebar.inc.css`, `toolbar.inc.css`, `zen-compact-mode.css` — hide the sidebar and toolbar, show them on hover.
- `src/zen/common/modules/ZenHasPolyfill.mjs` — watches selectors and sets attributes. It keeps the sidebar open while a popup or the urlbar is open.
- `src/zen/compact-mode/ZenMouseTracker.cpp`, `ZenMouseTrackerCocoa.mm`, `ZenMouseTrackerWin.cpp`, `nsIZenMouseTracker.idl` — C++ global pointer tracker.
- Prefs: `prefs/zen/compact-mode.yaml`.

**Layer:** CSS plus chrome JS. A small C++ part (about 15 KB).

**Main mechanism:**

1. `zen-compact-mode="true"` on `:root` turns on the CSS. The sidebar (`#navigator-toolbox`) floats off-screen.
2. Mouse over the edge sets `zen-has-hover` on the sidebar. CSS slides it in.
3. `ZenHasPolyfill.observeSelectorExistence()` sets `zen-compact-mode-active` while `[open]`, `[panelopen]` or `[breakout-extend]` elements exist. The sidebar stays open while a menu is open.
4. `flashSidebar()` shows the sidebar for a short time after some events.
5. The C++ tracker tells Zen when the pointer leaves the window through a screen edge (macOS and Windows only). This helps when the window touches the screen edge.

**Our target: `userChrome.css` + small `userChrome.js`.**

- Reason: hover show/hide works in pure CSS with `:hover` and `:has([open])`. Firefox supports `:has()`. We test `:has()` in chrome CSS first, before we add a JS observer like `ZenHasPolyfill`.
- `userChrome.js` adds only the toggle shortcut and the flash.
- The C++ mouse tracker is out of scope. It fixes one edge case only.

## Split view

**Zen files**

- `src/zen/split-view/ZenViewSplitter.mjs` (83 KB) — `gZenViewSplitter`. Split groups, layout tree, splitters, drag-to-split, session restore.
- `src/zen/split-view/zen-split-view.css`, `zen-split-group.inc.css` — grid layout of `#tabbrowser-tabpanels`.
- `src/zen/split-view/zen-splitview-overlay.inc.xhtml` — drop overlay.
- Prefs: `prefs/zen/split-view.yaml`. Zen locks `browser.tabs.splitView.enabled` to `false` in `prefs/firefox/browser.yaml`.
- Patches: `Tabbrowser-sys-mjs.patch`, `AsyncTabSwitcher-sys-mjs.patch`, `content/tabgroup-mjs.patch`, `TabGroupState-sys-mjs.patch`, `SessionStore-sys-mjs.patch`, `src/browser/modules/URILoadingHelper-sys-mjs.patch`.

**Layer:** chrome JS and CSS, plus Firefox patches (tab switcher, tab groups, session store).

**Main mechanism:**

1. A split group is a tree of nodes (`SplitNode`, `SplitLeafNode`) with sizes in percent. Grid types: `grid`, `vsep`, `hsep`.
2. `activateSplitView()` sets `zen-split="true"` on each browser container, then `zen-split-view="true"` on `#tabbrowser-tabpanels`.
3. CSS shows all `[zen-split]` containers at the same time. `applyGridLayout()` sets the position of each container.
4. `setTabsDocShellState()` sets `docShellIsActive = true` on all split browsers, so all panes render.
5. Splitters are DOM elements. Mouse drag changes node sizes.
6. The `AsyncTabSwitcher` patch keeps the other split browsers active on tab switch.

**Our target: native Firefox split view + `userChrome.css`.**

- Reason: Firefox 160 ships split view on (`browser.tabs.splitView.enabled = true`). Mozilla maintains it. Zen's version needs tabbrowser patches.
- We style the native split view with `userChrome.css`.
- We must check with the harness what the native split view supports (number of panes, resize). If we need more than the native feature, we decide again in a separate plan.

## Glance / Peek

**Zen files**

- `src/zen/glance/ZenGlanceManager.mjs` (63 KB) — `gZenGlanceManager`. Open, animate, close, expand to a full tab, split.
- `src/zen/glance/zen-glance.css`, `zen-glance.inc.xhtml` — overlay look and buttons.
- `src/zen/common/actors/ZenContentHandlerChild.sys.mjs` — content-process actor. On a modified link click it sends `ZenContentHandler:OpenGlance`.
- `src/zen/common/actors/ZenContentHandlerParent.sys.mjs` — calls `gZenGlanceManager.openGlance(message.data)`.
- `src/zen/common/sys/ZenActorsManager.sys.mjs` — registers the `ZenContentHandler` actor.
- `src/zen/vendor/motion.min.mjs` — animation library.
- Prefs: `prefs/zen/glance.yaml` (`zen.glance.activation-method` = `shift` by default).
- Patches: `Tabbrowser-sys-mjs.patch` (`zen-glance-tab`, `ZenGlanceManager`), `content/tabs-mjs.patch` (glance tabs in `allTabs`), `SessionStore-sys-mjs.patch` (`zenIsGlance`).

**Layer:** chrome JS and CSS, a JSWindowActor, and Firefox patches.

**Main mechanism:**

1. The child actor listens for `click` in the page. If the activation modifier is held, it sends the URL and the link position to the parent.
2. The parent creates a real tab with `gBrowser.addTab(url, { ownerTab, skipAnimation, insertTab })`.
3. Zen moves the new tab element inside the parent tab (`.tab-content`) and sets `zen-glance-tab` and `glance-id`. The glance tab is not in the tab list.
4. CSS shows the glance browser as an overlay above the parent page. The parent page is dimmed and scaled.
5. Close returns to the parent tab. "Expand" turns the glance tab into a normal tab.

**Our target: `userChrome.js` (+ `userChrome.css`).**

- Reason: Glance needs an overlay browser over the page area and a content-process click hook. An extension cannot add a browser over the content area.
- `ChromeUtils.registerWindowActor` works from autoconfig code. The actor module must be reachable by a `resource://` or `chrome://` URL. The loader must register that URL.
- We do not need the tabbrowser patches: we can hide the glance tab with `gBrowser.hideTab()` and close it on dismiss.
- Simple fallback for version 1: open the link in a native split view and close it on Escape.

## Boosts

**Zen files**

- `src/zen/boosts/ZenBoostsManager.sys.mjs` (31 KB) — store boosts per domain. Fields: `brightness`, `saturation`, `contrast`, `fontFamily`, `zapSelectors`, `focusSelectors`, `customCSS`.
- `src/zen/boosts/ZenBoostsEditor.mjs` (58 KB), `zen-boost-editor.inc.xhtml`, `zen-boosts.css` — editor UI.
- `src/zen/boosts/ZenZapBar.mjs`, `ZenZapOverlayChild.sys.mjs`, `ZenSelectorComponent.sys.mjs` — Zap: pick page elements to hide.
- `src/zen/boosts/actors/ZenBoostsChild.sys.mjs`, `ZenBoostsParent.sys.mjs` — content actor for zap and picker.
- `src/zen/boosts/ZenBoostShareDialog.mjs`, `ZenBoostReceiveDialog.mjs` — share boosts.
- C++: `nsIZenBoostsBackend.idl`, `nsZenBoostsBackend.cpp`, `nsZenBCOverrides.cpp`, `nsZenBoostsColorFilter.cpp` (20 KB), `nsZenBoostsContentSheets.cpp`, `nsZenBoostsStyle.cpp`, `nsZenBoostData.cpp`.
- Patches: `src/dom/chrome-webidl/BrowsingContext-webidl.patch`, `src/docshell/base/BrowsingContext-h.patch`, `src/layout/base/nsPresContext-h.patch`, `src/layout/base/PresShell-cpp.patch`, `src/layout/style/StyleColor-cpp.patch`, `src/layout/painting/nsImageRenderer-cpp.patch`, `src/layout/svg/SVGImageContext-*.patch`, `src/image/AutoRestoreSVGState-h.patch`, `src/widget/Theme-cpp.patch`.

**Layer:** C++ in the render engine, Firefox C++ patches, chrome JS, and a content actor.

**Main mechanism:**

1. `nsIZenBoostsBackend.setBoostForDomain()` stores the boost data in C++.
2. New synced `BrowsingContext` fields (`ZenBoostsData`, `IsZenBoostsInverted`, `ZenBoostsComplementaryRotation`) carry the boost to the content process.
3. `nsZenBoostsColorFilter.cpp` changes colours at style and paint time (text, backgrounds, images, SVG). This is not a CSS `filter`.
4. `nsZenBoostsContentSheets.cpp` adds the custom CSS and font as content sheets.
5. Zap and focus: the actor hides elements with CSS selectors.

**Our target: split.**

- Custom CSS, font, zap and focus per site: an **extension** ("boosts" extension). It uses `scripting.insertCSS` / `userScripts` with optional host permissions per site. This is separate from the command bar extension, which keeps "no content scripts, no `<all_urls>`".
- Colour filter (render-level colour change): **needs a fork**. Out of scope.
- Approximate colour change: a CSS `filter` on the page `<html>` element from the boosts extension. It is less exact than Zen and can be slow on large pages.
- Arc Boosts are mostly custom CSS and JS per site. The extension covers that core.

## Not in scope of this study

Zen also has folders, live folders, library, little window, media controls, sync, mods, and the welcome flow.
These are not in the plan feature list. We did not study them.
