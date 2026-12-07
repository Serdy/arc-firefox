// arc-firefox: Spaces, like Arc. Style: arc-spaces.uc.css. Decision: docs/decisions/0004-spaces.md.
// Loaded into each browser window by autoconfig/config.js.
//
// - The space list (id, name, icon, colour) is in the pref arc.spaces.list (JSON). All windows share it.
// - Each tab has the SessionStore value "arcSpace" = space id. Session restore keeps it.
// - Each window has an active space (SessionStore window value "arcActiveSpace").
//   Tabs of other spaces are hidden with gBrowser.hideTab(). Pinned tabs show in all spaces.
// - New tabs open in the active space. Selecting a tab of another space (Cmd+L tab switch,
//   Undo Close Tab) switches to its space.
// - UI: a row of space icons under the tab list, a "+" button with a small form, a space menu
//   (rename, colour, delete) on right-click or Ctrl+click of an icon or of the empty row,
//   "Move to Space" in the tab context menu, Ctrl+1..9 (macOS) to switch.
//   When the icons do not fit, the other spaces show as dots (like Arc) and the row scrolls.
// - The space colour tints the window: --arc-space-color on the root (arc-spaces.uc.css).
// - Firefox tab groups (our folders, arc-folders.uc.js) belong to one space: the space of their tabs.
//   A group of another space gets [arc-other-space] (hidden by CSS). A tab that joins a group joins its space.
//   "Keeper" tabs (SessionStore value arcFolderKeeper) keep an empty folder alive. They are always hidden.
// - A space can have a Firefox container (field "container" = userContextId, 0 = none).
//   arc-space-containers.uc.js opens the new tabs of the space in it.
// - Essentials per container (pref arc.essentials.perContainer, default true; docs/decisions/0014):
//   an Essential (pinned tab) is in the grid of its container. A space shows the grid of its container.
//   Spaces with no container show grid 0: Essentials with no container, or with a container of no space.
//   Firefox hideTab refuses pinned tabs, so this script sets their hidden attribute ([arc-other-grid]).
"use strict";
(function arcSpaces(win) {
  const { document, gBrowser, SessionStore } = win;
  const root = document.documentElement;
  if (!gBrowser || !SessionStore || win.arcSpaces) {
    return;
  }
  // Popup windows (window.open with features) keep all tabs visible and get no UI.
  if ((root.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const LIST_PREF = "arc.spaces.list";
  const TAB_KEY = "arcSpace";
  const WINDOW_KEY = "arcActiveSpace";
  const KEEPER_KEY = "arcFolderKeeper";
  const GRID_PREF = "arc.essentials.perContainer";
  const OTHER_GRID = "arc-other-grid";
  const MAX_SHORTCUTS = 9;
  const IS_MAC = Services.appinfo.OS === "Darwin";
  // macOS: Ctrl+1..9 (Cmd+1..9 stays tab select). Elsewhere Ctrl is accel, so Alt+Shift+1..9.
  const SHORTCUT_MODIFIERS = IS_MAC ? "control" : "alt,shift";
  const SHORTCUT_LABEL = IS_MAC ? "⌃" : "Alt+Shift+";
  const XHTML = "http://www.w3.org/1999/xhtml";

  // "grey" has no tint: the window keeps the default Arc colour.
  const COLORS = [
    { id: "grey", name: "Grey", value: null },
    { id: "blue", name: "Blue", value: "#4a7fe0" },
    { id: "purple", name: "Purple", value: "#8a63d2" },
    { id: "pink", name: "Pink", value: "#d9579a" },
    { id: "red", name: "Red", value: "#de5149" },
    { id: "orange", name: "Orange", value: "#e8873a" },
    { id: "yellow", name: "Yellow", value: "#d4ad2c" },
    { id: "green", name: "Green", value: "#45a866" },
    { id: "teal", name: "Teal", value: "#36a3a3" },
  ];
  const ICONS = ["🏠", "💼", "🎮", "📚", "🎨", "🛒", "✈️", "🎵", "⭐", "🔬", "💡", "🌱"];
  const DEFAULT_SPACE = { name: "Home", icon: "🏠", color: "grey" };

  const colorValue = (id) => COLORS.find((c) => c.id === id)?.value ?? null;
  const newId = () => Services.uuid.generateUUID().toString().slice(1, 9);
  const firstGrapheme = (text) => {
    const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text.trim());
    return [...seg][0]?.segment ?? "";
  };

  // The space list.
  function valid(space) {
    return space && typeof space.id === "string" && space.id && typeof space.name === "string";
  }

  function readSpaces() {
    let list = [];
    try {
      list = JSON.parse(Services.prefs.getStringPref(LIST_PREF, "[]"));
    } catch (e) {
      win.console.error("arc spaces: bad pref", LIST_PREF, e);
    }
    list = Array.isArray(list) ? list.filter(valid) : [];
    return list.map((s) => ({
      id: s.id,
      name: s.name,
      icon: typeof s.icon === "string" && s.icon ? s.icon : "•",
      color: COLORS.some((c) => c.id === s.color) ? s.color : "grey",
      container: containerId(s.container),
    }));
  }

  // A userContextId (> 0) or 0 (no container).
  function containerId(value) {
    const id = Number(value);
    return Number.isInteger(id) && id > 0 ? id : 0;
  }

  function writeSpaces(list) {
    Services.prefs.setStringPref(LIST_PREF, JSON.stringify(list));
  }

  let spaces = readSpaces();
  if (!spaces.length) {
    spaces = [{ id: newId(), ...DEFAULT_SPACE }];
    writeSpaces(spaces);
  }
  const getSpace = (id) => spaces.find((s) => s.id === id) ?? null;

  // Tab and window state.
  let activeId = null;

  // Both tabs of a split view (arc-split-view.uc.js) are in the space of the first tab.
  function spaceOf(tab) {
    const ref = tab.splitview?.tabs[0] ?? tab;
    const id = SessionStore.getCustomTabValue(ref, TAB_KEY);
    return getSpace(id) ? id : spaces[0].id;
  }

  function assign(tab, id) {
    if (SessionStore.getCustomTabValue(tab, TAB_KEY) !== id) {
      SessionStore.setCustomTabValue(tab, TAB_KEY, id);
    }
  }

  function setActive(id) {
    activeId = id;
    SessionStore.setCustomWindowValue(win, WINDOW_KEY, id);
  }

  function readActive() {
    const saved = SessionStore.getCustomWindowValue(win, WINDOW_KEY);
    return getSpace(saved) ? saved : spaces[0].id;
  }

  const isKeeper = (tab) => SessionStore.getCustomTabValue(tab, KEEPER_KEY) === "1";
  // An open Peek (arc-peek.uc.js) is a hidden tab. It stays hidden and is no tab of the space list.
  const isPeek = (tab) => tab.hasAttribute("arc-peek-tab");
  const spaceTabs = (id) =>
    gBrowser.tabs.filter((t) => !t.pinned && !t.closing && !isKeeper(t) && !isPeek(t) && spaceOf(t) === id);

  // The space of a Firefox tab group: the space of its keeper tab, else of its first tab.
  function groupSpace(group) {
    const tabs = group.tabs.filter((t) => !t.closing);
    const ref = tabs.find(isKeeper) ?? tabs[0];
    return ref ? spaceOf(ref) : activeId;
  }

  // Essentials grids. A grid is a userContextId (0 = the default grid).
  const perContainer = () => Services.prefs.getBoolPref(GRID_PREF, true);
  // The container of a space. A container that the user removed counts as none.
  function spaceContainer(id) {
    const c = getSpace(id)?.container ?? 0;
    return c && (win.arcSpaceContainers?.exists(c) ?? true) ? c : 0;
  }
  function spaceGrid(id) {
    return perContainer() ? spaceContainer(id) : 0;
  }
  function gridOf(tab) {
    const c = tab.userContextId || 0;
    return perContainer() && c && spaces.some((s) => spaceContainer(s.id) === c) ? c : 0;
  }
  // A space that shows a grid: the active space, else the first one.
  function spaceForGrid(grid) {
    if (spaceGrid(activeId) === grid) {
      return activeId;
    }
    return spaces.find((s) => spaceGrid(s.id) === grid)?.id ?? null;
  }

  // Hide or show the Essentials of other grids. A selected tab stays visible until another tab is selected
  // (like Firefox hideTab). Only the hidden attribute that this script set is removed.
  // The hidden Essentials go to the end of the pinned tabs, in their order. So the visible Essentials are
  // the first pinned tabs, and the drag code can use the visible count (see pinnedTabCount below).
  // The order in each grid stays the same.
  function applyGrid() {
    const grid = spaceGrid(activeId);
    let changed = false;
    const pinned = gBrowser.tabs.filter((t) => t.pinned && !t.closing);
    for (const tab of pinned) {
      const show = gridOf(tab) === grid;
      if (show && tab.hasAttribute(OTHER_GRID)) {
        tab.removeAttribute(OTHER_GRID);
        tab.removeAttribute("hidden");
        changed = true;
      } else if (!show && !tab.selected && !tab.hidden) {
        tab.setAttribute(OTHER_GRID, "true");
        tab.setAttribute("hidden", "true");
        gBrowser.replaceInSuccession(tab, gBrowser.getSuccessor(tab));
        gBrowser.setSuccessor(tab, null);
        changed = true;
      }
    }
    const hidden = pinned.filter((t) => t.hasAttribute(OTHER_GRID));
    const firstHidden = pinned.findIndex((t) => t.hasAttribute(OTHER_GRID));
    if (firstHidden >= 0 && pinned.slice(firstHidden).some((t) => !t.hasAttribute(OTHER_GRID))) {
      for (const tab of hidden) {
        const last = gBrowser.tabs.filter((t) => t.pinned).at(-1);
        if (last !== tab) {
          gBrowser.moveTabAfter(tab, last);
        }
      }
      changed = true;
    }
    if (changed) {
      gBrowser.tabContainer._invalidateCachedVisibleTabs();
    }
  }

  // The Firefox drag code mixes indexes in the visible tab strip (dragAndDropElements, visibleTabs) with
  // gBrowser.pinnedTabCount, which also counts hidden pinned tabs. While a drag handler runs,
  // pinnedTabCount gives only the pinned tabs that are not in another grid (they are the first pinned tabs).
  let dragDepth = 0;
  const countDesc = (() => {
    let proto = Object.getPrototypeOf(gBrowser);
    while (proto && !Object.getOwnPropertyDescriptor(proto, "pinnedTabCount")) {
      proto = Object.getPrototypeOf(proto);
    }
    return proto ? Object.getOwnPropertyDescriptor(proto, "pinnedTabCount") : null;
  })();
  if (countDesc?.get) {
    Object.defineProperty(gBrowser, "pinnedTabCount", {
      configurable: true,
      get() {
        const count = countDesc.get.call(this);
        if (!dragDepth) {
          return count;
        }
        return this.tabs.slice(0, count).filter((t) => !t.hasAttribute(OTHER_GRID)).length;
      },
    });
  }
  const dnd = gBrowser.tabContainer.tabDragAndDrop;
  for (const name of ["handle_dragstart", "handle_dragover", "handle_drop", "handle_dragend", "handle_dragleave"]) {
    const firefoxHandler = dnd?.[name];
    if (typeof firefoxHandler !== "function") {
      continue;
    }
    dnd[name] = function (...args) {
      dragDepth++;
      try {
        return firefoxHandler.apply(this, args);
      } finally {
        dragDepth--;
      }
    };
  }

  // Show the tabs of the active space, hide the others. A tab with an unknown space joins the first space.
  function apply() {
    if (!getSpace(activeId)) {
      setActive(spaces[0].id);
    }
    const selected = gBrowser.selectedTab;
    if (!selected.pinned && spaceOf(selected) !== activeId) {
      // For example a space was deleted in another window. Follow the selected tab.
      setActive(spaceOf(selected));
    }
    applyGrid();
    for (const tab of gBrowser.tabs) {
      if (tab.pinned || tab.closing) {
        continue;
      }
      if (tab.hasAttribute(OTHER_GRID)) {
        // An Essential of another grid was unpinned. hideTab and showTab below decide again.
        tab.removeAttribute(OTHER_GRID);
        tab.removeAttribute("hidden");
        gBrowser.tabContainer._invalidateCachedVisibleTabs();
      }
      assign(tab, spaceOf(tab));
      if (isPeek(tab)) {
        continue;
      }
      if (spaceOf(tab) === activeId && !isKeeper(tab)) {
        gBrowser.showTab(tab);
      } else {
        gBrowser.hideTab(tab);
      }
    }
    for (const group of gBrowser.tabContainer.allGroups ?? []) {
      group.toggleAttribute("arc-other-space", groupSpace(group) !== activeId);
    }
    render();
  }

  function openTabInActiveSpace() {
    const tab = gBrowser.addTrustedTab(win.BROWSER_NEW_TAB_URL);
    assign(tab, activeId);
    gBrowser.selectedTab = tab;
    return tab;
  }

  // Switch the window to a space. The last used tab of that space gets the focus.
  // An empty space gets a new tab. A selected pinned tab stays selected when the space shows its grid.
  function switchTo(id) {
    if (!getSpace(id)) {
      return false;
    }
    if (id === activeId) {
      return true;
    }
    setActive(id);
    const tabs = spaceTabs(id);
    const selected = gBrowser.selectedTab;
    if (!selected.pinned || gridOf(selected) !== spaceGrid(id)) {
      if (tabs.length) {
        const last = tabs.reduce((a, b) => ((b.lastAccessed || 0) > (a.lastAccessed || 0) ? b : a));
        gBrowser.showTab(last);
        gBrowser.selectedTab = last;
      } else {
        openTabInActiveSpace();
      }
    }
    apply();
    return true;
  }

  function switchToIndex(index) {
    const space = spaces[index];
    if (space) {
      switchTo(space.id);
    }
  }

  // options.container: "ask" (default), "reopen" or "keep" for a tab in another container than the space,
  // or "skip" (the caller checks the containers itself). See arc-space-containers.uc.js.
  function moveTab(tab, id, { container = "ask" } = {}) {
    if (!getSpace(id) || tab.pinned) {
      return;
    }
    const tabs = tab.splitview ? tab.splitview.tabs : [tab];
    moveTabNow(tab, id);
    if (container !== "skip") {
      win.arcSpaceContainers?.afterMove(tabs, id, container);
    }
  }

  function moveTabNow(tab, id) {
    // A split view moves as one unit: both tabs go to the space.
    const tabs = tab.splitview ? tab.splitview.tabs : [tab];
    // A folder belongs to one space. The tab leaves its folder first.
    if (tab.group && groupSpace(tab.group) !== id) {
      if (tab.splitview) {
        gBrowser.ungroupSplitView(tab.splitview);
      } else {
        gBrowser.ungroupTab(tab);
      }
    }
    const wasSelected = tabs.some((t) => t.selected);
    for (const t of tabs) {
      assign(t, id);
    }
    if (id === activeId) {
      apply();
      return;
    }
    if (wasSelected) {
      const others = spaceTabs(activeId);
      if (others.length) {
        gBrowser.selectedTab = others.reduce((a, b) => ((b.lastAccessed || 0) > (a.lastAccessed || 0) ? b : a));
      } else {
        openTabInActiveSpace();
      }
    }
    apply();
  }

  // Space list changes. Each one writes the pref; every window then updates (pref observer).
  function createSpace({ name, icon, color, container = 0 }) {
    const space = {
      id: newId(),
      name: name.trim() || "Space",
      icon: firstGrapheme(icon || "") || ICONS[spaces.length % ICONS.length],
      color: COLORS.some((c) => c.id === color) ? color : "grey",
      container: containerId(container),
    };
    spaces = [...spaces, space];
    writeSpaces(spaces);
    return space;
  }

  function updateSpace(id, changes) {
    const next = { ...changes };
    if ("name" in next) {
      next.name = next.name.trim() || getSpace(id)?.name || "Space";
    }
    if ("icon" in next) {
      next.icon = firstGrapheme(next.icon || "") || getSpace(id)?.icon || "•";
    }
    if ("color" in next && !COLORS.some((c) => c.id === next.color)) {
      delete next.color;
    }
    if ("container" in next) {
      next.container = containerId(next.container);
    }
    spaces = spaces.map((s) => (s.id === id ? { ...s, ...next } : s));
    writeSpaces(spaces);
  }

  // tabs: "move" (to the first other space) or "close". The last space cannot be deleted.
  function removeSpace(id, tabs = "move") {
    if (!getSpace(id) || spaces.length < 2) {
      return false;
    }
    const remaining = spaces.filter((s) => s.id !== id);
    const target = remaining[0].id;
    const orphans = spaceTabs(id);
    if (activeId === id) {
      switchTo(target);
    }
    if (tabs === "close") {
      gBrowser.removeTabs(orphans, { animate: false, skipPermitUnload: false });
    } else {
      for (const tab of orphans) {
        assign(tab, target);
      }
    }
    spaces = remaining;
    writeSpaces(spaces);
    // The rules of the space go too (arc-space-rules.uc.js).
    win.arcSpaceRules?.removeSpaceRules(id);
    apply();
    return true;
  }

  // The question before a delete. Tests replace arcSpaces.ask.
  // Returns "move", "close" or null (cancel).
  function askDelete(space, tabCount, target) {
    const ps = Services.prompt;
    if (!tabCount) {
      return ps.confirm(win, "Delete Space", `Delete the space "${space.name}"?`) ? "move" : null;
    }
    // Button 1 is Cancel: closing the dialog also returns 1.
    const flags =
      ps.BUTTON_POS_0 * ps.BUTTON_TITLE_IS_STRING +
      ps.BUTTON_POS_1 * ps.BUTTON_TITLE_CANCEL +
      ps.BUTTON_POS_2 * ps.BUTTON_TITLE_IS_STRING +
      ps.BUTTON_POS_0_DEFAULT;
    const tabsText = tabCount === 1 ? "1 tab" : `${tabCount} tabs`;
    const button = ps.confirmEx(
      win,
      "Delete Space",
      `The space "${space.name}" has ${tabsText}. Move them to "${target.name}" or close them?`,
      flags,
      "Move Tabs",
      null,
      "Close Tabs",
      null,
      {}
    );
    return { 0: "move", 2: "close" }[button] ?? null;
  }

  function deleteWithPrompt(id) {
    const space = getSpace(id);
    if (!space || spaces.length < 2) {
      return null;
    }
    const target = spaces.find((s) => s.id !== id);
    const choice = api.ask(space, spaceTabs(id).length, target);
    if (choice) {
      removeSpace(id, choice);
    }
    return choice;
  }

  // The space row under the tab list. It is a second element in the "tabstrip" slot of sidebar-main.
  const sidebarMain = document.querySelector("sidebar-main");
  const bar = document.createXULElement("hbox");
  bar.id = "arc-spaces-bar";
  bar.setAttribute("slot", "tabstrip");
  bar.setAttribute("align", "center");
  const iconsBox = document.createXULElement("hbox");
  iconsBox.id = "arc-spaces-icons";
  iconsBox.setAttribute("align", "center");
  const addButton = document.createXULElement("toolbarbutton");
  addButton.id = "arc-spaces-add";
  addButton.className = "arc-space-button";
  addButton.setAttribute("label", "+");
  addButton.setAttribute("tooltiptext", "New Space");
  addButton.addEventListener("command", () => openForm(null, addButton));
  bar.append(iconsBox, addButton);
  sidebarMain?.append(bar);

  // Too many icons for the row: the other spaces become dots. The row scrolls if the dots do not fit too.
  function iconWidth() {
    const style = win.getComputedStyle(iconsBox);
    const size = parseFloat(style.getPropertyValue("--arc-space-button-size")) || 28;
    return size + (parseFloat(style.columnGap) || 0);
  }
  function updateCompact() {
    const width = iconsBox.clientWidth;
    if (width > 0) {
      iconsBox.toggleAttribute("compact", spaces.length * iconWidth() > width);
    }
    iconsBox.querySelector(".arc-space-button[active]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  new win.ResizeObserver(updateCompact).observe(iconsBox);
  // A vertical mouse wheel scrolls the row.
  iconsBox.addEventListener(
    "wheel",
    (event) => {
      if (iconsBox.scrollWidth > iconsBox.clientWidth && Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
        iconsBox.scrollLeft += event.deltaY;
        event.preventDefault();
      }
    },
    { passive: false }
  );

  function render() {
    iconsBox.replaceChildren(
      ...spaces.map((space, i) => {
        const button = document.createXULElement("toolbarbutton");
        button.className = "arc-space-button";
        button.dataset.spaceId = space.id;
        button.setAttribute("label", space.icon);
        const key = i < MAX_SHORTCUTS ? ` (${SHORTCUT_LABEL}${i + 1})` : "";
        button.setAttribute("tooltiptext", space.name + key);
        button.toggleAttribute("active", space.id === activeId);
        const color = colorValue(space.color);
        if (color) {
          button.style.setProperty("--arc-space-dot", color);
        }
        return button;
      })
    );
    updateCompact();
    const space = getSpace(activeId);
    const color = colorValue(space?.color);
    if (color) {
      root.style.setProperty("--arc-space-color", color);
    } else {
      root.style.removeProperty("--arc-space-color");
    }
    root.toggleAttribute("arc-space-colored", !!color);
    root.setAttribute("arc-space", activeId ?? "");
    renderTabMenu();
    // The space header and the divider of arc-space-pins.uc.js follow the active space.
    win.arcSpacePins?.refresh();
  }

  iconsBox.addEventListener("click", (event) => {
    const id = event.target.closest?.(".arc-space-button")?.dataset.spaceId;
    if (id && event.button === 0) {
      switchTo(id);
    }
  });

  // Right-click and Ctrl+click (macOS) on the row. An icon opens the menu of its space. The empty row
  // and "+" open the menu of the active space. The XUL "context" attribute does not work here:
  // the contextmenu listener of sidebar-main on #sidebar-container calls preventDefault() for
  // targets it does not know. So this listener opens the menu and stops the event first.
  bar.addEventListener("contextmenu", (event) => {
    const button = event.target.closest?.("[data-space-id]");
    event.preventDefault();
    event.stopPropagation();
    // The context menu key gives no mouse position.
    const atPointer = event.screenX || event.screenY;
    openSpaceMenu(button?.dataset.spaceId ?? activeId, button ?? bar, atPointer ? event : null);
  });

  // The create and edit form.
  const panel = document.createXULElement("panel");
  panel.id = "arc-space-panel";
  panel.setAttribute("type", "arrow");
  panel.setAttribute("orient", "vertical");
  panel.setAttribute("role", "dialog");
  const form = document.createElementNS(XHTML, "form");
  form.id = "arc-space-form";
  const title = document.createElementNS(XHTML, "h2");
  const nameInput = document.createElementNS(XHTML, "input");
  nameInput.id = "arc-space-name";
  nameInput.placeholder = "Space name";
  nameInput.setAttribute("maxlength", "40");
  const iconRow = document.createElementNS(XHTML, "div");
  iconRow.className = "arc-space-form-row";
  const iconInput = document.createElementNS(XHTML, "input");
  iconInput.id = "arc-space-icon";
  iconInput.title = "Icon: type or paste an emoji";
  const iconChoices = document.createElementNS(XHTML, "div");
  iconChoices.className = "arc-space-choices";
  for (const icon of ICONS) {
    const b = document.createElementNS(XHTML, "button");
    b.type = "button";
    b.textContent = icon;
    b.addEventListener("click", () => {
      iconInput.value = icon;
    });
    iconChoices.append(b);
  }
  iconRow.append(iconInput, iconChoices);
  const colorRow = document.createElementNS(XHTML, "div");
  colorRow.className = "arc-space-choices arc-space-colors";
  let formColor = "grey";
  for (const color of COLORS) {
    const b = document.createElementNS(XHTML, "button");
    b.type = "button";
    b.title = color.name;
    b.dataset.color = color.id;
    b.style.setProperty("--swatch", color.value ?? "var(--arc-swatch-grey)");
    b.addEventListener("click", () => setFormColor(color.id));
    colorRow.append(b);
  }
  function setFormColor(id) {
    formColor = id;
    for (const b of colorRow.children) {
      b.toggleAttribute("selected", b.dataset.color === id);
    }
  }
  const actions = document.createElementNS(XHTML, "div");
  actions.className = "arc-space-form-actions";
  const cancel = document.createElementNS(XHTML, "button");
  cancel.type = "button";
  cancel.textContent = "Cancel";
  cancel.addEventListener("click", () => panel.hidePopup());
  const submit = document.createElementNS(XHTML, "button");
  submit.type = "submit";
  submit.className = "primary";
  actions.append(cancel, submit);
  form.append(title, nameInput, iconRow, colorRow, actions);
  panel.append(form);
  document.getElementById("mainPopupSet").append(panel);

  let editingId = null;
  function openForm(id, anchor) {
    const space = id ? getSpace(id) : null;
    editingId = space?.id ?? null;
    title.textContent = space ? "Edit Space" : "New Space";
    submit.textContent = space ? "Save" : "Create";
    nameInput.value = space?.name ?? "";
    iconInput.value = space?.icon ?? ICONS[spaces.length % ICONS.length];
    setFormColor(space?.color ?? COLORS[1 + (spaces.length % (COLORS.length - 1))].id);
    panel.openPopup(anchor ?? bar, "before_start", 0, 0, false, false);
  }
  panel.addEventListener("popupshown", () => {
    nameInput.focus();
    nameInput.select();
  });

  function submitForm() {
    const values = { name: nameInput.value, icon: iconInput.value, color: formColor };
    let id = editingId;
    if (id) {
      updateSpace(id, values);
    } else {
      id = createSpace(values).id;
    }
    panel.hidePopup();
    switchTo(id);
    return id;
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitForm();
  });

  // The context menu of a space icon.
  const menu = document.createXULElement("menupopup");
  menu.id = "arc-space-menu";
  const menuItem = (id, label, onCommand) => {
    const item = document.createXULElement("menuitem");
    item.id = id;
    item.setAttribute("label", label);
    item.addEventListener("command", onCommand);
    return item;
  };
  // The space of the open menu. Set by openSpaceMenu (right-click, Ctrl+click).
  let menuSpace = null;
  const menuSpaceId = () => menuSpace;
  function openSpaceMenu(id, anchor, event = null) {
    if (!getSpace(id)) {
      return false;
    }
    menuSpace = id;
    if (event) {
      menu.openPopupAtScreen(event.screenX, event.screenY, true, event);
    } else {
      menu.openPopup(anchor, "before_start", 0, 0, false, false);
    }
    return true;
  }
  const colorMenu = document.createXULElement("menu");
  colorMenu.id = "arc-space-menu-color";
  colorMenu.setAttribute("label", "Colour");
  const colorPopup = document.createXULElement("menupopup");
  for (const color of COLORS) {
    const item = menuItem(`arc-space-menu-color-${color.id}`, color.name, () => {
      updateSpace(menuSpaceId(), { color: color.id });
    });
    item.setAttribute("type", "radio");
    item.dataset.color = color.id;
    colorPopup.append(item);
  }
  colorMenu.append(colorPopup);
  const deleteItem = menuItem("arc-space-menu-delete", "Delete Space…", () => deleteWithPrompt(menuSpaceId()));
  menu.append(
    menuItem("arc-space-menu-rename", "Rename…", () => {
      const id = menuSpaceId();
      openForm(id, iconsBox.querySelector(`[data-space-id="${id}"]`) ?? bar);
    }),
    colorMenu,
    document.createXULElement("menuseparator"),
    deleteItem
  );
  menu.addEventListener("popupshowing", (event) => {
    if (event.target !== menu) {
      return;
    }
    // Opened by other code at an icon (menu.openPopup(icon)): use the space of that icon.
    const nodeSpace = (menu.triggerNode ?? menu.anchorNode)?.closest?.("[data-space-id]")?.dataset.spaceId;
    if (nodeSpace) {
      menuSpace = nodeSpace;
    }
    const space = getSpace(menuSpaceId());
    if (!space) {
      event.preventDefault();
      return;
    }
    deleteItem.disabled = spaces.length < 2;
    for (const item of colorPopup.children) {
      item.setAttribute("checked", String(item.dataset.color === space.color));
    }
  });
  document.getElementById("mainPopupSet").append(menu);

  // "Move to Space" in the tab context menu.
  const tabMenu = document.getElementById("tabContextMenu");
  const moveMenu = document.createXULElement("menu");
  moveMenu.id = "arc-move-to-space";
  moveMenu.setAttribute("label", "Move to Space");
  const movePopup = document.createXULElement("menupopup");
  moveMenu.append(movePopup);
  tabMenu?.querySelector("#context_moveTabOptions")?.after(moveMenu);
  if (tabMenu && !moveMenu.parentNode) {
    tabMenu.prepend(moveMenu);
  }

  function renderTabMenu() {
    movePopup.replaceChildren(
      ...spaces.map((space) => {
        const item = menuItem(`arc-move-to-space-${space.id}`, `${space.icon}  ${space.name}`, () => {
          const tabs = win.TabContextMenu?.contextTab?.multiselected
            ? gBrowser.selectedTabs
            : [win.TabContextMenu?.contextTab].filter(Boolean);
          const moved = [];
          for (const tab of tabs) {
            if (!tab.pinned && spaceOf(tab) !== space.id) {
              moveTab(tab, space.id, { container: "skip" });
              moved.push(...(tab.splitview ? tab.splitview.tabs : [tab]));
            }
          }
          // One question for all tabs.
          win.arcSpaceContainers?.afterMove([...new Set(moved)], space.id, "ask");
        });
        item.dataset.spaceId = space.id;
        return item;
      })
    );
  }
  tabMenu?.addEventListener("popupshowing", (event) => {
    if (event.target !== tabMenu) {
      return;
    }
    const tab = win.TabContextMenu?.contextTab;
    moveMenu.hidden = !tab || tab.pinned || spaces.length < 2;
    const current = tab ? spaceOf(tab) : null;
    for (const item of movePopup.children) {
      item.disabled = item.dataset.spaceId === current;
    }
  });

  // Ctrl+1..9. A key added to an existing keyset does not fire; a new keyset does (see floating-urlbar.uc.js).
  const keyset = document.createXULElement("keyset");
  keyset.id = "arc-spaces-keyset";
  const commandSet = document.getElementById("mainCommandSet");
  for (let i = 1; i <= MAX_SHORTCUTS; i++) {
    const command = document.createXULElement("command");
    command.id = `cmd_arcSpace${i}`;
    command.addEventListener("command", () => switchToIndex(i - 1));
    commandSet.append(command);
    const key = document.createXULElement("key");
    key.id = `key_arcSpace${i}`;
    key.setAttribute("key", String(i));
    key.setAttribute("modifiers", SHORTCUT_MODIFIERS);
    key.setAttribute("command", command.id);
    keyset.append(key);
  }
  document.getElementById("mainKeyset").after(keyset);

  // Tab events.
  const container = gBrowser.tabContainer;
  container.addEventListener("TabOpen", (event) => {
    // Session restore and Undo Close Tab put the saved value back after this (SSTabRestoring).
    assign(event.target, activeId);
    scheduleApply();
  });
  container.addEventListener("SSTabRestoring", scheduleApply);
  // A tab that joins a group (drag, "Add Tab to Group", "Move to Folder") joins the space of the group.
  // Not during session restore: then the saved values are already right and arrive later.
  let restoring = false;
  win.addEventListener("SSWindowRestoring", () => {
    restoring = true;
  });
  container.addEventListener("TabGrouped", (event) => {
    const tab = event.detail;
    const group = event.target;
    if (restoring || !tab || isKeeper(tab)) {
      return;
    }
    win.setTimeout(() => {
      if (tab.group === group && !tab.closing) {
        assign(tab, groupSpace(group));
        apply();
      }
    }, 0);
  });
  container.addEventListener("TabUngrouped", scheduleApply);
  container.addEventListener("TabGroupCreate", scheduleApply);

  // Firefox counts the label of every tab group as a drag and drop target, also when all its tabs are hidden.
  // Skip the groups of other spaces and the hidden subfolder rows (arc-folders.uc.js).
  // Number the rest again (the drop code uses elementIndex).
  function filterOtherSpaceLabels(name) {
    let proto = Object.getPrototypeOf(container);
    let desc = null;
    while (proto && !(desc = Object.getOwnPropertyDescriptor(proto, name))) {
      proto = Object.getPrototypeOf(proto);
    }
    if (!desc?.get) {
      return;
    }
    Object.defineProperty(container, name, {
      configurable: true,
      get() {
        const items = desc.get.call(this);
        const otherLabel = (el) =>
          el.classList?.contains("tab-group-label") &&
          (el.group?.hasAttribute("arc-other-space") || el.group?.hasAttribute("arc-folder-hidden"));
        if (!items.some(otherLabel)) {
          return items;
        }
        const out = items.filter((el) => !otherLabel(el));
        if (name === "dragAndDropElements") {
          out.forEach((el, i) => {
            el.elementIndex = i;
          });
        }
        return out;
      },
    });
  }
  filterOtherSpaceLabels("dragAndDropElements");
  filterOtherSpaceLabels("ariaFocusableItems");
  container.addEventListener("TabSelect", () => {
    const tab = gBrowser.selectedTab;
    if (!tab.pinned && spaceOf(tab) !== activeId) {
      switchTo(spaceOf(tab));
    } else if (tab.pinned && gridOf(tab) !== spaceGrid(activeId)) {
      // An Essential of another grid (Cmd+L tab switch, a script): go to a space that shows its grid.
      const target = spaceForGrid(gridOf(tab));
      if (target) {
        switchTo(target);
      }
    }
    // The tab that was selected can now be hidden (an Essential of another grid).
    applyGrid();
  });
  container.addEventListener("TabPinned", scheduleApply);
  container.addEventListener("TabUnpinned", (event) => {
    assign(event.target, activeId);
    scheduleApply();
  });
  // Firefox 160 closes the window when the last *visible* tab closes, also when hidden tabs exist
  // (Tabbrowser #isLastTabInWindow). The tabs of the other spaces would go with it.
  // So before the last visible tab goes, open a new tab in the active space. TabClose is too late:
  // Firefox decides before it fires. All closes go through removeTab; a move to another window
  // goes through swapBrowsersAndCloseOther of the receiving window (that window runs this script too).
  function keepWindowOpen(tab) {
    if (!tab || tab.hidden || tab.closing || !gBrowser.tabs.includes(tab)) {
      return;
    }
    const otherVisible = gBrowser.tabs.some((t) => t !== tab && !t.hidden && !t.closing);
    const hidden = gBrowser.tabs.some((t) => t !== tab && t.hidden && !t.closing);
    if (!otherVisible && hidden) {
      const placeholder = gBrowser.addTrustedTab(win.BROWSER_NEW_TAB_URL, { skipAnimation: true });
      assign(placeholder, activeId);
    }
  }
  const firefoxRemoveTab = gBrowser.removeTab;
  gBrowser.removeTab = function (tab, ...rest) {
    keepWindowOpen(tab);
    return firefoxRemoveTab.call(this, tab, ...rest);
  };
  const firefoxSwap = gBrowser.swapBrowsersAndCloseOther;
  gBrowser.swapBrowsersAndCloseOther = function (ourTab, otherTab, ...rest) {
    otherTab?.ownerGlobal?.arcSpaces?.keepWindowOpen?.(otherTab);
    return firefoxSwap.call(this, ourTab, otherTab, ...rest);
  };
  win.addEventListener("SSWindowRestored", () => {
    restoring = false;
    activeId = readActive();
    apply();
  });

  let applyQueued = false;
  function scheduleApply() {
    if (applyQueued) {
      return;
    }
    applyQueued = true;
    win.setTimeout(() => {
      applyQueued = false;
      apply();
    }, 0);
  }

  // Another window changed the list.
  const prefObserver = {
    observe() {
      spaces = readSpaces();
      if (!spaces.length) {
        return;
      }
      scheduleApply();
    },
  };
  Services.prefs.addObserver(LIST_PREF, prefObserver);
  const gridObserver = { observe: () => scheduleApply() };
  Services.prefs.addObserver(GRID_PREF, gridObserver);
  win.addEventListener(
    "unload",
    () => {
      Services.prefs.removeObserver(LIST_PREF, prefObserver);
      Services.prefs.removeObserver(GRID_PREF, gridObserver);
    },
    { once: true }
  );

  activeId = readActive();
  setActive(activeId);
  apply();

  const api = {
    spaces: () => spaces.map((s) => ({ ...s })),
    active: () => activeId,
    spaceOf,
    spaceTabs: (id) => spaceTabs(id),
    switchTo,
    switchToIndex,
    createSpace,
    updateSpace,
    removeSpace,
    deleteWithPrompt,
    moveTab,
    groupSpace,
    isKeeper,
    keepWindowOpen,
    refresh: scheduleApply,
    applyNow: apply,
    essentialsPerContainer: perContainer,
    spaceGrid,
    gridOf,
    spaceForGrid,
    openForm,
    openSpaceMenu,
    menuSpace: menuSpaceId,
    submitForm,
    ask: askDelete,
    colors: COLORS.map((c) => ({ ...c })),
    shortcutModifiers: SHORTCUT_MODIFIERS,
  };
  win.arcSpaces = api;
})(this);
