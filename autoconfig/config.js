// arc-firefox loader. Firefox skips the first line of this file.
//
// Installed to Firefox.app/Contents/Resources/config.js by scripts/install.sh.
// For each normal browser window (no popups, no mini windows), it loads <profile>/chrome/arc/*.uc.css (author sheets)
// and then <profile>/chrome/arc/*.uc.js (in the window scope), in name order, from resource://arc-firefox/.
// The scripts run with chrome privileges, like userChrome.js. Only the profile owner can add them.
"use strict";
(function arcLoader() {
  const DIR_NAME = "arc";
  const BROWSER_URL = "chrome://browser/content/browser.xhtml";
  // loadSubScript refuses file: URLs, so the folder gets a resource: URL.
  const HOST = "arc-firefox";
  let mapped = false;

  function scriptDir() {
    const dir = Services.dirsvc.get("UChrm", Ci.nsIFile);
    dir.append(DIR_NAME);
    return dir.exists() && dir.isDirectory() ? dir : null;
  }

  function filesWith(dir, suffix) {
    const out = [];
    for (const file of dir.directoryEntries) {
      if (file.isFile() && file.leafName.endsWith(suffix)) {
        out.push(file);
      }
    }
    return out.sort((a, b) => a.leafName.localeCompare(b.leafName));
  }

  // Only a normal browser window gets our UI. A popup (window.open with a size, an extension popup window)
  // has no toolbar. Firefox marks the other small windows with a root attribute.
  // "chromehidden" does not work: Firefox 161 and later do not set it.
  const OTHER_WINDOWS = ["popup-window", "mini-window", "taskbartab", "chromeless-window", "aswebauth"];
  function isNormalWindow(win) {
    const root = win.document.documentElement;
    return (
      win.location.href === BROWSER_URL &&
      win.toolbar.visible &&
      !win.browsingContext.isDocumentPiP &&
      !OTHER_WINDOWS.some((name) => root.hasAttribute(name))
    );
  }

  function load(win) {
    if (!isNormalWindow(win)) {
      return;
    }
    const dir = scriptDir();
    if (!dir) {
      return;
    }
    if (!mapped) {
      Services.io
        .getProtocolHandler("resource")
        .QueryInterface(Ci.nsIResProtocolHandler)
        .setSubstitution(HOST, Services.io.newFileURI(dir));
      mapped = true;
    }
    const url = (file) => `resource://${HOST}/${file.leafName}`;
    const utils = win.windowUtils;
    const loaded = [];
    for (const file of filesWith(dir, ".uc.css")) {
      try {
        utils.loadSheetUsingURIString(url(file), utils.AUTHOR_SHEET);
        loaded.push(file.leafName);
      } catch (e) {
        win.console.error(`arc loader: ${file.leafName}:`, e);
      }
    }
    for (const file of filesWith(dir, ".uc.js")) {
      try {
        Services.scriptloader.loadSubScriptWithOptions(url(file), {
          target: win,
          ignoreCache: true,
        });
        loaded.push(file.leafName);
      } catch (e) {
        win.console.error(`arc loader: ${file.leafName}:`, e);
      }
    }
    // Tests read this list to check what the loader did.
    win.arcLoaderFiles = loaded;
  }

  // A normal window must not start with the size of a popup: it shows as a small empty panel until Firefox
  // restores the session. Firefox puts the first saved window into the first normal window, also when the saved
  // window is a popup (the main window closed first). The small size then stays under the maximized state.
  // See docs/decisions/0002-floating-urlbar.md, "Start size".
  const MIN_HEIGHT = 400;
  const tooSmall = (height) => Number(height) > 0 && Number(height) < MIN_HEIGHT;

  function forget(saved, names) {
    const found = names.filter((name) => name in saved);
    found.forEach((name) => delete saved[name]);
    return found.length > 0;
  }

  // Firefox lets an observer change the saved session here. No change: Firefox uses its own copy.
  function fixSessionSizes(subject) {
    const state = subject.QueryInterface(Ci.nsISupportsString);
    if (!state.data) {
      return;
    }
    try {
      const session = JSON.parse(state.data);
      const windows = session.windows ?? [];
      let changed = false;
      if (windows[0]?.isPopup) {
        changed = forget(windows[0], ["width", "height", "screenX", "screenY", "sizemode"]);
      }
      for (const saved of [...windows, ...(session._closedWindows ?? [])]) {
        if (!saved.isPopup && tooSmall(saved.height)) {
          // A maximized window keeps its position: it selects the screen.
          const position = saved.sizemode === "maximized" ? [] : ["screenX", "screenY"];
          changed = forget(saved, ["width", "height", ...position]) || changed;
        }
      }
      if (changed) {
        state.data = JSON.stringify(session);
      }
    } catch (e) {
      Cu.reportError(e);
    }
  }

  // The size of the first window, before the session is restored.
  function fixFirstWindowSize() {
    const store = Services.xulStore;
    if (tooSmall(store.getValue(BROWSER_URL, "main-window", "height"))) {
      store.removeValue(BROWSER_URL, "main-window", "width");
      store.removeValue(BROWSER_URL, "main-window", "height");
    }
  }

  Services.obs.addObserver(fixSessionSizes, "sessionstore-state-read");
  Services.obs.addObserver(fixFirstWindowSize, "final-ui-startup");

  // The floating urlbar needs these sources. These are the Firefox defaults; a user-set value still wins.
  // See docs/decisions/0002-floating-urlbar.md, "Prefs".
  const DEFAULT_PREFS = {
    "browser.search.suggest.enabled": true,
    "browser.urlbar.suggest.searches": true,
    "browser.urlbar.suggest.history": true,
    "browser.urlbar.suggest.bookmark": true,
    "browser.urlbar.suggest.openpage": true,
    "keyword.enabled": true,
  };
  for (const [name, value] of Object.entries(DEFAULT_PREFS)) {
    defaultPref(name, value);
  }

  // gBrowser and gURLBar are ready when this fires, once per browser window.
  Services.obs.addObserver((win) => load(win), "browser-delayed-startup-finished");
})();
