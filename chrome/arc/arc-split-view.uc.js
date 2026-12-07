// arc-firefox: split view, like Arc. Style: arc-split-view.uc.css.
// Decision: docs/decisions/0012-split-view.md. Loaded into each browser window by autoconfig/config.js.
//
// Firefox 160 has a native split view (pref browser.tabs.splitView.enabled): two tabs in one
// <tab-split-view-wrapper> row, two panels side by side, a splitter to resize, session restore.
// This script adds only what the Arc behaviour needs:
// - Ctrl+Shift+= opens a split view (Arc shortcut): two selected tabs, or the current tab and a new pane.
//   The new pane is the Firefox tab picker (about:opentabs) with the Cmd+L box open: type a URL or pick a tab.
//   Ctrl+Shift+- separates the split view; both tabs stay. Alt+Shift on Linux and Windows.
// - Both tabs of a split view are in the same space (arc-spaces.uc.js) and in the same section
//   (arc-space-pins.uc.js): the first tab (left pane) gives its values to the other tab.
// - Cmd+W closes the focused pane only. The other tab stays as a normal tab and gets the focus.
//   A pinned tab of a space leaves the split view and goes back to its pinned URL (arc-essentials.uc.js).
// - Peek (arc-peek.uc.js) keeps both panes visible under the Peek, and its "Open in Split View" button
//   calls open() here.
// - Drag to split (Arc): hold a dragged tab over the middle of another tab, or drop it on the left or right
//   half of the page. The tab and the other tab open as a split view.
"use strict";
(function arcSplitView(win) {
  const { document, gBrowser, SessionStore } = win;
  const root = document.documentElement;
  if (!gBrowser || !SessionStore || win.arcSplitView) {
    return;
  }
  if ((root.getAttribute("chromehidden") || "").includes("toolbar")) {
    return;
  }

  const IS_MAC = Services.appinfo.OS === "Darwin";
  // Arc: Ctrl+Shift+= adds a split view, Ctrl+Shift+- closes it. On Linux and Windows, Ctrl+Shift+= is a
  // Firefox zoom key (accel is Ctrl), so the keys use Alt+Shift there. Change these values to rebind.
  const MODIFIERS = IS_MAC ? "control,shift" : "alt,shift";
  // With Shift, a US keyboard sends "+" and "_". Each key has both characters.
  const ADD_KEYS = ["=", "+"];
  const SEPARATE_KEYS = ["-", "_"];
  const ENABLED_PREF = "browser.tabs.splitView.enabled";
  const SPACE_KEY = "arcSpace";
  const PIN_KEY = "arcSpacePinned";
  const PICKER_URL = "about:opentabs";

  const container = gBrowser.tabContainer;
  const enabled = () => Services.prefs.getBoolPref(ENABLED_PREF, true);
  const essentials = () => win.arcEssentials;
  const isSplit = (el) => el?.tagName === "tab-split-view-wrapper";

  // Both tabs of a split view: the same space and the same section. The first tab gives the values.
  function sync(splitview) {
    const tabs = splitview?.tabs?.filter((t) => !t.closing) ?? [];
    if (tabs.length < 2) {
      return;
    }
    const [first, ...others] = tabs;
    copyValues(first, others);
    win.arcSpaces?.refresh();
    win.arcSpacePins?.refresh();
  }

  // Give the space and the section of one tab to other tabs.
  function copyValues(first, others) {
    for (const key of [SPACE_KEY, PIN_KEY]) {
      const value = SessionStore.getCustomTabValue(first, key);
      for (const tab of others) {
        const now = SessionStore.getCustomTabValue(tab, key);
        if (value && now !== value) {
          SessionStore.setCustomTabValue(tab, key, value);
        } else if (!value && now) {
          SessionStore.deleteCustomTabValue(tab, key);
        }
      }
    }
    // A space pin keeps its pinned URL (arc-essentials.uc.js); the other pane becomes a pin too.
    const pinned = SessionStore.getCustomTabValue(first, PIN_KEY) === "1";
    for (const tab of others) {
      if (pinned) {
        essentials()?.adopt(tab);
      } else {
        essentials()?.forget(tab);
      }
    }
  }

  function syncAll() {
    for (const splitview of gBrowser.splitViews ?? []) {
      sync(splitview);
    }
  }

  // The tabs that can go into a split view: not pinned (Essentials), not a Peek, not a folder keeper.
  const splittable = (tab) =>
    !!tab &&
    !tab.pinned &&
    !tab.closing &&
    !tab.hidden &&
    !tab.splitview &&
    !tab.hasAttribute("arc-peek-tab") &&
    !win.arcSpaces?.isKeeper(tab);

  // Open a split view.
  // - tabs: two tabs. They go into one split view, at the place of the first tab.
  // - no tabs: two selected tabs, else the current tab and a new pane with the tab picker.
  // Options: focus (the tab to select), at (the split view goes to the place of this tab, default: the first tab),
  // lead (this tab gives its space and section to the other tab, default: the first tab), trigger (telemetry).
  // Returns the split view, or null.
  function open(tabs = null, { focus = null, ask = true, at = null, lead = null, trigger = "menu_open" } = {}) {
    if (!enabled()) {
      return null;
    }
    if (!tabs) {
      const selected = gBrowser.selectedTabs.filter(splittable);
      if (gBrowser.multiSelectedTabsCount >= 2 && selected.length === 2) {
        tabs = selected;
      }
    }
    if (tabs) {
      tabs = tabs.slice(0, 2);
      if (tabs.length !== 2 || !tabs.every(splittable)) {
        return null;
      }
      if (lead && tabs.includes(lead)) {
        copyValues(lead, tabs.filter((t) => t !== lead));
      }
      const insertBefore = at && tabs.includes(at) ? at : tabs[0];
      const splitview = gBrowser.addTabSplitView(tabs, { insertBefore, trigger });
      if (splitview) {
        sync(splitview);
        gBrowser.selectedTab = focus && tabs.includes(focus) ? focus : tabs[0];
      }
      return splitview;
    }
    const current = gBrowser.selectedTab;
    if (!splittable(current)) {
      return null;
    }
    const picker = gBrowser.addTrustedTab(PICKER_URL, { skipAnimation: true });
    const splitview = gBrowser.addTabSplitView([current, picker], { insertBefore: current, trigger: "menu_add" });
    if (!splitview) {
      gBrowser.removeTab(picker, { animate: false, skipSessionStore: true });
      return null;
    }
    sync(splitview);
    gBrowser.selectedTab = picker;
    // Arc opens the command bar in the new pane. The Cmd+L box on the picker loads into that pane.
    if (ask) {
      win.arcFloatingUrlbar?.open("current");
    }
    return splitview;
  }

  // Separate the split view of the selected tab. Both tabs stay as normal tabs.
  function separate(tab = gBrowser.selectedTab) {
    const splitview = tab?.splitview;
    if (!splitview) {
      return false;
    }
    splitview.unsplitTabs("keyboard_shortcut");
    return true;
  }

  // Close one pane. The other tab stays as a normal tab and gets the focus.
  function closePane(tab = gBrowser.selectedTab) {
    const splitview = tab?.splitview;
    if (!splitview) {
      return false;
    }
    const other = splitview.tabs.find((t) => t !== tab && !t.closing) ?? null;
    if (essentials()?.kept(tab)) {
      // A space pin is not closed: it leaves the split view, goes back to its pinned URL and unloads.
      splitview.unsplitTabs("tab_close");
      if (other && tab.selected) {
        gBrowser.selectedTab = other;
      }
      essentials().close(tab).catch((e) => win.console.error("arc split view: close", e));
      return true;
    }
    if (other && tab.selected) {
      gBrowser.selectedTab = other;
    }
    gBrowser.removeTab(tab);
    return true;
  }

  // Cmd+W in a split view closes the focused pane only. A Peek over the split view closes first
  // (arc-peek.uc.js runs before this wrapper only when the Peek tab is selected).
  const commands = win.BrowserCommands;
  if (commands?.closeTabOrWindow) {
    const previousClose = commands.closeTabOrWindow.bind(commands);
    commands.closeTabOrWindow = function (event) {
      const tab = gBrowser.selectedTab;
      if (tab?.splitview && !gBrowser.multiSelectedTabsCount && !win.arcPeek?.current) {
        closePane(tab);
        return undefined;
      }
      return previousClose(event);
    };
  }

  // The keys. A key added to an existing keyset does not fire; a new keyset does.
  const commandSet = document.getElementById("mainCommandSet");
  const keyset = document.createXULElement("keyset");
  keyset.id = "arc-split-view-keyset";
  function bind(id, keys, onCommand) {
    const command = document.createXULElement("command");
    command.id = id;
    command.addEventListener("command", onCommand);
    commandSet?.append(command);
    keys.forEach((key, i) => {
      const el = document.createXULElement("key");
      el.id = `${id}-key-${i}`;
      el.setAttribute("key", key);
      el.setAttribute("modifiers", MODIFIERS);
      el.setAttribute("command", id);
      keyset.append(el);
    });
  }
  bind("cmd_arcSplitViewAdd", ADD_KEYS, () => open());
  bind("cmd_arcSplitViewSeparate", SEPARATE_KEYS, () => separate());
  document.getElementById("mainKeyset")?.after(keyset);

  // Keep the values of both tabs the same.
  container.addEventListener("SplitViewCreated", () => win.setTimeout(syncAll, 0));
  container.addEventListener("SplitViewTabChange", (event) => {
    if (isSplit(event.target)) {
      sync(event.target);
    }
  });
  win.addEventListener("SSWindowRestored", () => win.setTimeout(syncAll, 0));

  // Drag to split (Arc). Only in the Arc layout; pref arc.splitview.dragToSplit (default true).
  // - Sidebar: move a dragged tab over the middle of a tab (the row under the pointer) for HOLD_MS. The row
  //   shows the split mark. A drop opens a split view: the target tab left, the dragged tab right.
  //   The edges of a row reorder (Firefox). Over a split view (2 panes, the Firefox maximum) the row shows
  //   the "full" mark, and a drop does nothing.
  // - Page: drop the dragged tab on the left or right half of the page. The current tab and the dragged tab
  //   open as a split view; the dragged tab goes to that side.
  // The zone is the pointer place in the row under the pointer, like Zen (ZenDragAndDrop.js). Firefox moves a row
  // out of the way when the dragged row covers 80 % of it, which is in the middle of the row. So while the pointer
  // is in the middle of a row, Firefox does not move the rows (the _animateTabMove wrap below).
  // Firefox selects a tab at the mouse press. The page then shows the dragged tab, so the page drop selects the
  // tab of before the press again while the pointer is over the page.
  const DRAG_PREF = "arc.splitview.dragToSplit";
  const TAB_DROP_TYPE = "application/x-moz-tabbrowser-tab";
  const HOLD_MS = 300;
  // The top and the bottom EDGE part of a row reorder; the middle splits (Zen: 25 %).
  const EDGE = 0.25;
  const TARGET_ATTR = "arc-split-target";
  const SOURCE_ATTR = "arc-split-source";
  const isTab = (el) => el?.tagName === "tab";
  const isLabel = (el) => !!el?.classList?.contains("tab-group-label");
  const dragEnabled = () =>
    enabled() && root.hasAttribute("arc-sidebar") && Services.prefs.getBoolPref(DRAG_PREF, true);

  // The zone of the pointer in a row: "split" (the middle) or "reorder" (an edge). rect: { top, height }.
  function zone(y, rect, edge = EDGE) {
    if (!(rect.height > 0)) {
      return "reorder";
    }
    const part = (y - rect.top) / rect.height;
    return part >= edge && part <= 1 - edge ? "split" : "reorder";
  }

  // The page half under the pointer: "left" or "right". rect: { left, width }.
  function side(x, rect) {
    return x < rect.left + rect.width / 2 ? "left" : "right";
  }

  // The page drop zone: two halves over the page, and a note for a refused drop.
  const HTML_NS = "http://www.w3.org/1999/xhtml";
  const dropZone = document.createElementNS(HTML_NS, "div");
  dropZone.id = "arc-split-drop";
  for (const name of ["left", "right"]) {
    const half = document.createElementNS(HTML_NS, "div");
    half.className = "arc-split-drop-half";
    half.setAttribute("side", name);
    dropZone.append(half);
  }
  const dropNote = document.createElementNS(HTML_NS, "div");
  dropNote.className = "arc-split-drop-note";
  dropZone.append(dropNote);
  document.getElementById("tabbrowser-tabbox")?.append(dropZone);

  // The drag of now: { tab, from, grab, centered, target: { el, kind } | null, timer }.
  let drag = null;
  // The selected tab before the mouse press (Firefox selects a tab on mousedown), and the grab point.
  let fromAtPress = null;
  let fromAtStart = null;
  let grabAtStart = null;

  // The drag of the event, when it is a drag of one tab of this window that can split. Starts the state.
  function dragOf(event) {
    if (!dragEnabled()) {
      return null;
    }
    const dt = event.dataTransfer;
    if (!dt || dt.mozItemCount !== 1 || dt.mozTypesAt(0)[0] !== TAB_DROP_TYPE) {
      return null;
    }
    const tab = dt.mozGetDataAt(TAB_DROP_TYPE, 0);
    if (!isTab(tab) || tab.container !== container || tab._dragData?.fromTabList || !splittable(tab)) {
      return null;
    }
    if (drag?.tab !== tab) {
      endDrag();
      drag = { tab, from: fromAtStart, grab: grabAtStart, centered: false, target: null, timer: null };
      showZone();
    }
    return drag;
  }

  function clearTarget(d) {
    win.clearTimeout(d.timer);
    d.timer = null;
    d.target?.el.removeAttribute(TARGET_ATTR);
    d.tab.removeAttribute(SOURCE_ATTR);
    d.target = null;
  }

  // Start the hold over a target, or keep it. The mark shows HOLD_MS after the pointer comes to the target.
  // Pointer moves inside the middle of the same row do not start the time again (a hand is never still).
  function holdTarget(d, target) {
    if (target && d.target?.el === target.el && d.target.kind === target.kind) {
      return;
    }
    clearTarget(d);
    d.target = target;
    if (!target) {
      return;
    }
    d.timer = win.setTimeout(() => {
      d.timer = null;
      if (drag === d && d.target === target && target.el.isConnected) {
        target.el.setAttribute(TARGET_ATTR, target.kind);
        // The dragged row is over the target row: it shows the split that the drop makes (or that it cannot).
        d.tab.setAttribute(SOURCE_ATTR, target.kind);
      }
    }, HOLD_MS);
  }

  // The row under the pointer, when the pointer is in its middle. Rows have the Firefox shift (a transform),
  // and getBoundingClientRect() gives the place that the user sees. A folder row (tab group label) is no target:
  // a drop there goes into the folder (Firefox).
  function rowTarget(tab, x, y) {
    for (const el of container.dragAndDropElements ?? []) {
      if (el === tab || isLabel(el) || (isTab(el) && (el.pinned || el.hidden))) {
        continue;
      }
      const rect = el.getBoundingClientRect();
      if (!rect.height || y < rect.top || y > rect.bottom || x < rect.left || x > rect.right) {
        continue;
      }
      if (zone(y, rect) !== "split") {
        return null;
      }
      if (isSplit(el)) {
        return el.tabs?.includes(tab) ? null : { el, kind: "full" };
      }
      return splittable(el) ? { el, kind: "split" } : null;
    }
    return null;
  }

  container.addEventListener(
    "dragover",
    (event) => {
      const d = dragOf(event);
      if (!d) {
        return;
      }
      const pinnedArea = container.pinnedTabsContainer;
      const toGrid =
        pinnedArea?.contains(event.target) ||
        document.getElementById("pinned-drop-indicator")?.hasAttribute("interactive");
      // The pointer on the divider of the pinned section (arc-space-pins.uc.js): the drop sets the section.
      const divider = document.getElementById("arc-pins-divider");
      const box = divider && !divider.hidden ? divider.getBoundingClientRect() : null;
      const onDivider = box?.height > 0 && event.clientY >= box.top && event.clientY <= box.bottom;
      centerDragged(d);
      const target =
        toGrid || onDivider || event.dataTransfer.dropEffect === "copy"
          ? null
          : rowTarget(d.tab, event.clientX, event.clientY);
      holdTarget(d, target);
    },
    true
  );

  // Firefox moves the dragged row with the pointer and keeps the grab point. The row then covers 80 % of the next
  // row (the Firefox move point) at a place that depends on the grab point. With the row centred on the pointer,
  // the move point is always 30 % into the next row, inside its middle: Firefox moves no row while the pointer is
  // in the middle zone of it (see the _animateTabMove wrap). Firefox also centres the row when the pointer leaves it.
  function centerDragged(d) {
    const data = d.tab._dragData;
    if (d.centered || !data || !d.grab || data.animLastScreenPos != null) {
      return;
    }
    d.centered = true;
    data.screenY += d.grab.height / 2 - d.grab.dy;
  }

  const dnd = container.tabDragAndDrop;
  // While the pointer is in the middle of a row, only the dragged row follows the pointer. The other rows keep
  // their place, so the target row stays under the pointer. At the edge of a row the Firefox move goes on.
  if (typeof dnd?._animateTabMove === "function") {
    const firefoxMove = dnd._animateTabMove;
    dnd._animateTabMove = function (event, ...rest) {
      const d = drag;
      const data = d?.tab._dragData;
      if (!d?.target || !data || !container.verticalMode) {
        return firefoxMove.call(this, event, ...rest);
      }
      this._clearDragOverGroupingTimer?.();
      const translate = event.screenY - data.screenY;
      d.tab.style.transform = `translateY(${translate}px)`;
      data.translatePos = translate;
      return undefined;
    };
  }

  // Firefox makes a new tab group when a tab is held over a tab. In the Arc layout this gesture opens a split view.
  if (typeof dnd?._triggerDragOverGrouping === "function") {
    const firefoxGrouping = dnd._triggerDragOverGrouping;
    dnd._triggerDragOverGrouping = function (dropElement, ...rest) {
      if (drag && !isLabel(dropElement)) {
        this._clearDragOverGroupingTimer?.();
        return undefined;
      }
      return firefoxGrouping.call(this, dropElement, ...rest);
    };
  }

  // What Firefox does at the end of its drop, for a drop that this script takes.
  function endFirefoxDrop(tab) {
    for (const step of [
      () => dnd.finishMoveTogetherSelectedTabs(tab),
      () => dnd._resetTabsAfterDrop(tab),
      () => (dnd._tabDropIndicator.hidden = true),
      () => dnd.finishAnimateTabMove(),
    ]) {
      try {
        step();
      } catch (e) {
        win.console.error("arc split view: drop", e);
      }
    }
  }

  // A drop on a row. Capture on the window: before Firefox and before the section rule of arc-space-pins.uc.js.
  win.addEventListener(
    "drop",
    (event) => {
      const d = drag;
      if (!d || !container.contains(event.target)) {
        return;
      }
      if (d.tab._dragData) {
        d.tab._dragData.shouldCreateGroupOnDrop = false;
      }
      const target = d.target;
      // A drop before the mark shows is the Firefox drop: the tab goes to the gap that the list shows.
      if (!target?.el.hasAttribute(TARGET_ATTR)) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      endFirefoxDrop(d.tab);
      endDrag();
      if (target.kind === "split") {
        open([target.el, d.tab], { focus: d.tab, trigger: "drag_and_drop" });
      }
    },
    true
  );

  // The page drop. The partner is the tab that was selected before the drag.
  function pageState(d) {
    const from = d.from;
    if (!from || from === d.tab || from.closing || !from.isConnected || !gBrowser.tabs.includes(from)) {
      return null;
    }
    if (from.splitview) {
      return { ok: false, note: "Split View has 2 tabs. Drop on a tab instead." };
    }
    if (from.pinned) {
      return { ok: false, note: "An Essential cannot be in a Split View." };
    }
    if (from.hasAttribute("arc-peek-tab") || win.arcSpaces?.isKeeper(from)) {
      return null;
    }
    return { ok: true, note: "" };
  }

  function showZone() {
    const d = drag;
    if (!d || !pageState(d)) {
      return;
    }
    const r = gBrowser.tabpanels.getBoundingClientRect();
    Object.assign(dropZone.style, {
      left: `${r.left}px`,
      top: `${r.top}px`,
      width: `${r.width}px`,
      height: `${r.height}px`,
    });
    dropZone.setAttribute("arc-shown", "");
  }

  function hideZone() {
    for (const name of ["arc-shown", "arc-active", "arc-side", "arc-refuse"]) {
      dropZone.removeAttribute(name);
    }
    dropNote.textContent = "";
  }

  const zoneSide = (x) => {
    const r = dropZone.getBoundingClientRect();
    const s = side(x, r);
    // The first pane is on the right in a right-to-left layout.
    const rtl = win.getComputedStyle(gBrowser.tabpanels).direction === "rtl";
    return { shown: s, first: (s === "left") !== rtl };
  };

  function onZoneOver(event) {
    const d = dragOf(event);
    const state = d && pageState(d);
    if (!state) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "move";
    if (!dropZone.hasAttribute("arc-active")) {
      dropZone.setAttribute("arc-active", "");
      // Show the page that the drop splits.
      if (gBrowser.selectedTab !== d.from) {
        gBrowser.selectedTab = d.from;
      }
    }
    if (!state.ok) {
      dropZone.setAttribute("arc-refuse", "");
      dropNote.textContent = state.note;
      return;
    }
    dropZone.setAttribute("arc-side", zoneSide(event.clientX).shown);
  }
  dropZone.addEventListener("dragenter", onZoneOver);
  dropZone.addEventListener("dragover", onZoneOver);
  dropZone.addEventListener("dragleave", (event) => {
    if (event.relatedTarget && dropZone.contains(event.relatedTarget)) {
      return;
    }
    const d = drag;
    const wasActive = dropZone.hasAttribute("arc-active");
    for (const name of ["arc-active", "arc-side", "arc-refuse"]) {
      dropZone.removeAttribute(name);
    }
    dropNote.textContent = "";
    // Back in the sidebar: Firefox shows the dragged tab.
    if (d && wasActive && !d.tab.closing && gBrowser.selectedTab !== d.tab) {
      gBrowser.selectedTab = d.tab;
    }
  });
  dropZone.addEventListener("drop", (event) => {
    const d = dragOf(event);
    const state = d && pageState(d);
    if (!state) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const { first } = zoneSide(event.clientX);
    const from = d.from;
    endFirefoxDrop(d.tab);
    endDrag();
    if (state.ok) {
      // The current tab keeps its place, its space and its section.
      open(first ? [d.tab, from] : [from, d.tab], { focus: d.tab, at: from, lead: from, trigger: "drag_and_drop" });
    }
  });

  function endDrag() {
    if (drag) {
      clearTarget(drag);
    }
    drag = null;
    hideZone();
  }

  // A drag outside the tab list has no row target.
  win.addEventListener(
    "dragover",
    (event) => {
      if (drag && !container.contains(event.target)) {
        clearTarget(drag);
      }
    },
    true
  );
  win.addEventListener(
    "mousedown",
    (event) => {
      fromAtPress = event.button === 0 && container.contains(event.target) ? gBrowser.selectedTab : null;
    },
    true
  );
  win.addEventListener(
    "dragstart",
    (event) => {
      endDrag();
      const row = container.contains(event.target) ? event.target.closest?.("tab") : null;
      fromAtStart = row ? (fromAtPress ?? gBrowser.selectedTab) : null;
      const rect = row?.getBoundingClientRect();
      grabAtStart = rect?.height ? { dy: event.clientY - rect.top, height: rect.height } : null;
      fromAtPress = null;
    },
    true
  );
  win.addEventListener(
    "dragend",
    () => {
      endDrag();
      fromAtStart = null;
      grabAtStart = null;
    },
    true
  );

  win.arcSplitView = {
    open,
    separate,
    closePane,
    sync,
    splittable,
    zone,
    side,
    edge: EDGE,
    holdMs: HOLD_MS,
    dragPref: DRAG_PREF,
    modifiers: MODIFIERS,
    addKeys: ADD_KEYS,
    separateKeys: SEPARATE_KEYS,
  };
})(this);
