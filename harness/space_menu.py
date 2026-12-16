"""The space menu with real mouse events, for spaces_test.py and arc_import_test.py.

The events go through Window.synthesizeMouseEvent (like EventUtils.synthesizeMouse), so the
Firefox listeners (sidebar-main, the auto-hide overlay) see them like a user click.
macOS sends "contextmenu" from the widget, not from mousedown, so the script sends it itself:

- "right": mousedown (button 2), contextmenu (button 2), mouseup (button 2),
- "ctrl": the same with Ctrl. macOS Firefox makes Ctrl+click a button 2 event
  (widget/cocoa/nsCocoaWindow.mm, mouseDown:, menuForEvent:). A button 0 contextmenu is the menu key:
  Firefox sends it to the focused element.

The point is the centre of the element, or ("start") 3px from its left edge: the empty part of the space row.

Then the mouse leaves the overlay for the menu: a move over the page and a mouseout out of the window.
"""

from __future__ import annotations

import json
from collections.abc import Callable

OPEN_MENU_JS = """
const [selector, kind, at] = %s;
const target = document.querySelector(selector);
const menu = document.getElementById("arc-space-menu");
const root = document.documentElement;
const activeBefore = arcSpaces.active();
const r = target.getBoundingClientRect();
const x = at === "start" ? r.x + 3 : r.x + r.width / 2, y = r.y + r.height / 2;
const hit = document.elementFromPoint(x, y);
const CTRL = Ci.nsIDOMWindowUtils.MODIFIER_CONTROL;
const send = (type, button, modifiers = 0) =>
  window.synthesizeMouseEvent(type, x, y, { button, modifiers }, { isDOMEventSynthesized: false });
const shown = new Promise((res) => {
  menu.addEventListener("popupshown", () => res(true), { once: true });
  setTimeout(() => res(false), 1500);
});
if (kind === "right") {
  send("mousedown", 2); send("contextmenu", 2); send("mouseup", 2);
} else {
  send("mousedown", 2, CTRL); send("contextmenu", 2, CTRL); send("mouseup", 2, CTRL);
}
const opened = await shown;
const peekAtOpen = root.hasAttribute("arc-sidebar-peek");
// The mouse goes into the menu: over the page in this window, then out of the window.
const page = gBrowser.selectedBrowser.getBoundingClientRect();
window.synthesizeMouseEvent("mousemove", page.x + page.width / 2, page.y + page.height / 2, {},
  { isDOMEventSynthesized: false });
document.documentElement.dispatchEvent(new MouseEvent("mouseout", { bubbles: true, relatedTarget: null,
  clientX: page.x + page.width / 2, clientY: page.y + page.height / 2 }));
await new Promise((res) => setTimeout(res, 800));
return JSON.stringify({
  hit: hit === target || target.contains(hit),
  hitSpace: hit?.closest?.("[data-space-id]")?.dataset.spaceId ?? null,
  opened,
  state: menu.state,
  space: arcSpaces.menuSpace(),
  activeBefore,
  activeAfter: arcSpaces.active(),
  peekAtOpen,
  peekLater: root.hasAttribute("arc-sidebar-peek"),
  items: [...menu.children].filter((c) => !c.hidden).map((c) => c.getAttribute("label")).filter(Boolean),
  deleteDisabled: document.getElementById("arc-space-menu-delete").disabled,
});
"""

# Runs an item of the open menu like a user (activateItem), and waits for the menu to close.
ACTIVATE_JS = """
const [id] = %s;
const menu = document.getElementById("arc-space-menu");
const item = document.getElementById(id);
const hidden = new Promise((res) => menu.addEventListener("popuphidden", () => res(true), { once: true }));
if (item.parentNode === menu) {
  menu.activateItem(item);
} else {
  item.doCommand();
  menu.hidePopup();
}
await hidden;
// An open menu gets all mouse events, so the sidebar keeps :hover. The next user move reaches the page.
await new Promise((res) => setTimeout(res, 100));
const page = gBrowser.selectedBrowser.getBoundingClientRect();
window.synthesizeMouseEvent("mousemove", page.x + page.width / 2 + 10, page.y + page.height / 2, {},
  { isDOMEventSynthesized: false });
await new Promise((res) => setTimeout(res, 600));
return JSON.stringify({ state: menu.state, peek: document.documentElement.hasAttribute("arc-sidebar-peek") });
"""


def _async(js: str) -> str:
    return "return (async () => {" + js + "})()"


def open_js(selector: str, kind: str, at: str = "center") -> str:
    """JS that opens the space menu with real mouse events.

    kind: "right" or "ctrl". at: "center" or "start" (3px from the left edge).
    """
    return _async(OPEN_MENU_JS % json.dumps([selector, kind, at]))


def activate_js(item_id: str) -> str:
    """JS that runs an item of the open space menu (also in the Colour submenu)."""
    return _async(ACTIVATE_JS % json.dumps([item_id]))


def open_menu(chrome: Callable[[str], object], selector: str, kind: str, at: str = "center") -> dict:
    return json.loads(chrome(open_js(selector, kind, at)))


def activate(chrome: Callable[[str], object], item_id: str) -> dict:
    return json.loads(chrome(activate_js(item_id)))


def close_menu(chrome: Callable[[str], object]) -> None:
    chrome('document.getElementById("arc-space-menu").hidePopup(); return 1')
