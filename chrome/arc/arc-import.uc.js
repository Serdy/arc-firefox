// arc-firefox: "Import from Arc…". Style: arc-import.uc.css. Decision: docs/decisions/0005-arc-import.md.
// Loaded into each browser window by autoconfig/config.js. The data work is in arc-import.sys.mjs.
//
// - Menu items: Tools menu and the context menu of a space icon (arc-spaces.uc.js).
// - A modal dialog: checkboxes for spaces and pinned tabs, a bookmark copy and history, a path and "Choose…" for each.
// - Spaces: one of our spaces per Arc space (same name, emoji, nearest colour). Its pinned tabs open as unloaded
//   tabs in that space. Arc folders become our folders (arc-folders.uc.js, collapsed). Arc Favourites become
//   Essentials (Firefox pinned tabs, arc-essentials.uc.js).
// - A second import reuses the spaces (pref arc.import.spaces: Arc space id -> our id) and skips tabs that exist.
// - Arc profiles: one Firefox container per Arc profile other than the default (pref arc.import.profiles:
//   profile folder name -> userContextId). A space of that profile uses the container (0013).
"use strict";
(function arcImport(win) {
  const { document, gBrowser, SessionStore } = win;
  if (!gBrowser || !SessionStore || win.arcImport) {
    return;
  }
  if ((document.documentElement.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const ArcImport = ChromeUtils.importESModule("resource://arc-firefox/arc-import.sys.mjs");
  const MAP_PREF = "arc.import.spaces";
  const PROFILE_PREF = "arc.import.profiles";
  const SPACE_KEY = "arcSpace";
  const IMPORT_KEY = "arcImportId";
  const PIN_KEY = "arcSpacePinned";
  const XHTML = "http://www.w3.org/1999/xhtml";
  const html = (tag, props = {}) => Object.assign(document.createElementNS(XHTML, tag), props);
  const fmt = (n) => n.toLocaleString("en-US");
  const plural = (n, one, many = `${one}s`) => `${fmt(n)} ${n === 1 ? one : many}`;

  function readMap(pref = MAP_PREF) {
    try {
      const map = JSON.parse(Services.prefs.getStringPref(pref, "{}"));
      return map && typeof map === "object" && !Array.isArray(map) ? map : {};
    } catch {
      return {};
    }
  }

  const tabUrl = (tab) => tab.linkedBrowser?.currentURI?.spec ?? "";

  function allBrowserTabs() {
    const out = [];
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      if (w.gBrowser) {
        out.push(...w.gBrowser.tabs.filter((t) => !t.closing));
      }
    }
    return out;
  }

  // spaceId: the tab opens in the container of that space. null: the tab opens in userContextId
  // (Essentials: the container of the Arc profile, 0 = none).
  function openLazyTab(item, spaceId = null, userContextId = 0) {
    const tab = gBrowser.addTrustedTab(item.url, {
      createLazyBrowser: true,
      inBackground: true,
      skipAnimation: true,
      lazyTabTitle: item.title || undefined,
      ...(spaceId ? { arcSpace: spaceId } : { arcKeepContainer: true, userContextId }),
    });
    SessionStore.setCustomTabValue(tab, IMPORT_KEY, item.arcId);
    return tab;
  }

  // A folder of an earlier import in this space: the same Arc id, else the same name in the same parent,
  // else the flat name of an earlier import ("Parent / Child").
  function findFolder(spaceId, entry, parent) {
    const list = win.arcFolders.folders(spaceId);
    const match =
      list.find((f) => win.arcFolders.metaOf(f.id).arcImportId === entry.arcId) ??
      list.find((f) => f.name === entry.title && f.parent === (parent?.id ?? null)) ??
      list.find((f) => f.name === entry.path);
    return match ? win.arcFolders.getGroup(match.id) : null;
  }

  // Spaces, their tabs and folders, and the Favourites, in this window.
  function importSpaces(plan) {
    const spacesApi = win.arcSpaces;
    if (!spacesApi) {
      throw new Error("Spaces are not loaded in this window.");
    }
    const folders = win.arcFolders;
    const result = {
      spaces: 0,
      spacesNew: 0,
      tabs: 0,
      pinned: 0,
      tabsSkipped: 0,
      tabsMoved: 0,
      tabsBack: 0,
      tabsClosed: 0,
      folders: 0,
      foldersNested: 0,
      containers: 0,
    };
    // Arc profile -> Firefox container (arc-space-containers.uc.js). The default profile has no container.
    const containers = win.arcSpaceContainers;
    const profiles = readMap(PROFILE_PREF);
    const profileContainer = (space, spaceId) => {
      if (!space.profile || !containers) {
        return 0;
      }
      let id = Number(profiles[space.profile]) || 0;
      if (!id || !containers.exists(id)) {
        id = containers.newContainer(spaceId, space.name);
        profiles[space.profile] = id;
        result.containers++;
      }
      return id;
    };
    // Imported tabs of this window in no folder, in any space. "Delete Space" with "Move Tabs" puts the tabs
    // of an earlier import into another space. The import takes them back by their Arc id.
    const strays = (arcId, spaceId) =>
      gBrowser.tabs.filter(
        (t) =>
          !t.pinned &&
          !t.closing &&
          !t.group &&
          SessionStore.getCustomTabValue(t, IMPORT_KEY) === arcId &&
          SessionStore.getCustomTabValue(t, SPACE_KEY) !== spaceId
      );
    const closeCopies = (tabs) => {
      const copies = tabs.filter((t) => !t.selected);
      if (copies.length) {
        gBrowser.removeTabs(copies, { animate: false, skipPermitUnload: true });
        result.tabsClosed += copies.length;
      }
    };
    const map = readMap();
    for (const space of plan.spaces) {
      const current = spacesApi.spaces();
      let id = map[space.arcId];
      if (!current.some((s) => s.id === id)) {
        id = current.find((s) => s.name === space.name)?.id;
        if (!id) {
          id = spacesApi.createSpace({ name: space.name, icon: space.icon, color: space.color }).id;
          result.spacesNew++;
        }
        map[space.arcId] = id;
      }
      result.spaces++;
      // A space without a container gets the container of its Arc profile. A container that the user chose stays.
      const container = profileContainer(space, id);
      if (container && !spacesApi.spaces().find((s) => s.id === id)?.container) {
        containers.setContainer(id, container);
      }
      // Tabs of this space in all windows. A tab with the same Arc id or the same URL is not opened again.
      const inSpace = allBrowserTabs().filter((t) => !t.pinned && SessionStore.getCustomTabValue(t, SPACE_KEY) === id);
      const urls = new Set(inSpace.map(tabUrl));
      const arcIds = new Set(inSpace.map((t) => SessionStore.getCustomTabValue(t, IMPORT_KEY)).filter(Boolean));
      // A tab of an earlier import (version 1 had no folders) in this window and in no folder: it moves into
      // its folder.
      const looseTab = (item) =>
        inSpace.find(
          (t) =>
            !t.group &&
            gBrowser.tabs.includes(t) &&
            (SessionStore.getCustomTabValue(t, IMPORT_KEY) === item.arcId || tabUrl(t) === item.url)
        ) ?? null;
      const openTab = (item, inFolder = false) => {
        const others = strays(item.arcId, id);
        if (arcIds.has(item.arcId)) {
          // The tab is in its space. A copy in another space is a duplicate.
          closeCopies(others);
        } else if (others.length) {
          const [tab, ...copies] = others;
          spacesApi.moveTab(tab, id, { container: "reopen" });
          closeCopies(copies);
          inSpace.push(tab);
          urls.add(item.url);
          arcIds.add(item.arcId);
          result.tabsBack++;
          return tab;
        }
        if (urls.has(item.url) || arcIds.has(item.arcId)) {
          result.tabsSkipped++;
          const loose = inFolder ? looseTab(item) : null;
          if (loose) {
            result.tabsMoved++;
          }
          return loose;
        }
        const tab = openLazyTab(item, id);
        SessionStore.setCustomTabValue(tab, SPACE_KEY, id);
        // Arc pinned tabs go into the pinned section of the space, with their pinned URL (0008).
        SessionStore.setCustomTabValue(tab, PIN_KEY, "1");
        win.arcEssentials?.setEssentialUrl(tab, item.url);
        urls.add(item.url);
        result.tabs++;
        return tab;
      };
      // Arc folders become our folders (arc-folders.uc.js). Without it, their tabs open in the space.
      // An Arc folder in a folder becomes a subfolder.
      const byArcId = new Map();
      for (const entry of folders ? ArcImport.spaceLayout(space.items) : ArcImport.flattenTabs(space.items)) {
        if (entry.type !== "folder") {
          openTab(entry);
          continue;
        }
        const tabs = entry.tabs.map((item) => openTab(item, true)).filter(Boolean);
        const parent = entry.parentArcId ? (byArcId.get(entry.parentArcId) ?? null) : null;
        const existing = findFolder(id, entry, parent);
        if (existing) {
          for (const tab of tabs) {
            folders.moveTabToFolder(tab, existing);
          }
          // A flat "Parent / Child" folder of an earlier import becomes a subfolder. Its tabs stay in it.
          // An imported folder whose parent was removed goes back into the parent.
          const flat = existing.label === entry.path && entry.path !== entry.title;
          if (parent && !folders.parentOf(existing) && (flat || folders.metaOf(existing.id).arcImportId === entry.arcId)) {
            if (flat) {
              folders.renameFolder(existing, entry.title);
            }
            folders.setParent(existing, parent);
            existing.collapsed = true;
            folders.setMeta(existing.id, { arcImportId: entry.arcId, reopen: null });
            result.foldersNested++;
          }
          byArcId.set(entry.arcId, existing);
        } else {
          const group = folders.createFolder({ space: id, name: entry.title, tabs, collapsed: true, parent });
          folders.setMeta(group.id, { arcImportId: entry.arcId, reopen: null });
          byArcId.set(entry.arcId, group);
          result.folders++;
        }
      }
    }
    Services.prefs.setStringPref(MAP_PREF, JSON.stringify(map));
    Services.prefs.setStringPref(PROFILE_PREF, JSON.stringify(profiles));
    // Arc Favourites become Essentials (arc-essentials.uc.js): Firefox pinned tabs, in Arc order after the
    // Essentials that exist. Pinned tabs belong to a window. An Essential that left its page still matches by
    // its Essential URL. A Favourite that the user removed from Essentials (same Arc id) is not added again.
    // Essentials per container (arc.essentials.perContainer, 0014): the Favourites of an Arc profile open in
    // the container of that profile, so they show in the grid of its spaces. A URL can be in each grid once.
    const essentials = win.arcEssentials;
    const perContainer = spacesApi.essentialsPerContainer?.() ?? false;
    const favouriteContainer = (item) => {
      const id = perContainer && item.profile ? Number(profiles[item.profile]) || 0 : 0;
      return id && containers?.exists(id) ? id : 0;
    };
    const pinnedKey = (userContextId, url) => `${perContainer ? userContextId : 0}\n${url}`;
    const pinnedUrls = new Set(
      gBrowser.tabs
        .filter((t) => t.pinned && !t.closing)
        .flatMap((t) => [tabUrl(t), essentials?.essentialUrl(t)].map((u) => u && pinnedKey(t.userContextId, u)))
        .filter(Boolean)
    );
    const knownIds = new Set(
      gBrowser.tabs.map((t) => SessionStore.getCustomTabValue(t, IMPORT_KEY)).filter(Boolean)
    );
    for (const item of plan.favourites) {
      const userContextId = favouriteContainer(item);
      const key = pinnedKey(userContextId, item.url);
      if (pinnedUrls.has(key) || knownIds.has(item.arcId)) {
        result.tabsSkipped++;
        continue;
      }
      const tab = openLazyTab(item, null, userContextId);
      gBrowser.pinTab(tab);
      essentials?.setEssentialUrl(tab, item.url);
      pinnedUrls.add(key);
      result.pinned++;
    }
    // Tabs of an earlier import (they were flat, before 0008) become space pins.
    result.tabsPinned = win.arcSpacePins?.migrate() ?? 0;
    win.arcSpacePins?.refreshNow();
    spacesApi.refresh();
    return result;
  }

  // The dialog.
  const dialog = html("dialog", { id: "arc-import-dialog" });
  dialog.setAttribute("aria-labelledby", "arc-import-title");
  const heading = html("h2", { id: "arc-import-title", textContent: "Import from Arc" });
  const hint = html("p", {
    className: "arc-import-hint",
    textContent: "Quit Arc first. Arc can change its files while it runs. Passwords and cookies are not imported.",
  });

  function option(id, label, checked = true) {
    const row = html("label", { className: "arc-import-option" });
    const box = html("input", { type: "checkbox", id, checked });
    row.append(box, html("span", { textContent: label }));
    return { row, box };
  }

  function pathRow(id, folder) {
    const row = html("div", { className: "arc-import-path" });
    const input = html("input", { type: "text", id, spellcheck: false });
    const choose = html("button", { type: "button", textContent: "Choose…" });
    choose.addEventListener("click", () => pickFile(input, folder));
    row.append(input, choose);
    return { row, input, choose };
  }

  const spacesOpt = option("arc-import-spaces", "Spaces and pinned tabs");
  const sidebarPath = pathRow("arc-import-sidebar-path", false);
  const bookmarksOpt = option("arc-import-bookmarks", "Also save them as bookmarks (keeps the folders)");
  bookmarksOpt.row.classList.add("arc-import-sub");
  const historyOpt = option("arc-import-history", "History");
  const historyPath = pathRow("arc-import-history-path", true);
  const historyNote = html("p", {
    className: "arc-import-note",
    textContent: "A folder: all Arc profiles in it. A file: one Chromium History file.",
  });
  const status = html("p", { id: "arc-import-status" });
  status.setAttribute("role", "status");
  const actions = html("div", { className: "arc-import-actions" });
  const closeButton = html("button", { type: "button", id: "arc-import-close", textContent: "Cancel" });
  const startButton = html("button", { type: "button", id: "arc-import-start", className: "primary", textContent: "Import" });
  actions.append(closeButton, startButton);
  const section = (...children) => {
    const box = html("div", { className: "arc-import-section" });
    box.append(...children);
    return box;
  };
  dialog.append(
    heading,
    hint,
    section(spacesOpt.row, sidebarPath.row, bookmarksOpt.row),
    section(historyOpt.row, historyPath.row, historyNote),
    status,
    actions
  );
  document.documentElement.append(dialog);

  let running = false;
  function syncControls() {
    sidebarPath.input.disabled = sidebarPath.choose.disabled = running || !spacesOpt.box.checked;
    bookmarksOpt.box.disabled = running || !spacesOpt.box.checked;
    historyPath.input.disabled = historyPath.choose.disabled = running || !historyOpt.box.checked;
    spacesOpt.box.disabled = historyOpt.box.disabled = running;
    startButton.disabled = running || (!spacesOpt.box.checked && !historyOpt.box.checked);
    closeButton.disabled = running;
  }
  spacesOpt.box.addEventListener("change", syncControls);
  historyOpt.box.addEventListener("change", syncControls);

  function setStatus(message, kind = "") {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function open() {
    if (!running) {
      const paths = ArcImport.defaultPaths();
      sidebarPath.input.value = paths.sidebar;
      historyPath.input.value = paths.history;
      setStatus("");
      closeButton.textContent = "Cancel";
      startButton.textContent = "Import";
    }
    syncControls();
    if (!dialog.open) {
      dialog.showModal();
    }
  }

  closeButton.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (running) {
      event.preventDefault();
    }
  });
  startButton.addEventListener("click", () => run());

  function pickFile(input, folder) {
    const fp = Cc["@mozilla.org/filepicker;1"].createInstance(Ci.nsIFilePicker);
    const mode = folder ? Ci.nsIFilePicker.modeGetFolder : Ci.nsIFilePicker.modeOpen;
    fp.init(win.browsingContext, folder ? "Choose the Arc User Data folder" : "Choose StorableSidebar.json", mode);
    if (!folder) {
      fp.appendFilter("JSON", "*.json");
      fp.appendFilters(Ci.nsIFilePicker.filterAll);
    }
    try {
      const current = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
      current.initWithPath(input.value);
      fp.displayDirectory = current.exists() && current.isDirectory() ? current : current.parent;
    } catch {}
    fp.open((answer) => {
      if (answer === Ci.nsIFilePicker.returnOK && fp.file) {
        input.value = fp.file.path;
      }
    });
  }

  function errorText(e, path) {
    if (DOMException.isInstance(e) && e.name === "NotFoundError") {
      return `Not found: ${path}`;
    }
    return e?.message || String(e);
  }

  // Runs the import. Tests call it with options; the dialog calls it with the dialog values.
  async function run(options = null) {
    if (running) {
      return null;
    }
    const opts = options ?? {
      spaces: spacesOpt.box.checked,
      bookmarks: bookmarksOpt.box.checked,
      history: historyOpt.box.checked,
      sidebarPath: sidebarPath.input.value.trim(),
      historyPath: historyPath.input.value.trim(),
    };
    running = true;
    syncControls();
    const result = { spaces: null, bookmarks: 0, history: null, errors: [] };
    try {
      if (opts.spaces) {
        setStatus("Reading Arc spaces…");
        try {
          const plan = await ArcImport.readSidebar(opts.sidebarPath);
          result.spaces = importSpaces(plan);
          if (opts.bookmarks) {
            setStatus("Saving bookmarks…");
            result.bookmarks = await ArcImport.saveBookmarks(plan);
          }
        } catch (e) {
          result.errors.push(`Spaces: ${errorText(e, opts.sidebarPath)}`);
        }
      }
      if (opts.history) {
        setStatus("Reading Arc history…");
        try {
          const files = await ArcImport.findHistoryFiles(opts.historyPath);
          if (!files.length) {
            throw new Error(`No History file in ${opts.historyPath}`);
          }
          const pages = await ArcImport.readHistory(files);
          result.history = await ArcImport.importHistory(pages, {
            onProgress: ({ done, total, added }) =>
              setStatus(`History: ${fmt(done)} of ${fmt(total)} pages, ${plural(added, "entry", "entries")} added`),
          });
        } catch (e) {
          result.errors.push(`History: ${errorText(e, opts.historyPath)}`);
        }
      }
    } finally {
      running = false;
    }
    result.summary = summary(result);
    setStatus(result.summary, result.errors.length ? "error" : "done");
    closeButton.textContent = "Close";
    startButton.textContent = "Import Again";
    syncControls();
    api.lastResult = result;
    return result;
  }

  function summary({ spaces, bookmarks, history, errors }) {
    const done = [];
    const skipped = [];
    if (spaces) {
      done.push(plural(spaces.spaces, "space") + (spaces.spacesNew < spaces.spaces ? ` (${fmt(spaces.spacesNew)} new)` : ""));
      done.push(plural(spaces.folders, "folder"), plural(spaces.tabs, "tab"), plural(spaces.pinned, "pinned tab"));
      if (spaces.containers) {
        done.push(plural(spaces.containers, "container"));
      }
      if (bookmarks) {
        done.push(plural(bookmarks, "bookmark"));
      }
      if (spaces.tabsSkipped) {
        skipped.push(plural(spaces.tabsSkipped, "tab"));
      }
      if (spaces.foldersNested) {
        done.push(`${plural(spaces.foldersNested, "folder")} made subfolders`);
      }
      if (spaces.tabsMoved) {
        done.push(`${plural(spaces.tabsMoved, "tab")} moved into folders`);
      }
      if (spaces.tabsBack) {
        done.push(`${plural(spaces.tabsBack, "tab")} moved back to their space`);
      }
      if (spaces.tabsPinned) {
        done.push(`${plural(spaces.tabsPinned, "tab")} moved to the pinned section`);
      }
      if (spaces.tabsClosed) {
        done.push(`${plural(spaces.tabsClosed, "duplicate tab")} closed`);
      }
    }
    if (history) {
      done.push(plural(history.visits, "history entry", "history entries"));
      if (history.skipped) {
        skipped.push(plural(history.skipped, "history entry", "history entries"));
      }
    }
    const lines = [];
    if (done.length) {
      lines.push(`Imported: ${done.join(", ")}.`);
    }
    if (skipped.length) {
      lines.push(`Already in Firefox: ${skipped.join(", ")}.`);
    }
    lines.push(...errors);
    return lines.join("\n");
  }

  // Menu items. The space menu comes from arc-spaces.uc.js, which the loader runs after this file.
  function menuItem(id) {
    const item = document.createXULElement("menuitem");
    item.id = id;
    item.setAttribute("label", "Import from Arc…");
    item.addEventListener("command", open);
    return item;
  }
  document.getElementById("devToolsSeparator")?.before(menuItem("menu_arcImport"));
  win.setTimeout(() => {
    const spaceMenu = document.getElementById("arc-space-menu");
    if (spaceMenu) {
      spaceMenu.append(document.createXULElement("menuseparator"), menuItem("arc-space-menu-import"));
    }
  }, 0);

  const api = { open, run, importSpaces, dialog, lastResult: null, module: ArcImport };
  win.arcImport = api;
})(this);
