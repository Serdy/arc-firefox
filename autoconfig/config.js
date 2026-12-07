// arc-firefox loader. Firefox skips the first line of this file.
//
// Installed to Firefox.app/Contents/Resources/config.js by scripts/install.sh.
// For each browser window, it loads <profile>/chrome/arc/*.uc.css (author sheets)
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

  function load(win) {
    if (win.location.href !== BROWSER_URL) {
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
