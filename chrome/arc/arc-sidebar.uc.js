// arc-firefox: Arc look for the window. Style: arc-sidebar.uc.css.
// Loaded into each browser window by autoconfig/config.js.
//
// With native vertical tabs and an expanded sidebar, the top toolbox (window buttons, sidebar
// button, back, forward, reload) moves to the top of the sidebar. The page uses the full window height.
// This script:
// - sets [arc-sidebar] on the root while that layout applies (vertical tabs, expanded sidebar,
//   no fullscreen, not in customize mode, normal browser window),
// - keeps --arc-sidebar-width and --arc-toolbox-height on the root up to date for the CSS,
// - adds the URL pill under the toolbar. It shows the host of the page. A click opens the
//   floating urlbar for the current tab (like Cmd+L),
// - makes "+ New Tab" in the tab list open the floating urlbar for a new tab (like Cmd+T),
// - opens the floating urlbar when Firefox focuses the hidden urlbar,
// - auto-hide (pref arc.sidebar.autohide, like Arc and Zen compact mode): the sidebar button, Ctrl+Z
//   and Cmd+S hide the sidebar fully. The mouse at the left window edge (a 10px strip) or a move out of
//   the window through the left edge slides it in over the page.
//   It slides out 300 ms after the mouse leaves it, but stays while a menu, a drag or the floating
//   box is open.
// - hides the Firefox tool buttons and the "Customize sidebar" gear at the bottom of the sidebar.
"use strict";
(function arcSidebar(win) {
  const { document, gBrowser } = win;
  if (!gBrowser || win.arcSidebar) {
    return;
  }
  const root = document.documentElement;
  const LAYOUT_ATTR = "arc-sidebar";
  const PLACEHOLDER = "Search or Enter URL…";
  const SEARCH_ICON = "chrome://global/skin/icons/search-glass.svg";
  const EMPTY_PAGES = ["about:newtab", "about:home", "about:blank", "about:privatebrowsing"];

  const AUTOHIDE_PREF = "arc.sidebar.autohide";
  const AUTOHIDE_ATTR = "arc-autohide";
  const PEEK_ATTR = "arc-sidebar-peek";
  const HIDE_DELAY_MS = 300;
  const FLOATING_ATTR = "arc-floating-urlbar";

  const toolbox = document.getElementById("navigator-toolbox");
  const sidebarMain = document.querySelector("sidebar-main");
  const sidebarContainer = document.getElementById("sidebar-container");
  const tabs = document.getElementById("tabbrowser-tabs");
  if (!toolbox || !sidebarMain || !sidebarContainer || !tabs) {
    return;
  }
  const { SidebarController } = win;

  // Popup windows (window.open with features) hide the toolbar. They keep the Firefox layout.
  const isPopup = () => !win.toolbar.visible || (root.getAttribute("chromehidden") || "").includes("toolbar");

  function layoutApplies() {
    return (
      tabs.getAttribute("orient") === "vertical" &&
      sidebarMain.hasAttribute("expanded") &&
      !sidebarMain.hidden &&
      !root.hasAttribute("inDOMFullscreen") &&
      !root.hasAttribute("customizing") &&
      !isPopup()
    );
  }

  // In this layout the sidebar is never the collapsed icon strip. The sidebar button toggles auto-hide
  // instead (see below). Another path that collapses it (for example sidebar.visibility "hide-sidebar"
  // turned back, or session restore) also turns on auto-hide, and the sidebar expands again.
  // "expand-on-hover" is Firefox's own auto-hide; we leave it alone.
  // A popup window has a collapsed sidebar. It must not turn on auto-hide (the pref is for all windows).
  function collapsedInVerticalTabs() {
    return (
      !isPopup() &&
      tabs.getAttribute("orient") === "vertical" &&
      !sidebarMain.hasAttribute("expanded") &&
      !sidebarMain.hidden &&
      SidebarController?.sidebarRevampVisibility === "always-show"
    );
  }

  function updateLayout() {
    if (collapsedInVerticalTabs()) {
      setAutohide(true);
      SidebarController._state.launcherExpanded = true;
      return;
    }
    const applies = layoutApplies();
    root.toggleAttribute(LAYOUT_ATTR, applies);
    root.toggleAttribute(AUTOHIDE_ATTR, applies && autohide());
    if (!root.hasAttribute(AUTOHIDE_ATTR)) {
      setPeek(false);
    }
  }

  const watch = (el, attributeFilter) =>
    new win.MutationObserver(updateLayout).observe(el, { attributes: true, attributeFilter });
  watch(root, ["inDOMFullscreen", "customizing", "chromehidden"]);
  watch(sidebarMain, ["expanded", "hidden"]);
  watch(tabs, ["orient"]);

  // While hidden, the sidebar is out of the page flow with a fixed width. Keep the last docked width.
  const sizes = new win.ResizeObserver(() => {
    const width = sidebarMain.getBoundingClientRect().width;
    if (width > 0 && !root.hasAttribute(AUTOHIDE_ATTR)) {
      root.style.setProperty("--arc-sidebar-width", `${width}px`);
    }
    root.style.setProperty("--arc-toolbox-height", `${toolbox.getBoundingClientRect().height}px`);
  });
  const savedWidth = SidebarController?._state?.launcherWidth;
  if (savedWidth > 0) {
    root.style.setProperty("--arc-sidebar-width", `${savedWidth}px`);
  }
  sizes.observe(sidebarMain);
  sizes.observe(toolbox);

  // The URL pill.
  const pill = document.createXULElement("hbox");
  pill.id = "arc-url-pill";
  pill.setAttribute("align", "center");
  pill.setAttribute("role", "button");
  pill.setAttribute("tooltiptext", "Search or enter address (⌘L)");
  const pillIcon = document.createElementNS("http://www.w3.org/1999/xhtml", "img");
  pillIcon.id = "arc-url-pill-icon";
  pillIcon.alt = "";
  pillIcon.src = SEARCH_ICON;
  const pillLabel = document.createXULElement("label");
  pillLabel.id = "arc-url-pill-label";
  pillLabel.setAttribute("crop", "end");
  pill.append(pillIcon, pillLabel);
  document.getElementById("nav-bar").after(pill);

  function pillText(uri) {
    const spec = uri?.spec ?? "";
    if (!spec || EMPTY_PAGES.includes(spec)) {
      return { text: PLACEHOLDER, empty: true };
    }
    if (/^https?$/.test(uri.scheme) && uri.host) {
      return { text: uri.host.replace(/^www\./, ""), empty: false };
    }
    return { text: spec, empty: false };
  }

  function updatePill() {
    const { text, empty } = pillText(gBrowser.currentURI);
    pillLabel.setAttribute("value", text);
    pill.toggleAttribute("empty", empty);
  }

  function openFloating(mode) {
    if (win.arcFloatingUrlbar) {
      win.arcFloatingUrlbar.open(mode);
    } else if (mode === "new") {
      win.BrowserCommands.openTab();
    } else {
      win.gURLBar.select();
    }
  }

  pill.addEventListener("click", (event) => {
    if (event.button === 0) {
      openFloating("current");
    }
  });

  gBrowser.addProgressListener({
    onLocationChange(webProgress) {
      if (webProgress.isTopLevel) {
        updatePill();
      }
    },
  });
  gBrowser.tabContainer.addEventListener("TabSelect", updatePill);

  // The urlbar is off screen in this layout. When Firefox focuses it (F6, a new window, a search
  // from the new tab page), show it as the floating box. On an empty tab that is the Cmd+T box.
  win.gURLBar.inputField.addEventListener("focus", () => {
    const floating = win.arcFloatingUrlbar;
    if (root.hasAttribute(LAYOUT_ATTR) && floating && !floating.isOpen()) {
      floating.open("current");
    }
  });

  // "+ New Tab" in the tab list opens the Cmd+T box. A middle click keeps the Firefox action.
  const newTabCommand = document.createXULElement("command");
  newTabCommand.id = "cmd_arcSidebarNewTab";
  newTabCommand.addEventListener("command", () => openFloating("new"));
  document.getElementById("mainCommandSet").append(newTabCommand);
  for (const id of ["tabs-newtab-button", "vertical-tabs-newtab-button"]) {
    document.getElementById(id)?.setAttribute("command", newTabCommand.id);
  }


  // Auto-hide. The pref holds the state for all windows and across restarts.
  function autohide() {
    return Services.prefs.getBoolPref(AUTOHIDE_PREF, false);
  }

  function setAutohide(value) {
    Services.prefs.setBoolPref(AUTOHIDE_PREF, value);
  }

  const prefObserver = { observe: () => updateLayout() };
  Services.prefs.addObserver(AUTOHIDE_PREF, prefObserver);
  win.addEventListener("unload", () => Services.prefs.removeObserver(AUTOHIDE_PREF, prefObserver), {
    once: true,
  });

  // The sidebar button and Ctrl+Z (toggleSidebarKb) both call handleToolbarButtonClick.
  // In this layout they toggle auto-hide. Elsewhere (horizontal tabs, other visibility) Firefox keeps its action.
  if (SidebarController?.handleToolbarButtonClick) {
    const firefoxToggle = SidebarController.handleToolbarButtonClick.bind(SidebarController);
    SidebarController.handleToolbarButtonClick = function () {
      if (root.hasAttribute(LAYOUT_ATTR)) {
        toggleAutohide();
        return Promise.resolve();
      }
      return firefoxToggle();
    };
  }

  function toggleAutohide() {
    setAutohide(!autohide());
  }

  // Cmd+S (Ctrl+S) toggles auto-hide in this layout, like Arc. Elsewhere it is still Save Page.
  const toggleCommand = document.createXULElement("command");
  toggleCommand.id = "cmd_arcSidebarToggle";
  toggleCommand.addEventListener("command", () => {
    if (root.hasAttribute(LAYOUT_ATTR)) {
      toggleAutohide();
    } else {
      document.getElementById("Browser:SavePage")?.doCommand();
    }
  });
  document.getElementById("mainCommandSet").append(toggleCommand);
  document.getElementById("key_savePage")?.setAttribute("command", toggleCommand.id);

  // A strip at the left window edge (--arc-edge-width). The mouse on it slides the sidebar in over the page.
  const edge = document.createXULElement("box");
  edge.id = "arc-sidebar-edge";
  document.getElementById("browser").append(edge);

  const overlay = [sidebarContainer, toolbox, edge];
  const inOverlay = (node) => overlay.some((el) => el.contains(node));
  let pointerInside = false;
  let dragging = false;
  let hideTimer = null;
  // Menus and panels opened while the sidebar is shown (tab context menu, extensions panel, ...).
  const openPopups = new Set();

  function peeking() {
    return root.hasAttribute(PEEK_ATTR);
  }

  function setPeek(value) {
    win.clearTimeout(hideTimer);
    hideTimer = null;
    if (!value) {
      openPopups.clear();
      dragging = false;
    }
    root.toggleAttribute(PEEK_ATTR, value);
  }

  function keepOpen() {
    return (
      pointerInside ||
      overlay.some((el) => el.matches(":hover")) ||
      dragging ||
      openPopups.size > 0 ||
      root.hasAttribute(FLOATING_ATTR) ||
      win.gURLBar.focused
    );
  }

  function scheduleHide() {
    if (!peeking()) {
      return;
    }
    win.clearTimeout(hideTimer);
    hideTimer = win.setTimeout(() => {
      hideTimer = null;
      if (!keepOpen()) {
        setPeek(false);
      }
    }, HIDE_DELAY_MS);
  }

  function show() {
    if (root.hasAttribute(AUTOHIDE_ATTR)) {
      setPeek(true);
    }
  }

  // The hot zone: the strip, and all of the window to its left (clientX < 0). A fast move can put
  // the pointer outside the window when the window does not touch the screen edge (a gap from
  // tiling, or a small screen offset). Then the window gets only a mouseout with relatedTarget null.
  function atEdge(event) {
    if (!root.hasAttribute(AUTOHIDE_ATTR)) {
      return false;
    }
    const strip = edge.getBoundingClientRect();
    if (strip.width === 0) {
      return false;
    }
    return win.getComputedStyle(root).direction === "rtl"
      ? event.clientX >= strip.left
      : event.clientX <= strip.right;
  }

  // mouseover covers chrome and the page: the page <browser> element gets it in this document.
  // A mouseout to outside the window (relatedTarget null) keeps the last state: the sidebar stays
  // when the mouse leaves the window over it, and hides when the mouse comes back elsewhere.
  // It shows the sidebar when the mouse leaves the window through the left edge.
  function onPointer(event) {
    const leftWindow = event.type === "mouseout" && !event.relatedTarget;
    if (event.type === "mouseover") {
      pointerInside = inOverlay(event.target);
    }
    const reveal = (event.type !== "mouseout" || leftWindow) && atEdge(event);
    if (reveal) {
      show();
    }
    if (pointerInside || reveal) {
      win.clearTimeout(hideTimer);
      hideTimer = null;
    } else if (event.type === "mouseover") {
      scheduleHide();
    }
  }
  document.addEventListener("mouseover", onPointer, true);
  document.addEventListener("mouseout", onPointer, true);
  // Chrome only: moves over the page stay in the content process. The strip gets mouseover first.
  document.addEventListener(
    "mousemove",
    (event) => {
      if (!peeking()) {
        onPointer(event);
      }
    },
    true
  );
  edge.addEventListener("dragenter", show);

  win.addEventListener(
    "dragstart",
    (event) => {
      if (peeking() && inOverlay(event.target)) {
        dragging = true;
      }
    },
    true
  );
  win.addEventListener(
    "dragend",
    () => {
      if (dragging) {
        dragging = false;
        scheduleHide();
      }
    },
    true
  );

  const isMenu = (el) => ["menupopup", "panel"].includes(el.localName);
  document.addEventListener(
    "popupshowing",
    (event) => {
      if (peeking() && isMenu(event.target)) {
        openPopups.add(event.target);
      }
    },
    true
  );
  document.addEventListener(
    "popuphidden",
    (event) => {
      if (openPopups.delete(event.target)) {
        scheduleHide();
      }
    },
    true
  );

  // The floating box closed (Cmd+T, Cmd+L, the pill): the sidebar can hide again.
  new win.MutationObserver(() => {
    if (!root.hasAttribute(FLOATING_ATTR)) {
      scheduleHide();
    }
  }).observe(root, { attributes: true, attributeFilter: [FLOATING_ATTR] });
  win.gURLBar.inputField.addEventListener("blur", scheduleHide);

  // Arc has no tool buttons at the bottom of the sidebar. In the layout, hide the Firefox tool and extension
  // buttons and the "Customize sidebar" gear. They are in the shadow DOM of sidebar-main, where our author
  // sheets do not apply, so a style goes into the shadow root. Keys (Cmd+B, Cmd+Shift+H) and the View menu
  // still open the panels. Settings → General → Browser layout keeps the sidebar settings.
  const TOOLS_ATTR = "arc-hide-tools";
  const toolsStyle = document.createElementNS("http://www.w3.org/1999/xhtml", "style");
  toolsStyle.id = "arc-sidebar-tools-style";
  toolsStyle.textContent =
    `:host([${TOOLS_ATTR}]) :is(.buttons-wrapper, #sidebar-tools-and-extensions-splitter)` +
    " { display: none !important; }";
  sidebarMain.shadowRoot?.append(toolsStyle);
  const syncTools = () => sidebarMain.toggleAttribute(TOOLS_ATTR, root.hasAttribute(LAYOUT_ATTR));
  new win.MutationObserver(syncTools).observe(root, { attributes: true, attributeFilter: [LAYOUT_ATTR] });

  updateLayout();
  syncTools();
  updatePill();

  win.arcSidebar = {
    pill,
    updateLayout,
    layoutApplies,
    toggleAutohide,
    peeking,
    show,
    hide: () => setPeek(false),
    hideDelay: HIDE_DELAY_MS,
  };
})(this);
