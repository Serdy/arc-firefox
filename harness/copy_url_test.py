#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""End-to-end test of Cmd+Shift+C (chrome/arc/arc-copy-url.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1) or from a file in a temp folder.
Checks, each with a real key press (chrome context) and the system clipboard:

- the key copies the exact URL (scheme, query, fragment) and shows the toast; the toast goes after ~1.5 s,
- the DevTools element picker does not start; Firefox key_inspectorMac is gone, Cmd+Opt+C stays the Inspector,
- with DevTools open, the key copies and does not start the picker,
- a page that cancels the keydown cannot block the key,
- about: pages, a PDF (pdf.js), the Cmd+T and Cmd+L box open (the box stays open),
- a Peek (arc-peek.uc.js when it is loaded, else a stand-in win.arcPeek): the Peek URL is copied,
- a new window gets the key too,
- the Arc layout (vertical tabs): the toast is at the bottom of the content card.

The test writes to the macOS clipboard. It puts the text that was there before back at the end.
Screenshots (dark and light): shots/copy-url/.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "copy-url"
APP = ROOT / ".ff-app" / "Firefox.app"

# A one-page PDF with the text "arc pdf".
PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 41>>stream
BT /F1 24 Tf 40 100 Td (arc pdf) Tj ET
endstream endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
trailer<</Root 1 0 R>>
%%EOF
"""


class Server:
    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                path = self.path.split("?")[0]
                if path.startswith("/block"):
                    # The page cancels every keydown.
                    script = (
                        "window.blocked = 0; addEventListener('keydown', (e) => "
                        "{ window.blocked++; e.preventDefault(); }, true);"
                    )
                    body = f"<!doctype html><title>block</title><script>{script}</script><h1>block</h1>"
                else:
                    name = path.strip("/") or "root"
                    body = f"<!doctype html><title>{name}</title><h1>{name}</h1>"
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return self.base + path

    def stop(self) -> None:
        self.httpd.shutdown()


def ff(*args: str) -> str:
    res = subprocess.run(
        ["uv", "run", "-q", str(ROOT / "harness" / "ff.py"), *args], capture_output=True, text=True, cwd=ROOT
    )
    if res.returncode != 0:
        raise SystemExit(f"FAIL: ff {' '.join(args)}\n{res.stdout}{res.stderr}")
    return res.stdout.strip()


def chrome(js: str):
    return json.loads(ff("eval-chrome", js))


def chrome_json(js: str):
    return json.loads(chrome(js))


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def async_js(body: str) -> str:
    return "return (async () => {" + body + "})()"


def wait_for(js: str, what: str, timeout: float = 10.0):
    body = f"""
const end = Date.now() + {int(timeout * 1000)};
while (Date.now() < end) {{
  const v = await (async () => {{ {js} }})();
  if (v) return JSON.stringify(v);
  await new Promise((res) => setTimeout(res, 100));
}}
return JSON.stringify(null);
"""
    value = chrome_json(async_js(body))
    check(value is not None, f"wait: {what}")
    return value


CLIPBOARD_READ = """
const t = Cc["@mozilla.org/widget/transferable;1"].createInstance(Ci.nsITransferable);
t.init(null);
t.addDataFlavor("text/plain");
try {
  Services.clipboard.getData(t, Services.clipboard.kGlobalClipboard, null);
  const out = {};
  t.getTransferData("text/plain", out);
  return out.value.QueryInterface(Ci.nsISupportsString).data;
} catch {
  return null;
}
"""


def clipboard() -> str | None:
    return chrome(CLIPBOARD_READ)


def set_clipboard(text: str) -> None:
    chrome(
        'Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper)'
        f".copyString({json.dumps(text)}); return 1"
    )


DEVTOOLS_JS = """
const { require } = ChromeUtils.importESModule("resource://devtools/shared/loader/Loader.sys.mjs");
const { gDevTools } = require("devtools/client/framework/devtools");
const tb = gDevTools.getToolboxForTab(gBrowser.selectedTab);
return JSON.stringify({
  toolbox: !!tb, tool: tb?.currentToolId ?? null, picking: !!tb?.nodePicker?.isPicking,
});
"""

# Without a toolbox, do not load the DevTools loader (it is not loaded before a DevTools key).
TOOLBOX_OPEN_JS = """
return !!document.querySelector(".devtools-toolbox-bottom-iframe, .devtools-toolbox-side-iframe, "
  + ".devtools-toolbox-window-iframe");
