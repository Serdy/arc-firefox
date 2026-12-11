// arc-firefox: a toast when a link opens in a new background tab, like Arc ("New Tab Created").
// Style: arc-toast.uc.css (pill, shared with Copy URL) + arc-tab-toast.uc.css. Decision: docs/decisions/0018-tab-toast.md.
//
// - Shows for a link that opens in a background tab: the context menu "Open Link in New Tab", Cmd+click,
//   middle click. Firefox opens these with openLinkIn -> gBrowser.addTab({ inBackground: true, originPrincipal }).
// - Not for Cmd+T, a foreground tab, a bookmark or history item, Peek, session restore, or tabs that our code
//   opens (an option that starts with arc: import, live folders, Essentials).
// - Tab dedup (0017) can use an open tab of the space in place of a new tab: the toast says "Tab Already Open".
// - Place: the top right corner of the content area, for 1.5 s. Pref arc.toast.newTab (default true).
// - The script loads after arc-tab-dedup.uc.js (name order), so its addTab wrapper runs first.
"use strict";
(function arcTabToast(win) {
  const PREF = "arc.toast.newTab";
  const TOAST_MS = 1500;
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

  // kind: "created" or "existing".
  function show(kind) {
    const area = document.getElementById("tabbrowser-tabpanels").getBoundingClientRect();
    toast.style.left = `${area.right}px`;
    toast.style.top = `${area.top}px`;
    toast.setAttribute("arc-kind", kind);
    text.textContent = TEXT[kind];
    toast.setAttribute("arc-shown", "");
    win.clearTimeout(timer);
    timer = win.setTimeout(() => toast.removeAttribute("arc-shown"), TOAST_MS);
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
          show("existing");
        } else if (!tab.selected) {
          show("created");
        }
      } catch (e) {
        win.console.error("arc tab toast: show", e);
      }
    }
    return tab;
  };

  const api = {
    show,
    toast,
    toastMs: TOAST_MS,
    enabled,
    // Tests read these.
    shown: 0,
    last: null,
  };
  win.arcTabToast = api;
})(this);
