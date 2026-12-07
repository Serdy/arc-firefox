// arc-firefox: one tab per page. A URL that opens in a new tab selects the tab that already shows it.
// Decision: docs/decisions/0017-tab-dedup.md.
//
// - Pref arc.tabs.dedupe (default true). false = the Firefox behaviour.
// - Same page: the same scheme, host, port, path and query. The #fragment and a trailing slash do not count.
//   GitHub: a pull request or an issue with all its sub-pages (/pull/5, /pull/5/files, /issues/5) is one page.
// - Scope: the space where the new tab opens (the target space). A space rule (0015) gives the target space,
//   else the active space (a target=_blank tab: its own space). Tabs of that space in all normal windows count
//   (a private window looks only in private windows). Essentials (Firefox pinned tabs) never count.
//   The window switches to the target space and selects the tab. A page open only in another space: a new tab.
// - The tab then goes to the link: another GitHub sub-page loads, a new #fragment scrolls (same document).
// - Where: links from other apps (browserDOMWindow.openURI with OPEN_EXTERNAL), new tabs (gBrowser.addTab:
//   middle click, Cmd+click, the Cmd+T box, bookmarks), target=_blank and window.open (the first load of the
//   new tab), a URL typed in an empty tab. A background open (middle click) selects nothing and opens nothing.
// - Not: a navigation in a tab with a page, Peek, folder keepers, session restore, lazy tabs, and tabs that our
//   code opens (options arc*).
// - The script loads after arc-space-rules.uc.js (name order), so its wrappers run first.
"use strict";
(function arcTabDedup(win) {
  const { document, gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcTabDedup) {
    return;
  }
  if ((document.documentElement.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }
  const { BrowserWindowTracker } = ChromeUtils.importESModule("resource:///modules/BrowserWindowTracker.sys.mjs");
  const { PrivateBrowsingUtils } = ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs");

  const PREF = "arc.tabs.dedupe";
  // Test only: one more GitHub host. Accepted only for a test domain (*.example, *.test, localhost).
  const TEST_HOST_PREF = "arc.tabs.dedupe.testGithubHost";
  const KEEPER_KEY = "arcFolderKeeper";
  const NEW_PAGES = ["about:newtab", "about:home", "about:privatebrowsing"];
  const GITHUB_ITEM = /^\/([^/]+)\/([^/]+)\/(?:pull|issues)\/(\d+)(?:\/|$)/;
  const wpl = Ci.nsIWebProgressListener;

  const enabled = () => Services.prefs.getBoolPref(PREF, true);
  const isPrivate = (w) => PrivateBrowsingUtils.isWindowPrivate(w);

  function githubHosts() {
    const hosts = ["github.com", "www.github.com"];
    const test = Services.prefs.getStringPref(TEST_HOST_PREF, "").toLowerCase();
    if (test && /^([a-z0-9-]+\.)*([a-z0-9-]+\.(example|test)|localhost)$/.test(test)) {
      hosts.push(test);
    }
    return hosts;
  }

  function toUri(url) {
    try {
      const uri = typeof url === "string" ? Services.io.newURI(url) : url;
      return uri && (uri.schemeIs("http") || uri.schemeIs("https")) ? uri.QueryInterface(Ci.nsIURL) : null;
    } catch (e) {
      return null;
    }
  }

  // The page of a URL, without the GitHub grouping: scheme://host:port/path?query.
  function pageKey(uri) {
    const path = uri.filePath.replace(/\/+$/, "") || "/";
    return `${uri.scheme}://${uri.hostPort.toLowerCase()}${path}${uri.query ? `?${uri.query}` : ""}`;
  }
  // The key that two tabs must share to be the same tab. null: no dedup for this URL.
  function keyOf(url) {
    const uri = toUri(url);
    if (!uri) {
      return null;
    }
    if (githubHosts().includes(uri.host.toLowerCase())) {
      const m = GITHUB_ITEM.exec(uri.filePath);
      if (m) {
        // Pull requests and issues share their numbers (GitHub sends /issues/N of a pull request to /pull/N).
        return `github:${m[1].toLowerCase()}/${m[2].toLowerCase()}/${m[3]}`;
      }
    }
    return pageKey(uri);
  }

  // The URL of a tab. A lazy tab (no browser yet) has its URL in SessionStore.
  function tabUri(tab) {
    if (!tab.linkedPanel) {
      return toUri(SessionStore.getLazyTabValue(tab, "url"));
    }
    return toUri(tab.linkedBrowser.currentURI);
  }

  function candidate(tab, exclude, space) {
    const w = tab.ownerDocument.defaultView;
    return (
      tab !== exclude &&
      tab.isConnected &&
      !tab.closing &&
      !tab.pinned &&
      !tab.hasAttribute("arc-peek-tab") &&
      SessionStore.getCustomTabValue(tab, KEEPER_KEY) !== "1" &&
      (!space || !w.arcSpaces || w.arcSpaces.spaceOf(tab) === space)
    );
  }

  // The space where a new tab for url opens: the space of a rule (0015), else the given space, else the active space.
  // null: no spaces (all tabs count).
  function targetSpace(url, space = null) {
    let ruled = null;
    try {
      ruled = win.arcSpaceRules?.route(typeof url === "string" ? url : url?.spec) ?? null;
    } catch (e) {
      ruled = null;
    }
    return ruled ?? space ?? win.arcSpaces?.active() ?? null;
  }

  // The windows to look in: this window first, then the others from the most recent. Same private mode.
  function windows() {
    const out = [win];
    for (const w of BrowserWindowTracker.orderedWindows) {
      if (w !== win && !w.closed && w.toolbar?.visible && w.gBrowser && isPrivate(w) === isPrivate(win)) {
        out.push(w);
      }
    }
    return out;
  }

  // The tab of the target space that shows the page of url, or null. space: the target space (default: targetSpace).
  // In a window: the selected tab, then the other tabs from the most recently used.
  function findTab(url, { exclude = null, space = targetSpace(url) } = {}) {
    const key = keyOf(url);
    if (!key) {
      return null;
    }
    for (const w of windows()) {
      const tabs = [...w.gBrowser.tabs].filter((t) => candidate(t, exclude, space));
      tabs.sort((a, b) => (b.selected ? 1 : 0) - (a.selected ? 1 : 0) || (b.lastAccessed || 0) - (a.lastAccessed || 0));
      for (const t of tabs) {
        const uri = tabUri(t);
        if (uri && keyOf(uri) === key) {
          return t;
        }
      }
    }
    return null;
  }

  // The URL that the existing tab must load to show the link, or null. Another GitHub sub-page (or query):
  // the link URL. The same page with a new #fragment: the tab URL with that fragment (same document, no reload).
  function loadFor(tab, url) {
    const want = toUri(url);
    const have = tabUri(tab);
    if (!want || !have) {
      return null;
    }
    if (pageKey(want) !== pageKey(have)) {
      return want;
    }
    if (want.hasRef && want.ref && want.ref !== have.ref) {
      return have.mutate().setRef(want.ref).finalize();
    }
    return null;
  }

  // Select a tab in its window: switch to its space, select it, bring its window to the front.
  function show(tab) {
    const w = tab.ownerDocument.defaultView;
    const api = w.arcSpaces;
    if (api) {
      const space = api.spaceOf(tab);
      if (space && api.active() !== space) {
        api.switchTo(space);
      }
    }
    w.gBrowser.selectedTab = tab;
    api?.applyNow();
    if (w !== win) {
      w.focus();
    }
  }

  // Use the existing tab for url. foreground false: the tab only goes to the link (no select).
  function useTab(tab, url, { foreground = true, how = "" } = {}) {
    if (foreground) {
      show(tab);
    }
    const load = loadFor(tab, url);
    if (load) {
      const browser = tab.linkedBrowser;
      const own = tab.linkedPanel ? browser.contentPrincipal : null;
      browser.loadURI(load, {
        triggeringPrincipal: own?.isContentPrincipal ? own : Services.scriptSecurityManager.getSystemPrincipal(),
      });
    }
    api.last = { url, how, foreground, loaded: load?.spec ?? null, tabUrl: tabUri(tab)?.spec ?? null };
    return tab;
  }

  // Open url in its existing tab, if there is one. Returns that tab, or null. Our other scripts call it
  // (space rules: a navigation that a rule sends to a new tab).
  // space: the target space (default: the space of a rule, else the active space).
  function open(url, { foreground = true, exclude = null, space = null, how = "api" } = {}) {
    if (!enabled()) {
      return null;
    }
    const tab = findTab(url, { exclude, space: targetSpace(url, space) });
    return tab ? useTab(tab, url, { foreground, how }) : null;
  }

  // Window restore: the saved tabs arrive later. No dedup then.
  let restoring = false;
  win.addEventListener("SSWindowRestoring", () => {
    restoring = true;
  });
  win.addEventListener("SSWindowRestored", () => {
    restoring = false;
  });

  // Tabs that must keep their first load (our code, session restore), and tabs that a page opened
  // (target=_blank, window.open): Firefox makes these empty, the first load gives the URL.
  const keep = new WeakSet();
  const opened = new WeakSet();
  const ours = (o) => Object.keys(o).some((k) => k.startsWith("arc"));
  const skipped = (o) =>
    !!(
      ours(o) ||
      o.bulkOrderedOpen ||
      o.createLazyBrowser ||
      o.pinned ||
      o.tabGroup ||
      o.skipLoad ||
      (restoring && !o.fromExternal)
    );

  // New tabs. A found tab is returned in place of a new tab (Firefox callers use only its browser).
  const firefoxAddTab = gBrowser.addTab;
  gBrowser.addTab = function (uri, options = {}, ...rest) {
    const o = options ?? {};
    let found = null;
    try {
      if (enabled() && typeof uri === "string" && !skipped(o) && !o.openWindowInfo) {
        found = findTab(uri);
      }
    } catch (e) {
      win.console.error("arc tab dedup: addTab", e);
    }
    if (found) {
      return useTab(found, uri, { foreground: !o.inBackground, how: "addTab" });
    }
    const tab = firefoxAddTab.call(this, uri, options, ...rest);
    if (tab) {
      if (o.openWindowInfo) {
        opened.add(tab);
      } else if (skipped(o)) {
        keep.add(tab);
      }
    }
    return tab;
  };

  // Links from other apps. Firefox gives the link to the most recent window (BrowserContentHandler).
  // The properties of browserDOMWindow are read-only: a wrapper object replaces it (like Peek and space rules).
  const firefoxDOMWindow = win.browserDOMWindow;
  if (firefoxDOMWindow && !firefoxDOMWindow.arcDedupWrapped) {
    const call =
      (name) =>
      (...args) =>
        firefoxDOMWindow[name](...args);
    const openURI = (uri, opener, where, flags, ...rest) => {
      try {
        if (flags & Ci.nsIBrowserDOMWindow.OPEN_EXTERNAL && uri && enabled()) {
          const tab = findTab(uri.spec);
          if (tab) {
            useTab(tab, uri.spec, { how: "external" });
            return tab.linkedBrowser.browsingContext;
          }
        }
      } catch (e) {
        win.console.error("arc tab dedup: openURI", e);
      }
      return firefoxDOMWindow.openURI(uri, opener, where, flags, ...rest);
    };
    win.browserDOMWindow = {
      QueryInterface: ChromeUtils.generateQI(["nsIBrowserDOMWindow"]),
      arcDedupWrapped: true,
      arcRulesWrapped: !!firefoxDOMWindow.arcRulesWrapped,
      arcPeekWrapped: !!firefoxDOMWindow.arcPeekWrapped,
      createContentWindow: call("createContentWindow"),
      openURI,
      createContentWindowInFrame: call("createContentWindowInFrame"),
      openURIInFrame: call("openURIInFrame"),
      canClose: call("canClose"),
      get tabCount() {
        return firefoxDOMWindow.tabCount;
      },
    };
  }

  // The first load of a tab that a page opened, or of an empty new tab page (a URL typed in it).
  function isHistoryLoad(webProgress) {
    try {
      return !!((webProgress.loadType >> 16) & (Ci.nsIDocShell.LOAD_CMD_HISTORY | Ci.nsIDocShell.LOAD_CMD_RELOAD));
    } catch (e) {
      return false;
    }
  }
  function firstLoad(tab, browser) {
    const spec = browser.currentURI?.spec ?? "";
    if (NEW_PAGES.includes(spec) && !browser.canGoBack) {
      return true;
    }
    const initial = !!browser.browsingContext?.currentWindowGlobal?.isInitialDocument || spec === "about:blank";
    return initial && opened.has(tab) && !keep.has(tab);
  }
  // The existing tab for this load, or null. The space rules ask this first (dedup before rules).
  function duplicateFor(browser, webProgress, request, flags) {
    if (
      !enabled() ||
      restoring ||
      !webProgress?.isTopLevel ||
      !(flags & wpl.STATE_START) ||
      !(flags & wpl.STATE_IS_DOCUMENT) ||
      flags & wpl.STATE_RESTORING
    ) {
      return null;
    }
    let uri = null;
    try {
      uri = request.QueryInterface(Ci.nsIChannel).URI;
    } catch (e) {
      return null;
    }
    if (!toUri(uri) || browser.currentURI?.equals(uri)) {
      return null;
    }
    const tab = gBrowser.getTabForBrowser(browser);
    if (
      !tab ||
      tab.pinned ||
      tab.closing ||
      tab.splitview ||
      tab.hasAttribute("arc-peek-tab") ||
      isHistoryLoad(webProgress) ||
      !firstLoad(tab, browser)
    ) {
      return null;
    }
    const found = findTab(uri.spec, { exclude: tab, space: targetSpace(uri.spec, win.arcSpaces?.spaceOf(tab)) });
    return found ? { tab, found, url: uri.spec } : null;
  }

  gBrowser.addTabsProgressListener({
    onStateChange(browser, webProgress, request, flags) {
      let dup = null;
      try {
        dup = duplicateFor(browser, webProgress, request, flags);
      } catch (e) {
        win.console.error("arc tab dedup: first load", e);
      }
      if (!dup) {
        return;
      }
      const { tab, found, url } = dup;
      keep.add(tab);
      const foreground = tab.selected;
      try {
        browser.stop();
      } catch (e) {
        // The load can be done already.
      }
      // Changes of the tab strip wait for the end of the progress notification.
      win.setTimeout(() => {
        if (!found.isConnected || found.closing) {
          return;
        }
        useTab(found, url, { foreground, how: "firstLoad" });
        if (tab.isConnected && !tab.closing) {
          gBrowser.removeTab(tab, { animate: false, skipSessionStore: true });
        }
      }, 0);
    },
  });

  const api = {
    enabled,
    keyOf,
    findTab,
    targetSpace,
    open,
    duplicateFor,
    last: null,
  };
  win.arcTabDedup = api;
})(this);
