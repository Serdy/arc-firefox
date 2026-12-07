// arc-firefox: Peek, parent side. Decision: docs/decisions/0009-peek.md.
// The JSWindowActor parent gives the messages of arc-peek-child.sys.mjs to the window (arc-peek.uc.js).
// ArcPeekState publishes the kept tabs and the open Peeks of all windows to the content processes
// (Services.ppmm.sharedData "arc-peek"). The child reads them in its click handler, which must decide at once.
//
// Windows register by the id of their browsing context. A property on the window (window.arcPeek) does not
// work here: the loader scope sets it on its own wrapper, and this module does not see it.

const SHARED_KEY = "arc-peek";
// id -> { handler, kept: [browserId], peeks: [browserId] }
const windows = new Map();

function publish() {
  const kept = new Set();
  const peeks = new Set();
  for (const w of windows.values()) {
    w.kept.forEach((id) => kept.add(id));
    w.peeks.forEach((id) => peeks.add(id));
  }
  Services.ppmm.sharedData.set(SHARED_KEY, { kept: [...kept], peeks: [...peeks] });
  Services.ppmm.sharedData.flush();
}

export const ArcPeekState = {
  register(id, handler) {
    windows.set(id, { handler, kept: [], peeks: [] });
  },
  unregister(id) {
    windows.delete(id);
    publish();
  },
  // The kept tabs and the open Peek of one window, as browser ids.
  update(id, { kept, peeks }) {
    const w = windows.get(id);
    if (w) {
      w.kept = kept;
      w.peeks = peeks;
      publish();
    }
  },
  handlerFor(browser) {
    const id = browser?.ownerDocument?.defaultView?.browsingContext?.id;
    return id ? (windows.get(id)?.handler ?? null) : null;
  },
};

export class ArcPeekParent extends JSWindowActorParent {
  receiveMessage(message) {
    if (this.browsingContext !== this.browsingContext.top) {
      return;
    }
    const browser = this.browsingContext.embedderElement;
    const handler = ArcPeekState.handlerFor(browser);
    if (!handler) {
      return;
    }
    if (message.name === "ArcPeek:Open") {
      const data = message.data ?? {};
      // The window checks the request again with its own state. The page principal comes from the
      // window global, not from the content process.
      handler.onLinkClick(browser, {
        url: typeof data.url === "string" ? data.url : "",
        reason: ["auto", "peek"].includes(data.reason) ? data.reason : "modifier",
        referrerInfo: typeof data.referrerInfo === "string" ? data.referrerInfo : null,
        rect: data.rect ?? null,
        principal: this.manager.documentPrincipal,
      });
    } else if (message.name === "ArcPeek:Escape") {
      handler.onEscape(browser);
    }
  }
}
