// arc-firefox: Folders and Live Folders, like Arc. Style: arc-folders.uc.css. Decision: docs/decisions/0006-folders.md.
// Loaded into each browser window by autoconfig/config.js. The network part is in arc-live-folders.sys.mjs.
//
// - A folder is a Firefox tab group. Firefox does the collapse, the drag into and out of the folder,
//   and session restore. arc-spaces.uc.js hides the groups of other spaces.
// - Each folder has one hidden "keeper" tab (SessionStore value arcFolderKeeper). Firefox removes a group
//   without tabs; the keeper keeps an empty folder (Arc has empty folders).
// - Folder data that Firefox does not keep (icon, live folder settings) is in the pref arc.folders,
//   by group id. Firefox keeps the group id through session restore and a move to another window.
// - UI: a folder menu on right-click of the folder row, "Move to Folder" in the tab context menu,
//   "New Folder…" and "New Live Folder" in the space menu.
// - Live folder "GitHub Pull Requests": the tabs follow the open pull requests on github.com.
//   A refresh adds new ones and removes closed ones. It uses the user's github.com session, no token.
// - Subfolders: Firefox tab groups do not nest. A subfolder is a tab group of its own with a parent id in
//   arc.folders. arrange() keeps it right after its parent. A collapsed folder collapses its subfolders
//   and hides their rows ([arc-folder-hidden]). CSS indents the rows by depth (--arc-folder-depth).
"use strict";
(function arcFolders(win) {
  const { document, gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcFolders) {
    return;
  }
  if ((document.documentElement.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const Live = ChromeUtils.importESModule("resource://arc-firefox/arc-live-folders.sys.mjs");
  const META_PREF = "arc.folders";
  const KEEPER_KEY = "arcFolderKeeper";
  const SPACE_KEY = "arcSpace";
  const ITEM_KEY = "arcLiveItem";
  const DEFAULT_NAME = "New Folder";
  const LIVE_GITHUB = "github-pulls";
  const LIVE_NAME = "Pull Requests";
  const INTERVALS = [5, 15, 30, 60];
  const DEFAULT_INTERVAL = 15;
  const TICK_MS = 60 * 1000;
  const XHTML = "http://www.w3.org/1999/xhtml";
  const container = gBrowser.tabContainer;
  const spaces = () => win.arcSpaces;

  // Folder data by group id.
  function readMeta() {
    try {
      const meta = JSON.parse(Services.prefs.getStringPref(META_PREF, "{}"));
      return meta && typeof meta === "object" && !Array.isArray(meta) ? meta : {};
    } catch {
      return {};
    }
  }
  const metaOf = (id) => readMeta()[id] ?? {};
  function setMeta(id, changes) {
    const all = readMeta();
    const next = { ...(all[id] ?? {}), ...changes };
    for (const [key, value] of Object.entries(next)) {
      if (value === null || value === undefined) {
        delete next[key];
      }
    }
    all[id] = next;
    Services.prefs.setStringPref(META_PREF, JSON.stringify(all));
  }
  function dropMeta(id) {
    const all = readMeta();
    if (id in all) {
      delete all[id];
      Services.prefs.setStringPref(META_PREF, JSON.stringify(all));
    }
  }

  const groups = () => container.allGroups ?? [];
  const getGroup = (id) => groups().find((g) => g.id === id) ?? null;
  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  const realTabs = (group) => group.tabs.filter((t) => !t.closing && !isKeeper(t));
  const activeSpace = () => spaces()?.active() ?? null;
  function groupSpace(group) {
    return spaces()?.groupSpace(group) ?? null;
  }
  const foldersIn = (spaceId) => groups().filter((g) => groupSpace(g) === spaceId);

  // Subfolders. The parent must exist and be in the same space, else the folder is a top-level folder.
  function parentOf(group) {
    const id = metaOf(group.id).parent;
    const parent = id ? getGroup(id) : null;
    return parent && parent !== group && groupSpace(parent) === groupSpace(group) ? parent : null;
  }
  function ancestors(group) {
    const out = [];
    const seen = new Set([group]);
    for (let p = parentOf(group); p && !seen.has(p); p = parentOf(p)) {
      out.push(p);
      seen.add(p);
    }
    return out;
  }
  const childrenOf = (group) => groups().filter((g) => g !== group && parentOf(g) === group);
  function descendants(group, seen = new Set([group])) {
    const out = [];
    for (const child of childrenOf(group)) {
      if (!seen.has(child)) {
        seen.add(child);
        out.push(child, ...descendants(child, seen));
      }
    }
    return out;
  }

  // Put each subfolder right after its parent (after the subfolders before it). Firefox keeps this order
  // through session restore. A user drag of a folder starts arrange() again (TabGroupMoved).
  let arranging = false;
  function arrange() {
    if (arranging) {
      return;
    }
    arranging = true;
    try {
      const seen = new Set();
      const place = (group, after) => {
        if (seen.has(group)) {
          return after;
        }
        seen.add(group);
        if (after && group.previousElementSibling !== after) {
          gBrowser.moveTabAfter(group, after);
        }
        let last = group;
        for (const child of childrenOf(group)) {
          last = place(child, last);
        }
        return last;
      };
      for (const root of groups().filter((g) => !parentOf(g))) {
        place(root, null);
      }
    } finally {
      arranging = false;
    }
  }

  // A folder in a collapsed folder is collapsed too. "reopen" remembers that it was open.
  function hideInCollapsed(group) {
    if (!group.collapsed && ancestors(group).some((a) => a.collapsed)) {
      setMeta(group.id, { reopen: true });
      group.collapsed = true;
    }
  }

  // parent: a folder, or null for a top-level folder. Returns false for a parent in another space or in the subtree.
  function setParent(group, parent) {
    if (parent && (parent === group || groupSpace(parent) !== groupSpace(group) || descendants(group).includes(parent))) {
      return false;
    }
    setMeta(group.id, { parent: parent?.id ?? null, reopen: null });
    arrange();
    hideInCollapsed(group);
    descendants(group).forEach(hideInCollapsed);
    renderAll();
    return true;
  }

  // The subfolders of a folder that goes move up one level.
  function liftChildren(group) {
    const up = parentOf(group)?.id ?? null;
    for (const child of childrenOf(group)) {
      setMeta(child.id, { parent: up });
    }
  }

  function makeKeeper(spaceId) {
    const keeper = gBrowser.addTrustedTab("about:blank", {
      createLazyBrowser: true,
      inBackground: true,
      skipAnimation: true,
    });
    SessionStore.setCustomTabValue(keeper, KEEPER_KEY, "1");
    if (spaceId) {
      SessionStore.setCustomTabValue(keeper, SPACE_KEY, spaceId);
    }
    gBrowser.hideTab(keeper);
    return keeper;
  }

  function ensureKeeper(group) {
    if (!group.isConnected || group.tabs.some((t) => !t.closing && isKeeper(t))) {
      return;
    }
    const first = realTabs(group)[0];
    const spaceId = first ? spaces()?.spaceOf(first) : activeSpace();
    gBrowser.moveTabToExistingGroup(makeKeeper(spaceId), group);
  }

  // Create a folder in a space. tabs: tabs to move into it (the folder goes where the first tab is).
  // parent: a folder of the same space; the new folder is its subfolder.
  function createFolder({ space = activeSpace(), name = DEFAULT_NAME, icon = null, tabs = [], live = null, collapsed = false, parent = null } = {}) {
    let spaceId = spaces()?.spaces().some((s) => s.id === space) ? space : activeSpace();
    if (parent?.isConnected) {
      spaceId = groupSpace(parent);
    }
    const members = tabs.filter((t) => t && !t.pinned && !t.closing);
    for (const tab of members) {
      if (tab.group) {
        gBrowser.ungroupTab(tab);
      }
      SessionStore.setCustomTabValue(tab, SPACE_KEY, spaceId);
    }
    const keeper = makeKeeper(spaceId);
    const group = gBrowser.addTabGroup([...members, keeper], {
      label: name.trim() || DEFAULT_NAME,
      color: "gray",
      insertBefore: members[0] ?? null,
    });
    setMeta(group.id, { icon: icon || null, live, parent: parent?.isConnected ? parent.id : null });
    group.collapsed = collapsed;
    spaces()?.refresh();
    if (parent?.isConnected) {
      arrange();
      hideInCollapsed(group);
    }
    renderAll();
    return group;
  }

  function renameFolder(group, name) {
    if (name?.trim()) {
      group.label = name.trim();
    }
  }

  function setIcon(group, icon) {
    const text = (icon ?? "").trim();
    const first = text ? [...new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text)][0].segment : null;
    setMeta(group.id, { icon: first });
    render(group);
  }

  // A folder moves to another space with all its tabs.
  function moveFolderToSpace(group, spaceId) {
    if (!spaces()?.spaces().some((s) => s.id === spaceId)) {
      return;
    }
    // The subfolders go too. The folder leaves its parent.
    const moving = [group, ...descendants(group)];
    const selectedInside = moving.some((g) => g.tabs.includes(gBrowser.selectedTab));
    setMeta(group.id, { parent: null });
    for (const g of moving) {
      for (const tab of g.tabs) {
        SessionStore.setCustomTabValue(tab, SPACE_KEY, spaceId);
      }
    }
    if (selectedInside) {
      spaces().switchTo(spaceId);
    }
    spaces().refresh();
    arrange();
    renderAll();
  }

  function moveTabToFolder(tab, group) {
    if (!tab || tab.pinned || !group || tab.group === group) {
      return;
    }
    gBrowser.moveTabToExistingGroup(tab, group);
  }

  function removeFromFolder(tab) {
    if (tab?.group) {
      gBrowser.ungroupTab(tab);
    }
  }

  // "Remove Folder": the tabs stay, the folder goes. Its subfolders move up one level.
  function ungroupFolder(group) {
    liftChildren(group);
    const keepers = group.tabs.filter(isKeeper);
    for (const tab of realTabs(group).reverse()) {
      gBrowser.ungroupTab(tab);
    }
    gBrowser.removeTabs(keepers, { animate: false, skipSessionStore: true });
  }

  // subfolders: true closes the subfolders and their tabs too; false moves them up one level.
  async function deleteFolder(group, subfolders = false) {
    if (subfolders) {
      for (const child of descendants(group).reverse()) {
        await gBrowser.removeTabGroup(child, { animate: false });
      }
    } else {
      liftChildren(group);
    }
    await gBrowser.removeTabGroup(group, { animate: false });
    arrange();
    renderAll();
  }

  // The folder row: icon before the name, a warning button for a live folder that needs attention.
  function render(group) {
    if (!group?.isConnected) {
      return;
    }
    const meta = metaOf(group.id);
    const highlight = group.querySelector(".tab-group-label-hover-highlight");
    const label = group.labelElement;
    if (!highlight || !label) {
      return;
    }
    let icon = highlight.querySelector(".arc-folder-icon");
    if (!icon) {
      icon = document.createXULElement("label");
      icon.className = "arc-folder-icon";
      highlight.insertBefore(icon, label);
    }
    let warn = highlight.querySelector(".arc-folder-warning");
    if (!warn) {
      warn = document.createXULElement("image");
      warn.className = "arc-folder-warning";
      warn.setAttribute("role", "button");
      // The click must not collapse the folder.
      warn.addEventListener("mousedown", (e) => e.stopPropagation());
      warn.addEventListener("click", (e) => {
        e.stopPropagation();
        onWarningClick(group);
      });
      label.after(warn);
    }
    group.setAttribute("arc-folder", "");
    group.style.setProperty("--arc-folder-depth", String(ancestors(group).length));
    group.toggleAttribute("arc-folder-hidden", ancestors(group).some((a) => a.collapsed));
    group.toggleAttribute("arc-folder-empty", !realTabs(group).length);
    icon.textContent = meta.icon ?? "";
    group.toggleAttribute("arc-folder-emoji", !!meta.icon);
    group.setAttribute("arc-live", meta.live?.provider ?? "");
    const status = meta.live?.status ?? "";
    group.setAttribute("arc-live-status", status);
    warn.hidden = !meta.live || !["logged-out", "error", "no-filter"].includes(status);
    warn.setAttribute(
      "tooltiptext",
      status === "logged-out"
        ? "Not logged in to GitHub. Click to log in."
        : status === "no-filter"
          ? "No filter is on. Right-click the folder to choose one."
          : `Refresh failed: ${meta.live?.message ?? ""}. Click to try again.`
    );
  }
  const renderAll = () => groups().forEach(render);

  function onWarningClick(group) {
    const status = metaOf(group.id).live?.status;
    if (status === "logged-out") {
      openLogin();
    } else if (status === "error") {
      refresh(group.id);
    } else {
      openFolderMenu(group, group.labelElement);
    }
  }

  function openLogin() {
    const tab = gBrowser.addTrustedTab(Live.loginUrl(), {
      inBackground: false,
      // The login must be in the container of this space: live folders read GitHub with it. No space rules.
      arcSkipRoute: true,
    });
    gBrowser.selectedTab = tab;
    return tab;
  }

  // Live folders.
  function makeLive(group, provider = LIVE_GITHUB) {
    const live = {
      provider,
      options: { ...Live.DEFAULT_PULL_OPTIONS },
      interval: DEFAULT_INTERVAL,
      lastFetched: 0,
      status: "",
      dismissed: [],
    };
    setMeta(group.id, { live });
    // Pull request tabs that are already in the folder become items: a refresh removes them when they close.
    for (const tab of realTabs(group)) {
      const pull = Live.pullFromUrl(tab.linkedBrowser?.currentURI?.spec ?? "");
      if (pull) {
        SessionStore.setCustomTabValue(tab, ITEM_KEY, pull.id);
      }
    }
    render(group);
    refresh(group.id);
    return group;
  }

  function createLiveFolder({ space = activeSpace(), provider = LIVE_GITHUB } = {}) {
    const group = createFolder({ space, name: LIVE_NAME });
    return makeLive(group, provider);
  }

  function setLive(group, changes) {
    const live = metaOf(group.id).live;
    if (live) {
      setMeta(group.id, { live: { ...live, ...changes } });
    }
  }

  // Tabs that this script removes. Their close is not a user dismissal.
  const removing = new WeakSet();
  const inFlight = new Map();

  function refresh(groupId) {
    if (!inFlight.has(groupId)) {
      inFlight.set(
        groupId,
        doRefresh(groupId).finally(() => inFlight.delete(groupId))
      );
    }
    return inFlight.get(groupId);
  }

  async function doRefresh(groupId) {
    const live = metaOf(groupId).live;
    if (!getGroup(groupId) || live?.provider !== LIVE_GITHUB) {
      return null;
    }
    getGroup(groupId)?.setAttribute("arc-live-busy", "");
    // The GitHub session of the folder's space container (arc-space-containers.uc.js).
    const userContextId = win.arcSpaceContainers?.containerOf(groupSpace(getGroup(groupId))) ?? 0;
    const result = await Live.fetchPulls(live.options, new win.DOMParser(), { userContextId });
    const group = getGroup(groupId);
    if (!group) {
      return result;
    }
    group.removeAttribute("arc-live-busy");
    const changes = { lastFetched: Date.now(), status: result.status, message: result.message ?? null };
    if (result.status === "ok") {
      Object.assign(changes, syncItems(group, result.items, metaOf(groupId).live));
    }
    setLive(group, changes);
    render(group);
    return result;
  }

  // Close the tabs of closed pull requests, open the new ones. The selected tab stays until the next refresh.
  function syncItems(group, items, live) {
    const wanted = new Map(items.map((item) => [item.id, item]));
    const dismissed = new Set((live.dismissed ?? []).filter((id) => wanted.has(id)));
    const present = new Set();
    const stale = [];
    for (const tab of realTabs(group)) {
      const id = SessionStore.getCustomTabValue(tab, ITEM_KEY);
      if (!id) {
        continue;
      }
      if (wanted.has(id)) {
        present.add(id);
      } else if (!tab.selected) {
        stale.push(tab);
      }
    }
    for (const tab of stale) {
      removing.add(tab);
    }
    if (stale.length) {
      gBrowser.removeTabs(stale, { animate: false, skipSessionStore: true });
    }
    const spaceId = groupSpace(group);
    let added = 0;
    for (const item of items) {
      if (present.has(item.id) || dismissed.has(item.id)) {
        continue;
      }
      const tab = gBrowser.addTrustedTab(item.url, {
        createLazyBrowser: true,
        inBackground: true,
        skipAnimation: true,
        lazyTabTitle: item.title,
        // The container of the folder's space (arc-space-containers.uc.js), also when the space is not active.
        arcSpace: spaceId,
      });
      SessionStore.setCustomTabValue(tab, ITEM_KEY, item.id);
      if (spaceId) {
        SessionStore.setCustomTabValue(tab, SPACE_KEY, spaceId);
      }
      moveTabToFolder(tab, group);
      added++;
    }
    spaces()?.refresh();
    return { dismissed: [...dismissed], added, removed: stale.length };
  }

  function dismiss(tab, group) {
    const id = SessionStore.getCustomTabValue(tab, ITEM_KEY);
    const live = group ? metaOf(group.id).live : null;
    if (!id || !live || removing.has(tab)) {
      return;
    }
    if (!live.dismissed?.includes(id)) {
      setLive(group, { dismissed: [...(live.dismissed ?? []), id] });
    }
  }

  // Refresh the live folders of this window when they are due.
  function tick(now = Date.now()) {
    const due = [];
    for (const group of groups()) {
      const live = metaOf(group.id).live;
      if (live && now - (live.lastFetched || 0) >= (live.interval || DEFAULT_INTERVAL) * 60000) {
        due.push(refresh(group.id));
      }
    }
    return Promise.all(due);
  }
  const timer = win.setInterval(() => tick(), TICK_MS);
  win.addEventListener("unload", () => win.clearInterval(timer), { once: true });

  // The folder menu (right-click on the folder row).
  const menu = document.createXULElement("menupopup");
  menu.id = "arc-folder-menu";
  let menuGroup = null;
  const item = (id, label, onCommand, attrs = {}) => {
    const el = document.createXULElement("menuitem");
    el.id = id;
    el.setAttribute("label", label);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, v);
    }
    el.addEventListener("command", onCommand);
    return el;
  };
  const submenu = (id, label) => {
    const m = document.createXULElement("menu");
    m.id = id;
    m.setAttribute("label", label);
    const popup = document.createXULElement("menupopup");
    m.append(popup);
    return [m, popup];
  };
  const sep = (cls) => {
    const s = document.createXULElement("menuseparator");
    if (cls) {
      s.className = cls;
    }
    return s;
  };

  const collapseItem = item("arc-folder-menu-collapse", "Collapse", () => {
    menuGroup.collapsed = !menuGroup.collapsed;
  });
  const [showMenu, showPopup] = submenu("arc-folder-menu-show", "Show");
  for (const filter of Live.PULL_FILTERS) {
    const el = item(`arc-folder-menu-show-${filter.key}`, filter.label, () => {
      const live = metaOf(menuGroup.id).live;
      setLive(menuGroup, { options: { ...live.options, [filter.key]: !live.options?.[filter.key] } });
      refresh(menuGroup.id);
    }, { type: "checkbox" });
    el.dataset.key = filter.key;
    showPopup.append(el);
  }
  const [intervalMenu, intervalPopup] = submenu("arc-folder-menu-interval", "Refresh Every");
  for (const minutes of INTERVALS) {
    const el = item(`arc-folder-menu-interval-${minutes}`, `${minutes} Minutes`, () => {
      setLive(menuGroup, { interval: minutes });
    }, { type: "radio", name: "arc-folder-interval" });
    el.dataset.minutes = String(minutes);
    intervalPopup.append(el);
  }
  const liveItems = [
    item("arc-folder-menu-refresh", "Refresh Now", () => refresh(menuGroup.id)),
    item("arc-folder-menu-login", "Log in to GitHub", () => openLogin()),
    showMenu,
    intervalMenu,
  ];
  const [makeLiveMenu, makeLivePopup] = submenu("arc-folder-menu-make-live", "Make Live Folder");
  makeLivePopup.append(item("arc-folder-menu-make-live-github", "GitHub Pull Requests", () => makeLive(menuGroup)));
  const [moveSpaceMenu, moveSpacePopup] = submenu("arc-folder-menu-move-space", "Move Folder to Space");
  const [moveFolderMenu, moveFolderPopup] = submenu("arc-folder-menu-move-folder", "Move Folder to Folder");
  menu.append(
    item("arc-folder-menu-rename", "Rename…", () => {
      const name = api.prompt("Rename Folder", "Folder name:", menuGroup.label);
      if (name !== null) {
        renameFolder(menuGroup, name);
      }
    }),
    item("arc-folder-menu-icon", "Change Icon…", () => {
      const icon = api.prompt("Folder Icon", "Type or paste an emoji. Leave empty for the folder icon.", metaOf(menuGroup.id).icon ?? "");
      if (icon !== null) {
        setIcon(menuGroup, icon);
      }
    }),
    collapseItem,
    item("arc-folder-menu-new-subfolder", "New Subfolder…", () => {
      const name = api.prompt("New Subfolder", "Folder name:", DEFAULT_NAME);
      if (name !== null) {
        menuGroup.collapsed = false;
        createFolder({ name, parent: menuGroup });
      }
    }),
    sep("arc-folder-menu-live"),
    ...liveItems,
    makeLiveMenu,
    sep(),
    moveFolderMenu,
    moveSpaceMenu,
    sep(),
    item("arc-folder-menu-ungroup", "Remove Folder (Keep Tabs)", () => ungroupFolder(menuGroup)),
    item("arc-folder-menu-delete", "Delete Folder and Tabs…", () => {
      const group = menuGroup;
      const count = realTabs(group).length;
      const tabs = count === 1 ? "1 tab" : `${count} tabs`;
      const subs = descendants(group).length;
      if (subs) {
        const choice = api.askSubfolders(
          "Delete Folder",
          `The folder "${group.label}" has ${subs === 1 ? "1 subfolder" : `${subs} subfolders`}.\n\n` +
            `"Delete All" closes the folder, its subfolders and all their tabs.\n` +
            `"Keep Subfolders" closes the folder and its ${tabs}. The subfolders move up one level.`
        );
        if (choice) {
          deleteFolder(group, choice === "delete");
        }
      } else if (!count || api.confirm("Delete Folder", `Close the folder "${group.label}" and its ${tabs}?`)) {
        deleteFolder(group);
      }
    })
  );
  document.getElementById("mainPopupSet").append(menu);

  menu.addEventListener("popupshowing", (event) => {
    if (event.target !== menu) {
      return;
    }
    if (!menuGroup?.isConnected) {
      event.preventDefault();
      return;
    }
    const meta = metaOf(menuGroup.id);
    const live = meta.live;
    collapseItem.setAttribute("label", menuGroup.collapsed ? "Expand" : "Collapse");
    for (const el of liveItems) {
      el.hidden = !live;
    }
    document.getElementById("arc-folder-menu-login").hidden = live?.status !== "logged-out";
    makeLiveMenu.hidden = !!live;
    for (const el of showPopup.children) {
      el.setAttribute("checked", String(!!live?.options?.[el.dataset.key]));
    }
    for (const el of intervalPopup.children) {
      el.setAttribute("checked", String(Number(el.dataset.minutes) === (live?.interval ?? DEFAULT_INTERVAL)));
    }
    const current = groupSpace(menuGroup);
    moveSpacePopup.replaceChildren(
      ...(spaces()?.spaces() ?? []).map((space) => {
        const el = item(`arc-folder-menu-move-space-${space.id}`, `${space.icon}  ${space.name}`, () =>
          moveFolderToSpace(menuGroup, space.id)
        );
        el.disabled = space.id === current;
        return el;
      })
    );
    moveSpaceMenu.hidden = (spaces()?.spaces().length ?? 0) < 2;
    const group = menuGroup;
    const parent = parentOf(group);
    const blocked = new Set([group, ...descendants(group)]);
    const targets = foldersIn(current).filter((g) => !blocked.has(g));
    const top = item("arc-folder-menu-move-folder-top", "Top Level", () => setParent(group, null));
    top.disabled = !parent;
    moveFolderPopup.replaceChildren(
      top,
      ...(targets.length ? [sep()] : []),
      ...targets.map((target) => {
        const el = item(`arc-folder-menu-move-folder-${target.id}`, treeLabel(target), () => setParent(group, target));
        el.dataset.groupId = target.id;
        el.disabled = target === parent;
        return el;
      })
    );
    moveFolderMenu.hidden = !parent && !targets.length;
  });

  // A menu label that shows the depth of a folder.
  const treeLabel = (group) => "\u2003".repeat(ancestors(group).length) + (group.label || DEFAULT_NAME);

  function openFolderMenu(group, anchor, event = null) {
    menuGroup = group;
    if (event && (event.screenX || event.screenY)) {
      menu.openPopupAtScreen(event.screenX, event.screenY, true, event);
    } else {
      menu.openPopup(anchor ?? group.labelElement, "after_start", 0, 0, false, false);
    }
  }

  // Right-click on a folder row opens our menu, not the Firefox group editor.
  // Capture on the tab container runs before the listener of the label.
  container.addEventListener(
    "contextmenu",
    (event) => {
      const group = event.target.closest?.("tab-group");
      if (!group || !event.target.closest(".tab-group-label-container")) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      openFolderMenu(group, group.labelElement, event);
    },
    true
  );

  // "Move to Folder" in the tab context menu.
  const tabMenu = document.getElementById("tabContextMenu");
  const [moveMenu, movePopup] = submenu("arc-move-to-folder", "Move to Folder");
  (document.getElementById("arc-move-to-space") ?? tabMenu?.querySelector("#context_moveTabOptions"))?.after(moveMenu);
  if (tabMenu && !moveMenu.parentNode) {
    tabMenu.prepend(moveMenu);
  }
  const contextTabs = () => {
    const tab = win.TabContextMenu?.contextTab;
    return tab?.multiselected ? gBrowser.selectedTabs : [tab].filter(Boolean);
  };
  tabMenu?.addEventListener("popupshowing", (event) => {
    if (event.target !== tabMenu) {
      return;
    }
    // arc-spaces.uc.js adds "Move to Space" after this script runs. Keep this menu after it.
    document.getElementById("arc-move-to-space")?.after(moveMenu);
    const tab = win.TabContextMenu?.contextTab;
    moveMenu.hidden = !tab || tab.pinned;
    if (moveMenu.hidden) {
      return;
    }
    const spaceId = spaces()?.spaceOf(tab) ?? activeSpace();
    const entries = foldersIn(spaceId).map((group) => {
      const el = item(`arc-move-to-folder-${group.id}`, treeLabel(group), () => {
        for (const t of contextTabs()) {
          moveTabToFolder(t, group);
        }
      });
      el.dataset.groupId = group.id;
      el.disabled = tab.group === group;
      return el;
    });
    movePopup.replaceChildren(
      ...entries,
      ...(entries.length ? [sep()] : []),
      item("arc-move-to-folder-new", "New Folder…", () => {
        const name = api.prompt("New Folder", "Folder name:", DEFAULT_NAME);
        if (name !== null) {
          createFolder({ space: spaceId, name, tabs: contextTabs() });
        }
      }),
      Object.assign(
        item("arc-move-to-folder-remove", "Remove from Folder", () => contextTabs().forEach(removeFromFolder)),
        { hidden: !tab.group }
      )
    );
  });

  // "New Folder…" and "New Live Folder" in the space menu. arc-spaces.uc.js runs after this file.
  win.setTimeout(() => {
    const spaceMenu = document.getElementById("arc-space-menu");
    const before = document.getElementById("arc-space-menu-delete")?.previousElementSibling;
    if (!spaceMenu) {
      return;
    }
    const spaceOfMenu = () => spaces()?.menuSpace() ?? activeSpace();
    const [liveMenu, livePopup] = submenu("arc-space-menu-new-live", "New Live Folder");
    livePopup.append(
      item("arc-space-menu-new-live-github", "GitHub Pull Requests", () => createLiveFolder({ space: spaceOfMenu() }))
    );
    const nodes = [
      sep(),
      item("arc-space-menu-new-folder", "New Folder…", () => {
        const name = api.prompt("New Folder", "Folder name:", DEFAULT_NAME);
        if (name !== null) {
          const space = spaceOfMenu();
          spaces()?.switchTo(space);
          createFolder({ space, name });
        }
      }),
      liveMenu,
    ];
    if (before) {
      before.before(...nodes);
    } else {
      spaceMenu.append(...nodes);
    }
  }, 0);

  // Group and tab events.
  let restoring = false;
  win.addEventListener("SSWindowRestoring", () => {
    restoring = true;
  });
  win.addEventListener("SSWindowRestored", () => {
    restoring = false;
    groups().forEach(ensureKeeper);
    arrange();
    renderAll();
    win.setTimeout(() => tick(), 5000);
  });
  container.addEventListener("TabGroupCreate", (event) => {
    const group = event.target;
    // A group made with the Firefox UI ("Add Tab to New Group") becomes a folder too.
    win.setTimeout(() => {
      if (!restoring) {
        ensureKeeper(group);
      }
      render(group);
    }, 0);
  });
  // A closed window keeps its groups in the session (Undo Close Window). Its folder data stays.
  let unloading = false;
  win.addEventListener("unload", () => {
    unloading = true;
  });
  container.addEventListener("TabGroupRemoved", (event) => {
    const group = event.target;
    // A second copy of an open folder closed (arc-pin-restore.uc.js): the open folder keeps its data.
    if (!unloading && win.arcPinRestore?.groupOpen(group.id, group)) {
      return;
    }
    if (!unloading && !event.detail?.adopting && !SessionStore.getSavedTabGroup?.(group.id)) {
      // Subfolders of a removed folder move up one level.
      const up = metaOf(group.id).parent ?? null;
      for (const [id, meta] of Object.entries(readMeta())) {
        if (meta.parent === group.id && getGroup(id)) {
          setMeta(id, { parent: up });
        }
      }
      dropMeta(group.id);
      win.setTimeout(renderAll, 0);
    }
  });
  // A user drag of a folder: its subfolders follow it, and a subfolder goes back after its parent.
  let arrangeTimer = 0;
  container.addEventListener("TabGroupMoved", () => {
    if (arranging || restoring) {
      return;
    }
    win.clearTimeout(arrangeTimer);
    arrangeTimer = win.setTimeout(() => {
      arrange();
      renderAll();
    }, 0);
  });
  container.addEventListener("TabGrouped", (event) => {
    win.setTimeout(() => render(event.target), 0);
  });
  container.addEventListener("TabUngrouped", (event) => {
    const group = event.target;
    const tab = event.detail;
    if (tab && isKeeper(tab)) {
      // A keeper outside a folder has no use.
      win.setTimeout(() => {
        if (tab.isConnected && !tab.closing && !tab.group) {
          gBrowser.removeTab(tab, { animate: false, skipSessionStore: true });
        }
      }, 0);
    } else if (tab && SessionStore.getCustomTabValue(tab, ITEM_KEY)) {
      // A pull request tab dragged out of its live folder becomes a normal tab.
      dismiss(tab, group);
      if (!tab.closing) {
        SessionStore.deleteCustomTabValue(tab, ITEM_KEY);
      }
    }
    win.setTimeout(() => render(group), 0);
  });
  container.addEventListener("TabClose", (event) => {
    const tab = event.target;
    if (tab.group && SessionStore.getCustomTabValue(tab, ITEM_KEY)) {
      dismiss(tab, tab.group);
    }
  });
  // A collapsed folder collapses its subfolders. Expand opens the subfolders that were open.
  container.addEventListener("TabGroupCollapse", (event) => {
    if (!restoring) {
      descendants(event.target).forEach(hideInCollapsed);
    }
    renderAll();
  });
  container.addEventListener("TabGroupExpand", (event) => {
    if (!restoring) {
      for (const child of childrenOf(event.target)) {
        if (metaOf(child.id).reopen) {
          setMeta(child.id, { reopen: null });
          child.collapsed = false;
        }
      }
    }
    renderAll();
  });

  // Another window changed the data.
  const prefObserver = { observe: () => renderAll() };
  Services.prefs.addObserver(META_PREF, prefObserver);
  win.addEventListener("unload", () => Services.prefs.removeObserver(META_PREF, prefObserver), { once: true });

  win.setTimeout(() => {
    groups().forEach(ensureKeeper);
    renderAll();
  }, 0);

  const api = {
    module: Live,
    folders: (spaceId) =>
      (spaceId ? foldersIn(spaceId) : groups()).map((g) => ({
        id: g.id,
        name: g.label,
        space: groupSpace(g),
        collapsed: g.collapsed,
        hidden: g.hasAttribute("arc-other-space"),
        parent: parentOf(g)?.id ?? null,
        depth: ancestors(g).length,
        rowHidden: g.hasAttribute("arc-folder-hidden"),
        icon: metaOf(g.id).icon ?? null,
        live: metaOf(g.id).live ?? null,
        tabs: realTabs(g),
      })),
    getGroup,
    metaOf,
    parentOf,
    childrenOf,
    descendants,
    setParent,
    arrange,
    setMeta,
    isKeeper,
    createFolder,
    renameFolder,
    setIcon,
    moveFolderToSpace,
    moveTabToFolder,
    removeFromFolder,
    ungroupFolder,
    deleteFolder,
    createLiveFolder,
    makeLive,
    setLive,
    refresh,
    tick,
    openFolderMenu,
    openLogin,
    menu,
    prompt(title, text, value) {
      const out = { value };
      return Services.prompt.prompt(win, title, text, out, null, {}) ? out.value : null;
    },
    confirm(title, text) {
      return Services.prompt.confirm(win, title, text);
    },
    // "delete", "keep" or null (Cancel).
    askSubfolders(title, text) {
      const P = Services.prompt;
      const flags =
        P.BUTTON_POS_0 * P.BUTTON_TITLE_IS_STRING +
        P.BUTTON_POS_1 * P.BUTTON_TITLE_CANCEL +
        P.BUTTON_POS_2 * P.BUTTON_TITLE_IS_STRING +
        P.BUTTON_POS_1_DEFAULT;
      const button = P.confirmEx(win, title, text, flags, "Delete All", null, "Keep Subfolders", null, {});
      return button === 0 ? "delete" : button === 2 ? "keep" : null;
    },
  };
  win.arcFolders = api;
})(this);
