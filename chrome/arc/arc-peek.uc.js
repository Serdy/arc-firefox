// arc-firefox: Peek, like Arc Peek and Zen Glance. Style: arc-peek.uc.css.
// Decision: docs/decisions/0009-peek.md. Loaded into each browser window by autoconfig/config.js.
//
// A Peek is a floating page over the current tab, with a dimmed backdrop.
// - A click on a link to another site from a kept tab (an Essential or a space pin) opens it in a Peek
//   (pref arc.peek.auto). A link click with the Peek modifier opens a Peek from any tab
//   (pref arc.peek.modifier, default "shift"). The content side is the JSWindowActor "ArcPeek"
//   (arc-peek-child.sys.mjs, arc-peek-parent.sys.mjs). This script registers it.
// - A new tab that a kept tab opens by script (window.open, target=_blank) to another site becomes the Peek
//   tab. The wrapped window.browserDOMWindow sees it; Firefox makes the tab, so window.opener stays.
// - The Peek page is a real Firefox tab: hidden (gBrowser.hideTab) and selected while the Peek is open.
//   So the urlbar (Cmd+L), history, permissions and private browsing work like in a normal tab.
//   The tab under it stays loaded and rendered: its panel keeps the Firefox split view class
//   "split-view-panel-active", and the tab switcher does not deactivate its browser.
// - Esc, a click on the backdrop, the close button, Cmd+W or a select of another tab close the Peek.
//   "Open as Tab" makes the Peek tab a normal tab at the top of the unpinned tabs of the active space.
//   "Copy Link" copies the Peek URL. "Open in Split View" puts the Peek page next to its tab in a split view
//   (arc-split-view.uc.js).
// - A Peek over a split view keeps both panes visible under it.
// - A Peek does not survive a restart: a restored Peek tab (SessionStore value "arcPeek") closes.
"use strict";
(function arcPeek(win) {
  const { document, gBrowser, SessionStore } = win;
  const root = document.documentElement;
  if (!gBrowser || !SessionStore || win.arcPeek) {
    return;
  }
  if ((root.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const AUTO_PREF = "arc.peek.auto";
  const MODIFIER_PREF = "arc.peek.modifier";
  const PEEK_KEY = "arcPeek";
  const TAB_ATTR = "arc-peek-tab";
  const PARENT_ATTR = "arc-peek-parent";
  const PANEL_ATTR = "arc-peek-panel";
  const SHOWN_ATTR = "arc-peek-shown";
  const OPEN_ATTR = "arc-peek-open";
  // Firefox shows a tab panel that is not selected only with this split view class (xul.css).
  const UNDER_CLASS = "split-view-panel-active";
  const ANIMATION_MS = 180;
  const BASE = "resource://arc-firefox/";

  const defaults = Services.prefs.getDefaultBranch("");
  defaults.setBoolPref(AUTO_PREF, true);
  defaults.setStringPref(MODIFIER_PREF, "shift");

  const { ArcPeekState } = ChromeUtils.importESModule(`${BASE}arc-peek-parent.sys.mjs`);
  const { E10SUtils } = ChromeUtils.importESModule("resource://gre/modules/E10SUtils.sys.mjs");

  // The actor is per process. The first window registers it.
  try {
    ChromeUtils.registerWindowActor("ArcPeek", {
      parent: { esModuleURI: `${BASE}arc-peek-parent.sys.mjs` },
      child: {
        esModuleURI: `${BASE}arc-peek-child.sys.mjs`,
        events: {
          // Capture at the window: Firefox marks a link click as handled before a bubble listener runs.
          click: { capture: true },
          keydown: { mozSystemGroup: true },
          // Adds the Navigation API "navigate" listener (navigations by script).
          DOMWindowCreated: {},
        },
      },
      matches: ["http://*/*", "https://*/*"],
      messageManagerGroups: ["browsers"],
      // Firefox loads an actor into a web content process only with this flag. The parent checks each message.
      safeForUntrustedWebProcess: true,
    });
  } catch (e) {
    if (e.name !== "NotSupportedError") {
      win.console.error("arc peek: actor", e);
    }
  }

  const essentials = () => win.arcEssentials;
  const spacePins = () => win.arcSpacePins;
  const kept = (tab) => !!tab && !tab.closing && (essentials()?.kept(tab) ?? tab.pinned);
  const isPeekTab = (tab) => !!tab?.hasAttribute(TAB_ATTR);
  const reducedMotion = win.matchMedia("(prefers-reduced-motion: reduce)");

  function siteOf(uri) {
    try {
      return Services.eTLD.getSchemelessSite(uri);
    } catch {
      try {
        return uri.host;
      } catch {
        return "";
      }
    }
  }

  const windowId = win.browsingContext.id;
  ArcPeekState.register(windowId, {
    onLinkClick: (browser, data) => onLinkClick(browser, data),
    onEscape: (browser) => onEscape(browser),
  });

  // The open Peek: { tab, parent, panel, parentPanel, under, underPanels, closing }.
  let peek = null;

  // Browsers that the tab switcher must keep active: the tab under the Peek.
  const keepActive = new Set();
  const firefoxGetSwitcher = gBrowser._getSwitcher;
  if (typeof firefoxGetSwitcher === "function") {
    gBrowser._getSwitcher = function (...args) {
      const switcher = firefoxGetSwitcher.apply(this, args);
      if (switcher && !switcher.arcPeekWrapped) {
        const firefoxShould = switcher.shouldDeactivateDocShell.bind(switcher);
        switcher.shouldDeactivateDocShell = (browser) => !keepActive.has(browser) && firefoxShould(browser);
        switcher.arcPeekWrapped = true;
      }
      return switcher;
    };
  }

  // The kept tabs and the open Peek, for the content processes (arc-peek-parent.sys.mjs).
  let publishQueued = false;
  function publishNow() {
    publishQueued = false;
    const ids = (tabs) => tabs.map((t) => t.linkedBrowser?.browserId).filter((id) => id > 0);
    ArcPeekState.update(windowId, {
      kept: ids(gBrowser.tabs.filter(kept)),
      peeks: ids(peek ? [peek.tab] : []),
    });
  }
  function publish() {
    if (!publishQueued) {
      publishQueued = true;
      win.setTimeout(publishNow, 0);
    }
  }

  // The buttons next to the Peek card.
  const buttons = document.createXULElement("vbox");
  buttons.id = "arc-peek-buttons";
  const button = (id, tooltip, onCommand) => {
    const b = document.createXULElement("toolbarbutton");
    b.id = id;
    b.className = "arc-peek-button";
    b.setAttribute("tooltiptext", tooltip);
    b.addEventListener("command", onCommand);
    buttons.append(b);
    return b;
  };
  button("arc-peek-close", "Close (Esc)", () => close());
  button("arc-peek-expand", "Open as Tab", () => openAsTab());
  const copyButton = button("arc-peek-copy", "Copy Link", () => copyLink());
  const splitButton = button("arc-peek-split", "Open in Split View", () => openInSplitView());

  function cardOrigin(parentBrowser, panel, rect) {
    if (!rect) {
      return "50% 50%";
    }
    const b = parentBrowser.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    const style = win.getComputedStyle(panel);
    const left = p.x + parseFloat(style.paddingLeft);
    const top = p.y + parseFloat(style.paddingTop);
    const x = b.x + rect.x + rect.width / 2 - left;
    const y = b.y + rect.y + rect.height / 2 - top;
    return `${Math.round(x)}px ${Math.round(y)}px`;
  }

  // Firefox shows the selected tab (Tabbrowser updateCurrentBrowser calls showTab), and hideTab refuses a
  // selected tab. So the Peek tab gets the hidden attribute here, like hideTab sets it.
  function hideSelected(tab) {
    if (!tab.hidden) {
      tab.setAttribute("hidden", "true");
      gBrowser.tabContainer._invalidateCachedVisibleTabs?.();
    }
  }

  function open(parent, { url, principal, referrerInfo, rect }) {
    if (peek?.closing) {
      peek.finish();
    } else if (peek) {
      close({ animate: false, select: false });
    }
    let tab;
    try {
      tab = gBrowser.addTab(url, {
        triggeringPrincipal: principal ?? Services.scriptSecurityManager.createNullPrincipal({}),
        referrerInfo: referrerInfo ? E10SUtils.deserializeReferrerInfo(referrerInfo) : undefined,
        userContextId: parent.userContextId,
        ownerTab: parent,
        skipAnimation: true,
        // Peek stays over its page: space rules do not move it (arc-space-rules.uc.js).
        arcSkipRoute: true,
      });
    } catch (e) {
      win.console.error("arc peek: open", e);
      return null;
    }
    return adopt(parent, tab, rect);
  }

  // Make a tab the Peek tab over its parent. The tab is new: from open(), or a tab that a page opened
  // (wrapped browserDOMWindow below).
  function adopt(parent, tab, rect) {
    tab.setAttribute(TAB_ATTR, "");
    SessionStore.setCustomTabValue(tab, PEEK_KEY, "1");
    if (!tab.selected) {
      gBrowser.hideTab(tab);
    }
    // Firefox selects the owner when the tab closes (also when the page calls window.close()).
    tab.owner = parent;

    const panel = document.getElementById(tab.linkedPanel);
    const parentPanel = document.getElementById(parent.linkedPanel);
    // The tabs under the Peek: the parent, and the other pane of its split view.
    const under = (parent.splitview?.tabs ?? [parent]).filter((t) => t.linkedBrowser && !t.closing);
    const underPanels = under.map((t) => document.getElementById(t.linkedPanel)).filter(Boolean);
    peek = { tab, parent, panel, parentPanel, under, underPanels, closing: false };
    const keepUnder = () => {
      for (const t of under) {
        keepActive.add(t.linkedBrowser);
      }
      for (const p of underPanels) {
        p.classList.add(UNDER_CLASS);
      }
    };
    keepUnder();
    parent.setAttribute(PARENT_ATTR, "");
    panel.setAttribute(PANEL_ATTR, "");
    panel.append(buttons);
    splitButton.hidden = !win.arcSplitView?.splittable(parent);
    root.setAttribute(OPEN_ATTR, "");
    panel.style.setProperty("--arc-peek-origin", cardOrigin(parent.linkedBrowser, panel, rect));

    gBrowser.selectedTab = tab;
    // The split view suspends its panels when another tab is selected (TabSelect). Show them again.
    keepUnder();
    hideSelected(tab);
    publishNow();
    // Two frames: the card is laid out small first, then the transition starts.
    win.requestAnimationFrame(() =>
      win.requestAnimationFrame(() => {
        if (peek?.tab === tab && !peek.closing) {
          panel.setAttribute(SHOWN_ATTR, "");
        }
      })
    );
    return tab;
  }

  // A page in a kept tab opens a new tab: window.open() without features, a target=_blank link, a link that
  // the page clicks with script. Firefox makes the tab (browserDOMWindow), so window.opener and
  // postMessage work. The tab becomes the Peek tab, also for a page on the same site: a same-site link
  // (for example the AWS access portal "#/console?...") can redirect to another site after it loads.
  // Popups (window.open with features) open a new window: Firefox does not call these methods for them.
  const BDW = Ci.nsIBrowserDOMWindow;
  function parentForNewTab(openerBrowser, uri, where) {
    if (where !== BDW.OPEN_NEWTAB || !openerBrowser || !Services.prefs.getBoolPref(AUTO_PREF, true)) {
      return null;
    }
    const tab = gBrowser.getTabForBrowser(openerBrowser);
    if (!tab?.selected || !kept(tab) || isPeekTab(tab) || (peek && !peek.closing)) {
      return null;
    }
    const here = openerBrowser.currentURI;
    if (!/^https?$/.test(uri?.scheme ?? "") || !/^https?$/.test(here?.scheme ?? "")) {
      return null;
    }
    return tab;
  }
  // The methods of the Firefox object are read-only here. So the window gets a new object that calls it.
  function wrapOpen(firefoxMethod) {
    return (uri, params, where, flags, frameName) => {
      let parent = null;
      try {
        parent = parentForNewTab(params?.openerBrowser, uri, where);
      } catch (e) {
        win.console.error("arc peek: new tab", e);
      }
      if (!parent) {
        return firefoxMethod(uri, params, where, flags, frameName);
      }
      if (peek?.closing) {
        peek.finish();
      }
      // The parent must stay active while Firefox selects the new tab.
      keepActive.add(parent.linkedBrowser);
      let browser = null;
      try {
        browser = firefoxMethod(uri, params, where, flags, frameName);
      } finally {
        const tab = browser ? gBrowser.getTabForBrowser(browser) : null;
        if (tab && !tab.closing) {
          adopt(parent, tab, null);
        } else {
          keepActive.delete(parent.linkedBrowser);
        }
      }
      return browser;
    };
  }
  const firefoxDOMWindow = win.browserDOMWindow;
  if (firefoxDOMWindow && !firefoxDOMWindow.arcPeekWrapped) {
    const call =
      (name) =>
      (...args) =>
        firefoxDOMWindow[name](...args);
    win.browserDOMWindow = {
      QueryInterface: ChromeUtils.generateQI(["nsIBrowserDOMWindow"]),
      arcPeekWrapped: true,
      createContentWindow: call("createContentWindow"),
      openURI: call("openURI"),
      createContentWindowInFrame: wrapOpen(call("createContentWindowInFrame")),
      openURIInFrame: wrapOpen(call("openURIInFrame")),
      canClose: call("canClose"),
      get tabCount() {
        return firefoxDOMWindow.tabCount;
      },
    };
  }

  // Remove the Peek look from both panels and the parent tab.
  function unstyle(state) {
    const { tab, parent, panel, under, underPanels } = state;
    // The panels of the selected split view keep the class: Firefox shows them (split view).
    const shown = new Set((gBrowser.activeSplitView?.tabs ?? []).map((t) => t.linkedPanel));
    for (const t of under) {
      keepActive.delete(t.linkedBrowser);
    }
    for (const p of underPanels) {
      if (!shown.has(p.id)) {
        p.classList.remove(UNDER_CLASS);
      }
    }
    parent.removeAttribute(PARENT_ATTR);
    panel?.removeAttribute(PANEL_ATTR);
    panel?.removeAttribute(SHOWN_ATTR);
    panel?.style.removeProperty("--arc-peek-origin");
    if (buttons.parentNode === panel) {
      buttons.remove();
    }
    tab.removeAttribute(TAB_ATTR);
    if (!peek) {
      root.removeAttribute(OPEN_ATTR);
    }
  }

  // Close: the Peek tab goes (not into "Recently Closed Tabs"), and the tab under it gets the focus again.
  // select = false: another tab was selected already (TabSelect).
  function close({ animate = true, select = true } = {}) {
    const state = peek;
    if (!state || state.closing) {
      return false;
    }
    state.closing = true;
    let done = false;
    const finish = () => {
      if (done) {
        return;
      }
      done = true;
      if (peek === state) {
        peek = null;
      }
      const { tab, parent } = state;
      if (select && tab.selected && parent.isConnected && !parent.closing) {
        gBrowser.selectedTab = parent;
      }
      unstyle(state);
      if (tab.isConnected && !tab.closing) {
        gBrowser.removeTab(tab, { animate: false, skipSessionStore: true });
      }
      publishNow();
    };
    state.finish = finish;
    if (animate && !reducedMotion.matches && state.panel?.hasAttribute(SHOWN_ATTR)) {
      state.panel.removeAttribute(SHOWN_ATTR);
      win.setTimeout(finish, ANIMATION_MS);
    } else {
      finish();
    }
    return true;
  }

  // Open as Tab: the Peek tab becomes a normal tab of the active space, at the top of the unpinned tabs.
  // It keeps its page, its history and its state.
  function openAsTab() {
    const state = peek;
    if (!state || state.closing) {
      return null;
    }
    peek = null;
    const { tab } = state;
    unstyle(state);
    SessionStore.deleteCustomTabValue(tab, PEEK_KEY);
    gBrowser.showTab(tab);
    const pins = spacePins();
    if (pins && root.hasAttribute("arc-sidebar")) {
      const { pinned, today } = pins.sections();
      const first = today.find((el) => el !== tab);
      const last = pinned.filter((el) => el !== tab).at(-1);
      if (first) {
        gBrowser.moveTabBefore(tab, first);
      } else if (last) {
        gBrowser.moveTabAfter(tab, last);
      }
      pins.refresh();
    }
    gBrowser.selectedTab = tab;
    publishNow();
    return tab;
  }

  // Open in Split View: the Peek tab becomes a normal tab, in one split view with the tab under it.
  // It keeps its page, its history and its state. The new pane gets the focus.
  function openInSplitView() {
    const state = peek;
    const split = win.arcSplitView;
    if (!state || state.closing || !split?.splittable(state.parent)) {
      return null;
    }
    peek = null;
    const { tab, parent } = state;
    unstyle(state);
    SessionStore.deleteCustomTabValue(tab, PEEK_KEY);
    gBrowser.showTab(tab);
    const splitview = split.open([parent, tab], { focus: tab });
    if (!splitview) {
      gBrowser.selectedTab = tab;
    }
    publishNow();
    return splitview;
  }

  function copyLink() {
    const url = peek?.tab.linkedBrowser.currentURI?.spec;
    if (!url) {
      return null;
    }
    Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(url);
    copyButton.setAttribute("arc-copied", "");
    win.setTimeout(() => copyButton.removeAttribute("arc-copied"), 1200);
    return url;
  }

  // A link click from the content side (arc-peek-parent.sys.mjs). The child stopped the navigation.
  function onLinkClick(browser, data) {
    const tab = gBrowser.getTabForBrowser(browser);
    let uri;
    try {
      uri = Services.io.newURI(data.url);
    } catch {
      return;
    }
    if (!tab || !/^https?$/.test(uri.scheme)) {
      return;
    }
    const loadHere = () =>
      browser.fixupAndLoadURIString(uri.spec, {
        triggeringPrincipal: data.principal,
        referrerInfo: data.referrerInfo ? E10SUtils.deserializeReferrerInfo(data.referrerInfo) : undefined,
      });
    // A link in the Peek page loads in the Peek.
    if (peek?.tab === tab) {
      loadHere();
      return;
    }
    if (data.reason === "auto") {
      const here = browser.currentURI;
      const auto = Services.prefs.getBoolPref(AUTO_PREF, true);
      if (!auto || !kept(tab) || !/^https?$/.test(here?.scheme ?? "") || siteOf(here) === siteOf(uri)) {
        // The state changed after the child decided. Do what the click would have done.
        loadHere();
        return;
      }
    }
    if (!tab.selected) {
      return;
    }
    open(tab, data);
  }

  function onEscape(browser) {
    if (peek && peek.tab.linkedBrowser === browser) {
      close();
    }
  }

  // Esc with the focus in the browser UI (for example on a Peek button). Not in the urlbar: Esc there
  // closes the urlbar first (floating-urlbar.uc.js).
  win.addEventListener("keydown", (event) => {
    if (!peek || event.key !== "Escape" || event.defaultPrevented) {
      return;
    }
    const target = event.composedTarget ?? event.target;
    if (target?.closest?.("#urlbar, panel, menupopup, browser")) {
      return;
    }
    event.preventDefault();
    close();
  });

  // A click on the backdrop (the Peek panel outside the card).
  gBrowser.tabpanels.addEventListener("click", (event) => {
    if (!peek || event.button !== 0 || event.target !== peek.panel) {
      return;
    }
    close();
  });

  // Cmd+W in a Peek closes the Peek.
  const commands = win.BrowserCommands;
  if (commands?.closeTabOrWindow) {
    const previousClose = commands.closeTabOrWindow.bind(commands);
    commands.closeTabOrWindow = function (event) {
      if (peek && gBrowser.selectedTab === peek.tab) {
        close();
        return undefined;
      }
      return previousClose(event);
    };
  }

  const container = gBrowser.tabContainer;
  container.addEventListener("TabSelect", () => {
    if (peek && !peek.closing && gBrowser.selectedTab !== peek.tab) {
      close({ animate: false, select: false });
    }
  });
  container.addEventListener("TabClose", (event) => {
    const tab = event.target;
    if (peek && (tab === peek.tab || tab === peek.parent)) {
      const state = peek;
      peek = null;
      unstyle(state);
      if (tab === state.parent && state.tab.isConnected && !state.tab.closing) {
        win.setTimeout(() => gBrowser.removeTab(state.tab, { animate: false, skipSessionStore: true }), 0);
      }
    }
    publish();
  });
  for (const type of ["TabOpen", "TabPinned", "TabUnpinned", "TabBrowserInserted", "SSTabRestored"]) {
    container.addEventListener(type, publish);
  }
  // A space pin changes [arc-space-pinned] (arc-space-pins.uc.js).
  new win.MutationObserver(publish).observe(container, {
    subtree: true,
    attributes: true,
    attributeFilter: ["pinned", "arc-space-pinned"],
  });

  // A Peek does not survive a restart.
  function dropRestored(tab) {
    if (SessionStore.getCustomTabValue(tab, PEEK_KEY) === "1" && !tab.closing && tab !== peek?.tab) {
      win.setTimeout(() => {
        if (tab.isConnected && !tab.closing && tab !== peek?.tab) {
          gBrowser.removeTab(tab, { animate: false, skipSessionStore: true });
        }
      }, 0);
    }
  }
  container.addEventListener("SSTabRestoring", (event) => dropRestored(event.target));
  win.addEventListener("SSWindowRestored", () => gBrowser.tabs.forEach(dropRestored));
  gBrowser.tabs.forEach(dropRestored);

  const quitObserver = {
    observe() {
      close({ animate: false });
    },
  };
  Services.obs.addObserver(quitObserver, "quit-application-requested");
  win.addEventListener(
    "unload",
    () => {
      Services.obs.removeObserver(quitObserver, "quit-application-requested");
      ArcPeekState.unregister(windowId);
    },
    { once: true }
  );

  publish();

  win.arcPeek = {
    open: (parent, url) =>
      open(parent, { url, principal: Services.scriptSecurityManager.getSystemPrincipal(), rect: null }),
    close,
    openAsTab,
    openInSplitView,
    copyLink,
    onLinkClick,
    onEscape,
    isPeekTab,
    get current() {
      return peek ? { tab: peek.tab, parent: peek.parent, closing: peek.closing } : null;
    },
  };
})(this);
