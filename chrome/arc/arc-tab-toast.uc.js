// arc-firefox: a toast when a link opens in a new background tab, like Arc ("New Tab Created").
// Style: arc-toast.uc.css (pill, shared with Copy URL) + arc-tab-toast.uc.css. Decision: docs/decisions/0018-tab-toast.md.
//
// - Shows for a link that opens in a background tab: the context menu "Open Link in New Tab", Cmd+click,
//   middle click. Firefox opens these with openLinkIn -> gBrowser.addTab({ inBackground: true, originPrincipal }).
// - Not for Cmd+T, a foreground tab, a bookmark or history item, Peek, session restore, or tabs that our code
//   opens (an option that starts with arc: import, live folders, Essentials).
// - Tab dedup (0017) can use an open tab of the space in place of a new tab: the toast says "Tab Already Open".
// - Place: the top right corner of the content area, for 3.5 s. Pref arc.toast.newTab (default true).
// - A click on the toast selects its tab, like Arc. Space, folder, Peek and split view code react to TabSelect.
//   A collapsed folder (and its parent folders) expands. A closed tab: the click only hides the toast.
// - The mouse over the toast stops the timer. It starts again when the mouse leaves.
// - The script loads after arc-tab-dedup.uc.js (name order), so its addTab wrapper runs first.
"use strict";
(function arcTabToast(win) {
  const PREF = "arc.toast.newTab";
  const TOAST_MS = 3500;
  const TEXT = { created: "New Tab Created", existing: "Tab Already Open" };

  const { document, gBrowser } = win;
  if (!gBrowser || win.arcTabToast) {
    return;
  }

  const enabled = () => Services.prefs.getBoolPref(PREF, true);

  const toast = document.createElement("div");
  toast.id = "arc-tab-toast";
  toast.className = "arc-toast";
  toast.setAttribute("role", "status");
  toast.setAttribute("aria-live", "polite");
  const icon = document.createElement("span");
  icon.className = "arc-toast-icon";
  const text = document.createElement("span");
  toast.append(icon, text);
  document.body.append(toast);
  let timer = 0;
  // The tab that a click on the toast selects.
  let target = null;

  function hide() {
    win.clearTimeout(timer);
    toast.removeAttribute("arc-shown");
    target = null;
  }

  function startTimer() {
    win.clearTimeout(timer);
    timer = win.setTimeout(() => {
      api.timeouts++;
      // The mouse is over the toast: mouseleave starts the timer again.
      if (!toast.matches(":hover")) {
        hide();
      }
    }, api.toastMs);
  }

  // The window of an open tab, else null. Tab dedup can find a tab in another window.
  // tab.ownerGlobal can be another wrapper of a window: compare with gBrowser.tabs.
  function windowOf(tab) {
    if (!tab || tab.closing || !tab.isConnected) {
      return null;
    }
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      if (!w.closed && w.gBrowser?.tabs.includes(tab)) {
        return w;
      }
    }
    return null;
  }

  // A tab in a collapsed folder: expand the folder and its parent folders (the top folder first).
  function expandFolders(tab) {
    const chain = [];
    for (let g = tab.group; g; g = win.arcFolders?.parentOf?.(g) ?? null) {
      chain.unshift(g);
    }
    for (const g of chain) {
      if (g.collapsed) {
        g.collapsed = false;
      }
    }
  }

  function selectTarget() {
    const tab = target;
    hide();
    const w = windowOf(tab);
    if (!w) {
      return false;
    }
    expandFolders(tab);
    w.gBrowser.selectedTab = tab;
    if (!gBrowser.tabs.includes(tab)) {
      // Tab dedup found the tab in another window.
      w.focus();
    }
    api.clicked++;
    return true;
  }

  // The page keeps the focus: the toast takes no focus on mousedown.
  toast.addEventListener("mousedown", (event) => event.preventDefault());
  toast.addEventListener("click", (event) => {
    if (event.button === 0 && toast.hasAttribute("arc-shown")) {
      event.preventDefault();
      event.stopPropagation();
      selectTarget();
    }
  });
  toast.addEventListener("mouseleave", () => {
    if (toast.hasAttribute("arc-shown")) {
      startTimer();
    }
  });

  // kind: "created" or "existing". tab: the tab that a click selects.
  function show(kind, tab = null) {
    const area = document.getElementById("tabbrowser-tabpanels").getBoundingClientRect();
    toast.style.left = `${area.right}px`;
    toast.style.top = `${area.top}px`;
    toast.setAttribute("arc-kind", kind);
    text.textContent = TEXT[kind];
    toast.setAttribute("arc-shown", "");
    target = tab;
    startTimer();
    api.shown++;
    api.last = { kind, text: TEXT[kind] };
  }

  // A link in a new background tab. Firefox sets originPrincipal only for a link of a page (openLinkIn from the
  // context menu or ClickHandlerParent). Cmd+T, bookmarks and history have none.
  const isLinkInBackground = (o) =>
    o.inBackground === true &&
    !!o.originPrincipal &&
    !o.openWindowInfo &&
    !o.bulkOrderedOpen &&
    !o.createLazyBrowser &&
    !o.pinned &&
    !o.skipLoad &&
    !Object.keys(o).some((k) => k.startsWith("arc"));

  const innerAddTab = gBrowser.addTab;
  gBrowser.addTab = function (uri, options = {}, ...rest) {
    const o = options ?? {};
    let watch = false;
    try {
      watch = enabled() && isLinkInBackground(o);
    } catch (e) {
      win.console.error("arc tab toast: addTab", e);
    }
    const dedup = win.arcTabDedup;
    const before = dedup?.last;
    const tab = innerAddTab.call(this, uri, options, ...rest);
    if (watch && tab) {
      try {
        const reused = !!dedup && dedup.last !== before && dedup.last?.how === "addTab";
        if (reused) {
          show("existing", tab);
        } else if (!tab.selected) {
          show("created", tab);
        }
      } catch (e) {
        win.console.error("arc tab toast: show", e);
      }
    }
    return tab;
  };

  const api = {
    show,
    hide,
    select: selectTarget,
    restartTimer: startTimer,
    get target() {
      return target;
    },
    toast,
    toastMs: TOAST_MS,
    enabled,
    // Tests read these.
    shown: 0,
    clicked: 0,
    timeouts: 0,
    last: null,
  };
  win.arcTabToast = api;
})(this);
