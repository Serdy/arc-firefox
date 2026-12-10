#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20", "pillow>=10.3"]
# ///
# ruff: noqa: E501 - embedded HTML, CSS and JS
"""Make the README hero GIF (docs/hero-light.gif, docs/hero-dark.gif) with synthetic data only.

Runs on the Firefox copy in .ff-app/Firefox.app and a fresh throwaway profile, headless.
All pages come from a local HTTP proxy in this process: http://<app>.example.com/ gives a fake web app
("Docs", "Mail", ...). The proxy refuses HTTPS (CONNECT), so Firefox makes no other network calls.

Scenes: Work space, switch to Home space, the Cmd+T box, Peek from an Essential, split view.

    uv run harness/hero_demo.py            # writes shots/hero/*.png and docs/hero-*.gif
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import async_js, chrome, ff, set_dark, wait_for  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "hero"
DOCS = ROOT / "docs"
APP = ffcli.test_app()

# host -> (title, accent colour, letter)
APPS = {
    "mail": ("Mail", "#3b82f6", "M"),
    "calendar": ("Calendar", "#ef4444", "C"),
    "chat": ("Chat", "#8b5cf6", "C"),
    "music": ("Music", "#ec4899", "M"),
    "docs": ("Docs", "#2563eb", "D"),
    "tasks": ("Tasks", "#10b981", "T"),
    "design": ("Design", "#f59e0b", "D"),
    "notes": ("Notes", "#eab308", "N"),
    "recipes": ("Recipes", "#f97316", "R"),
    "news": ("News", "#64748b", "N"),
    "travel": ("Travel", "#06b6d4", "T"),
    "photos": ("Photos", "#14b8a6", "P"),
}

# path -> (page title, lines of fake content)
PAGES = {
    "docs/roadmap": ("Roadmap", ["Q1: Spaces and folders", "Q2: Peek and split view", "Q3: Import from Arc"]),
    "docs/q3-plan": (
        "Q3 plan",
        ["Goals", "Launch the new home page", "Ship the mobile beta", "Hire two people"],
    ),
    "docs/meeting-notes": ("Meeting notes", ["Agenda", "Status of the beta", "Next steps"]),
    "tasks/sprint": ("Sprint board", ["To do: Fix the login page", "Doing: New settings", "Done: Dark mode"]),
    "design/icons": ("Icon set", ["24 icons", "Light and dark", "Export as SVG"]),
    "design/colors": ("Colour palette", ["Primary", "Secondary", "Neutral"]),
    "notes/ideas": ("Ideas", ["A quiet mode for the weekend", "Shared lists", "Keyboard first"]),
    "mail/inbox": ("Inbox", []),
    "calendar/week": ("This week", ["Mon: Team sync", "Wed: Design review", "Fri: Demo"]),
    "chat/general": ("#general", ["Alex: Lunch at 12?", "Sam: Sounds good", "Kim: The demo is ready"]),
    "music/mix": ("Weekend mix", ["Track 1", "Track 2", "Track 3"]),
    "recipes/pasta": ("Pasta night", ["Tomatoes", "Garlic", "Basil"]),
    "news/today": ("Today", ["Local weather: sunny", "City park opens a new trail", "Market prices"]),
    "travel/trip": ("Trip ideas", ["Lisbon in May", "A week in the mountains", "Train routes"]),
    "photos/album": ("Summer album", ["128 photos", "Shared with 3 people"]),
}


def favicon(color: str, letter: str) -> str:
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>"
        f"<rect width='32' height='32' rx='8' fill='{color}'/>"
        "<text x='16' y='22.5' font-family='Helvetica,Arial' font-size='18' font-weight='700'"
        f" fill='white' text-anchor='middle'>{letter}</text></svg>"
    )
    return "data:image/svg+xml," + svg.replace("#", "%23").replace("<", "%3C").replace(">", "%3E")


def page(host: str, path: str) -> bytes:
    name = host.split(".")[0]
    app, color, letter = APPS[name]
    key = f"{name}/{path.strip('/')}"
    title, lines = PAGES.get(key, (app, ["Welcome"]))
    nav = "".join(
        f"<a class='nav' href='/{p.split('/', 1)[1]}'>{t}</a>"
        for p, (t, _) in PAGES.items()
        if p.startswith(name)
    )
    if key == "mail/inbox":
        body = (
            "<div class='mail'><b>Kim</b> Q3 plan for review<br><span>Hi team, the plan is ready. "
            "<a id=link href='http://docs.example.com/q3-plan'>Open the Q3 plan</a></span></div>"
            "<div class='mail'><b>Sam</b> Demo on Friday<br><span>The room is booked.</span></div>"
            "<div class='mail'><b>Alex</b> Lunch?<br><span>Noodles at 12.</span></div>"
        )
    else:
        body = "".join(f"<div class='card'>{line}</div>" for line in lines)
    doc = f"""<!doctype html><html><head><meta charset=utf-8><title>{title}</title>
