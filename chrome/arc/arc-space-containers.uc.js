// arc-firefox: a Firefox container per space, like the Arc profile of a space.
// Style: arc-space-containers.uc.css. Decision: docs/decisions/0013-space-containers.md.
//
// - The container of a space is the field "container" (userContextId, 0 = none) in arc.spaces.list.
// - New tabs of a space open in its container: gBrowser.addTab is wrapped. A tab with no container
//   gets the container of its space. A tab that asks for another container keeps it (the user chose it).
//   Session restore, Undo Close Tab and Duplicate Tab keep the container of the tab.
// - Firefox cannot change the container of an open tab. "Reopen" opens each tab again with the same URL in the
//   new container, at the same place, with the same tab values (space, pin, folder), and closes the old tab.
//   The script does this only after a question or an explicit menu command.
// - Space menu: "Container" submenu (No Container, the Firefox containers, New Container…, Reopen Tabs…).
// - Essentials (Firefox pinned tabs) keep their own container. With arc.essentials.perContainer (default) each
//   container has its own grid (arc-spaces.uc.js, docs/decisions/0014). "Copy Essentials from No Container"
//   opens the Essentials of the default grid again in the container of the space.
"use strict";
(function arcSpaceContainers(win) {
  const { document, gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcSpaceContainers) {
    return;
  }
  if ((document.documentElement.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }
  const { ContextualIdentityService: CIS } = ChromeUtils.importESModule(
    "moz-src:///toolkit/components/contextualidentity/ContextualIdentityService.sys.mjs"
  );

  // "ask", "reopen" or "keep": what a move to a space with another container does with the tab.
  const MOVE_PREF = "arc.spaces.containerOnMove";
  const ENABLED_PREF = "privacy.userContext.enabled";
  const KEEPER_KEY = "arcFolderKeeper";

  // The space colours of arc-spaces.uc.js -> Firefox container colours.
  const COLOR_MAP = {
    grey: "gray",
    blue: "blue",
    purple: "purple",
    pink: "pink",
    red: "red",
    orange: "orange",
    yellow: "yellow",
    green: "green",
    teal: "cyan",
  };
  const ICON_MAP = {
    "🏠": "fence",
    "💼": "briefcase",
    "🛒": "cart",
    "✈️": "vacation",
    "🌱": "tree",
    "🎮": "chill",
    "🎵": "chill",
  };

  const spacesApi = () => win.arcSpaces;
  const identity = (id) => (id ? CIS.getPublicIdentityFromId(id) : null);
  const label = (id) => (id ? CIS.getUserContextLabel(id) : "No Container");
  const colorCode = (color) => {
    try {
      // Containers made before Firefox 150 can have the old colour names.
      const name = { turquoise: "cyan", toolbar: "gray" }[color] ?? color;
      return CIS.getContainerColorCode(name);
    } catch (e) {
      return null;
    }
  };

  // The container of a space. A container that the user removed counts as none.
  function containerOf(spaceId) {
    const id = spacesApi()?.spaces().find((s) => s.id === spaceId)?.container ?? 0;
    return identity(id) ? id : 0;
  }

  // New tabs. Returns the container for a new tab, or null (Firefox decides).
  function containerFor(uri, o) {
    const api = spacesApi();
    // Session restore and Undo Close Tab (url null or bulk), a page that opens a window (openWindowInfo),
    // Essentials (pinned) and the reopen code keep their container.
    if (!api || uri == null || o.bulkOrderedOpen || o.openWindowInfo || o.pinned || o.arcKeepContainer) {
      return null;
    }
    const want = containerOf(o.arcSpace ?? api.active());
    if (o.arcRouteContainer) {
      // Space rules (arc-space-rules.uc.js, docs/decisions/0015): a container that the user chose stays.
      // No container, or the container of the current space (inherited), becomes the target container (also 0).
      const asked = o.userContextId;
      if (o.fromExternal || asked == null || asked === "" || Number(asked) === containerOf(api.active())) {
        return want;
      }
      return null;
    }
    if (!want) {
      return null;
    }
    let have = o.userContextId;
    if (have == null || have === "") {
      // Firefox gives the tab the container of the tab that opened it.
      const opener =
        (o.openerBrowser && gBrowser.getTabForBrowser(o.openerBrowser)) ||
        (o.relatedToCurrent || (o.relatedToCurrent == null && o.referrerInfo?.originalReferrer)
          ? gBrowser.selectedTab
          : null);
      have = opener?.userContextId ?? 0;
    }
    return Number(have) ? null : want;
  }

  // The principals of a load must have the userContextId of the tab.
  function withContainer(o, userContextId) {
    const fix = (p) => {
      if (!p || p.isSystemPrincipal) {
        return p;
      }
      if (p.isNullPrincipal) {
        return Services.scriptSecurityManager.createNullPrincipal({ ...p.originAttributes, userContextId });
      }
      return Services.scriptSecurityManager.principalWithOA(p, { ...p.originAttributes, userContextId });
    };
    return {
      ...o,
      userContextId,
      triggeringPrincipal: fix(o.triggeringPrincipal),
      originPrincipal: fix(o.originPrincipal),
      originStoragePrincipal: fix(o.originStoragePrincipal),
    };
  }

  const firefoxAddTab = gBrowser.addTab;
  gBrowser.addTab = function (uri, options = {}, ...rest) {
    const o = options ?? {};
    let want = null;
    try {
      want = containerFor(uri, o);
    } catch (e) {
      win.console.error("arc space containers: addTab", e);
    }
    return firefoxAddTab.call(this, uri, want != null ? withContainer(o, want) : options, ...rest);
  };

  // Reopen. Tabs that are not in the container of their space (folder keepers excluded).
  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  function mismatched(spaceId) {
    const api = spacesApi();
    const want = containerOf(spaceId);
    return (api?.spaceTabs(spaceId) ?? []).filter((t) => t.userContextId !== want);
  }

  // The URL and title of a tab. SessionStore collects the state of a loaded page later, so a loaded tab
  // gives its browser URL. An unloaded tab gives its saved state.
  function tabUrl(tab, state) {
    const spec = tab.linkedPanel ? tab.linkedBrowser.currentURI?.spec : null;
    if (spec && spec !== "about:blank") {
      return { url: spec, title: tab.label };
    }
    const entries = state.entries ?? [];
    const entry = entries[(state.index || entries.length) - 1];
    const lazy = tab.linkedPanel ? null : SessionStore.getLazyTabValue(tab, "url");
    return { url: entry?.url || lazy || spec || "about:blank", title: entry?.title || tab.label };
  }

  // Open a copy of one tab in a container, after the tab, with all its tab values. Returns the new tab.
  function copyTab(tab, userContextId) {
    const state = JSON.parse(SessionStore.getTabState(tab));
    const { url, title } = tabUrl(tab, state);
    const copy = gBrowser.addTrustedTab(url, {
      userContextId,
      createLazyBrowser: !tab.selected,
      lazyTabTitle: title || tab.label,
      inBackground: true,
      skipAnimation: true,
      tabIndex: tab._tPos + 1,
      arcKeepContainer: true,
    });
    for (const [key, value] of Object.entries(state.extData ?? {})) {
      SessionStore.setCustomTabValue(copy, key, value);
    }
    if (tab.image) {
      gBrowser.setIcon(copy, tab.image);
    }
    if (tab.group && copy.group !== tab.group) {
      tab.group.addTabs([copy]);
    }
    gBrowser.moveTabAfter(copy, tab);
    return copy;
  }

  // Reopen tabs in a container. Split views stay split views, tabs keep their place, space, pin and folder.
  // Returns the new tabs.
  function reopen(tabs, userContextId) {
    const todo = [];
    const seen = new Set();
    for (const tab of tabs) {
      if (!tab || tab.closing || tab.pinned || isKeeper(tab) || !gBrowser.tabs.includes(tab)) {
        continue;
      }
      const unit = tab.splitview ?? tab;
      if (!seen.has(unit)) {
        seen.add(unit);
        todo.push(unit);
      }
    }
    const out = [];
    const old = [];
    let select = null;
    for (const unit of todo) {
      const members = unit.tabs ?? [unit];
      if (members.every((t) => t.userContextId === userContextId)) {
        continue;
      }
      const last = members.at(-1);
      const group = members[0].group;
      // Copies go after the last tab of the unit, in order.
      let anchor = last;
      const copies = members.map((t) => {
        const copy = copyTab(t, userContextId);
        gBrowser.moveTabAfter(copy, anchor);
        anchor = copy;
        return copy;
      });
      if (unit.tabs) {
        const split = gBrowser.addTabSplitView(copies, { insertBefore: copies[0], trigger: "menu_open" });
        if (split && group && split.group !== group) {
          group.addTabs([split]);
        }
      }
      members.forEach((t, i) => {
        if (t.selected) {
          select = copies[i];
        }
      });
      out.push(...copies);
      old.push(...members);
    }
    if (select) {
      gBrowser.selectedTab = select;
    }
    for (const t of old) {
      gBrowser.removeTab(t, { animate: false, skipSessionStore: true });
    }
    spacesApi()?.refresh();
    win.arcSpacePins?.refresh?.();
    return out;
  }

  // Reopen the tabs of a space in its container, in all windows.
  function reopenSpace(spaceId) {
    let count = 0;
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      const c = w.arcSpaceContainers;
      if (c) {
        count += c.reopenHere(spaceId).length;
      }
    }
    return count;
  }
  function reopenHere(spaceId) {
    return reopen(mismatched(spaceId), containerOf(spaceId));
  }

  function countMismatched(spaceId) {
    let count = 0;
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      count += w.arcSpaceContainers?.mismatchedHere(spaceId).length ?? 0;
    }
    return count;
  }

  // Questions. Tests replace api.askReopen and api.askMove.
  const LOGIN_NOTE = "Sites in the new container do not have your logins. You must log in again.";
  // Returns true (reopen) or false (only new tabs use the container).
  function askReopen(space, count, userContextId) {
    const ps = Services.prompt;
    const flags =
      ps.BUTTON_POS_0 * ps.BUTTON_TITLE_IS_STRING + ps.BUTTON_POS_1 * ps.BUTTON_TITLE_IS_STRING + ps.BUTTON_POS_0_DEFAULT;
    const tabsText = count === 1 ? "1 open tab is" : `${count} open tabs are`;
    const button = ps.confirmEx(
      win,
      "Space Container",
      `New tabs of "${space.name}" open in "${label(userContextId)}". ${tabsText} in another container.\n\n` +
        `Reopen them in "${label(userContextId)}"? ${LOGIN_NOTE}`,
      flags,
      "Reopen Tabs",
      "Not Now",
      null,
      null,
      {}
    );
    return button === 0;
  }

  // Returns { reopen: bool, remember: bool }.
  function askMove(space, count, userContextId) {
    const ps = Services.prompt;
    const flags =
      ps.BUTTON_POS_0 * ps.BUTTON_TITLE_IS_STRING + ps.BUTTON_POS_1 * ps.BUTTON_TITLE_IS_STRING + ps.BUTTON_POS_0_DEFAULT;
    const check = { value: false };
    const tabsText = count === 1 ? "The tab is" : `${count} tabs are`;
    const button = ps.confirmEx(
      win,
      "Move to Space",
      `"${space.name}" uses the container "${label(userContextId)}". ${tabsText} in another container.\n\n` +
        `Reopen in "${label(userContextId)}"? ${LOGIN_NOTE}`,
      flags,
      "Reopen",
      "Keep Container",
      null,
      "Always do this",
      check
    );
    return { reopen: button === 0, remember: check.value };
  }

  // Called by arc-spaces.uc.js after a move to a space. mode: "ask", "reopen" or "keep".
  function afterMove(tabs, spaceId, mode = "ask") {
    const want = containerOf(spaceId);
    const wrong = tabs.filter((t) => !t.closing && !t.pinned && t.userContextId !== want);
    if (!wrong.length) {
      return [];
    }
    if (mode === "ask") {
      const pref = Services.prefs.getStringPref(MOVE_PREF, "ask");
      if (pref === "reopen" || pref === "keep") {
        mode = pref;
      } else {
        const space = spacesApi().spaces().find((s) => s.id === spaceId);
        const answer = api.askMove(space, wrong.length, want);
        mode = answer.reopen ? "reopen" : "keep";
        if (answer.remember) {
          Services.prefs.setStringPref(MOVE_PREF, mode);
        }
      }
    }
    return mode === "reopen" ? reopen(wrong, want) : [];
  }

  // Set the container of a space. reopenTabs: "ask" (default), true or false.
  function setContainer(spaceId, userContextId, { reopenTabs = "ask" } = {}) {
    const api2 = spacesApi();
    const space = api2?.spaces().find((s) => s.id === spaceId);
    const id = identity(userContextId) ? userContextId : 0;
    if (!space) {
      return false;
    }
    if (id && !Services.prefs.getBoolPref(ENABLED_PREF, true)) {
      // The user turned containers off in Firefox. A space container is an explicit request to use them.
      Services.prefs.setBoolPref(ENABLED_PREF, true);
    }
    if (space.container !== id) {
      api2.updateSpace(spaceId, { container: id });
    }
    const count = countMismatched(spaceId);
    if (count) {
      const yes = reopenTabs === "ask" ? api.askReopen(space, count, id) : !!reopenTabs;
      if (yes) {
        reopenSpace(spaceId);
      }
    }
    render();
    return true;
  }

  // "New Container…": a Firefox container with the name, colour and icon of the space.
  function askName(space) {
    const value = { value: space.name };
    return Services.prompt.prompt(win, "New Container", "Name of the new container:", value, null, {})
      ? value.value.trim()
      : null;
  }
  function newContainer(spaceId, name = null) {
    const space = spacesApi()?.spaces().find((s) => s.id === spaceId);
    if (!space) {
      return 0;
    }
    name ??= api.askName(space);
    if (!name) {
      return 0;
    }
    const created = CIS.create(name, ICON_MAP[space.icon] ?? "fingerprint", COLOR_MAP[space.color] ?? "gray");
    return created.userContextId;
  }

  // The "Container" submenu of the space menu (arc-spaces.uc.js).
  const menu = document.createXULElement("menu");
  menu.id = "arc-space-menu-container";
  menu.setAttribute("label", "Container");
  const popup = document.createXULElement("menupopup");
  popup.id = "arc-space-menu-container-popup";
  menu.append(popup);
  const menuSpace = () => spacesApi()?.menuSpace();

  function item(id, text, onCommand) {
    const el = document.createXULElement("menuitem");
    el.id = id;
    el.setAttribute("label", text);
    el.addEventListener("command", onCommand);
    return el;
  }

  popup.addEventListener("popupshowing", (event) => {
    if (event.target !== popup) {
      return;
    }
    const spaceId = menuSpace();
    const current = containerOf(spaceId);
    const radio = (el, id) => {
      el.setAttribute("type", "radio");
      el.setAttribute("checked", String(id === current));
      el.dataset.usercontextid = String(id);
      return el;
    };
    const items = [radio(item("arc-space-container-0", "No Container", () => setContainer(spaceId, 0)), 0)];
    items.push(document.createXULElement("menuseparator"));
    for (const ident of CIS.getPublicIdentities()) {
      const id = ident.userContextId;
      const el = radio(item(`arc-space-container-${id}`, label(id), () => setContainer(spaceId, id)), id);
      el.setAttribute("data-usercontextid", String(id));
      el.classList.add("menuitem-iconic", `identity-color-${ident.color}`, `identity-icon-${ident.icon}`);
      items.push(el);
    }
    items.push(document.createXULElement("menuseparator"));
    items.push(
      item("arc-space-container-new", "New Container…", () => {
        const id = newContainer(spaceId);
        if (id) {
          setContainer(spaceId, id);
        }
      })
    );
    const count = countMismatched(spaceId);
    const again = item("arc-space-container-reopen", "Reopen Tabs in Container…", () =>
      setContainer(spaceId, containerOf(spaceId), { reopenTabs: "ask" })
    );
    again.disabled = !count;
    items.push(again);
    // Essentials per container: the grid of a new container is empty. Copy the default grid into it.
    const copy = item("arc-space-container-copy-essentials", "Copy Essentials from No Container", () =>
      copyEssentials(spaceId)
    );
    copy.hidden = !current || !spacesApi()?.essentialsPerContainer();
    copy.disabled = !copy.hidden && !essentialsToCopy(spaceId);
    items.push(copy);
    popup.replaceChildren(...items);
  });

  // The Essentials of the default grid that are not in the grid of the space container.
  function essentialsToCopy(spaceId) {
    const id = containerOf(spaceId);
    const ess = win.arcEssentials;
    const api2 = spacesApi();
    if (!id || !ess || !api2) {
      return 0;
    }
    const have = new Set(ess.tabs().filter((t) => t.userContextId === id).map((t) => ess.essentialUrl(t)));
    return ess.tabs().filter((t) => api2.gridOf(t) === 0 && ess.essentialUrl(t) && !have.has(ess.essentialUrl(t)))
      .length;
  }
  // Returns the number of new Essentials.
  function copyEssentials(spaceId) {
    const id = containerOf(spaceId);
    return id ? (win.arcEssentials?.copyGrid(0, id).length ?? 0) : 0;
  }

  // The space icons get a thin mark in the container colour (arc-space-containers.uc.css).
  function render() {
    const api2 = spacesApi();
    if (!api2) {
      return;
    }
    for (const button of document.querySelectorAll("#arc-spaces-icons .arc-space-button[data-space-id]")) {
      const id = containerOf(button.dataset.spaceId);
      const ident = identity(id);
      const code = ident ? colorCode(ident.color) : null;
      button.toggleAttribute("arc-container", !!ident);
      if (code) {
        button.style.setProperty("--arc-container-color", code);
      } else {
        button.style.removeProperty("--arc-container-color");
      }
      const tip = button.getAttribute("tooltiptext")?.replace(/ · Container: .*$/, "") ?? "";
      button.setAttribute("tooltiptext", ident ? `${tip} · Container: ${label(id)}` : tip);
    }
    const active = containerOf(api2.active());
    document.documentElement.toggleAttribute("arc-space-container", !!active);
    // A tab in another container than its space keeps the Firefox container line (CSS).
    // An Essential compares with the active space: with Essentials per container (0014) they normally match.
    for (const tab of gBrowser.tabs) {
      const spaceId = tab.pinned ? api2.active() : api2.spaceOf(tab);
      tab.toggleAttribute("arc-container-other", tab.userContextId !== containerOf(spaceId));
    }
  }

  // A container changed or was removed in Firefox settings.
  const TOPICS = ["contextual-identity-updated", "contextual-identity-deleted", "contextual-identity-created"];
  const observer = { observe: () => render() };
  for (const topic of TOPICS) {
    Services.obs.addObserver(observer, topic);
  }
  win.addEventListener(
    "unload",
    () => {
      for (const topic of TOPICS) {
        Services.obs.removeObserver(observer, topic);
      }
    },
    { once: true }
  );

  // arc-spaces.uc.js runs after this file. Add the menu and follow its renders.
  win.setTimeout(() => {
    const spaceMenu = document.getElementById("arc-space-menu");
    const colour = document.getElementById("arc-space-menu-color");
    if (spaceMenu && colour) {
      colour.after(menu);
    }
    const icons = document.getElementById("arc-spaces-icons");
    if (icons) {
      new win.MutationObserver(render).observe(icons, { childList: true });
    }
    render();
  }, 0);

  const api = {
    exists: (id) => !!identity(id),
    containerOf,
    containerFor,
    setContainer,
    newContainer,
    reopen,
    reopenSpace,
    reopenHere,
    mismatchedHere: (spaceId) => mismatched(spaceId),
    countMismatched,
    essentialsToCopy,
    copyEssentials,
    afterMove,
    askReopen,
    askMove,
    askName,
    render,
    colorMap: { ...COLOR_MAP },
  };
  win.arcSpaceContainers = api;
})(this);
