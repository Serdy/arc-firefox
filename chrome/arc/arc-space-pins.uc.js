// arc-firefox: pinned tabs of a space, like Arc. Style: arc-space-pins.uc.css.
// Decision: docs/decisions/0008-space-pins.md. Loaded into each browser window by autoconfig/config.js.
//
// The tab list of a space has two sections, like Arc:
//   space header ("🏠 Home") / pinned tabs and folders / divider with "Clear" / "+ New Tab" / unpinned tabs.
// - A space pin is a normal tab with the SessionStore value "arcSpacePinned" = "1". "0" means the user
//   unpinned it. A tab in a folder (arc-folders.uc.js) is always in the pinned section.
//   Firefox pinned tabs stay Essentials (arc-essentials.uc.js).
// - A space pin remembers its URL like an Essential: arc-essentials.uc.js does the dot, "Reset to Pinned URL",
//   "Replace Pinned URL with Current" and Cmd+W (back to the pinned URL, unloaded). The close button of a
//   pinned row does the same as Cmd+W.
// - Order: in each space, all pinned items come before all unpinned tabs. normalize() keeps this order.
//   Tabs of other spaces are hidden (arc-spaces.uc.js), so the sections show only for the active space.
// - The divider is our element in the Firefox tab list (#tabbrowser-arrowscrollbox), after the last pinned
//   item of the active space. gBrowser.tabs does not include it (allTabs is filtered).
// - A tab dropped above the divider line becomes a space pin; below the line, an unpinned tab.
// - New tabs open at the top of the unpinned section. A tab that Firefox opens next to an unpinned
//   tab (a link, "New Tab Below") stays there.
// - "Clear" closes the unpinned tabs of the space. Auto-archive closes unpinned tabs that were not used for
//   arc.spaces.archiveHours hours (default 12, 0 = off). Closed tabs go to the Firefox "Recently Closed Tabs".
// - Tabs of an earlier Arc import (SessionStore value arcImportId) and tabs in folders become space pins once
//   (migrate()).
"use strict";
(function arcSpacePins(win) {
  const { document, gBrowser, SessionStore } = win;
  const root = document.documentElement;
  if (!gBrowser || !SessionStore || win.arcSpacePins) {
    return;
  }
  if ((root.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const PIN_KEY = "arcSpacePinned";
  const KEEPER_KEY = "arcFolderKeeper";
  const IMPORT_KEY = "arcImportId";
  const LIVE_ITEM_KEY = "arcLiveItem";
  const ARCHIVE_PREF = "arc.spaces.archiveHours";
  const ARCHIVE_SINCE_PREF = "arc.spaces.archiveSince";
  const DEFAULT_ARCHIVE_HOURS = 12;
  const ARCHIVE_CHECK_MS = 10 * 60 * 1000;
  const TAB_DROP_TYPE = "application/x-moz-tabbrowser-tab";
  const container = gBrowser.tabContainer;
  const scrollbox = container.arrowScrollbox;
  const periphery = document.getElementById("tabbrowser-arrowscrollbox-periphery");
  const spaces = () => win.arcSpaces;
  const essentials = () => win.arcEssentials;
  if (!scrollbox || !periphery) {
    return;
  }

  // Tab state.
  const isTab = (el) => el?.tagName === "tab";
  const isGroup = (el) => el?.tagName === "tab-group";
  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  // An open Peek (arc-peek.uc.js) is a hidden tab outside the sections.
  const isPeek = (tab) => tab.hasAttribute("arc-peek-tab");
  const pinValue = (tab) => SessionStore.getCustomTabValue(tab, PIN_KEY) || "";
  // In the pinned section: a space pin, or a tab in a folder. A split view (arc-split-view.uc.js) is one item:
  // its first tab sets the section.
  const lead = (tab) => tab.splitview?.tabs[0] ?? tab;
  const isPinned = (tab) => !tab.pinned && (!!tab.group || pinValue(lead(tab)) === "1");
  // Both tabs of a split view change together.
  const withSplits = (tabs) => [...new Set(tabs.flatMap((t) => (t?.splitview ? t.splitview.tabs : [t])))];
  const isToday = (tab) => !tab.pinned && !tab.closing && !isKeeper(tab) && !isPeek(tab) && !isPinned(tab);
  const spaceOf = (tab) => spaces()?.spaceOf(tab) ?? null;
  const activeSpace = () => spaces()?.active() ?? null;

  function setPinValue(tab, value) {
    if (pinValue(tab) !== value) {
      SessionStore.setCustomTabValue(tab, PIN_KEY, value);
    }
  }

  // The items of the tab list: top-level tabs, folders (tab groups) and split views. Each item has a space
  // and a section.
  function items() {
    const out = [];
    for (const el of scrollbox.children) {
      if (el === divider || el === periphery) {
        continue;
      }
      if (isGroup(el)) {
        out.push({ el, space: spaces()?.groupSpace(el) ?? null, pinned: true });
      } else if (isTab(el)) {
        if (!el.closing && !isKeeper(el) && !isPeek(el)) {
          out.push({ el, space: spaceOf(el), pinned: isPinned(el) });
        }
      } else if (el.tabs?.length) {
        const first = el.tabs[0];
        out.push({ el, space: spaceOf(first), pinned: isPinned(first) });
      }
    }
    return out;
  }

  // In each space the pinned items come first. An unpinned tab above the last pinned item of its space
  // moves to the top of the unpinned section (just after that item). Both sections keep their order.
  let normalizing = false;
  function normalize() {
    const all = items();
    const bySpace = new Map();
    for (const item of all) {
      if (!bySpace.has(item.space)) {
        bySpace.set(item.space, []);
      }
      bySpace.get(item.space).push(item);
    }
    normalizing = true;
    try {
      for (const list of bySpace.values()) {
        const last = list.findLastIndex((i) => i.pinned);
        if (last < 0) {
          continue;
        }
        const misplaced = list.slice(0, last).filter((i) => !i.pinned);
        for (const item of misplaced.reverse()) {
          gBrowser.moveTabAfter(item.el, list[last].el);
        }
      }
    } finally {
      normalizing = false;
    }
  }

  // The space header (above the pinned section) and the divider (after it).
  const header = document.createXULElement("hbox");
  header.id = "arc-space-header";
  header.setAttribute("align", "center");
  const headerIcon = document.createXULElement("label");
  headerIcon.className = "arc-space-header-icon";
  const headerName = document.createXULElement("label");
  headerName.className = "arc-space-header-name";
  headerName.setAttribute("crop", "end");
  header.append(headerIcon, headerName);
  scrollbox.before(header);
  header.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const atPointer = event.screenX || event.screenY;
    spaces()?.openSpaceMenu(activeSpace(), header, atPointer ? event : null);
  });

  const divider = document.createXULElement("vbox");
  divider.id = "arc-pins-divider";
  const rule = document.createXULElement("hbox");
  rule.id = "arc-pins-rule";
  rule.setAttribute("align", "center");
  const line = document.createXULElement("box");
  line.id = "arc-pins-line";
  line.setAttribute("flex", "1");
  const clearButton = document.createXULElement("toolbarbutton");
  clearButton.id = "arc-pins-clear";
  clearButton.setAttribute("label", "↓ Clear");
  clearButton.setAttribute("tooltiptext", "Close the unpinned tabs of this space");
  clearButton.addEventListener("command", () => clear());
  rule.append(line, clearButton);
  const newTabButton = document.createXULElement("toolbarbutton");
  newTabButton.id = "arc-pins-newtab";
  newTabButton.setAttribute("label", "New Tab");
  newTabButton.setAttribute("tooltiptext", "Open a new tab");
  // The Firefox "+ New Tab" command of the Arc layout (arc-sidebar.uc.js) opens the Cmd+T box.
  const sidebarNewTab = document.getElementById("cmd_arcSidebarNewTab");
  if (sidebarNewTab) {
    newTabButton.setAttribute("command", sidebarNewTab.id);
  } else {
    newTabButton.addEventListener("command", () => win.BrowserCommands?.openTab());
  }
  divider.append(rule, newTabButton);
  // A double click on the empty tab list opens a tab (Firefox). Not on the divider.
  divider.addEventListener("dblclick", (event) => event.stopPropagation());
  periphery.before(divider);

  // gBrowser.tabs is the tab container's allTabs. Firefox makes it from the children of the tab list, so the
  // divider is not a tab there.
  (function filterAllTabs() {
    let proto = Object.getPrototypeOf(container);
    let desc = null;
    while (proto && !(desc = Object.getOwnPropertyDescriptor(proto, "allTabs"))) {
      proto = Object.getPrototypeOf(proto);
    }
    if (!desc?.get) {
      return;
    }
    let raw = null;
    let filtered = null;
    Object.defineProperty(container, "allTabs", {
      configurable: true,
      get() {
        const tabs = desc.get.call(this);
        if (tabs !== raw) {
          raw = tabs;
          filtered = tabs.includes(divider) ? tabs.filter((t) => t !== divider) : tabs;
        }
        return filtered;
      },
    });
  })();

  function placeDivider() {
    const space = activeSpace();
    const list = items().filter((i) => i.space === space);
    const lastPinned = list.findLast((i) => i.pinned);
    const firstToday = list.find((i) => !i.pinned);
    if (lastPinned) {
      if (lastPinned.el.nextElementSibling !== divider) {
        lastPinned.el.after(divider);
      }
    } else if (firstToday) {
      if (firstToday.el.previousElementSibling !== divider) {
        firstToday.el.before(divider);
      }
    } else if (divider.nextElementSibling !== periphery) {
      periphery.before(divider);
    }
    return { pinned: list.filter((i) => i.pinned).length, today: list.filter((i) => !i.pinned).length };
  }

  function render() {
    const space = spaces()?.spaces().find((s) => s.id === activeSpace());
    headerIcon.value = space?.icon ?? "";
    headerName.value = space?.name ?? "";
    header.setAttribute("tooltiptext", space?.name ?? "");
    const counts = placeDivider();
    clearButton.hidden = !counts.today;
    divider.toggleAttribute("arc-pins-empty", !counts.pinned);
    for (const tab of gBrowser.tabs) {
      tab.toggleAttribute("arc-space-pinned", isPinned(tab) && !isKeeper(tab));
    }
    // Save the pins (arc-pin-restore.uc.js).
    win.arcPinRestore?.changed();
  }

  // Run after the current changes: migration, the section of dropped tabs, the order, the divider.
  let queued = false;
  function refresh() {
    if (queued) {
      return;
    }
    queued = true;
    win.setTimeout(() => {
      queued = false;
      if (restoring) {
        return;
      }
      applyDrop();
      normalize();
      render();
    }, 0);
  }

  function refreshNow() {
    queued = false;
    applyDrop();
    normalize();
    render();
  }

  // Pin and unpin.
  function pin(tabs) {
    for (const tab of withSplits(tabs)) {
      if (!tab || tab.pinned || tab.closing || isKeeper(tab)) {
        continue;
      }
      setPinValue(tab, "1");
      essentials()?.adopt(tab);
    }
    refreshNow();
  }

  function unpin(tabs) {
    for (const tab of withSplits(tabs)) {
      if (!tab || tab.pinned || tab.closing || isKeeper(tab)) {
        continue;
      }
      if (tab.group && tab.splitview) {
        gBrowser.ungroupSplitView(tab.splitview);
      } else if (tab.group) {
        gBrowser.ungroupTab(tab);
      }
      setPinValue(tab, "0");
      essentials()?.forget(tab);
    }
    refreshNow();
  }

  // The unpinned tabs of a space (default: the active space), in all their states.
  const todayTabs = (space = activeSpace()) =>
    gBrowser.tabs.filter((t) => isToday(t) && spaceOf(t) === space);

  function clear(space = activeSpace()) {
    const tabs = todayTabs(space);
    if (tabs.length) {
      gBrowser.removeTabs(tabs, { animate: false });
    }
    refresh();
    return tabs.length;
  }

  // Auto-archive: close unpinned tabs not used for arc.spaces.archiveHours hours. The time counts from the
  // first start with this feature, so an update does not close old tabs at once.
  function archiveHours() {
    return Services.prefs.getIntPref(ARCHIVE_PREF, DEFAULT_ARCHIVE_HOURS);
  }

  function archive(now = Date.now()) {
    const hours = archiveHours();
    if (hours <= 0) {
      return [];
    }
    let since = Number(Services.prefs.getStringPref(ARCHIVE_SINCE_PREF, "0"));
    if (!since) {
      since = now;
      Services.prefs.setStringPref(ARCHIVE_SINCE_PREF, String(now));
    }
    const limit = now - hours * 3600 * 1000;
    const stale = gBrowser.tabs.filter(
      (t) =>
        isToday(t) &&
        !t.selected &&
        !t.multiselected &&
        !t.hasAttribute("soundplaying") &&
        Math.max(Number.isFinite(t.lastAccessed) ? t.lastAccessed : now, since) <= limit
    );
    if (stale.length) {
      gBrowser.removeTabs(stale, { animate: false, skipPermitUnload: true });
      refresh();
    }
    return stale;
  }

  // Migration: tabs of an earlier Arc import and tabs in folders, with no section value, are space pins.
  function migrate() {
    let count = 0;
    for (const tab of gBrowser.tabs) {
      if (tab.pinned || tab.closing || isKeeper(tab) || pinValue(tab)) {
        continue;
      }
      if (tab.group || SessionStore.getCustomTabValue(tab, IMPORT_KEY)) {
        setPinValue(tab, "1");
        essentials()?.adopt(tab);
        count++;
      }
    }
    return count;
  }

  // New tabs: the top of the unpinned section of their space, after the code that opened them has run
  // (the import, folders and live folders set their values right after addTrustedTab).
  const fresh = new WeakSet();
  const restored = new WeakSet();
  // Tabs that Firefox opened at a given place (an index, or next to the tab that opened them).
  const placedByFirefox = new WeakSet();
  const firefoxAddTab = gBrowser.addTab;
  gBrowser.addTab = function (uri, options = {}, ...rest) {
    const tab = firefoxAddTab.call(this, uri, options, ...rest);
    const o = options ?? {};
    const atIndex = o.tabIndex != null || o.elementIndex != null || o.index != null;
    if (tab && (atIndex || o.relatedToCurrent || o.openerBrowser || o.ownerTab)) {
      placedByFirefox.add(tab);
    }
    return tab;
  };
  function placeNew(tab) {
    fresh.delete(tab);
    if (!tab.isConnected || tab.closing || tab.pinned || restored.has(tab) || pinValue(tab)) {
      return;
    }
    if (isKeeper(tab) || isPeek(tab) || SessionStore.getCustomTabValue(tab, LIVE_ITEM_KEY)) {
      return;
    }
    // A tab that is already in a split view (arc-split-view.uc.js) stays in its split view row.
    if (tab.splitview) {
      refresh();
      return;
    }
    // Horizontal tabs or a collapsed sidebar show no sections: the Firefox place stays.
    if (!root.hasAttribute("arc-sidebar")) {
      refresh();
      return;
    }
    const opener = tab.openerTab ?? tab.owner ?? null;
    if (tab.group) {
      if (!opener) {
        // Code put it into a folder ("New Folder" with tabs, "New Tab Below" on a tab in a folder).
        setPinValue(tab, "1");
        essentials()?.adopt(tab);
        refresh();
        return;
      }
      // Firefox opens a link of a tab in a folder in that folder. Arc opens it with the unpinned tabs.
      gBrowser.ungroupTab(tab);
    }
    const space = spaceOf(tab);
    const all = items();
    const index = all.findIndex((i) => i.el === tab);
    const list = all.filter((i) => i.space === space && i.el !== tab);
    const prev = all
      .slice(0, Math.max(index, 0))
      .filter((i) => i.space === space)
      .at(-1);
    // A tab that Firefox put next to an unpinned tab on purpose (a link, "New Tab Below") stays there.
    if (placedByFirefox.has(tab) && prev && !prev.pinned) {
      refresh();
      return;
    }
    const firstToday = list.find((i) => !i.pinned);
    const lastPinned = list.findLast((i) => i.pinned);
    normalizing = true;
    try {
      if (firstToday) {
        gBrowser.moveTabBefore(tab, firstToday.el);
      } else if (lastPinned) {
        gBrowser.moveTabAfter(tab, lastPinned.el);
      }
    } finally {
      normalizing = false;
    }
    refresh();
  }

  // Drag and drop: the pointer position at the drop sets the section. Firefox moves the tab first.
  let pendingDrop = null;
  function applyDrop() {
    const drop = pendingDrop;
    pendingDrop = null;
    if (!drop) {
      return;
    }
    const crossed = [];
    drop.tabs.forEach((tab, i) => {
      if (!tab.isConnected || tab.closing || tab.pinned || isKeeper(tab) || tab.group) {
        return;
      }
      if (drop.pinned) {
        setPinValue(tab, "1");
        essentials()?.adopt(tab);
      } else if (pinValue(tab) === "1" || !pinValue(tab)) {
        setPinValue(tab, "0");
        essentials()?.forget(tab);
      }
      if (drop.was[i] !== drop.pinned) {
        crossed.push(tab);
      }
    });
    // Firefox finds the drop place from tab sizes; it does not know the divider rows. A tab that changes
    // its section goes where the pointer was, among the visible items of that section.
    if (!crossed.length) {
      return;
    }
    const others = drop.places.filter((p) => p.pinned === drop.pinned && !crossed.includes(p.el) && p.el.isConnected);
    const target = others.find((p) => p.mid > drop.y);
    normalizing = true;
    try {
      if (target) {
        for (const tab of crossed) {
          gBrowser.moveTabBefore(tab, target.el);
        }
      } else if (others.length) {
        let after = others.at(-1).el;
        for (const tab of crossed) {
          gBrowser.moveTabAfter(tab, after);
          after = tab;
        }
      }
    } finally {
      normalizing = false;
    }
  }

  container.addEventListener(
    "drop",
    (event) => {
      const dt = event.dataTransfer;
      if (!root.hasAttribute("arc-sidebar") || !dt || dt.mozTypesAt(0)[0] !== TAB_DROP_TYPE) {
        return;
      }
      const dragged = dt.mozGetDataAt(TAB_DROP_TYPE, 0);
      if (!dragged || dragged.container !== container || dt.dropEffect === "copy") {
        return;
      }
      // A drop on the Essentials grid pins the tab in Firefox (arc-essentials.uc.js).
      if (container.pinnedTabsContainer?.contains(event.target)) {
        return;
      }
      const moving = dragged._dragData?.movingTabs ?? [dragged];
      const tabs = moving.flatMap((m) => {
        if (isTab(m)) {
          return [m];
        }
        return m.tagName === "tab-split-view-wrapper" ? m.tabs : [];
      });
      if (!tabs.length) {
        return;
      }
      const r = line.getBoundingClientRect();
      // The places of the other items at the drop, without the Firefox drag animation (a translate).
      const space = activeSpace();
      const places = items()
        .filter((i) => i.space === space && !tabs.includes(i.el) && !i.el.hidden)
        .map((i) => {
          const b = i.el.getBoundingClientRect();
          const shift = new win.DOMMatrix(win.getComputedStyle(i.el).transform).m42 || 0;
          return { el: i.el, pinned: i.pinned, mid: b.y - shift + b.height / 2, height: b.height };
        })
        .filter((p) => p.height > 0);
      pendingDrop = {
        tabs,
        was: tabs.map(isPinned),
        y: event.clientY,
        pinned: event.clientY < r.y + r.height / 2,
        places,
      };
      refresh();
    },
    true
  );

  // The close button of a pinned row: like Cmd+W (arc-essentials.uc.js), the tab goes back to its pinned URL
  // and unloads. It stays in the list.
  container.addEventListener(
    "click",
    (event) => {
      const tab = event.target.closest?.("tab");
      if (
        event.button !== 0 ||
        !tab ||
        !event.target.classList?.contains("tab-close-button") ||
        tab.multiselected ||
        !essentials()?.spacePinned(tab)
      ) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      essentials().close(tab);
    },
    true
  );

  // The tab context menu: "Pin Tab" and "Unpin Tab", before "Add to Essentials".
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
  const pinItem = menuItem("arc-space-pin", "Pin Tab", () => pin(contextTabs()));
  const unpinItem = menuItem("arc-space-unpin", "Unpin Tab", () => unpin(contextTabs()));
  const essentialsItem = document.getElementById("arc-essentials-add");
  if (essentialsItem) {
    essentialsItem.before(pinItem, unpinItem);
  } else {
    tabMenu?.append(pinItem, unpinItem);
  }
  tabMenu?.addEventListener("popupshowing", (event) => {
    if (event.target !== tabMenu) {
      return;
    }
    const tabs = contextTabs().filter((t) => !t.pinned && !isKeeper(t));
    const show = container.getAttribute("orient") === "vertical" && tabs.length > 0;
    pinItem.hidden = !show || !tabs.some(isToday);
    unpinItem.hidden = !show || !tabs.some(isPinned);
  });

  // Events.
  let restoring = false;
  win.addEventListener("SSWindowRestoring", () => {
    restoring = true;
  });
  win.addEventListener("SSWindowRestored", () => {
    restoring = false;
    migrate();
    refreshNow();
  });
  container.addEventListener("SSTabRestoring", (event) => {
    restored.add(event.target);
    refresh();
  });
  container.addEventListener("TabPinned", (event) => {
    SessionStore.deleteCustomTabValue(event.target, PIN_KEY);
    refresh();
  });
  container.addEventListener("TabUnpinned", refresh);
  container.addEventListener("TabClose", refresh);
  container.addEventListener("TabHide", refresh);
  container.addEventListener("TabShow", refresh);
  for (const type of ["TabMove", "TabGroupMoved", "TabUngrouped", "TabGroupCreate", "TabGroupRemoved"]) {
    container.addEventListener(type, () => {
      if (!normalizing) {
        refresh();
      }
    });
  }
  // A tab that joins a folder is in the pinned section (a drag into a folder, "Move to Folder").
  container.addEventListener("TabGrouped", (event) => {
    const tab = event.detail;
    if (!restoring && tab && !fresh.has(tab) && !isKeeper(tab) && !tab.pinned) {
      setPinValue(tab, "1");
      essentials()?.adopt(tab);
    }
    refresh();
  });

  let archiveTimer = 0;
  function init() {
    // arc-spaces.uc.js loads after this file: register after its TabOpen listener (it sets the space).
    container.addEventListener("TabOpen", (event) => {
      if (restoring) {
        return;
      }
      const tab = event.target;
      fresh.add(tab);
      Promise.resolve().then(() => placeNew(tab));
    });
    migrate();
    refreshNow();
    archiveTimer = win.setInterval(() => archive(), ARCHIVE_CHECK_MS);
    win.setTimeout(() => archive(), 60 * 1000);
  }
  win.setTimeout(init, 0);
  win.addEventListener("unload", () => win.clearInterval(archiveTimer), { once: true });

  win.arcSpacePins = {
    isPinned,
    isToday,
    pin,
    unpin,
    clear,
    archive,
    archiveHours,
    migrate,
    normalize,
    refresh,
    refreshNow,
    todayTabs,
    sections(space = activeSpace()) {
      const list = items().filter((i) => i.space === space);
      return {
        pinned: list.filter((i) => i.pinned).map((i) => i.el),
        today: list.filter((i) => !i.pinned).map((i) => i.el),
      };
    },
    divider,
    header,
  };
})(this);
