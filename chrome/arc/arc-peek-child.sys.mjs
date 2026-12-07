// arc-firefox: Peek, content side. Decision: docs/decisions/0009-peek.md.
// arc-peek.uc.js registers this JSWindowActor (ChromeUtils.registerWindowActor). It runs in the content
// process of each top-level page of a tab.
//
// - A left click on a link with the Peek modifier (pref arc.peek.modifier, default "shift") opens Peek.
// - A plain left click on a link to another site from a kept tab (an Essential or a space pin) opens Peek
//   (pref arc.peek.auto). The chrome side publishes the kept tabs in sharedData ("arc-peek").
// - In a Peek page, a link that would open a new tab loads in the Peek.
// - A target=_blank link from a kept tab is not handled here. Firefox opens the new tab, and arc-peek.uc.js
//   makes it the Peek tab (browserDOMWindow). So the opener relation stays.
// - A navigation by script to another site from a kept tab (location.href in a click handler) opens Peek.
//   The Navigation API "navigate" event shows it; only with transient user activation, only GET.
// - Escape in a Peek page closes the Peek.
// The click listener is a capture listener on the window: it runs before the page handlers. After the link
// code, a click is already "handled" (defaultPrevented), so a later listener cannot decide.
// Our preventDefault stops the navigation and the Firefox link click handler (ClickHandlerChild checks
// defaultPrevented); stopPropagation keeps the page handlers out of a click that opens a Peek.

import { XPCOMUtils } from "resource://gre/modules/XPCOMUtils.sys.mjs";

const lazy = {};
ChromeUtils.defineESModuleGetters(lazy, {
  BrowserUtils: "resource://gre/modules/BrowserUtils.sys.mjs",
  E10SUtils: "resource://gre/modules/E10SUtils.sys.mjs",
});
XPCOMUtils.defineLazyPreferenceGetter(lazy, "auto", "arc.peek.auto", true);
XPCOMUtils.defineLazyPreferenceGetter(lazy, "modifier", "arc.peek.modifier", "shift");

const SHARED_KEY = "arc-peek";
const MODIFIERS = ["shift", "alt", "ctrl", "meta"];

// "shift", "alt+shift", "accel" (Cmd on macOS, else Ctrl). "" or "none": no manual Peek.
export function parseModifier(value, platform = Services.appinfo.OS) {
  const accel = platform === "Darwin" ? "meta" : "ctrl";
  const names = String(value ?? "")
    .toLowerCase()
    .split("+")
    .map((n) => n.trim())
    .filter(Boolean)
    .map((n) => ({ accel, cmd: "meta", command: "meta", control: "ctrl", option: "alt" })[n] ?? n);
  if (!names.length || names.includes("none") || names.some((n) => !MODIFIERS.includes(n))) {
    return null;
  }
  return new Set(names);
}

function modifiersOf(event) {
  return new Set(MODIFIERS.filter((n) => event[`${n}Key`]));
}

function sameSet(a, b) {
  return a.size === b.size && [...a].every((n) => b.has(n));
}

// The site without the scheme: the registrable domain (eTLD+1), or the host for an IP or "localhost".
function siteOf(uri) {
  try {
    return Services.eTLD.getSchemelessSite(uri);
  } catch {
    try {
      return uri.host;
    } catch {
      return "";
    }
  }
}

// A link target other than this frame: "_blank" or a window name. The <base target> counts too.
function opensNewWindow(node) {
  const target = (node.getAttribute?.("target") || node.ownerDocument?.querySelector("base[target]")?.target || "")
    .trim()
    .toLowerCase();
  return !!target && !["_self", "_top", "_parent"].includes(target);
}

export class ArcPeekChild extends JSWindowActorChild {
  handleEvent(event) {
    if (event.type === "click") {
      this.onClick(event);
    } else if (event.type === "DOMWindowCreated") {
      this.contentWindow?.navigation?.addEventListener("navigate", (e) => this.onNavigate(e));
    } else if (event.type === "keydown") {
      this.onKeyDown(event);
    }
  }

  state() {
    const value = Services.cpmm.sharedData.get(SHARED_KEY);
    const id = this.browsingContext.browserId;
    return { kept: !!value?.kept?.includes(id), peek: !!value?.peeks?.includes(id) };
  }

