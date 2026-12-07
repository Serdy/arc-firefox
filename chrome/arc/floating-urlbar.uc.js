// arc-firefox: floating urlbar ("new tab box"), like Arc's Cmd+T and Cmd+L.
// Loaded into each browser window by autoconfig/config.js. Style: floating-urlbar.uc.css.
//
// The shortcuts open the Firefox urlbar centred over the page. Results (arc-urlbar-tabs.sys.mjs):
// top hit with inline autofill (open tab, else history site), one search row, open tabs and history,
// then at most 3 search suggestions. Empty box: the open tabs of the window, most recent first.
// Cmd+T: the box starts empty. Enter opens the result in a new tab, or switches to an open tab.
// Cmd+L: the box starts with the page URL, selected. The list shows the current page (selected)
// and top sites. Enter opens the result in the current tab.
// On an empty tab (about:newtab, or the tab picker about:opentabs of a new split view pane), Cmd+L works
// like Cmd+T: Enter loads in that tab. Esc or a click outside closes the box.
// The icon left of the input: the page favicon (Cmd+L), a magnifier (empty box) or the selected row's icon.
// A click on the normal urlbar does not change.
"use strict";
(function arcFloatingUrlbar(win) {
  // The shortcuts. "accel" is Cmd on macOS, Ctrl elsewhere. Change these values to rebind.
  const SHORTCUT = { key: "T", modifiers: "accel" };
  const SHORTCUT_CURRENT_TAB = { key: "L", modifiers: "accel" };

  const ATTR = "arc-floating";
  const ROOT_ATTR = "arc-floating-urlbar";
  const { document, gURLBar, gBrowser } = win;
  if (!gURLBar || win.arcFloatingUrlbar) {
    return;
  }

  // null (closed), "new" (Cmd+T: new tab) or "current" (Cmd+L: current tab).
  let mode = null;
  // True after Firefox asked where to open a picked result. Then blur must not revert the urlbar.
  let picked = false;

  function isEmptyTab(tab) {
    const spec = tab.linkedBrowser.currentURI?.spec ?? "";
    // The URL check first: tab.isEmpty throws for an unloaded blank tab.
    return ["about:newtab", "about:home", "about:blank", "about:privatebrowsing", "about:opentabs"].includes(spec) || tab.isEmpty;
  }

  function open(requested = "new") {
    const next = requested === "current" && isEmptyTab(gBrowser.selectedTab) ? "new" : requested;
    if (mode === next) {
      close();
      return;
    }
    mode = next;
    picked = false;
    gURLBar.setAttribute(ATTR, "true");
    document.documentElement.setAttribute(ROOT_ATTR, "true");
    if (mode === "new") {
      // The box starts empty, like a new tab. Esc or blur puts the page URL back.
      gURLBar.value = "";
    } else {
      // The box starts with the page URL. Browser:OpenLocation selects all of it.
      gURLBar.handleRevert();
    }
    document.getElementById("Browser:OpenLocation").doCommand();
    updateIcon();
  }

  function close({ revert = true } = {}) {
    if (!mode) {
      return;
    }
    mode = null;
    gURLBar.removeAttribute(ATTR);
    document.documentElement.removeAttribute(ROOT_ATTR);
    if (revert) {
      gURLBar.handleRevert();
    }
    gURLBar.view.close();
  }

  // Icons come only from local sources: the favicon cache (page-icon:), tab images (data:) and
  // Firefox icons (chrome:). Never a network URL. Other icons fall back to page-icon:.
  const SEARCH_ICON = "chrome://global/skin/icons/search-glass.svg";
  const { UrlbarShared } = ChromeUtils.importESModule("chrome://browser/content/urlbar/UrlbarShared.mjs");
  const icon = document.createElementNS("http://www.w3.org/1999/xhtml", "img");
  icon.id = "arc-floating-icon";
  icon.alt = "";
  gURLBar.querySelector(".urlbar-input-box").before(icon);

  // moz-remote-image: is local only when it wraps a data: URI.
  function localIcon(url) {
    const local = /^(data|page-icon|chrome|moz-icon|resource):|^moz-remote-image:\/\/\?url=data%3A/i;
    return typeof url === "string" && local.test(url) ? url : null;
  }

  function pageIcon(url) {
    return url ? `page-icon:${url}` : SEARCH_ICON;
  }

  function resultIcon(result) {
    if (result.type === UrlbarShared.RESULT_TYPE.SEARCH) {
      return SEARCH_ICON;
    }
    return localIcon(result.payload.icon) || pageIcon(result.payload.url);
  }

  function updateIcon() {
    if (!mode) {
      return;
    }
    const result = gURLBar.value && gURLBar.view.isOpen ? gURLBar.view.selectedResult : null;
    let src = SEARCH_ICON;
    if (result) {
      src = resultIcon(result);
    } else if (mode === "current") {
      const tab = gBrowser.selectedTab;
      src = localIcon(tab.image) || pageIcon(tab.linkedBrowser.currentURI?.spec);
    }
    if (icon.getAttribute("src") !== src) {
      icon.setAttribute("src", src);
    }
  }

  // The view keeps its row elements and changes their content. A new selection or a new row icon
  // changes a "selected" or "src" attribute in the view.
  new win.MutationObserver(updateIcon).observe(gURLBar.view.panel, {
    subtree: true,
    attributes: true,
    attributeFilter: ["selected", "src"],
  });
  gURLBar.inputField.addEventListener("input", updateIcon);

  // Floating queries use our muxer. The muxer name also turns on the open-tabs provider.
  const { MUXER_NAME, FLOATING_PROVIDERS, register } = ChromeUtils.importESModule(
    "resource://arc-firefox/arc-urlbar-tabs.sys.mjs"
  );
  const parentController = gURLBar.controller.parentController;
  register(parentController.manager);
  const debug = debugLog();
  const startQuery = parentController.startQuery.bind(parentController);
  parentController.startQuery = function (queryContext) {
    // Cmd+L before typing: the current page, then top sites (ArcCurrentPage provider).
    if (mode) {
      queryContext.muxer = MUXER_NAME;
      queryContext.arcMode = mode;
      // The top hit switches only to a tab of the current space, not to an Essential (like tab dedup, 0017).
      queryContext.arcTopHitTab = (tab) =>
        !tab.pinned && (!win.arcSpaces || win.arcSpaces.spaceOf(tab) === win.arcSpaces.active());
      // Only the providers the box shows. A slow isActive() of another provider blocks the whole query.
      if (!queryContext.searchMode && !queryContext.providers) {
        queryContext.providers = FLOATING_PROVIDERS;
      }
    }
    const done = startQuery(queryContext);
    debug.query(queryContext, done);
    return done;
  };

  // Debug logs for user reports. Set the pref arc.urlbar.debug to true, then open the Browser Console
  // (Cmd+Shift+J). No restart is necessary. The logs show the input events, each floating query,
  // the isActive() and startQuery() time of each provider, and the rows the box gets.
  function debugLog() {
    const PREF = "arc.urlbar.debug";
    const on = () => Services.prefs.getBoolPref(PREF, false);
    const t0 = Date.now();
    const log = (...args) => win.console.log(`arc urlbar +${Date.now() - t0}ms:`, ...args);
    const rows = (context) =>
      (context.results ?? [])
        .slice(0, 6)
        .map((r) => `${r.heuristic ? "*" : ""}${r.providerName}:${r.type}:${(r.payload.url ?? r.payload.query ?? "").slice(0, 60)}`);
    let wrapped = false;
    let header = false;
    const prefValue = (name) => {
      const { prefs } = Services;
      switch (prefs.getPrefType(name)) {
        case prefs.PREF_BOOL:
          return prefs.getBoolPref(name);
        case prefs.PREF_INT:
          return prefs.getIntPref(name);
        case prefs.PREF_STRING:
          return prefs.getStringPref(name);
        default:
          return "unset";
      }
    };

    // Times isActive() and startQuery() of every provider, for floating queries only.
    function wrapProviders() {
      wrapped = true;
      for (const provider of parentController.manager.providers) {
        for (const method of ["isActive", "startQuery"]) {
          const original = provider[method];
          provider[method] = async function (context, ...rest) {
            if (!on() || context?.muxer !== MUXER_NAME) {
              return original.call(this, context, ...rest);
            }
            const start = Date.now();
            const slow = setTimeout(() => log(`${provider.name}.${method} still running`, context.searchString), 1000);
            try {
              const value = await original.call(this, context, ...rest);
              const ms = Date.now() - start;
              if (method === "startQuery" || value || ms > 20) {
                log(`${provider.name}.${method}`, JSON.stringify(context.searchString), value ?? "", `${ms} ms`);
              }
              return value;
            } catch (e) {
              log(`${provider.name}.${method} error`, e);
              throw e;
            } finally {
              clearTimeout(slow);
            }
          };
        }
      }
    }

    for (const type of ["input", "compositionstart", "compositionend", "keydown"]) {
      gURLBar.inputField.addEventListener(
        type,
        (event) => {
          if (mode && on()) {
            log(type, event.key ?? "", event.inputType ?? "", JSON.stringify(event.data ?? ""), {
              isComposing: event.isComposing,
              value: gURLBar.value,
            });
          }
        },
        true
      );
    }

    gURLBar.controller.addListener?.({
      onQueryResults(context) {
        if (mode && on()) {
          log("view gets rows", JSON.stringify(context.searchString), rows(context));
        }
      },
      onQueryCancelled(context) {
        if (mode && on()) {
          log("query cancelled", JSON.stringify(context.searchString));
        }
      },
    });

    return {
      query(context, done) {
        if (!on() || !mode) {
          return;
        }
        if (!header) {
          header = true;
          const prefs = ["keepPanelOpenDuringImeComposition", "autoFill", "delay", "maxRichResults"];
          log("Firefox", Services.appinfo.version, "module exports providers:", !!FLOATING_PROVIDERS, {
            ...Object.fromEntries(prefs.map((p) => [p, prefValue(`browser.urlbar.${p}`)])),
            providers: parentController.manager.providers.map((p) => p.name).join(","),
          });
        }
        if (!wrapped) {
          wrapProviders();
        }
        const start = Date.now();
        log("query start", JSON.stringify(context.searchString), {
          allowAutofill: context.allowAutofill,
          searchMode: !!context.searchMode,
          providers: context.providers?.length ?? "all",
        });
        done.then(
          () => log("query end", JSON.stringify(context.searchString), `${Date.now() - start} ms`, rows(context)),
          (e) => log("query error", JSON.stringify(context.searchString), e)
        );
      },
    };
  }

  // Cmd+T: picked results open in a new tab. An empty tab (about:newtab) is reused.
  // Cmd+L: the Firefox default ("current", Alt+Enter "tab").
  // Tab-switch results do not use this: Firefox switches to the open tab.
  const controller = gURLBar.controller;
  const whereToOpen = controller.whereToOpen.bind(controller);
  controller.whereToOpen = function (event) {
    const where = whereToOpen(event);
    if (mode) {
      picked = true;
    }
    if (mode === "new" && where === "current" && !isEmptyTab(gBrowser.selectedTab)) {
      return "tab";
    }
    return where;
  };

  gURLBar.inputField.addEventListener(
    "keydown",
    (event) => {
      if (mode && event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close();
        gBrowser.selectedBrowser.focus();
      }
    },
    true
  );

  // A click outside, a picked result or a tab switch moves the focus away. That closes the box.
  // A click outside puts the page URL back. After a pick, Firefox already shows the new URL.
  gURLBar.inputField.addEventListener("blur", () => close({ revert: !picked }));

  // A click on browser UI that takes no focus (the sidebar, a toolbar) does not blur the input.
  // Close the box on it too. Menus and panels (the input context menu) keep it open.
  win.addEventListener(
    "mousedown",
    (event) => {
      const target = event.target;
      if (mode && !gURLBar.contains(target) && !target.closest?.("menupopup, panel")) {
        close();
      }
    },
    true
  );

  function sameModifiers(a, b) {
    const norm = (m) =>
      (m || "")
        .split(/[\s,]+/)
        .filter(Boolean)
        .map((x) => x.toLowerCase())
        .sort()
        .join(",");
    return norm(a) === norm(b);
  }

  // A key with the same combo (Cmd+T: key_newNavigatorTab, Cmd+L: focusURLBar) now runs our command.
  // In tests, a disabled key with the same combo still blocked a new key, so we reuse the key.
  function bind(shortcut, id, onCommand) {
    const command = document.createXULElement("command");
    command.id = `cmd_${id}`;
    command.addEventListener("command", onCommand);
    document.getElementById("mainCommandSet").append(command);

    const matches = [...document.querySelectorAll("keyset key")].filter(
      (key) =>
        (key.getAttribute("key") || "").toUpperCase() === shortcut.key.toUpperCase() &&
        sameModifiers(key.getAttribute("modifiers"), shortcut.modifiers)
    );
    for (const key of matches) {
      key.removeAttribute("oncommand");
      key.setAttribute("command", command.id);
    }
    // A key added to an existing keyset does not fire; a new keyset does.
    if (!matches.length) {
      const keyset = document.createXULElement("keyset");
      keyset.id = `${id}-keyset`;
      const key = document.createXULElement("key");
      key.id = `${id}-key`;
      key.setAttribute("key", shortcut.key);
      key.setAttribute("modifiers", shortcut.modifiers);
      key.setAttribute("command", command.id);
      keyset.append(key);
      document.getElementById("mainKeyset").after(keyset);
    }
  }

  bind(SHORTCUT, "arcFloatingUrlbar", () => open("new"));
  bind(SHORTCUT_CURRENT_TAB, "arcFloatingUrlbarCurrentTab", () => open("current"));

  win.arcFloatingUrlbar = {
    open,
    close,
    isOpen: () => !!mode,
    mode: () => mode,
    shortcut: SHORTCUT,
    shortcutCurrentTab: SHORTCUT_CURRENT_TAB,
  };
})(this);
