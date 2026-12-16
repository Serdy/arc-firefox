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
  // A popup of a page (window.open with a size) must not take the pins. Its root has no "chromehidden" attribute.
  if (!win.toolbar.visible) {
    return;
  }
  const { PrivateBrowsingUtils } = ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs");
  if (PrivateBrowsingUtils.isWindowPrivate(win)) {
    return;
  }
  const { ArcPinStore: store, ID_KEY, newId, trim } = ChromeUtils.importESModule("resource://arc-firefox/arc-pin-store.sys.mjs");
  const { E10SUtils } = ChromeUtils.importESModule("resource://gre/modules/E10SUtils.sys.mjs");

  const KEEPER_KEY = "arcFolderKeeper";
  const COLLECT_MS = 300;
  const key = newId();
  const container = gBrowser.tabContainer;

  const idOf = (tab) => SessionStore.getCustomTabValue(tab, ID_KEY) || "";
  const openTabs = () => gBrowser.tabs.filter((t) => !t.closing);
  const isKept = (tab) => !tab.closing && (tab.pinned || !!win.arcSpacePins?.isPinned(tab));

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
    const used = new Set(store.tabs(key).map((t) => t.id));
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
    gBrowser.tabGroups.some((g) => g.id === id && g !== except) || store.tabs(key).some((t) => t.group === id);

  // Tabs that Firefox restored a second time close. `isNew(tab)`: only these tabs can close.
  // Firefox does not save the keeper tab of a folder (arc-folders.uc.js makes a new one), so a keeper is
  // a double when its folder is open. Other tabs of a double folder go to the folder that is open.
  function removeDoubles(isNew) {
    const fresh = openTabs().filter(isNew);
    const others = new Set([
      ...store.tabs(key).map((t) => t.id),
      ...openTabs()
        .filter((t) => !isNew(t))
        .map(idOf),
    ]);
    others.delete("");
    const isKeeper = (t) => SessionStore.getCustomTabValue(t, KEEPER_KEY) === "1";
    const doubleGroup = (t) => t.group && t.group.tabs.every(isNew) && groupOpen(t.group.id, t.group);
    const doubles = fresh.filter((t) => (isKeeper(t) ? doubleGroup(t) : others.has(idOf(t))));
    for (const tab of fresh) {
      if (!doubles.includes(tab) && doubleGroup(tab)) {
        gBrowser.tabGroups.find((g) => g.id === tab.group.id && g !== tab.group)?.addTabs([tab]);
      }
    }
    for (const tab of doubles) {
      gBrowser.removeTab(tab, { animate: false, skipPermitUnload: true, skipSessionStore: true });
    }
    return doubles.length;
  }

  // A session that Firefox saved before the tabs got their ids: find the tab by its place and URL.
  const signature = (state) =>
    JSON.stringify([
      !!state.pinned,
      state.groupId ?? "",
      state.extData?.arcSpace ?? "",
      state.userContextId || 0,
      state.extData?.arcEssentialUrl || state.entries?.[0]?.url || "",
    ]);

  const tried = new Set();
  function reconcile() {
    const orphans = store.orphans();
    const saved = [...orphans, key].map((k) => store.get(k)).filter(Boolean);
    const open = new Set(store.tabs().map((t) => t.id));
    const noId = openTabs().filter((t) => isKept(t) && !idOf(t));
    const missing = [];
    for (const state of saved.flatMap((e) => e.tabs)) {
      const id = state.extData?.[ID_KEY];
      if (!id || open.has(id) || tried.has(id)) {
        continue;
      }
      const at = noId.findIndex((t) => signature(tabState(t)) === signature(state));
      if (at >= 0) {
        SessionStore.setCustomTabValue(noId.splice(at, 1)[0], ID_KEY, id);
      } else {
        missing.push(state);
      }
      open.add(id);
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
    // An orphan goes only when all its tabs are open.
    const now = new Set(store.tabs().map((t) => t.id));
    for (const orphan of orphans) {
      if (store.get(orphan)?.tabs.every((s) => now.has(s.extData?.[ID_KEY]))) {
        store.delete(orphan);
      }
    }
  }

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

  store.open(key, { tabs: () => openTabs().map((tab) => ({ id: idOf(tab), group: tab.group?.id ?? null })) });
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

  win.arcPinRestore = { key, changed, collect, reconcile, groupOpen, store, idOf };
})(this);
