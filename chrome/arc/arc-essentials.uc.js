// arc-firefox: Essentials, like Arc Favourites. Style: arc-essentials.uc.css.
// Decision: docs/decisions/0007-essentials.md. Loaded into each browser window by autoconfig/config.js.
//
// An Essential is a Firefox pinned tab. In the Arc layout (arc-sidebar.uc.js) the pinned tabs show as a
// grid of square tiles at the top of the sidebar. Firefox already keeps pinned tabs visible in all spaces
// (arc-spaces.uc.js does not hide them), and its drag code pins, unpins and reorders them.
// This script adds:
// - the Essential URL: SessionStore tab value "arcEssentialUrl", set when the tab becomes an Essential.
//   A tab that leaves that page gets [arc-essential-changed] (a small dot on the tile).
// - tab context menu: "Add to Essentials", "Remove from Essentials", "Reset to Essential URL",
//   "Replace Essential URL with Current". They replace the Firefox "Pin Tab" items in vertical tabs.
// - Cmd+W (cmd_close) on an Essential: the tab goes back to its Essential URL, unloads, and the last used
//   tab of the space gets the focus. The Essential stays.
// - the tile icon of an unloaded Essential with no icon: the Firefox favicon cache (Places) only.
// - --arc-essentials-columns on the grid: 3 or 4 tiles per row, from the sidebar width.
// - Essentials per container (docs/decisions/0014): an Essential is in the grid of its container
//   (tab.userContextId). arc-spaces.uc.js shows the grid of the active space. copyGrid() opens the
//   Essentials of one grid again in another container.
// The remembered URL, the dot, "Reset"/"Replace" and Cmd+W also apply to space pins (arc-space-pins.uc.js,
// docs/decisions/0008-space-pins.md): normal tabs with the SessionStore value arcSpacePinned = "1".
// The code calls both "kept" tabs. Their URL uses the same values (arcEssentialUrl, ...).
"use strict";
(function arcEssentials(win) {
  const { document, gBrowser, SessionStore } = win;
  const root = document.documentElement;
  if (!gBrowser || !SessionStore || win.arcEssentials) {
    return;
  }
  if ((root.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const URL_KEY = "arcEssentialUrl";
  // A load of the Essential URL that ends on another URL (a redirect, for example http → https or
  // example.com → www.example.com) gives a second URL that also counts as the Essential page.
  const LANDING_KEY = "arcEssentialLanding";
  // The favicon of the Essential page (a data: URI that Firefox made from the page). It comes back
  // when the tab returns to its Essential URL unloaded. Places does not keep every favicon (for example
  // a favicon sent with "Cache-Control: no-store").
  const ICON_KEY = "arcEssentialIcon";
  const MAX_ICON_CHARS = 65536;
  const CHANGED_ATTR = "arc-essential-changed";
  const SPACE_PIN_KEY = "arcSpacePinned";
  const WIDE_GRID_PX = 196;
  const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
  const { E10SUtils } = ChromeUtils.importESModule("resource://gre/modules/E10SUtils.sys.mjs");

  const pinnedContainer = document.getElementById("pinned-tabs-container");

  // URLs that are no page of their own. A pinned tab on such a page gets its Essential URL later.
  // about:opentabs is the tab picker of a new split view pane (arc-split-view.uc.js).
  const EMPTY = /^about:(blank|newtab|home|privatebrowsing|opentabs)$/;

  function noFragment(url) {
    try {
      const uri = Services.io.newURI(url);
      return uri.ref ? uri.specIgnoringRef : uri.spec;
    } catch {
      return url ?? "";
    }
  }

  // The URL of a tab, also of an unloaded tab (lazy or pending).
  // An unloaded browser keeps its last currentURI; the saved state has the URL it loads next.
  function tabUrl(tab) {
    const spec = tab.linkedBrowser?.currentURI?.spec;
    const unloaded = tab.hasAttribute("pending") || !tab.linkedPanel;
    if (spec && !EMPTY.test(spec) && !unloaded) {
      return spec;
    }
    try {
      const state = JSON.parse(SessionStore.getTabState(tab));
      const entry = state.entries?.[(state.index || state.entries.length) - 1];
      if (entry?.url && !EMPTY.test(entry.url)) {
        return entry.url;
      }
      if (state.userTypedValue) {
        return state.userTypedValue;
      }
    } catch {}
    return SessionStore.getLazyTabValue(tab, "url") || spec || "";
  }

  // A kept tab remembers its URL: an Essential (Firefox pinned tab) or a space pin (0008).
  const spacePinned = (tab) => !tab.pinned && SessionStore.getCustomTabValue(tab, SPACE_PIN_KEY) === "1";
  const kept = (tab) => tab.pinned || spacePinned(tab);

  const essentialUrl = (tab) => SessionStore.getCustomTabValue(tab, URL_KEY) || "";
  const landingUrl = (tab) => SessionStore.getCustomTabValue(tab, LANDING_KEY) || "";

  function setEssentialUrl(tab, url) {
    SessionStore.setCustomTabValue(tab, URL_KEY, url);
    SessionStore.deleteCustomTabValue(tab, LANDING_KEY);
    SessionStore.deleteCustomTabValue(tab, ICON_KEY);
    updateChanged(tab);
    keepIcon(tab);
  }

  function forget(tab) {
    for (const key of [URL_KEY, LANDING_KEY, ICON_KEY]) {
      SessionStore.deleteCustomTabValue(tab, key);
    }
    tab.removeAttribute(CHANGED_ATTR);
  }

  // A loaded Essential on its Essential page: keep its favicon.
  function keepIcon(tab) {
    const image = tab.getAttribute("image") || "";
    const loaded = tab.linkedPanel && !tab.hasAttribute("pending");
    if (!kept(tab) || !loaded || !essentialUrl(tab) || isChanged(tab)) {
      return;
    }
    if (image.startsWith("data:image/") && image.length <= MAX_ICON_CHARS) {
      if (SessionStore.getCustomTabValue(tab, ICON_KEY) !== image) {
        SessionStore.setCustomTabValue(tab, ICON_KEY, image);
      }
    }
  }

  function isEssentialPage(tab, url) {
    const target = noFragment(url);
    return [essentialUrl(tab), landingUrl(tab)].some((u) => u && noFragment(u) === target);
  }

  function isChanged(tab) {
    if (!kept(tab) || !essentialUrl(tab)) {
      return false;
    }
    const url = tabUrl(tab);
    return !!url && !EMPTY.test(url) && !isEssentialPage(tab, url);
  }

  function updateChanged(tab) {
    tab.toggleAttribute(CHANGED_ATTR, isChanged(tab));
  }

  // A kept tab (an Essential or a space pin) with no remembered URL takes its current page (not an empty page).
  function adopt(tab) {
    if (!kept(tab) || tab.closing) {
      return;
    }
    if (!essentialUrl(tab)) {
      const url = tabUrl(tab);
      if (url && !EMPTY.test(url)) {
        setEssentialUrl(tab, url);
      }
    }
    updateChanged(tab);
    keepIcon(tab);
    fillIcon(tab);
  }

  // An unloaded Essential with no icon (for example from the Arc import), or one that goes back to its
  // Essential URL (replace: true): the favicon of the Essential URL from the Places cache.
  // No network: getFaviconForPage reads only the local database.
  async function fillIcon(tab, replace = false) {
    if (!replace && (tab.getAttribute("image") || (tab.linkedPanel && !tab.hasAttribute("pending")))) {
      return;
    }
    const kept = SessionStore.getCustomTabValue(tab, ICON_KEY);
    if (kept) {
      gBrowser.setIcon(tab, kept);
      return;
    }
    const url = essentialUrl(tab) || tabUrl(tab);
    if (!/^https?:/.test(url)) {
      if (replace) {
        gBrowser.setIcon(tab, null);
      }
      return;
    }
    try {
      const icon = await PlacesUtils.favicons.getFaviconForPage(Services.io.newURI(url));
      if (!tab.isConnected || (!replace && tab.getAttribute("image"))) {
        return;
      }
      if (icon?.dataURI) {
        gBrowser.setIcon(tab, icon.dataURI.spec);
      } else if (replace) {
        gBrowser.setIcon(tab, null);
      }
    } catch (e) {
      win.console.error("arc essentials: favicon", e);
    }
  }

  // Add and remove.
  function add(tabs) {
    for (const tab of tabs) {
      if (!tab.pinned && !tab.closing) {
        gBrowser.pinTab(tab);
      }
    }
  }

  function remove(tabs) {
    for (const tab of tabs) {
      if (tab.pinned) {
        gBrowser.unpinTab(tab);
      }
    }
  }

  // The tab state with one history entry: the Essential URL. Scroll and session storage go too,
  // so the page starts fresh (a site can route from session storage).
  function resetState(tab) {
    const url = essentialUrl(tab);
    const state = JSON.parse(SessionStore.getTabState(tab));
    let principal;
    // The principal has the container of the tab (Essentials per container, 0014).
    const attrs = { userContextId: tab.userContextId || 0 };
    try {
      principal = Services.scriptSecurityManager.createContentPrincipal(Services.io.newURI(url), attrs);
    } catch {
      principal = Services.scriptSecurityManager.createNullPrincipal(attrs);
    }
    state.entries = [
      {
        url,
        title: tab.label,
        triggeringPrincipal_base64: E10SUtils.serializePrincipal(principal),
      },
    ];
    state.index = 1;
    delete state.image;
    delete state.scroll;
    delete state.storage;
    delete state.formdata;
    delete state.userTypedValue;
    return state;
  }

  // Reset: a loaded tab loads its Essential URL. An unloaded tab gets the URL in its saved state and
  // stays unloaded.
  function reset(tab) {
    const url = essentialUrl(tab);
    if (!kept(tab) || !url) {
      return false;
    }
    if (tab.linkedPanel && !tab.hasAttribute("pending")) {
      tab.linkedBrowser.fixupAndLoadURIString(url, {
        triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
      });
    } else {
      SessionStore.setTabState(tab, resetState(tab));
      fillIcon(tab, true);
    }
    tab.removeAttribute(CHANGED_ATTR);
    return true;
  }

  function replaceUrl(tab) {
    const url = tabUrl(tab);
    if (!kept(tab) || !url || EMPTY.test(url)) {
      return false;
    }
    setEssentialUrl(tab, url);
    return true;
  }

  // The tab that gets the focus when a kept tab closes: the last used visible tab that is no Essential.
  function nextTab(except) {
    const candidates = gBrowser.visibleTabs.filter((t) => t !== except && !t.pinned && !t.closing);
    if (!candidates.length) {
      return null;
    }
    return candidates.reduce((a, b) => ((b.lastAccessed || 0) > (a.lastAccessed || 0) ? b : a));
  }

  // Cmd+W on a kept tab: back to its URL, unloaded, and the focus goes to the last used tab.
  async function close(tab) {
    if (!tab || !kept(tab)) {
      return false;
    }
    if (tab.selected) {
      gBrowser.selectedTab = nextTab(tab) ?? gBrowser.addTrustedTab(win.BROWSER_NEW_TAB_URL, { skipAnimation: true });
    }
    if (tab.linkedPanel && !tab.hasAttribute("pending")) {
      await gBrowser.explicitUnloadTabs([tab]);
    }
    // A page can stop the unload (beforeunload). Then the tab stays loaded and keeps its page.
    if (!tab.isConnected || tab.closing || tab.selected || !tab.hasAttribute("pending")) {
      return false;
    }
    if (essentialUrl(tab) && isChanged(tab)) {
      SessionStore.setTabState(tab, resetState(tab));
      fillIcon(tab, true);
    }
    tab.removeAttribute(CHANGED_ATTR);
    return true;
  }

  const commands = win.BrowserCommands;
  if (commands?.closeTabOrWindow) {
    const firefoxClose = commands.closeTabOrWindow.bind(commands);
    commands.closeTabOrWindow = function (event) {
      const tab = gBrowser.selectedTab;
      if (!gBrowser.multiSelectedTabsCount && tab && kept(tab)) {
        close(tab).catch((e) => win.console.error("arc essentials: close", e));
        return undefined;
      }
      return firefoxClose(event);
    };
  }

  // Page loads: the changed dot, the first real page of a pinned empty tab, and redirects of the Essential URL.
  gBrowser.addTabsProgressListener({
    onLocationChange(browser, webProgress, request, location) {
      if (!webProgress.isTopLevel) {
        return;
      }
      const tab = gBrowser.getTabForBrowser(browser);
      if (!tab || !kept(tab)) {
        return;
      }
      if (!essentialUrl(tab)) {
        adopt(tab);
        return;
      }
      let original = null;
      try {
        original = request?.QueryInterface(Ci.nsIChannel).originalURI?.spec ?? null;
      } catch {
        original = request?.originalURI?.spec ?? null;
      }
      const spec = location?.spec ?? "";
      if (original && spec && !isEssentialPage(tab, spec) && noFragment(original) === noFragment(essentialUrl(tab))) {
        SessionStore.setCustomTabValue(tab, LANDING_KEY, spec);
      }
      updateChanged(tab);
    },
  });

  const container = gBrowser.tabContainer;
  container.addEventListener("TabPinned", (event) => adopt(event.target));
  container.addEventListener("TabUnpinned", (event) => forget(event.target));
  container.addEventListener("SSTabRestored", (event) => {
    if (kept(event.target)) {
      adopt(event.target);
    }
  });
  container.addEventListener("TabAttrModified", (event) => {
    const changed = event.detail?.changed ?? [];
    if (!kept(event.target)) {
      return;
    }
    if (changed.includes("pending")) {
      fillIcon(event.target);
    }
    if (changed.includes("image")) {
      keepIcon(event.target);
    }
  });
  win.addEventListener("SSWindowRestored", () => gBrowser.tabs.filter(kept).forEach(adopt));

  // The tab context menu.
  const tabMenu = document.getElementById("tabContextMenu");
  const contextTabs = () => {
    const tab = win.TabContextMenu?.contextTab;
    if (!tab) {
      return [];
    }
    return tab.multiselected ? gBrowser.selectedTabs : [tab];
  };
  const menuItem = (id, label, onCommand) => {
    const item = document.createXULElement("menuitem");
    item.id = id;
    item.setAttribute("label", label);
    item.addEventListener("command", onCommand);
    return item;
  };
  const addItem = menuItem("arc-essentials-add", "Add to Essentials", () => add(contextTabs()));
  const removeItem = menuItem("arc-essentials-remove", "Remove from Essentials", () => remove(contextTabs()));
  const resetItem = menuItem("arc-essentials-reset", "Reset to Essential URL", () => contextTabs().forEach(reset));
  const replaceItem = menuItem("arc-essentials-replace", "Replace Essential URL with Current", () =>
    contextTabs().forEach(replaceUrl)
  );
  const items = [addItem, removeItem, resetItem, replaceItem];
  const firefoxPinItems = ["context_pinTab", "context_unpinTab", "context_pinSelectedTabs", "context_unpinSelectedTabs"]
    .map((id) => document.getElementById(id))
    .filter(Boolean);
  const anchor = firefoxPinItems.at(-1);
  if (anchor) {
    anchor.after(...items);
  } else {
    tabMenu?.prepend(...items);
  }

  const verticalTabs = () => container.getAttribute("orient") === "vertical";

  tabMenu?.addEventListener("popupshowing", (event) => {
    if (event.target !== tabMenu) {
      return;
    }
    const tabs = contextTabs();
    const show = verticalTabs() && tabs.length > 0;
    for (const item of firefoxPinItems) {
      if (show) {
        item.hidden = true;
      }
    }
    addItem.hidden = !show || tabs.every((t) => t.pinned);
    removeItem.hidden = !show || !tabs.some((t) => t.pinned);
    const changedTabs = tabs.filter((t) => kept(t) && isChanged(t));
    const changed = changedTabs.length > 0;
    resetItem.hidden = !show || !changed;
    replaceItem.hidden = !show || !changed;
    const kind = changedTabs.every((t) => t.pinned) ? "Essential" : "Pinned";
    resetItem.setAttribute("label", `Reset to ${kind} URL`);
    replaceItem.setAttribute("label", `Replace ${kind} URL with Current`);
  });

  // 3 or 4 tiles per row.
  if (pinnedContainer) {
    const columns = new win.ResizeObserver(() => {
      const width = pinnedContainer.getBoundingClientRect().width;
      if (width > 0) {
        pinnedContainer.style.setProperty("--arc-essentials-columns", width >= WIDE_GRID_PX ? "4" : "3");
      }
    });
    columns.observe(pinnedContainer);
  }

  for (const tab of gBrowser.tabs) {
    if (kept(tab)) {
      adopt(tab);
    }
  }

  // Open the Essentials of one grid again in another container, unloaded, at the end of the Essentials.
  // A URL that is already in the target grid is skipped. Sites in the new container have no logins.
  // Returns the new tabs.
  function copyGrid(fromGrid, userContextId) {
    const spaces = win.arcSpaces;
    if (!spaces || fromGrid === userContextId) {
      return [];
    }
    const pinned = gBrowser.tabs.filter((t) => t.pinned && !t.closing);
    const have = new Set(
      pinned
        .filter((t) => (t.userContextId || 0) === userContextId)
        .flatMap((t) => [essentialUrl(t), tabUrl(t)])
        .filter(Boolean)
    );
    const out = [];
    for (const source of pinned.filter((t) => spaces.gridOf(t) === fromGrid)) {
      const url = essentialUrl(source) || tabUrl(source);
      if (!url || EMPTY.test(url) || have.has(url)) {
        continue;
      }
      const tab = gBrowser.addTrustedTab(url, {
        userContextId,
        createLazyBrowser: true,
        lazyTabTitle: source.label,
        inBackground: true,
        skipAnimation: true,
        arcKeepContainer: true,
      });
      gBrowser.pinTab(tab);
      setEssentialUrl(tab, url);
      const icon = SessionStore.getCustomTabValue(source, ICON_KEY);
      if (icon) {
        SessionStore.setCustomTabValue(tab, ICON_KEY, icon);
      }
      fillIcon(tab);
      have.add(url);
      out.push(tab);
    }
    spaces.refresh();
    return out;
  }

  win.arcEssentials = {
    tabs: () => gBrowser.tabs.filter((t) => t.pinned && !t.closing),
    kept,
    spacePinned,
    adopt,
    forget,
    essentialUrl,
    setEssentialUrl,
    landingUrl,
    tabUrl,
    isChanged,
    add,
    remove,
    reset,
    replaceUrl,
    close,
    fillIcon,
    copyGrid,
  };
})(this);