<link rel=icon href="{favicon(color, letter)}">
<style>
:root {{ color-scheme: light dark; --bg: #f8fafc; --fg: #0f172a; --card: #fff; --line: #e2e8f0; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #0f172a; --fg: #e2e8f0; --card: #1e293b; --line: #334155; }} }}
body {{ margin: 0; font: 15px/1.5 -apple-system, system-ui, sans-serif; background: var(--bg); color: var(--fg); }}
header {{ display: flex; align-items: center; gap: 10px; padding: 14px 24px; border-bottom: 1px solid var(--line); }}
header i {{ width: 26px; height: 26px; border-radius: 7px; background: {color}; color: #fff; font: 700 15px/26px system-ui;
  text-align: center; font-style: normal; }}
main {{ display: grid; grid-template-columns: 180px 1fr; gap: 24px; padding: 24px; }}
.nav {{ display: block; padding: 6px 10px; border-radius: 6px; color: inherit; text-decoration: none; }}
.nav:hover {{ background: var(--line); }}
h1 {{ margin: 0 0 16px; font-size: 26px; }}
.card, .mail {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px;
  margin-bottom: 10px; }}
.mail span {{ opacity: .75; }}
.mail a {{ color: {color}; font-weight: 600; }}
.bar {{ height: 8px; border-radius: 4px; background: {color}; opacity: .25; margin: 8px 0; }}
</style></head><body>
<header><i>{letter}</i><b>{app}</b></header>
<main><nav>{nav}</nav><section><h1>{title}</h1>{body}
<div class='bar' style='width:70%'></div><div class='bar' style='width:45%'></div></section></main>
</body></html>"""
    return doc.encode()


class Proxy:
    """An HTTP proxy that answers http://<app>.example.com/... itself. It refuses all other requests."""

    def __init__(self) -> None:
        self.refused: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def refuse(self) -> None:
                outer.refused.append(f"{self.command} {self.path}")
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_CONNECT(self) -> None:
                self.refuse()

            def do_POST(self) -> None:
                self.refuse()

            def do_GET(self) -> None:
                url = urlsplit(self.path)
                host = url.hostname or ""
                if not host.endswith(".example.com") or host.split(".")[0] not in APPS:
                    self.refuse()
                    return
                body = page(host, url.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()


def url(app: str, path: str) -> str:
    return f"http://{app}.example.com/{path}"


def setup_prefs(port: int) -> None:
    prefs = {
        "network.proxy.type": 1,
        "network.proxy.http": "127.0.0.1",
        "network.proxy.http_port": port,
        "network.proxy.ssl": "127.0.0.1",
        "network.proxy.ssl_port": port,
        "network.proxy.no_proxies_on": "",
        "dom.security.https_first": False,
        "dom.security.https_first_schemeless": False,
        "browser.urlbar.suggest.searches": False,
        "browser.urlbar.trending.featureGate": False,
        "browser.urlbar.quicksuggest.enabled": False,
        "arc.spaces.archiveHours": 0,
        "sidebar.verticalTabs": True,
    }
    js = []
    for k, v in prefs.items():
        kind = "Bool" if isinstance(v, bool) else "Int" if isinstance(v, int) else "String"
        js.append(f"Services.prefs.set{kind}Pref({json.dumps(k)}, {json.dumps(v)});")
    chrome("".join(js) + " return 1")


SETUP_JS = """
const U = %s;
const work = arcSpaces.spaces()[0].id;
arcSpaces.updateSpace(work, { name: "Work", icon: "💼", color: "purple" });
const home = arcSpaces.createSpace({ name: "Home", icon: "🏠", color: "green" }).id;
arcSpaces.createSpace({ name: "Study", icon: "📚", color: "blue" });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const add = (u, space) => gBrowser.addTrustedTab(u, { arcSpace: space, arcSkipRoute: true, inBackground: true });
const first = gBrowser.selectedTab;
const ess = U.essentials.map((u) => add(u, work));
await wait(1500);
arcEssentials.add(ess);
const pins = U.workPins.map((u) => add(u, work));
const folderTabs = U.folder.map((u) => add(u, work));
const loose = U.workTabs.map((u) => add(u, work));
await wait(1500);
arcSpacePins.pin([...folderTabs, ...pins.reverse()]);
arcFolders.createFolder({ space: work, name: "Design", icon: "🎨", tabs: folderTabs });
arcSpaces.switchTo(home);
await wait(300);
const hpins = U.homePins.map((u) => add(u, home));
const htabs = U.homeTabs.map((u) => add(u, home));
await wait(1500);
arcSpacePins.pin(hpins.reverse());
gBrowser.selectedTab = htabs[0];
for (const t of gBrowser.tabs.filter((t) => !t.pinned && t.linkedBrowser.currentURI.spec === "about:newtab")) {
  if (arcSpaces.spaceOf(t) === home) gBrowser.removeTab(t, { animate: false });
}
arcSpaces.switchTo(work);
await wait(300);
gBrowser.selectedTab = loose[0];
if (!first.closing && gBrowser.tabs.includes(first)) gBrowser.removeTab(first, { animate: false });
await wait(1500);
// Marionette stripes the urlbar ("remote control"). Real users do not see it.
document.documentElement.removeAttribute("remotecontrol");
return 1;
"""

PAGE_CLICK_JS = """
const [x, y] = %s;
const b = gBrowser.selectedBrowser.getBoundingClientRect();
const send = (type) => window.synthesizeMouseEvent(type, b.x + x, b.y + y,
  { button: 0, clickCount: 1 }, { isDOMEventSynthesized: false });
send("mousemove"); send("mousedown"); send("mouseup");
return 1;
"""


def shot(name: str) -> None:
    for dark in (False, True):
        set_dark(dark)
        ff("sleep", "0.6")
        ff("shot", str(SHOTS / f"{name}-{'dark' if dark else 'light'}.png"))


def select(u: str) -> None:
    chrome(
        "gBrowser.selectedTab = gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === "
        f"{json.dumps(u)}); return 1"
    )
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(u)} ? 1 : 0", f"{u} selected")


def scenes() -> list[str]:
    data = {
        "essentials": [
            url("mail", "inbox"),
            url("calendar", "week"),
            url("chat", "general"),
            url("music", "mix"),
        ],
        "workPins": [url("docs", "roadmap"), url("tasks", "sprint")],
        "folder": [url("design", "icons"), url("design", "colors")],
        "workTabs": [url("docs", "q3-plan"), url("notes", "ideas"), url("docs", "meeting-notes")],
        "homePins": [url("recipes", "pasta"), url("news", "today")],
        "homeTabs": [url("travel", "trip"), url("photos", "album")],
    }
    chrome(async_js(SETUP_JS % json.dumps(data)))
    names = []

    shot("1-work")
    names.append("1-work")

    ff("key", "Ctrl+2")
    wait_for("return arcSpaces.spaces()[1].id === arcSpaces.active() ? 1 : 0", "Home space")
    shot("2-home")
    names.append("2-home")
    ff("key", "Ctrl+1")
    wait_for("return arcSpaces.spaces()[0].id === arcSpaces.active() ? 1 : 0", "Work space")

    for dark in (False, True):
        set_dark(dark)
        ff(
            "steps",
            "key Cmd+T",
            "sleep 1.2",
            f"shot {SHOTS / ('3-cmdt-' + ('dark' if dark else 'light') + '.png')}",
            "key Escape",
        )
    names.append("3-cmdt")

    select(url("mail", "inbox"))
    point = json.loads(
        ff(
            "eval-content",
            "const b = document.getElementById('link').getBoundingClientRect(); return [b.x + b.width / 2, b.y + 8]",
        )
    )
    chrome(PAGE_CLICK_JS % json.dumps(point))
    wait_for(
        "const p = arcPeek.current; return p && !p.closing && !p.tab.hasAttribute('busy')"
        " && document.getElementById(p.tab.linkedPanel).hasAttribute('arc-peek-shown') ? 1 : 0",
        "Peek opens",
    )
    shot("4-peek")
    names.append("4-peek")
    ff("key", "Escape")
    wait_for("return arcPeek.current ? 0 : 1", "Peek closes")

    left, right = url("docs", "q3-plan"), url("notes", "ideas")
    chrome(
        "const f = (u) => gBrowser.tabs.find((t) => t.linkedBrowser.currentURI.spec === u);"
        f" arcSplitView.open([f({json.dumps(left)}), f({json.dumps(right)})]); return 1"
    )
    wait_for("return gBrowser.selectedTab.splitview ? 1 : 0", "split view")
    shot("5-split")
    names.append("5-split")
    return names


CAPTIONS = {
    "1-work": "Spaces, Essentials, pinned tabs and folders",
    "2-home": "Ctrl+2: switch to another space",
    "3-cmdt": "Cmd+T: tabs of the space, history and URLs",
    "4-peek": "Peek: a link from an Essential opens over the page",
    "5-split": "Split view: two tabs side by side",
}


def make_gif(names: list[str], theme: str, width: int = 1280) -> Path:
    font_path = "/System/Library/Fonts/SFNS.ttf"
    try:
        font = ImageFont.truetype(font_path, 32)
    except OSError:
        font = ImageFont.load_default(size=32)
    frames = []
    for n in names:
        img = Image.open(SHOTS / f"{n}-{theme}.png").convert("RGB")
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
        bar = 64
        canvas = Image.new("RGB", (img.width, img.height + bar), "#111827" if theme == "dark" else "#f3f4f6")
        canvas.paste(img, (0, 0))
        draw = ImageDraw.Draw(canvas)
        text = CAPTIONS[n]
        w = draw.textlength(text, font=font)
        draw.text(
            ((img.width - w) / 2, img.height + 14),
            text,
            font=font,
            fill="#f9fafb" if theme == "dark" else "#111827",
        )
        frames.append(canvas.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))
    out = DOCS / f"hero-{theme}.gif"
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=2200, loop=0, optimize=True)
    return out


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    if "--gif-only" in sys.argv:
        names = list(CAPTIONS)
    else:
        proxy = Proxy()
        ff("stop")
        ff("start", "--fresh")
        ff("stop")
        ff("install-chrome")
        print(ff("start"))
        try:
            setup_prefs(proxy.port)
            ff("sleep", "1")
            names = scenes()
        finally:
            ff("stop")
            proxy.stop()
        print(f"proxy refused {len(proxy.refused)} requests: {sorted(set(proxy.refused))[:10]}")
    for theme in ("light", "dark"):
        out = make_gif(names, theme)
        print(f"{out.relative_to(ROOT)}: {out.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
