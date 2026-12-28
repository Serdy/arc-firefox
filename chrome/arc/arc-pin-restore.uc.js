// arc-firefox: pins come back in each new window. Decision: docs/decisions/0020-pin-store.md.
// Loaded into each browser window by autoconfig/config.js. The file: arc-pin-store.sys.mjs.
//
// - Firefox brings back only its own pinned tabs (Essentials) when "Open previous windows and tabs" is off,
//   and on macOS always after the last window closed. Space pins and folders are normal tabs for Firefox.
// - This script saves the kept tabs of the window (Essentials, space pins, folders) in the pin store.
// - A new window takes back the saved tabs of closed windows that are not open in any window.
// - Each kept tab has an id (SessionStore value "arcPinId"). The id stops double tabs: a window that
//   Firefox restores later ("Restore Previous Session", "Undo Close Window") loses the tabs that are open.
"use strict";
(function arcPinRestore(win) {
  const { gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcPinRestore) {
    return;
  }
  const { PrivateBrowsingUtils } = ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs");
  if (PrivateBrowsingUtils.isWindowPrivate(win)) {
    return;
  }
  const { ArcPinStore: store, ID_KEY, newId, trim } = ChromeUtils.importESModule("resource://arc-firefox/arc-pin-store.sys.mjs");
  const { E10SUtils } = ChromeUtils.importESModule("resource://gre/modules/E10SUtils.sys.mjs");

  const KEEPER_KEY = "arcFolderKeeper";
  const PIN_KEY = "arcSpacePinned";
  const COLLECT_MS = 300;
  const key = newId();
  const container = gBrowser.tabContainer;

  const idOf = (tab) => SessionStore.getCustomTabValue(tab, ID_KEY) || "";
  const openTabs = () => gBrowser.tabs.filter((t) => !t.closing);
  const isKept = (tab) => !tab.closing && (tab.pinned || !!win.arcSpacePins?.isPinned(tab));

  // Firefox restores the tabs of a window before our scripts load there (config.js: at the end of the delayed
  // startup, after the first paint). These tabs are open too: without them, this window takes the pins of a
  // window that starts later. Such a window can stay unpainted for a long time, so we do not wait for it.
  const startingTabs = () =>
    [...Services.wm.getEnumerator("navigator:browser")]
      .filter((w) => !w.closed && w.gBrowser && !w.gBrowserInit?.delayedStartupFinished)
      .filter((w) => !PrivateBrowsingUtils.isWindowPrivate(w))
      .flatMap((w) => w.gBrowser.tabs.filter((t) => !t.closing));
  const tabInfo = (tab) => ({ id: idOf(tab), group: tab.group?.id ?? null });
  // The open tabs of all windows, or of all windows but one.
  const allTabs = (exceptKey = null) => [...store.tabs(exceptKey), ...startingTabs().map(tabInfo)];

  function tabState(tab) {
    const state = trim(JSON.parse(SessionStore.getTabState(tab)));
    // SessionStore collects a page that just loaded a little later.
    const url = state.entries.length ? "" : win.arcEssentials?.tabUrl(tab);
    if (url) {
      const principal = Services.scriptSecurityManager.createNullPrincipal({ userContextId: state.userContextId });
      const base64 = E10SUtils.serializePrincipal(principal);
      state.entries = [{ url, title: tab.label, triggeringPrincipal_base64: base64 }];
    }
    return state;
  }

  // Save the kept tabs of this window. A copied tab (Duplicate Tab) has the id of its source: it gets a new one.
  let ready = false;
  let restoring = false;
  let timer = 0;
  function collect() {
    win.clearTimeout(timer);
    timer = 0;
    if (!ready || restoring) {
      return;
    }
    const used = new Set(allTabs(key).map((t) => t.id));
    const tabs = openTabs().filter(isKept);
    for (const tab of tabs) {
      if (!idOf(tab) || used.has(idOf(tab))) {
        SessionStore.setCustomTabValue(tab, ID_KEY, newId());
      }
      used.add(idOf(tab));
    }
    const groups = [...new Set(tabs.map((t) => t.group).filter(Boolean))].map((g) => ({
      id: g.id,
      name: g.label,
      color: g.color,
      collapsed: g.collapsed,
    }));
    store.set(key, { tabs: tabs.map(tabState), groups });
  }
  function changed() {
    timer ||= win.setTimeout(collect, COLLECT_MS);
  }

  // A folder (tab group) with this id is open in another element of this window, or in another window.
  const groupOpen = (id, except = null) =>
    gBrowser.tabGroups.some((g) => g.id === id && g !== except) || allTabs(key).some((t) => t.group === id);

  // Tabs that Firefox restored a second time close. `isNew(tab)`: only these tabs can close.
  // Firefox does not save the keeper tab of a folder (arc-folders.uc.js makes a new one), so a keeper is
  // a double when its folder is open and no other tab stays in this copy (a folder needs its keeper).
  // Other tabs of a double folder go to the folder that is open in this window.
  function removeDoubles(isNew) {
    const fresh = openTabs().filter(isNew);
    const others = new Set([
      ...allTabs(key).map((t) => t.id),
      ...openTabs()
        .filter((t) => !isNew(t))
        .map(idOf),
    ]);
    others.delete("");
    const doubleGroup = (t) => t.group && t.group.tabs.every(isNew) && groupOpen(t.group.id, t.group);
    const openHere = (group) => gBrowser.tabGroups.find((g) => g.id === group.id && g !== group);
    const staysEmpty = (group) =>
      !!openHere(group) || group.tabs.every((t) => t.closing || isKeeper(t) || others.has(idOf(t)));
    const doubles = fresh.filter((t) =>
      isKeeper(t) ? doubleGroup(t) && staysEmpty(t.group) : others.has(idOf(t))
    );
    for (const tab of fresh) {
      if (!doubles.includes(tab) && doubleGroup(tab)) {
        openHere(tab.group)?.addTabs([tab]);
      }
    }
    for (const tab of doubles) {
      gBrowser.removeTab(tab, { animate: false, skipPermitUnload: true, skipSessionStore: true });
    }
    return doubles.length;
  }

  // The same pin: section, folder, space, container and pinned URL. Two windows can have the same pin with
  // different ids (both windows restored before this script ran, or a session saved before the ids).
  const signature = (state) =>
    JSON.stringify([
      !!state.pinned,
      state.groupId ?? "",
      state.pinned ? "" : (state.extData?.arcSpace ?? ""),
      state.userContextId || 0,
      state.extData?.arcEssentialUrl || state.entries?.[0]?.url || "",
    ]);

  // Give the id to a tab with this signature and no id yet.
  function claimIn(tabs, wanted, id) {
    const tab = tabs.find((t) => !idOf(t) && signature(tabState(t)) === wanted);
    if (tab) {
      SessionStore.setCustomTabValue(tab, ID_KEY, id);
    }
    return !!tab;
  }
  const isStartingKept = (tab) =>
    tab.pinned || !!tab.group || SessionStore.getCustomTabValue(tab, PIN_KEY) === "1";
  const claimStarting = (wanted, id) => claimIn(startingTabs().filter(isStartingKept), wanted, id);

  const tried = new Set();
  // Saved ids that this window has as another tab with the same signature. The other windows read them too:
  // a window that starts at the same time must not restore these pins again.
  const merged = new Set();
  function reconcile() {
    const orphans = store.orphans();
    const saved = [...orphans, key].map((k) => store.get(k)).filter(Boolean);
    const open = new Set(allTabs().map((t) => t.id));
    const here = openTabs()
      .filter(isKept)
      .map((tab) => ({ id: idOf(tab), tab, signature: signature(tabState(tab)) }));
    const missing = [];
    for (const entry of saved) {
      const idIn = (state) => state.extData?.[ID_KEY];
      const ids = new Set(entry.tabs.map(idIn));
      // Each entry compares with all tabs of this window. So a pin that is two times in one window stays
      // two times, and a pin that is in two windows comes one time.
      const free = here.filter((t) => !t.id || !ids.has(t.id));
      for (const state of entry.tabs) {
        const id = idIn(state);
        if (!id || open.has(id) || tried.has(id) || merged.has(id)) {
          continue;
        }
        const at = free.findIndex((t) => t.signature === signature(state));
        if (at < 0 && store.merged().has(id)) {
          continue;
        }
        if (at < 0 && (store.claim(key, signature(state), id) || claimStarting(signature(state), id))) {
          open.add(id);
          continue;
        }
        if (at < 0) {
          missing.push(state);
          open.add(id);
          here.push({ id, tab: null, signature: signature(state) });
          continue;
        }
        const [same] = free.splice(at, 1);
        if (same.id) {
          merged.add(id);
        } else {
          SessionStore.setCustomTabValue(same.tab, ID_KEY, id);
          same.id = id;
          open.add(id);
        }
      }
    }
    if (missing.length) {
      restore(missing, saved.flatMap((e) => e.groups));
    }
    ready = true;
    // A restore runs reconcile() again when it ends (SSWindowRestored).
    if (restoring) {
      return;
    }
    collect();
    // An orphan goes only when all its tabs are open in windows that run this script.
    const now = new Set([...store.merged(), ...store.tabs().map((t) => t.id)]);
    for (const orphan of orphans) {
      if (store.get(orphan)?.tabs.every((s) => now.has(s.extData?.[ID_KEY]))) {
        store.delete(orphan);
      }
    }
  }

  // "Close Double Pins…" in the space menu: pins of this window with the same signature. The selected one
  // stays, else the first one. A pin that is also in a folder is a double: the one in the folder stays.
  // Closed tabs go to "Recently Closed Tabs".
  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  function doublePins() {
    const pins = openTabs()
      .filter((t) => isKept(t) && !isKeeper(t))
      .map((tab) => ({ tab, state: tabState(tab) }))
      .filter((p) => p.state.entries.length)
      .sort((a, b) => !!b.state.groupId - !!a.state.groupId || b.tab.selected - a.tab.selected);
    const seen = new Set();
    const out = [];
    for (const { tab, state } of pins) {
      const anywhere = `any ${signature({ ...state, groupId: "" })}`;
      if (seen.has(signature(state)) || (!state.groupId && seen.has(anywhere))) {
        out.push(tab);
      }
      seen.add(signature(state)).add(anywhere);
    }
    return out;
  }
  function closeDoublePins() {
    const tabs = doublePins();
    const text = `Close ${tabs.length} double pins in all spaces? One copy of each pin stays.`;
    if (!tabs.length || !api.ask(text)) {
      return;
    }
    gBrowser.removeTabs(tabs, { animate: false });
    // A folder needs one keeper tab (arc-folders.uc.js).
    for (const group of gBrowser.tabGroups) {
      for (const keeper of group.tabs.filter((t) => !t.closing && isKeeper(t)).slice(1)) {
        gBrowser.removeTab(keeper, { animate: false, skipSessionStore: true });
      }
    }
    changed();
  }
  win.setTimeout(() => {
    const menu = win.document.getElementById("arc-space-menu");
    if (!menu) {
      return;
    }
    const item = win.document.createXULElement("menuitem");
    item.id = "arc-space-menu-double-pins";
    item.setAttribute("label", "Close Double Pins…");
    item.addEventListener("command", closeDoublePins);
    menu.append(item);
    menu.addEventListener("popupshowing", (event) => {
      if (event.target === menu) {
        item.hidden = !doublePins().length;
      }
    });
  }, 0);

  function restore(tabs, groups) {
    const used = new Set(tabs.map((t) => t.groupId).filter(Boolean));
    // A folder that is open takes its missing tabs after the restore: Firefox makes a new group for each id.
    const openGroups = new Map(gBrowser.tabGroups.map((g) => [g.id, g]));
    const back = new Map();
    for (const state of tabs) {
      tried.add(state.extData[ID_KEY]);
      if (openGroups.has(state.groupId)) {
        back.set(state.extData[ID_KEY], openGroups.get(state.groupId));
      }
    }
    const current = SessionStore.getWindowState(win).windows[0];
    const window = {
      tabs: tabs.map((t) => (back.has(t.extData[ID_KEY]) ? { ...t, groupId: undefined } : t)),
      groups: groups.filter((g, i) => used.has(g.id) && !openGroups.has(g.id) && groups.findIndex((o) => o.id === g.id) === i),
      // setWindowState replaces the closed groups of the window.
      closedGroups: current.closedGroups ?? [],
      lastClosedTabGroupId: current.lastClosedTabGroupId ?? null,
    };
    SessionStore.setWindowState(win, JSON.stringify({ windows: [window] }), false);
    for (const tab of openTabs()) {
      back.get(idOf(tab))?.addTabs([tab]);
    }
  }

  // The other scripts handle SSWindowRestored first (spaces, folders, migration), so this waits for a timeout.
  let before = null;
  let restoredTimer = 0;
  win.addEventListener("SSWindowRestoring", () => {
    win.clearTimeout(restoredTimer);
    restoring = true;
    before ??= new Set(gBrowser.tabs);
  });
  win.addEventListener("SSWindowRestored", () => {
    win.clearTimeout(restoredTimer);
    restoredTimer = win.setTimeout(() => {
      const old = before ?? new Set();
      before = null;
      restoring = false;
      if (ready) {
        removeDoubles((t) => !old.has(t));
        reconcile();
      }
    }, 0);
  });
  for (const type of ["TabClose", "TabMove", "TabPinned", "TabUnpinned", "TabGrouped", "TabUngrouped"]) {
    container.addEventListener(type, changed);
  }
  for (const type of ["TabGroupUpdate", "TabGroupCollapse", "TabGroupExpand", "SSTabRestored"]) {
    container.addEventListener(type, changed);
  }
  container.addEventListener("TabAttrModified", (event) => {
    if (isKept(event.target)) {
      changed();
    }
  });

  store.open(key, {
    tabs: () => openTabs().map(tabInfo),
    merged: () => [...merged],
    claim: (wanted, id) => claimIn(openTabs().filter(isKept), wanted, id),
  });
  win.addEventListener(
    "unload",
    () => {
      try {
        if (timer) {
          collect();
        }
      } catch (e) {
        // Firefox does not track the window any more. The last saved entry stays.
        win.console.error("arc pin restore: last save", e);
      }
      store.close(key);
    },
    { once: true }
  );

  Promise.all([store.ready, SessionStore.promiseAllWindowsRestored])
    // The other scripts set up their tabs in a timeout (migration, folder keepers).
    .then(() => new Promise((resolve) => win.setTimeout(resolve, 0)))
    .then(() => {
      if (!win.closed) {
        removeDoubles(() => true);
        reconcile();
      }
    })
    .catch((e) => win.console.error("arc pin restore:", e));

  const api = {
    key,
    changed,
    collect,
    reconcile,
    groupOpen,
    store,
    idOf,
    doublePins,
    // Tests replace this.
    ask: (text) => Services.prompt.confirm(win, "Close Double Pins", text),
  };
  win.arcPinRestore = api;
})(this);