"""

# The state right after the key: one WebDriver session (`steps`), so the toast is still up.
PRESS_STATE = """
const toast = document.getElementById("arc-copy-toast");
const r = toast.getBoundingClientRect();
const area = document.getElementById("tabbrowser-tabpanels").getBoundingClientRect();
const cs = getComputedStyle(toast);
return JSON.stringify({
  copies: arcCopyUrl.copies,
  shown: toast.hasAttribute("arc-shown"),
  opacity: Number(cs.opacity),
  text: toast.textContent,
  inArea: r.width > 0 && r.left >= area.left && r.right <= area.right && r.top >= area.top
    && r.bottom <= area.bottom,
  bottomGap: area.bottom - r.bottom,
  urlbarFloating: gURLBar.hasAttribute("arc-floating"),
  urlbarFocused: gURLBar.focused,
  selected: gBrowser.selectedBrowser.currentURI.spec,
});
"""


def one_line(js: str) -> str:
    return " ".join(line.strip() for line in js.strip().splitlines())


def press(*before: str, shot: str | None = None) -> dict:
    """Run the steps in `before`, press Cmd+Shift+C, read the state. One WebDriver session."""
    steps = [*before, "key Cmd+Shift+C", "sleep 0.4", "eval-chrome " + shlex.quote(one_line(PRESS_STATE))]
    if shot:
        steps.append(f"shot {shlex.quote(str(SHOTS / shot))}")
    out = ff("steps", *steps).splitlines()
    line = next(x for x in reversed(out) if x.startswith('"'))
    return json.loads(json.loads(line))


def expect_copy(url: str, what: str, *before: str, shot: str | None = None) -> dict:
    count = chrome("arcCopyUrl.copies")
    set_clipboard("arc-test-before")
    st = press(*before, shot=shot)
    check(st["copies"] == count + 1, f"{what}: the key fired once ({st['copies'] - count})")
    check(st["shown"] and st["text"] == "Copied URL", f"{what}: toast shown")
    got = clipboard()
    check(got == url, f"{what}: clipboard is {got!r}")
    return st


def load(url: str) -> None:
    chrome("gBrowser.selectedTab = gBrowser.addTrustedTab(" + json.dumps(url) + "); return 1")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)} "
        "&& !gBrowser.selectedBrowser.webProgress.isLoadingDocument",
        f"{url} loads",
    )


def test_basic(srv: Server) -> None:
    url = srv.url("/Page-One?q=a%20b&x=1#Part")
    load(url)
    st = expect_copy(url, "web page", shot="toast-dark.png")
    check(st["inArea"] and 0 < st["bottomGap"] < 80, f"toast at the bottom of the content area: {st}")
    check(st["opacity"] > 0.5, f"toast visible (opacity {st['opacity']})")
    hidden = wait_for(
        'return !document.getElementById("arc-copy-toast").hasAttribute("arc-shown")',
        "toast goes after ~1.5 s",
        timeout=3,
    )
    check(hidden, "toast hidden")
    check(not chrome(TOOLBOX_OPEN_JS), "DevTools did not open")
    check(chrome('!document.getElementById("key_inspectorMac")'), "Firefox key_inspectorMac removed")
    mods = chrome('document.getElementById("key_inspector")?.getAttribute("modifiers")')
    check(mods == "accel,alt", f"Cmd+Opt+C stays the Inspector key ({mods})")


# A real key press with the page focused: nsITextInputProcessor sends it the way the OS does
# (parent, then the page, then the parent again). The chrome-context `ff key` does not reach the page.
PAGE_KEY_JS = """
return (async () => {
  const before = arcCopyUrl.copies;
  gBrowser.selectedBrowser.focus();
  const tip = Cc["@mozilla.org/text-input-processor;1"].createInstance(Ci.nsITextInputProcessor);
  if (!tip.beginInputTransactionForTests(window)) return JSON.stringify({ error: "no input transaction" });
  const ev = (key, code) => new KeyboardEvent("", { key, code });
  tip.keydown(ev("Meta", "MetaLeft"));
  tip.keydown(ev("Shift", "ShiftLeft"));
  tip.keydown(ev("C", "KeyC"));
  tip.keyup(ev("C", "KeyC"));
  tip.keyup(ev("Shift", "ShiftLeft"));
  tip.keyup(ev("Meta", "MetaLeft"));
  await new Promise((res) => setTimeout(res, 400));
  return JSON.stringify({
    fired: arcCopyUrl.copies - before,
    shown: document.getElementById("arc-copy-toast").hasAttribute("arc-shown"),
  });
})()
"""


def expect_page_key_copy(url: str, what: str) -> None:
    set_clipboard("arc-test-before")
    st = chrome_json(PAGE_KEY_JS)
    check(st.get("fired") == 1 and st.get("shown"), f"{what}, page focused, real key: fired and toast {st}")
    got = clipboard()
    check(got == url, f"{what}, page focused, real key: clipboard is {got!r}")


def test_block(srv: Server) -> None:
    url = srv.url("/block")
    load(url)
    expect_copy(url, "page that cancels keydown")
    expect_page_key_copy(url, "page that cancels keydown")
    blocked = json.loads(ff("eval-content", "window.blocked"))
    check(blocked >= 1, f"the page got keydown events and cancelled them ({blocked})")


def test_about_and_pdf(pdf: Path) -> None:
    for url in ("about:robots", "about:preferences", "about:newtab"):
        load(url)
        expect_copy(url, url)
    pdf_url = pdf.as_uri()
    load(pdf_url)
    wait_for(
        'return gBrowser.selectedBrowser.contentPrincipal?.spec?.startsWith("resource://pdf.js") '
        '|| gBrowser.selectedBrowser.documentContentType === "application/pdf"',
        "PDF viewer",
    )
    expect_copy(pdf_url, "PDF", shot="pdf.png")
    expect_page_key_copy(pdf_url, "PDF")


def test_urlbar_box(srv: Server) -> None:
    url = srv.url("/box")
    load(url)
    st = expect_copy(url, "Cmd+T box open", "key Cmd+T", "sleep 0.5", shot="box-t.png")
    check(st["urlbarFloating"] and st["urlbarFocused"], f"Cmd+T box stays open: {st}")
    ff("steps", "key Escape")
    st = expect_copy(url, "Cmd+L box open", "key Cmd+L", "sleep 0.5")
    check(st["urlbarFloating"] and st["urlbarFocused"], f"Cmd+L box stays open: {st}")
    ff("steps", "key Escape")


PEEK_STUB = """
const [url] = %s;
const peekTab = gBrowser.addTrustedTab(url);
window.arcPeek = { current: { tab: peekTab, parent: gBrowser.selectedTab, closing: false }, stub: true };
return 1;
"""


def test_peek(srv: Server) -> None:
    parent = srv.url("/peek-parent")
    target = srv.url("/peek-target?id=7")
    load(parent)
    real = "arc-peek.uc.js" in chrome("window.arcLoaderFiles")
    if real:
        chrome(f"arcPeek.open(gBrowser.selectedTab, {json.dumps(target)}); return 1")
        wait_for(
            "const p = arcPeek.current; return p && !p.closing "
            f"&& p.tab.linkedBrowser.currentURI.spec === {json.dumps(target)} "
            "&& !p.tab.linkedBrowser.webProgress.isLoadingDocument",
            "Peek open",
        )
    else:
        chrome(PEEK_STUB % json.dumps([target]))
        wait_for(
            f"return arcPeek.current.tab.linkedBrowser.currentURI.spec === {json.dumps(target)}",
            "stand-in Peek tab loads",
        )
    what = "Peek" if real else "Peek (stand-in, arc-peek.uc.js not on this branch)"
    expect_copy(target, what, shot="peek.png" if real else None)
    if real:
        chrome("arcPeek.close({ animate: false }); return 1")
    else:
        chrome("const t = arcPeek.current.tab; delete window.arcPeek; gBrowser.removeTab(t); return 1")
    expect_copy(parent, "after the Peek closes")


def test_devtools(srv: Server) -> None:
    url = srv.url("/devtools")
    load(url)
    ff("key", "Cmd+Alt+C")
    st = wait_for(
        "const s = JSON.parse((() => {" + DEVTOOLS_JS + "})()); return s.toolbox && s.picking ? s : 0",
        "Cmd+Opt+C opens the Inspector picker",
    )
    check(st["tool"] == "inspector", f"Inspector: {st}")
    ff("key", "--content", "Escape")
    wait_for(
        "const s = JSON.parse((() => {" + DEVTOOLS_JS + "})()); return !s.picking ? 1 : 0", "picker stops"
    )
    expect_copy(url, "DevTools open", shot="devtools.png")
    st = chrome_json(DEVTOOLS_JS)
    check(st["toolbox"] and not st["picking"], f"the key did not start the picker: {st}")
    chrome(
        'const { require } = ChromeUtils.importESModule("resource://devtools/shared/loader/Loader.sys.mjs");'
        'require("devtools/client/framework/devtools").gDevTools.closeToolboxForTab(gBrowser.selectedTab);'
        "return 1"
    )
    wait_for(
        "return " + one_line(TOOLBOX_OPEN_JS).removeprefix("return ").rstrip(";") + " ? 0 : 1",
        "DevTools closed",
    )


# The second browser window (the test opens it).
# Marionette can switch to the new window, so the first window gets a mark.
OTHER = (
    '[...Services.wm.getEnumerator("navigator:browser")]'
    ".find((w) => !w.document.documentElement.hasAttribute('arc-test-first'))"
)


def test_new_window(srv: Server) -> None:
    url = srv.url("/second-window")
    w = f"const W = {OTHER};"
    chrome('document.documentElement.setAttribute("arc-test-first", ""); OpenBrowserWindow(); return 1')
    wait_for(w + "return W?.arcCopyUrl && W.gBrowser ? 1 : 0", "new window loads the script")
    keys = chrome(
        w + "const d = W.document;"
        'return [!!d.getElementById("key_arcCopyUrl"), !d.getElementById("key_inspectorMac")]'
    )
    check(keys == [True, True], f"new window: our key, no key_inspectorMac {keys}")
    chrome(w + f"W.gBrowser.selectedTab = W.gBrowser.addTrustedTab({json.dumps(url)}); return 1")
    wait_for(
        w + f"return W.gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)}",
        "page loads in the new window",
    )
    set_clipboard("arc-test-before")
    js = (
        PAGE_KEY_JS.replace("return (async () => {", "return (async () => {" + w)
        .replace("arcCopyUrl.", "W.arcCopyUrl.")
        .replace("gBrowser.selectedBrowser.focus()", "W.gBrowser.selectedBrowser.focus()")
        .replace("beginInputTransactionForTests(window)", "beginInputTransactionForTests(W)")
        .replace('document.getElementById("arc-copy-toast")', 'W.document.getElementById("arc-copy-toast")')
        .replace("new KeyboardEvent(", "new W.KeyboardEvent(")
    )
    st = chrome_json(js)
    check(st.get("fired") == 1 and st.get("shown"), f"new window, real key: fired and toast {st}")
    got = clipboard()
    check(got == url, f"new window: clipboard is {got!r}")
    chrome(w + "W.close(); return 1")
    wait_for(
        'const all = [...Services.wm.getEnumerator("navigator:browser")];'
        "return all.length === 1 && all[0].document.documentElement.hasAttribute('arc-test-first') ? 1 : 0",
        "only the first window stays",
    )


def test_arc_layout(srv: Server) -> None:
    chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
    wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
    url = srv.url("/arc-layout")
    load(url)
    st = expect_copy(url, "Arc layout", shot="arc-layout.png")
    check(
        st["inArea"] and 0 < st["bottomGap"] < 80, f"Arc layout: toast at the bottom of the content area {st}"
    )
    chrome('Services.prefs.setBoolPref("sidebar.verticalTabs", false); return 1')


def test_light_shot(srv: Server) -> None:
    chrome('Services.prefs.setIntPref("ui.systemUsesDarkTheme", 0); return 1')
    load(srv.url("/light"))
    press("sleep 0.5", shot="toast-light.png")
    chrome('Services.prefs.setIntPref("ui.systemUsesDarkTheme", 1); return 1')


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = Server()
    tmp = tempfile.TemporaryDirectory()
    pdf = Path(tmp.name) / "arc test.pdf"
    pdf.write_bytes(PDF)
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    saved = None
    try:
        saved = clipboard()
        chrome('Services.prefs.setIntPref("ui.systemUsesDarkTheme", 1); return 1')
        loaded = chrome("window.arcLoaderFiles")
        check("arc-copy-url.uc.js" in loaded and "arc-copy-url.uc.css" in loaded, f"loader: {loaded}")
        test_basic(srv)
        test_block(srv)
        test_about_and_pdf(pdf)
        test_urlbar_box(srv)
        test_peek(srv)
        test_devtools(srv)
        test_new_window(srv)
        test_arc_layout(srv)
        test_light_shot(srv)
        print("PASS")
    finally:
        if saved is not None:
            set_clipboard(saved)
        ff("stop")
        srv.stop()
        tmp.cleanup()


if __name__ == "__main__":
    main()
