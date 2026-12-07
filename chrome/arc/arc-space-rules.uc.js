// arc-firefox: space rules. A URL that matches a rule opens in the space of the rule.
// Style: arc-space-rules.uc.css. Decision: docs/decisions/0015-space-rules.md.
//
// - Rules: pref arc.spaces.rules (JSON), one ordered list for all spaces: [{ id, space, type, pattern }].
//   type "host": "login.example.com" (this host only) or "*.example.com" (the domain and all its subdomains).
//   type "contains": the URL contains the text (no case). type "regex": a JavaScript regular expression (no case).
//   The first rule that matches wins. No match: the current space. Only http and https URLs are routed.
// - Where (see 0015):
//   - links from other apps: browserDOMWindow.openURI with OPEN_EXTERNAL. A window that shows the target space
//     gets the link. At startup, the first tabs of a window that Firefox opened for external URLs move;
//   - new tabs: gBrowser.addTab is wrapped (the Cmd+T box, typed URLs, links in a new tab, bookmarks);
//   - navigation in a tab (progress listener): the first load of an empty tab moves the tab (or opens it again
//     in the target container). A tab with a page keeps its page and the URL opens in a new tab in the target
//     space (pref arc.spaces.rules.sameTab: "newtab", default, or "off").
//   A routed tab opens in the target space and its container (arc-space-containers.uc.js), and the window
//   switches to that space (not for a background tab).
// - Not routed: Essentials (pinned tabs), Peek, folder keepers, split views, session restore, lazy tabs,
//   tabs that our code opens with a space (arcSpace) or a container (arcKeepContainer), and option arcSkipRoute.
// - UI: space menu "Rules…" (editor panel), tab context menu "Always Open <host> in This Space".
"use strict";
(function arcSpaceRules(win) {
  const { document, gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcSpaceRules) {
    return;
  }
  if ((document.documentElement.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const RULES_PREF = "arc.spaces.rules";
  const SAME_TAB_PREF = "arc.spaces.rules.sameTab";
  const KEEPER_KEY = "arcFolderKeeper";
  const SPACE_KEY = "arcSpace";
  const TYPES = [
    { id: "host", name: "Host", hint: "login.example.com or *.example.com" },
    { id: "contains", name: "URL contains", hint: "text in the URL" },
    { id: "regex", name: "Regex", hint: "regular expression" },
  ];
  const EMPTY_PAGES = ["about:blank", "about:newtab", "about:home", "about:opentabs", "about:privatebrowsing"];
  const XHTML = "http://www.w3.org/1999/xhtml";
  const wpl = Ci.nsIWebProgressListener;

  const spacesApi = () => win.arcSpaces;
  const getSpace = (id) => spacesApi()?.spaces().find((s) => s.id === id) ?? null;
  const newId = () => Services.uuid.generateUUID().toString().slice(1, 9);

  // Patterns. Returns the normal form of a pattern, or throws an Error with a message for the user.
  function normalize(type, pattern) {
    const text = String(pattern ?? "").trim();
    if (!text) {
      throw new Error("Type a pattern.");
    }
    if (type === "contains") {
      return text;
    }
    if (type === "regex") {
      try {
        new RegExp(text, "i");
      } catch (e) {
        throw new Error(`Not a valid regular expression: ${e.message}`);
      }
      return text;
    }
    if (type !== "host") {
      throw new Error(`Unknown rule type: ${type}`);
    }
    // A host, "*.domain", or a full URL (the host of the URL is used).
    let rest = text.toLowerCase();
    let wildcard = false;
    if (rest.startsWith("*.")) {
      wildcard = true;
      rest = rest.slice(2);
    }
    let host = "";
    try {
      host = new URL(/^[a-z][a-z0-9+.-]*:\/\//.test(rest) ? rest : `http://${rest}`).hostname;
    } catch (e) {
      host = "";
    }
    if (!host || host.includes("*") || !/^[a-z0-9.\-[\]:]+$/.test(host)) {
      throw new Error("Not a valid host. Example: login.example.com or *.example.com");
    }
    return wildcard ? `*.${host}` : host;
  }

  function validRule(r) {
    return (
      r &&
      typeof r.id === "string" &&
      typeof r.space === "string" &&
      TYPES.some((t) => t.id === r.type) &&
      typeof r.pattern === "string" &&
      r.pattern.trim()
    );
  }

  function readRules() {
    let list = [];
    try {
      list = JSON.parse(Services.prefs.getStringPref(RULES_PREF, "[]"));
    } catch (e) {
      win.console.error("arc space rules: bad pref", RULES_PREF, e);
    }
    return Array.isArray(list) ? list.filter(validRule).map(({ id, space, type, pattern }) => ({ id, space, type, pattern })) : [];
  }
  let rules = readRules();
  function writeRules(list) {
    rules = list;
    Services.prefs.setStringPref(RULES_PREF, JSON.stringify(list));
  }

  // Matching. One compiled regex per pattern.
  const regexCache = new Map();
  function regexOf(pattern) {
    if (!regexCache.has(pattern)) {
      let re = null;
      try {
        re = new RegExp(pattern, "i");
      } catch (e) {
        re = null;
      }
      regexCache.set(pattern, re);
    }
    return regexCache.get(pattern);
  }

  // url: a URL string. Returns { scheme, host, spec } for http and https, else null.
  function parse(url) {
    try {
      const uri = Services.io.newURI(String(url));
      if (!uri.schemeIs("http") && !uri.schemeIs("https")) {
        return null;
      }
      return { host: uri.asciiHost.toLowerCase(), spec: uri.spec };
    } catch (e) {
      return null;
    }
  }

  function matches(rule, u) {
    switch (rule.type) {
      case "host": {
        const p = rule.pattern.toLowerCase();
        if (p.startsWith("*.")) {
          const domain = p.slice(2);
          return u.host === domain || u.host.endsWith(`.${domain}`);
        }
        return u.host === p;
      }
      case "contains":
        return u.spec.toLowerCase().includes(rule.pattern.toLowerCase());
      case "regex":
        return !!regexOf(rule.pattern)?.test(u.spec);
    }
    return false;
  }

  // The first rule (of an existing space) that matches the URL, or null.
  function ruleFor(url) {
    const u = parse(url);
    if (!u) {
      return null;
    }
    return rules.find((r) => getSpace(r.space) && matches(r, u)) ?? null;
  }
  const route = (url) => ruleFor(url)?.space ?? null;

  // Rule list changes.
  function addRule(space, type, pattern, { first = false } = {}) {
    if (!getSpace(space)) {
      throw new Error("Unknown space.");
    }
    const rule = { id: newId(), space, type, pattern: normalize(type, pattern) };
    writeRules(first ? [rule, ...rules] : [...rules, rule]);
    return { ...rule };
  }
  function removeRule(id) {
    const next = rules.filter((r) => r.id !== id);
    if (next.length !== rules.length) {
      writeRules(next);
      return true;
    }
    return false;
  }
  // Move a rule up (-1) or down (+1). With a space, only the rules of that space count as neighbours.
  function moveRule(id, delta, space = null) {
    const view = rules.filter((r) => !space || r.space === space);
    const i = view.findIndex((r) => r.id === id);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= view.length) {
      return false;
    }
    // The rule goes before (up) or after (down) its neighbour. The rules of other spaces keep their order.
    const rule = rules.find((r) => r.id === id);
    const next = rules.filter((r) => r.id !== id);
    const k = next.findIndex((r) => r.id === view[j].id);
    next.splice(delta < 0 ? k : k + 1, 0, rule);
    writeRules(next);
    return true;
  }
  // A space was deleted (arc-spaces.uc.js removeSpace). Its rules go.
  function removeSpaceRules(space) {
    const next = rules.filter((r) => r.space !== space);
    if (next.length !== rules.length) {
      writeRules(next);
    }
  }

  // Tabs.
  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  const isPeek = (tab) => tab.hasAttribute("arc-peek-tab");
  const containers = () => win.arcSpaceContainers;
  const containerOf = (space) => containers()?.containerOf(space) ?? 0;

  function assign(tab, space) {
    if (SessionStore.getCustomTabValue(tab, SPACE_KEY) !== space) {
      SessionStore.setCustomTabValue(tab, SPACE_KEY, space);
    }
  }

  // Show a routed tab: switch the window to its space and select it.
  function showRouted(tab, space) {
    const api = spacesApi();
    if (!api || !tab.isConnected || tab.closing) {
      return;
    }
    if (api.active() !== space) {
      api.switchTo(space);
    }
    gBrowser.selectedTab = tab;
    api.applyNow();
  }

  // Window restore: the saved tab values and the saved active space arrive later. Do not route then.
  let restoring = false;
  win.addEventListener("SSWindowRestoring", () => {
    restoring = true;
  });
  win.addEventListener("SSWindowRestored", () => {
    restoring = false;
  });

  // The space that a new tab would get without rules.
  const homeSpace = (o) => o.arcSpace ?? spacesApi()?.active() ?? null;

  // Code that decides the space or the container itself, session restore, lazy tabs, Essentials, folders.
  // These tabs are not routed at their first load either (noRoute).
  const skipped = (o) =>
    !!(
      o.arcSkipRoute ||
      o.arcSpace ||
      o.arcKeepContainer ||
      o.bulkOrderedOpen ||
      o.createLazyBrowser ||
      o.pinned ||
      o.tabGroup ||
      (restoring && !o.fromExternal)
    );
  const noRoute = new WeakSet();

  // New tabs. Returns the target space, or null (no routing). A page that opens a window (openWindowInfo)
  // needs the container of the opener: the navigation listener decides at its first load.
  function targetFor(uri, o) {
    if (typeof uri !== "string" || !spacesApi() || skipped(o) || o.openWindowInfo) {
      return null;
    }
    const target = route(uri);
    return target && target !== homeSpace(o) ? target : null;
  }

  const firefoxAddTab = gBrowser.addTab;
  gBrowser.addTab = function (uri, options = {}, ...rest) {
    const o = options ?? {};
    let target = null;
    try {
      target = targetFor(uri, o);
    } catch (e) {
      win.console.error("arc space rules: addTab", e);
    }
    if (!target) {
      const tab = firefoxAddTab.call(this, uri, options, ...rest);
      if (tab && skipped(o)) {
        noRoute.add(tab);
      }
      return tab;
    }
    // The tab opens in the background in the target space and its container, then the window switches.
    const tab = firefoxAddTab.call(
      this,
      uri,
      { ...o, inBackground: true, ownerTab: null, arcSpace: target, arcRouteContainer: true },
      ...rest
    );
    if (tab) {
      assign(tab, target);
      spacesApi()?.refresh();
      if (o.inBackground === false) {
        showRouted(tab, target);
      }
      rulesApi.lastRoute = { url: uri, space: target, how: "addTab" };
    }
    return tab;
  };

  // Open a URL in a new tab in a space (navigation routing). principal: the page that started the load.
  function openIn(url, space, { foreground = true, principal = null } = {}) {
    const p =
      principal && principal.isContentPrincipal ? principal : Services.scriptSecurityManager.createNullPrincipal({});
    const tab = firefoxAddTab.call(gBrowser, url, {
      triggeringPrincipal: p,
      inBackground: true,
      arcSpace: space,
      arcRouteContainer: true,
    });
    if (tab) {
      assign(tab, space);
      spacesApi()?.refresh();
      if (foreground) {
        showRouted(tab, space);
      }
    }
    return tab;
  }

  // Links from other apps. Firefox gives the link to the most recent window (BrowserContentHandler).
  // A window that shows the target space takes it instead (like Zen).
  function windowFor(space) {
    const { BrowserWindowTracker } = ChromeUtils.importESModule("resource:///modules/BrowserWindowTracker.sys.mjs");
    for (const w of BrowserWindowTracker.orderedWindows) {
      if (w !== win && !w.closed && w.toolbar?.visible && w.arcSpaces?.active() === space && w.arcSpaceRules) {
        return w;
      }
    }
    return null;
  }
  // The properties of browserDOMWindow are read-only: a wrapper object replaces it (like arc-peek.uc.js).
  const firefoxDOMWindow = win.browserDOMWindow;
  if (firefoxDOMWindow && !firefoxDOMWindow.arcRulesWrapped) {
    const call =
      (name) =>
      (...args) =>
        firefoxDOMWindow[name](...args);
    const openURI = (uri, opener, where, flags, ...rest) => {
      try {
        if (flags & Ci.nsIBrowserDOMWindow.OPEN_EXTERNAL && uri) {
          const target = route(uri.spec);
          if (target && spacesApi()?.active() !== target) {
            const other = windowFor(target);
            if (other) {
              rulesApi.lastRoute = { url: uri.spec, space: target, how: "window" };
              return other.browserDOMWindow.openURI(uri, opener, where, flags, ...rest);
            }
          }
        }
      } catch (e) {
        win.console.error("arc space rules: openURI", e);
      }
      return firefoxDOMWindow.openURI(uri, opener, where, flags, ...rest);
    };
    win.browserDOMWindow = {
      QueryInterface: ChromeUtils.generateQI(["nsIBrowserDOMWindow"]),
      arcRulesWrapped: true,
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

  // Navigation in a tab.
  function isEmptyDocument(browser) {
    if (browser.browsingContext?.currentWindowGlobal?.isInitialDocument) {
      return true;
    }
    const spec = browser.currentURI?.spec ?? "";
    return EMPTY_PAGES.includes(spec) && !browser.canGoBack;
  }
  function isHistoryLoad(webProgress) {
    let type = 0;
    try {
      type = webProgress.loadType >> 16;
    } catch (e) {
      return false;
    }
    return !!(type & (Ci.nsIDocShell.LOAD_CMD_HISTORY | Ci.nsIDocShell.LOAD_CMD_RELOAD));
  }

  function onNavigation(browser, webProgress, request, flags) {
    // Tab dedup (arc-tab-dedup.uc.js) comes first: it closes this tab and selects the existing one.
    if (win.arcTabDedup?.duplicateFor(browser, webProgress, request, flags)) {
      return;
    }
    if (
      !webProgress?.isTopLevel ||
      !(flags & wpl.STATE_START) ||
      !(flags & wpl.STATE_IS_DOCUMENT) ||
      flags & wpl.STATE_RESTORING ||
      restoring
    ) {
      return;
    }
    let uri = null;
    try {
      uri = request.QueryInterface(Ci.nsIChannel).URI;
    } catch (e) {
      return;
    }
    if (!uri || !(uri.schemeIs("http") || uri.schemeIs("https")) || browser.currentURI?.equals(uri)) {
      return;
    }
    const api = spacesApi();
    const tab = gBrowser.getTabForBrowser(browser);
    if (!api || !tab || tab.pinned || tab.closing || tab.splitview || isPeek(tab) || isKeeper(tab)) {
      return;
    }
    if (isHistoryLoad(webProgress)) {
      return;
    }
    const target = route(uri.spec);
    const here = api.spaceOf(tab);
    if (!target || target === here) {
      return;
    }
    const url = uri.spec;
    const wasSelected = tab.selected;
    if (isEmptyDocument(browser)) {
      // A new tab: a target=_blank link, window.open, or a URL typed in an empty tab.
      // Not a tab that our code or session restore opened in its space (noRoute).
      if (!noRoute.has(tab)) {
        moveTab(tab, url, target, { how: "move" });
      }
      return;
    }
    // A tab with a page. The page of the tab can already belong to the target (the user keeps it here).
    if (Services.prefs.getStringPref(SAME_TAB_PREF, "newtab") === "off" || route(browser.currentURI?.spec) === target) {
      return;
    }
    const principal = browser.contentPrincipal;
    try {
      browser.stop();
    } catch (e) {
      return;
    }
    win.setTimeout(() => {
      // An open tab with this page in the target space wins over a new tab (tab dedup).
      if (win.arcTabDedup?.open(url, { foreground: wasSelected, exclude: tab, space: target, how: "rule" })) {
        rulesApi.lastRoute = { url, space: target, how: "dedup" };
        return;
      }
      openIn(url, target, { foreground: wasSelected, principal });
      rulesApi.lastRoute = { url, space: target, how: "newtab" };
    }, 0);
  }

  // Move a tab that loads its first page to a space. Same container: the tab moves. Other container: Firefox
  // cannot change the container of a tab, so the URL opens again in a new tab and the old tab closes.
  // Changes of the tab strip wait for the end of the progress notification. Calls done(newTab).
  function moveTab(tab, url, target, { how, done = null } = {}) {
    const api = spacesApi();
    const here = api.spaceOf(tab);
    const wasSelected = tab.selected;
    if (tab.userContextId === containerOf(target)) {
      win.setTimeout(() => {
        if (!tab.isConnected || tab.closing) {
          return;
        }
        if (wasSelected) {
          const owner = tab.owner;
          if (owner?.isConnected && !owner.closing && api.spaceOf(owner) === here) {
            gBrowser.selectedTab = owner;
          }
        }
        assign(tab, target);
        api.refresh();
        if (wasSelected) {
          showRouted(tab, target);
        }
        rulesApi.lastRoute = { url, space: target, how };
        done?.(tab);
      }, 0);
      return;
    }
    try {
      tab.linkedBrowser.stop();
    } catch (e) {
      // The load can be done already.
    }
    win.setTimeout(() => {
      if (!tab.isConnected || tab.closing) {
        return;
      }
      const opened = openIn(url, target, { foreground: wasSelected });
      if (opened) {
        gBrowser.removeTab(tab, { animate: false, skipSessionStore: true });
      }
      rulesApi.lastRoute = { url, space: target, how: how === "move" ? "reopen" : how };
      done?.(opened);
    }, 0);
  }

  // Startup: a window that Firefox opened for links from other apps (a cold start with URLs, or
  // browser.link.open_newwindow.override.external). Their loads started before this script ran.
  function startupUrls() {
    const args = win.arguments;
    const first = args?.[0];
    if (!first || win.XULElement.isInstance(first)) {
      return [];
    }
    // A list (nsIArray) comes from the command line (BrowserContentHandler, loadTabs with fromExternal).
    if (first instanceof Ci.nsIArray) {
      return Array.from(first.enumerate(Ci.nsISupportsString), (str) => str.data);
    }
    const extra = args[1];
    const external =
      extra instanceof Ci.nsIPropertyBag2 && extra.hasKey("fromExternal") && extra.getPropertyAsBool("fromExternal");
    if (!external) {
      return [];
    }
    return [first instanceof Ci.nsISupportsString ? first.data : String(first)];
  }
  const specOf = (url) => {
    try {
      return Services.io.newURI(url).spec;
    } catch (e) {
      return null;
    }
  };
  // URL -> target space, for the startup URLs that have a rule. Session restore puts its tabs before the
  // tab of a startup URL, so the script finds the tab by its URL: at the start of its load or at a location
  // change (the load can start before this script).
  const startup = { pending: new Map(), tabs: [], show: null };
  function startupTab(tab, spec) {
    const target = spec && startup.pending.get(spec);
    const api = spacesApi();
    if (!target || !api || tab.pinned || tab.closing) {
      return false;
    }
    startup.pending.delete(spec);
    if (target === api.spaceOf(tab)) {
      return true;
    }
    const selected = tab.selected || !startup.show;
    moveTab(tab, spec, target, {
      how: "startup",
      done: (routed) => {
        if (!routed) {
          return;
        }
        startup.tabs.push(routed);
        if (selected) {
          startup.show = { tab: routed, space: target };
          showRouted(routed, target);
        }
      },
    });
    return true;
  }
  function routeStartup() {
    for (const url of startupUrls()) {
      const target = route(url);
      const spec = specOf(url);
      if (target && spec) {
        startup.pending.set(spec, target);
      }
    }
    if (!startup.pending.size) {
      return;
    }
    for (const tab of gBrowser.tabs) {
      startupTab(tab, tab.linkedBrowser.currentURI?.spec);
    }
    // A startup URL that never loads (an error, a redirect to another URL) stops waiting.
    win.setTimeout(() => startup.pending.clear(), 30000);
  }
  gBrowser.addTabsProgressListener({
    onStateChange(browser, webProgress, request, flags) {
      if (startup.pending.size && webProgress?.isTopLevel && flags & wpl.STATE_START) {
        try {
          const tab = gBrowser.getTabForBrowser(browser);
          if (tab && startupTab(tab, request.QueryInterface(Ci.nsIChannel).URI?.spec)) {
            return;
          }
        } catch (e) {
          // Not a channel.
        }
      }
      onNavigation(browser, webProgress, request, flags);
    },
    onLocationChange(browser, webProgress, request, location) {
      if (startup.pending.size && webProgress?.isTopLevel) {
        const tab = gBrowser.getTabForBrowser(browser);
        if (tab) {
          startupTab(tab, location?.spec);
        }
      }
    },
  });
  // Session restore can select its own tab and space after this. The routed tab stays selected.
  win.addEventListener("SSWindowRestored", () => {
    if (startup.show) {
      win.setTimeout(() => showRouted(startup.show.tab, startup.show.space), 0);
    }
  });

  // The editor panel ("Rules…" in the space menu).
  const h = (tag, props = {}, ...children) => {
    const el = document.createElementNS(XHTML, tag);
    for (const [k, v] of Object.entries(props)) {
      if (k === "class") {
        el.className = v;
      } else if (k === "dataset") {
        Object.assign(el.dataset, v);
      } else if (k.startsWith("on")) {
        el.addEventListener(k.slice(2), v);
      } else if (k in el) {
        el[k] = v;
      } else {
        el.setAttribute(k, v);
      }
    }
    el.append(...children);
    return el;
  };
  const panel = document.createXULElement("panel");
  panel.id = "arc-rules-panel";
  panel.setAttribute("type", "arrow");
  panel.setAttribute("orient", "vertical");
  panel.setAttribute("role", "dialog");
  const title = h("h2", { id: "arc-rules-title" });
  const intro = h("p", {
    class: "arc-rules-note",
    textContent: "URLs that match a rule open in this space. The first matching rule wins.",
  });
  const allBox = h("input", { type: "checkbox", id: "arc-rules-all", onchange: () => renderEditor() });
  const allLabel = h("label", { class: "arc-rules-check" }, allBox, " Show the rules of all spaces");
  const list = h("ol", { id: "arc-rules-list" });
  const emptyNote = h("p", { id: "arc-rules-empty", class: "arc-rules-note", textContent: "No rules." });
  const typeSelect = h(
    "select",
    { id: "arc-rules-type", onchange: () => updateHint() },
    ...TYPES.map((t) => h("option", { value: t.id, textContent: t.name }))
  );
  const patternInput = h("input", { id: "arc-rules-pattern", type: "text", spellcheck: false });
  const addButton = h("button", { id: "arc-rules-add", type: "submit", class: "primary", textContent: "Add" });
  const error = h("p", { id: "arc-rules-error", class: "arc-rules-error" });
  const addForm = h("form", { id: "arc-rules-add-form", class: "arc-rules-row" }, typeSelect, patternInput, addButton);
  const testInput = h("input", {
    id: "arc-rules-test",
    type: "text",
    spellcheck: false,
    placeholder: "Test a URL: which space gets it?",
    oninput: () => renderTest(),
  });
  const testResult = h("p", { id: "arc-rules-test-result", class: "arc-rules-note" });
  const done = h("button", { id: "arc-rules-done", type: "button", textContent: "Done", onclick: () => panel.hidePopup() });
  const box = h(
    "div",
    { id: "arc-rules-editor" },
    title,
    intro,
    allLabel,
    list,
    emptyNote,
    addForm,
    error,
    h("hr"),
    testInput,
    testResult,
    h("div", { class: "arc-space-form-actions" }, done)
  );
  panel.append(box);
  document.getElementById("mainPopupSet").append(panel);

  let editorSpace = null;
  function updateHint() {
    patternInput.placeholder = TYPES.find((t) => t.id === typeSelect.value)?.hint ?? "";
  }
  function spaceLabel(id) {
    const s = getSpace(id);
    return s ? `${s.icon} ${s.name}` : "?";
  }
  function renderEditor() {
    const space = getSpace(editorSpace);
    if (!space) {
      return;
    }
    title.textContent = `Rules for ${space.icon} ${space.name}`;
    const all = allBox.checked;
    const view = rules.filter((r) => all || r.space === editorSpace);
    list.replaceChildren(
      ...view.map((r, i) => {
        const type = TYPES.find((t) => t.id === r.type);
        const button = (cls, text, tip, fn, disabled = false) =>
          h("button", { type: "button", class: cls, textContent: text, title: tip, disabled, onclick: fn });
        return h(
          "li",
          { class: "arc-rules-rule", dataset: { ruleId: r.id, space: r.space } },
          h("span", { class: "arc-rules-kind", textContent: type?.name ?? r.type }),
          h("span", { class: "arc-rules-pattern", textContent: r.pattern, title: r.pattern }),
          all ? h("span", { class: "arc-rules-space", textContent: spaceLabel(r.space) }) : "",
          button("arc-rules-up", "↑", "Move up", () => moveRule(r.id, -1, all ? null : editorSpace), i === 0),
          button("arc-rules-down", "↓", "Move down", () => moveRule(r.id, 1, all ? null : editorSpace), i === view.length - 1),
          button("arc-rules-remove", "✕", "Remove", () => removeRule(r.id))
        );
      })
    );
    emptyNote.hidden = view.length > 0;
    renderTest();
  }
  function renderTest() {
    const text = testInput.value.trim();
    if (!text) {
      testResult.textContent = "";
      return;
    }
    const url = /^[a-z][a-z0-9+.-]*:/i.test(text) ? text : `https://${text}`;
    if (!parse(url)) {
      testResult.textContent = "Only http and https URLs are routed.";
      return;
    }
    const rule = ruleFor(url);
    testResult.textContent = rule
      ? `→ ${spaceLabel(rule.space)} (rule: ${TYPES.find((t) => t.id === rule.type)?.name} ${rule.pattern})`
      : "→ the current space (no rule)";
  }
  addForm.addEventListener("submit", (event) => {
    event.preventDefault();
    submitAdd();
  });
  function submitAdd() {
    try {
      addRule(editorSpace, typeSelect.value, patternInput.value);
      patternInput.value = "";
      error.textContent = "";
      return true;
    } catch (e) {
      error.textContent = e.message;
      return false;
    }
  }
  function openEditor(space, anchor = null) {
    if (!getSpace(space)) {
      return false;
    }
    editorSpace = space;
    allBox.checked = false;
    error.textContent = "";
    patternInput.value = "";
    testInput.value = "";
    typeSelect.value = "host";
    updateHint();
    renderEditor();
    const icon = document.querySelector(`#arc-spaces-icons .arc-space-button[data-space-id="${space}"]`);
    panel.openPopup(anchor ?? icon ?? document.getElementById("arc-spaces-bar"), "before_start", 0, 0, false, false);
    return true;
  }
  panel.addEventListener("popupshown", () => patternInput.focus());

  // The space menu item (arc-spaces.uc.js runs after this file).
  const menuItem = document.createXULElement("menuitem");
  menuItem.id = "arc-space-menu-rules";
  menuItem.setAttribute("label", "Rules…");
  menuItem.addEventListener("command", () => openEditor(spacesApi()?.menuSpace()));

  // The tab context menu: "Always Open <host> in This Space" (the space of the tab). A checkbox: on = an
  // exact host rule of this space is first for the host.
  const tabMenu = document.getElementById("tabContextMenu");
  const tabItem = document.createXULElement("menuitem");
  tabItem.id = "arc-rules-tab-always";
  tabItem.setAttribute("type", "checkbox");
  tabMenu?.querySelector("#context_moveTabOptions")?.after(tabItem);
  if (tabMenu && !tabItem.parentNode) {
    tabMenu.append(tabItem);
  }
  const contextTab = () => win.TabContextMenu?.contextTab ?? null;
  function tabHost(tab) {
    return parse(tab?.linkedBrowser?.currentURI?.spec ?? "")?.host ?? null;
  }
  function hostRule(host, space) {
    return rules.find((r) => r.type === "host" && r.pattern === host && r.space === space) ?? null;
  }
  // The host of the tab opens in the space of the tab: a host rule goes first in the list.
  // A rule for the same host in another space goes away. Returns the rule.
  function alwaysOpen(tab) {
    const host = tabHost(tab);
    const api = spacesApi();
    if (!host || !api || tab.pinned) {
      return null;
    }
    const space = api.spaceOf(tab);
    const rule = { id: newId(), space, type: "host", pattern: host };
    writeRules([rule, ...rules.filter((r) => !(r.type === "host" && r.pattern === host))]);
    return { ...rule };
  }
  tabItem.addEventListener("command", () => {
    const tab = contextTab();
    const host = tabHost(tab);
    const space = tab && spacesApi()?.spaceOf(tab);
    const existing = host && hostRule(host, space);
    if (existing && route(tab.linkedBrowser.currentURI.spec) === space) {
      removeRule(existing.id);
    } else if (tab) {
      alwaysOpen(tab);
    }
  });
  tabMenu?.addEventListener("popupshowing", (event) => {
    if (event.target !== tabMenu) {
      return;
    }
    const tab = contextTab();
    const host = tabHost(tab);
    const api = spacesApi();
    tabItem.hidden = !host || !api || tab.pinned || (tab.multiselected && gBrowser.selectedTabs.length > 1);
    if (tabItem.hidden) {
      return;
    }
    const space = api.spaceOf(tab);
    tabItem.setAttribute("label", `Always Open ${host} in This Space`);
    const on = !!hostRule(host, space) && route(tab.linkedBrowser.currentURI.spec) === space;
    tabItem.setAttribute("checked", String(on));
  });

  // Another window or the editor changed the rules.
  const observer = {
    observe() {
      rules = readRules();
      regexCache.clear();
      if (panel.state === "open" || panel.state === "showing") {
        renderEditor();
      }
    },
  };
  Services.prefs.addObserver(RULES_PREF, observer);
  win.addEventListener("unload", () => Services.prefs.removeObserver(RULES_PREF, observer), { once: true });

  win.setTimeout(() => {
    const spaceMenu = document.getElementById("arc-space-menu");
    const anchor = document.getElementById("arc-space-menu-container") ?? document.getElementById("arc-space-menu-color");
    if (spaceMenu && anchor) {
      anchor.after(menuItem);
    }
    try {
      routeStartup();
    } catch (e) {
      win.console.error("arc space rules: startup", e);
    }
  }, 0);

  const rulesApi = {
    types: TYPES.map((t) => ({ ...t })),
    rules: () => rules.map((r) => ({ ...r })),
    normalize,
    ruleFor: (url) => {
      const r = ruleFor(url);
      return r ? { ...r } : null;
    },
    route,
    addRule,
    removeRule,
    moveRule,
    removeSpaceRules,
    alwaysOpen,
    openEditor,
    submitAdd,
    openIn,
    startupTabs: () => startup.tabs.slice(),
    lastRoute: null,
  };
  win.arcSpaceRules = rulesApi;
})(this);
