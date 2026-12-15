// arc-firefox: Cmd+Shift+C copies the URL of the current tab, like Arc. Style: arc-copy-url.uc.css.
// Decision: docs/decisions/0010-copy-url.md. Loaded into each browser window by autoconfig/config.js.
//
// - The key is a reserved XUL key: it also works when a web page, a PDF, an about: page or the urlbar
//   (the Cmd+T / Cmd+L box, open or closed) has the focus. A page cannot block it.
// - Firefox binds Cmd+Shift+C to the DevTools element picker (key_inspectorMac). This script removes each
//   DevTools key with the same combination from #devtoolsKeyset. Cmd+Opt+C (key_inspector) stays the Inspector.
// - The copied text is the exact URL of the page (currentURI.spec), with the Firefox clipboard helper.
// - With an open Peek (arc-peek.uc.js), the Peek URL is copied.
// - A toast ("Copied URL") shows at the bottom of the content area for 1.5 s.
"use strict";
(function arcCopyUrl(win) {
  // "accel" is Cmd on macOS, Ctrl elsewhere. Change these values to rebind.
  const SHORTCUT = { key: "C", modifiers: "accel,shift" };
  const TOAST_MS = 1500;
  const TOAST_TEXT = "Copied URL";

  const { document, gBrowser } = win;
  if (!gBrowser || win.arcCopyUrl) {
    return;
  }

  const sameShortcut = (key) => {
    const mods = (key.getAttribute("modifiers") || "")
      .split(/[,\s]+/)
      .filter(Boolean)
      .sort()
      .join(",");
    const want = SHORTCUT.modifiers.split(",").sort().join(",");
    return (key.getAttribute("key") || "").toUpperCase() === SHORTCUT.key && mods === want;
  };

  // DevTools adds its keyset at window start and again when DevTools is turned on (devtools.policy.disabled).
  // A changed keyset must be detached and attached again, else Firefox keeps the old keys (bug 832984).
  function releaseDevtoolsKey() {
    const keyset = document.getElementById("devtoolsKeyset");
    if (!keyset) {
      return;
    }
    const keys = [...keyset.querySelectorAll("key")].filter(sameShortcut);
    if (!keys.length) {
      return;
    }
    for (const key of keys) {
      key.remove();
    }
    const parent = keyset.parentNode;
    const next = keyset.nextSibling;
    keyset.remove();
    parent.insertBefore(keyset, next);
  }

  // The page whose URL the key copies: the Peek page if a Peek is open, else the selected tab.
  function currentBrowser() {
    const peek = win.arcPeek?.current;
    if (peek && !peek.closing && peek.tab?.linkedBrowser) {
      return peek.tab.linkedBrowser;
    }
    return gBrowser.selectedBrowser;
  }

  function currentUrl() {
    return currentBrowser()?.currentURI?.spec || "";
  }

  const toast = document.createElement("div");
  toast.id = "arc-copy-toast";
  toast.className = "arc-toast";
  toast.setAttribute("role", "status");
  toast.setAttribute("aria-live", "polite");
  const toastIcon = document.createElement("span");
  toastIcon.className = "arc-toast-icon";
  const toastText = document.createElement("span");
  toastText.textContent = TOAST_TEXT;
  toast.append(toastIcon, toastText);
  document.body.append(toast);
  let toastTimer = 0;
  // Tests read this number.
  let copies = 0;

  function showToast() {
    // The toast is centred at the bottom of the content area (also with the Arc sidebar or a Peek).
    const area = document.getElementById("tabbrowser-tabpanels").getBoundingClientRect();
    toast.style.left = `${area.x + area.width / 2}px`;
    toast.style.top = `${area.bottom}px`;
    toast.setAttribute("arc-shown", "");
    win.clearTimeout(toastTimer);
    toastTimer = win.setTimeout(() => toast.removeAttribute("arc-shown"), TOAST_MS);
  }

  function copy() {
    const url = currentUrl();
    if (!url) {
      return null;
    }
    Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(url);
    copies++;
    showToast();
    return url;
  }

  const command = document.createXULElement("command");
  command.id = "cmd_arcCopyUrl";
  command.addEventListener("command", () => copy());
  document.getElementById("mainCommandSet").append(command);

  // A key added to an existing keyset does not fire; a new keyset does (see floating-urlbar.uc.js).
  const keyset = document.createXULElement("keyset");
  keyset.id = "arc-copy-url-keyset";
  const key = document.createXULElement("key");
  key.id = "key_arcCopyUrl";
  key.setAttribute("key", SHORTCUT.key);
  key.setAttribute("modifiers", SHORTCUT.modifiers);
  key.setAttribute("reserved", "true");
  key.setAttribute("command", command.id);
  keyset.append(key);
  document.getElementById("mainKeyset").after(keyset);

  releaseDevtoolsKey();
  const keysetParent = document.getElementById("mainKeyset").parentNode;
  new win.MutationObserver(releaseDevtoolsKey).observe(keysetParent, { childList: true });

  win.arcCopyUrl = {
    copy,
    currentUrl,
    toast,
    shortcut: SHORTCUT,
    toastMs: TOAST_MS,
    get copies() {
      return copies;
    },
  };
})(this);