  onClick(event) {
    if (!event.isTrusted || event.defaultPrevented || event.button !== 0) {
      return;
    }
    const doc = this.document;
    const [href, node] = lazy.BrowserUtils.hrefAndLinkNodeForClickEvent(event);
    if (!href || !node || node.hasAttribute?.("download")) {
      return;
    }
    let uri;
    try {
      uri = Services.io.newURI(href);
    } catch {
      return;
    }
    if (uri.scheme !== "http" && uri.scheme !== "https") {
      return;
    }
    const pressed = modifiersOf(event);
    const wanted = parseModifier(lazy.modifier);
    let reason = null;
    if (wanted && sameSet(pressed, wanted)) {
      reason = "modifier";
    } else if (!pressed.size) {
      const state = this.state();
      const here = doc.documentURIObject;
      if (state.peek) {
        // In a Peek, a link that would open a new tab or window loads in the Peek.
        if (opensNewWindow(node)) {
          reason = "peek";
        }
      } else if (
        lazy.auto &&
        state.kept &&
        !opensNewWindow(node) &&
        /^https?$/.test(here.scheme) &&
        siteOf(here) !== siteOf(uri)
      ) {
        reason = "auto";
      }
    }
    if (!reason) {
      return;
    }
    try {
      Services.scriptSecurityManager.checkLoadURIStrWithPrincipal(doc.nodePrincipal, href);
    } catch {
      return;
    }
    const referrerInfo = Cc["@mozilla.org/referrer-info;1"].createInstance(Ci.nsIReferrerInfo);
    referrerInfo.initWithElement(node);
    // The link rectangle (CSS pixels of the page, with the zoom): the open animation starts there.
    const r = node.getBoundingClientRect?.();
    const zoom = this.browsingContext.fullZoom || 1;
    event.preventDefault();
    event.stopPropagation();
    this.sendAsyncMessage("ArcPeek:Open", {
      url: uri.spec,
      reason,
      referrerInfo: lazy.E10SUtils.serializeReferrerInfo(referrerInfo),
      rect: r ? { x: r.x * zoom, y: r.y * zoom, width: r.width * zoom, height: r.height * zoom } : null,
    });
  }

  // A navigation of this page by script (location.href, location.assign, a form GET), not by the browser UI.
  // A plain link click does not come here: onClick stopped it before.
  onNavigate(event) {
    if (
      !event.cancelable ||
      event.defaultPrevented ||
      event.hashChange ||
      event.downloadRequest !== null ||
      event.formData ||
      !["push", "replace"].includes(event.navigationType)
    ) {
      return;
    }
    const win = this.contentWindow;
    const doc = this.document;
    // Only after a user action (transient activation). An automatic redirect, for example a login, stays.
    if (!lazy.auto || !win?.navigator.userActivation?.isActive) {
      return;
    }
    const state = this.state();
    if (!state.kept || state.peek) {
      return;
    }
    let uri;
    try {
      uri = Services.io.newURI(event.destination.url);
    } catch {
      return;
    }
    const here = doc.documentURIObject;
    if (!/^https?$/.test(uri.scheme) || !/^https?$/.test(here.scheme) || siteOf(here) === siteOf(uri)) {
      return;
    }
    try {
      Services.scriptSecurityManager.checkLoadURIStrWithPrincipal(doc.nodePrincipal, uri.spec);
    } catch {
      return;
    }
    const referrerInfo = Cc["@mozilla.org/referrer-info;1"].createInstance(Ci.nsIReferrerInfo);
    referrerInfo.initWithDocument(doc);
    // Firefox cancels the navigation only for a cancel by content (defaultPrevented by a chrome caller
    // does not count). Without Xrays, the call runs in the page compartment.
    Cu.waiveXrays(event).preventDefault();
    this.sendAsyncMessage("ArcPeek:Open", {
      url: uri.spec,
      reason: "auto",
      referrerInfo: lazy.E10SUtils.serializeReferrerInfo(referrerInfo),
      rect: null,
    });
  }

  onKeyDown(event) {
    if (event.key !== "Escape" || event.defaultPrevented || !event.isTrusted) {
      return;
    }
    if (this.state().peek) {
      this.sendAsyncMessage("ArcPeek:Escape", {});
    }
  }
}
