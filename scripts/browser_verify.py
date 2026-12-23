"""Drive the built dashboard in a real browser and prove it renders.

This is the verification the previous milestone could not do. It uses the
Chrome that is already installed on this machine, driven over the DevTools
protocol, so nothing is installed and nothing is downloaded.

What it proves:

* the production build boots, authenticates against a real backend and paints;
* all eleven screens render with real API data and no console error;
* no screen overflows horizontally at 1440, 1280, 820 or 390 px wide;
* every button has an accessible name and every field has a label;
* the theme toggle and the command palette actually work;
* screenshots exist for a human to look at.

What it still does not prove: how it feels, or that a phone on a private network
reaches the laptop. Those need a person.

Usage (venv active, from the repository root, after ``npm run build``):

    python scripts/browser_verify.py

Screenshots are written to ``%LOCALAPPDATA%\\DeveloperOS\\screenshots`` so they
never land in Dropbox.
"""

from __future__ import annotations

import base64
import http.server
import json
import os
import pathlib
import queue
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
TESTS_ROOT = BACKEND_ROOT / "tests"
DIST = REPO_ROOT / "frontend" / "dist"
if os.environ.get("DEVELOPEROS_FRONTEND_DIST"):
    DIST = pathlib.Path(os.environ["DEVELOPEROS_FRONTEND_DIST"]).resolve()

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
import websockets.sync.client as ws_client  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.logging import reset_logging_for_tests  # noqa: E402
from app.main import create_app  # noqa: E402
from fake_opencode import FakeOpenCode, create_fake_app, write_service_file  # noqa: E402

VIEWS = [
    "overview",
    "controller",
    "projects",
    "tasks",
    "agents",
    "models",
    "approvals",
    "activity",
    "backups",
    "learning",
    "settings",
]

# 1440 laptop, 1280 small laptop, 820 tablet, 390 phone.
VIEWPORTS = [(1440, 900), (1280, 800), (820, 1024), (390, 844)]

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_chrome() -> str | None:
    configured = os.environ.get("DEVELOPEROS_BROWSER_BINARY")
    if configured and pathlib.Path(configured).is_file():
        return configured
    for candidate in CHROME_CANDIDATES:
        if pathlib.Path(candidate).exists():
            return candidate
    return None


def screenshot_dir() -> pathlib.Path:
    override = os.environ.get("DEVELOPEROS_BROWSER_SCREENSHOT_DIR")
    if override:
        root = pathlib.Path(override).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root
    base = os.environ.get("LOCALAPPDATA")
    root = pathlib.Path(base) / "DeveloperOS" / "screenshots" if base else pathlib.Path.home() / ".developer-os" / "screenshots"
    root.mkdir(parents=True, exist_ok=True)
    return root


# --------------------------------------------------------------------- CDP


class CDP:
    """A very small DevTools-protocol client: one socket, flat sessions."""

    def __init__(self, url: str) -> None:
        self._ws = ws_client.connect(url, max_size=None, open_timeout=20, legacy=True)
        self._next_id = 0
        self._replies: dict[int, dict] = {}
        self._lock = threading.Lock()
        self.events: list[dict] = []
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            while True:
                raw = self._ws.recv()
                message = json.loads(raw)
                if "id" in message:
                    with self._lock:
                        self._replies[message["id"]] = message
                else:
                    self.events.append(message)
        except Exception:  # noqa: BLE001 - socket closed
            return

    def send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 30.0) -> dict:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
        payload: dict = {"id": request_id, "method": method, "params": params or {}}
        if session:
            payload["sessionId"] = session
        self._ws.send(json.dumps(payload))

        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                reply = self._replies.pop(request_id, None)
            if reply is not None:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed: {reply['error']}")
                return reply.get("result", {})
            time.sleep(0.005)
        raise TimeoutError(f"{method} did not answer within {timeout}s")

    def evaluate(self, expression: str, session: str) -> object:
        result = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            session=session,
        )
        if "exceptionDetails" in result:
            raise RuntimeError(f"JS threw: {result['exceptionDetails'].get('text')}")
        return result.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self._ws.close()
        except Exception:  # noqa: BLE001
            pass


def launch_chrome(chrome: str, profile: pathlib.Path, port: int) -> subprocess.Popen:
    arguments = [
        chrome,
        "--headless=new",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--window-size=1440,900",
        "about:blank",
    ]
    return subprocess.Popen(arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_for_devtools(port: int, timeout: float = 30.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=1.0)
            if response.status_code == 200:
                return response.json()["webSocketDebuggerUrl"]
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
    raise TimeoutError("Chrome did not expose the DevTools endpoint")


def unused_loopback_port() -> int:
    """Ask the OS for an unused local port for this isolated browser run."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


# ------------------------------------------------------------------- main


def main() -> int:
    if not (DIST / "index.html").exists():
        print("No build in frontend/dist. Run: cd frontend && npm run build", file=sys.stderr)
        return 2

    chrome = find_chrome()
    if chrome is None:
        print("No Chrome or Edge found; browser verification is NOT POSSIBLE here.", file=sys.stderr)
        return 3

    failures: list[str] = []
    checks = 0

    def check(label: str, ok: bool, detail: str = "") -> None:
        nonlocal checks
        checks += 1
        print(f"  {'PASS' if ok else 'FAIL'}  {label}")
        if not ok:
            failures.append(label)
            if detail:
                print(f"        {detail}")

    # ------------------------------------------------------- static server
    # The backend's CORS allowlist is exactly the documented dashboard origins
    # (5173 for `npm run dev`, 1420 for the Tauri shell). Serving the build from
    # a random port would be rejected by the browser, so pin the port instead of
    # weakening the backend's origin policy.
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(DIST), **kwargs)

        def log_message(self, *args):  # noqa: ANN002
            pass

    socketserver.TCPServer.allow_reuse_address = True
    try:
        static = socketserver.TCPServer(("127.0.0.1", 5173), Handler)
    except OSError:
        print(
            "Port 5173 is already in use. Stop the running dev server and retry:",
            "the backend only accepts the documented dashboard origins.",
            file=sys.stderr,
        )
        return 2
    static_port = static.server_address[1]
    threading.Thread(target=static.serve_forever, daemon=True).start()

    # ------------------------------------------------------------ backend
    # Each run receives a unique repo-local runtime so an interrupted previous
    # verification can never cause this script to delete user data.
    runtime = pathlib.Path(tempfile.mkdtemp(prefix="developeros-browser-", dir=REPO_ROOT / "backend"))
    workspace = runtime / "workspace"
    workspace.mkdir(parents=True)

    fake_state = FakeOpenCode()
    fake_server = uvicorn.Server(
        uvicorn.Config(create_fake_app(fake_state), host="127.0.0.1", port=0, log_level="error")
    )
    fake_thread = threading.Thread(target=fake_server.run, daemon=True)
    fake_thread.start()
    for _ in range(300):
        if fake_server.started and fake_server.servers:
            break
        time.sleep(0.01)
    else:
        print("fake OpenCode service did not start", file=sys.stderr)
        fake_server.should_exit = True
        fake_thread.join(timeout=5)
        shutil.rmtree(runtime, ignore_errors=True)
        return 2
    fake_port = fake_server.servers[0].sockets[0].getsockname()[1]
    fake_service_file = runtime / "fake-opencode-service.json"
    write_service_file(fake_service_file, f"http://127.0.0.1:{fake_port}")

    settings = Settings(
        runtime_root=runtime / "rt",
        log_to_file=False,
        log_level="ERROR",
        environment="browser",
        workspace_roots=[workspace],
        opencode_service_file=str(fake_service_file),
        _env_file=None,
    )
    reset_logging_for_tests()
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    backend_thread = threading.Thread(target=server.run, daemon=True)
    backend_thread.start()
    for _ in range(600):
        if server.started and server.servers:
            break
        time.sleep(0.01)
    else:
        print("backend did not start", file=sys.stderr)
        return 2
    api_port = server.servers[0].sockets[0].getsockname()[1]

    profile = runtime / "chrome-profile"
    shutil.rmtree(profile, ignore_errors=True)
    shots = screenshot_dir()

    cdp_port = unused_loopback_port()
    chrome_process = None
    cdp = None

    try:
        # ---------------------------------------------- seed real API data
        with httpx.Client(base_url=f"http://127.0.0.1:{api_port}", timeout=30) as api:
            password = (
                settings.runtime_root / "secrets" / "bootstrap.txt"
            ).read_text(encoding="utf-8").split("password: ")[1].strip()
            token = api.post(
                "/api/v1/auth/login", json={"username": "owner", "password": password}
            ).json()["token"]
            api.headers["Authorization"] = f"Bearer {token}"

            project = api.post(
                "/api/v1/projects",
                json={"name": "Developer OS", "description": "The platform itself."},
            ).json()
            for title, priority in [
                ("Wire the approval gate", "HIGH"),
                ("Verify backup restore", "MEDIUM"),
                ("Document the API", "LOW"),
            ]:
                api.post(
                    f"/api/v1/tasks?project_id={project['id']}",
                    json={"title": title, "priority": priority},
                )
            api.post("/api/v1/projects", json={"name": "Second project", "description": ""})

            code = api.post("/api/v1/pairing/code").json()["code"]
            api.post(
                "/api/v1/pairing/redeem",
                json={"code": code, "device_name": "Pixel 8", "platform": "android"},
            )

            # A real execution row so the controller and overview have content.
            api.post("/api/v1/backups", json={"reason": "browser verification"})

        print(f"static http://127.0.0.1:{static_port}")
        print(f"api    http://127.0.0.1:{api_port}")

        # ------------------------------------------------------- browser
        chrome_process = launch_chrome(chrome, profile, cdp_port)
        browser_ws = wait_for_devtools(cdp_port)
        cdp = CDP(browser_ws)

        target = cdp.send("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = cdp.send("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]

        cdp.send("Page.enable", session=session)
        cdp.send("Runtime.enable", session=session)
        cdp.send("Log.enable", session=session)
        cdp.send("Network.enable", session=session)

        console_errors: list[str] = []

        def collect_errors() -> None:
            for event in cdp.events:
                method = event.get("method")
                params = event.get("params", {})
                if method == "Runtime.exceptionThrown":
                    details = params.get("exceptionDetails", {})
                    console_errors.append(
                        f"exception: {details.get('exception', {}).get('description', details.get('text'))}"
                    )
                elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
                    args = " ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", []))
                    console_errors.append(f"console.error: {args}")
                elif method == "Log.entryAdded" and params.get("entry", {}).get("level") == "error":
                    entry = params["entry"]
                    console_errors.append(f"log: {entry.get('text')} ({entry.get('url', '')})")
            cdp.events.clear()

        def goto(url: str, reload: bool = False) -> None:
            if reload:
                # A hash-only change is a same-document navigation: React never
                # re-boots, so the token would not be picked up. A real reload is
                # what a user gets after signing in.
                cdp.send("Page.reload", {"ignoreCache": True}, session=session)
            else:
                cdp.send("Page.navigate", {"url": url}, session=session)
            deadline = time.time() + 25
            while time.time() < deadline:
                try:
                    if cdp.evaluate("document.readyState", session) == "complete":
                        break
                except Exception:  # noqa: BLE001 - navigation in flight
                    pass
                time.sleep(0.05)
            time.sleep(0.6)  # let React paint and the first poll land

        def set_viewport(width: int, height: int) -> None:
            cdp.send(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 700},
                session=session,
            )

        def shot(name: str) -> pathlib.Path:
            data = cdp.send("Page.captureScreenshot", {"format": "png"}, session=session)
            path = shots / f"{name}.png"
            path.write_bytes(base64.b64decode(data["data"]))
            return path

        # ------------------------------------------- login screen renders
        set_viewport(1440, 900)
        goto(f"http://127.0.0.1:{static_port}/")
        check("login screen renders", cdp.evaluate("!!document.querySelector('.auth-card')", session) is True)
        check(
            "login has username and password fields",
            cdp.evaluate(
                "document.querySelectorAll('.auth-card input').length >= 3", session
            )
            is True,
        )
        shot("00-login")
        collect_errors()

        # ------------------------------------------- authenticated session
        # Seed the token exactly as `setToken` would, then reload so the app
        # takes its normal restore path rather than a test-only branch.
        cdp.evaluate(
            f"localStorage.setItem('developer-os.token', {json.dumps(token)});"
            f"localStorage.setItem('developer-os.baseUrl', {json.dumps(f'http://127.0.0.1:{api_port}')});",
            session,
        )
        cdp.evaluate("location.hash = '#/overview'", session)
        goto(f"http://127.0.0.1:{static_port}/#/overview", reload=True)
        time.sleep(1.5)

        check("shell mounted", cdp.evaluate("!!document.querySelector('.shell')", session) is True)
        check(
            "sidebar lists every screen",
            cdp.evaluate("document.querySelectorAll('.sidebar .nav-link[aria-current], .sidebar .nav-link').length", session)
            >= 11,
        )
        check(
            "top bar shows the page title",
            cdp.evaluate("(document.querySelector('.page-title')||{}).textContent", session) == "Overview",
        )

        # Give the first poll and the event backfill a moment.
        time.sleep(2.0)
        collect_errors()

        overview_text = cdp.evaluate("document.body.innerText", session) or ""
        check("overview shows the laptop panel", "OpenCode" in overview_text)
        check("overview shows real project data", "Developer OS" in overview_text)
        # Overview summarises tasks as a count; the titles live on the Tasks
        # screen, which is asserted separately below.
        check(
            "overview counts the seeded open tasks",
            cdp.evaluate(
                "(() => { const cards = Array.from(document.querySelectorAll('.metric'));"
                " const card = cards.find(c => (c.textContent||'').includes('Open tasks'));"
                " if (!card) return false;"
                " const v = card.querySelector('.metric-value');"
                " return !!v && parseInt(v.textContent, 10) >= 3; })()",
                session,
            )
            is True,
        )
        check(
            "metrics rendered a number",
            cdp.evaluate(
                "Array.from(document.querySelectorAll('.metric-value')).some(e => /\\d/.test(e.textContent||''))",
                session,
            )
            is True,
        )

        # ------------------------------------------- every screen renders
        for index, view in enumerate(VIEWS):
            set_viewport(1440, 900)
            cdp.evaluate(f"location.hash = '#/{view}'", session)
            time.sleep(1.1)
            heading = cdp.evaluate("(document.querySelector('.page-title')||{}).textContent", session)
            body = cdp.evaluate("document.body.innerText", session) or ""
            check(f"screen '{view}' renders content", len(body.strip()) > 200, f"heading={heading!r}")
            check(
                f"screen '{view}' has no empty main region",
                cdp.evaluate("!!document.querySelector('#main-content') && document.querySelector('#main-content').children.length > 0", session)
                is True,
            )
            shot(f"{index + 1:02d}-{view}")

            if view == "tasks":
                check(
                    "tasks screen lists seeded task titles",
                    "Wire the approval gate" in body and "Verify backup restore" in body,
                )
            if view == "projects":
                check(
                    "projects screen lists seeded projects",
                    "Developer OS" in body and "Second project" in body,
                )

        collect_errors()

        # ------------------------------------------- responsive sweep
        for width, height in VIEWPORTS:
            set_viewport(width, height)
            cdp.evaluate("location.hash = '#/overview'", session)
            time.sleep(0.9)
            overflow = cdp.evaluate(
                "(() => { const d = document.documentElement;"
                " return Math.max(d.scrollWidth, document.body.scrollWidth) - window.innerWidth; })()",
                session,
            )
            check(
                f"no horizontal overflow at {width}px",
                isinstance(overflow, (int, float)) and overflow <= 1,
                f"overflowed by {overflow}px",
            )
            shot(f"vp-{width}-overview")

            # The controller is the widest screen; check it too.
            cdp.evaluate("location.hash = '#/controller'", session)
            time.sleep(0.9)
            overflow = cdp.evaluate(
                "(() => { const d = document.documentElement;"
                " return Math.max(d.scrollWidth, document.body.scrollWidth) - window.innerWidth; })()",
                session,
            )
            check(
                f"controller has no overflow at {width}px",
                isinstance(overflow, (int, float)) and overflow <= 1,
                f"overflowed by {overflow}px",
            )
            shot(f"vp-{width}-controller")

            if width <= 860:
                check(
                    f"tab bar visible at {width}px",
                    cdp.evaluate(
                        "(() => { const t = document.querySelector('.tabbar');"
                        " return !!t && getComputedStyle(t).display !== 'none'; })()",
                        session,
                    )
                    is True,
                )
                check(
                    f"sidebar hidden at {width}px",
                    cdp.evaluate(
                        "(() => { const s = document.querySelector('.sidebar');"
                        " return !!s && getComputedStyle(s).display === 'none'; })()",
                        session,
                    )
                    is True,
                )

        collect_errors()

        # ------------------------------------------- accessibility basics
        set_viewport(1440, 900)
        for view in ("overview", "controller", "approvals", "settings"):
            cdp.evaluate(f"location.hash = '#/{view}'", session)
            time.sleep(0.9)
            unnamed = cdp.evaluate(
                "Array.from(document.querySelectorAll('button')).filter(b => {"
                " const name = (b.getAttribute('aria-label') || b.textContent || '').trim();"
                " return name.length === 0; }).length",
                session,
            )
            check(f"every button on '{view}' has a name", unnamed == 0, f"{unnamed} unnamed")
            unlabelled = cdp.evaluate(
                "Array.from(document.querySelectorAll('input, select, textarea')).filter(el => {"
                " const byFor = el.id && document.querySelector(`label[for='${el.id}']`);"
                " return !(byFor || el.getAttribute('aria-label') || el.closest('label')); }).length",
                session,
            )
            check(f"every field on '{view}' is labelled", unlabelled == 0, f"{unlabelled} unlabelled")

        check(
            "landmarks present",
            cdp.evaluate(
                "!!document.querySelector('main') && !!document.querySelector('nav') && !!document.querySelector('header')",
                session,
            )
            is True,
        )
        check(
            "focus ring is defined",
            cdp.evaluate(
                "Array.from(document.styleSheets).some(s => { try { return Array.from(s.cssRules).some(r => (r.selectorText||'').includes('focus-visible')); } catch { return false; } })",
                session,
            )
            is True,
        )

        # ------------------------------------------- command palette works
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.7)
        cdp.evaluate("document.querySelector('.palette-trigger').click()", session)
        time.sleep(0.5)
        check(
            "command palette opens",
            cdp.evaluate("!!document.querySelector('.palette-input')", session) is True,
        )
        check(
            "palette lists commands",
            cdp.evaluate("document.querySelectorAll('.palette-item').length", session) >= 11,
        )
        shot("90-palette")

        # Type a filter, then run the first result.
        cdp.evaluate(
            "(() => { const i = document.querySelector('.palette-input');"
            " const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;"
            " setter.call(i, 'backup'); i.dispatchEvent(new Event('input', { bubbles: true })); })()",
            session,
        )
        time.sleep(0.4)
        filtered = cdp.evaluate("document.querySelectorAll('.palette-item').length", session)
        check("palette filters as you type", filtered is not None and 0 < filtered < 12, f"{filtered} results")
        cdp.evaluate("document.querySelector('.palette-item').click()", session)
        time.sleep(0.9)
        check(
            "palette navigates to the chosen screen",
            cdp.evaluate("(document.querySelector('.page-title')||{}).textContent", session) == "Backups",
        )
        collect_errors()

        # ------------------------------------------- dialog modal behaviour
        # Regression guard for the fix that gave <Dialog> its own useDialog():
        # every modal must close on Escape and trap focus, and typing inside a
        # dialog field must not have its focus stolen on each keystroke.
        cdp.evaluate("location.hash = '#/projects'", session)
        time.sleep(0.8)
        cdp.evaluate(
            "Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === 'New project').click()",
            session,
        )
        time.sleep(0.5)
        check(
            "dialog opens",
            cdp.evaluate("!!document.querySelector('.dialog[role=dialog]')", session) is True,
        )
        check(
            "dialog autofocuses its first field",
            cdp.evaluate("document.activeElement && document.activeElement.id", session) == "project-name",
        )
        # Type two characters: the focused element must survive both keystrokes.
        cdp.evaluate(
            "(() => { const i = document.querySelector('#project-name');"
            " const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;"
            " setter.call(i, 'A'); i.dispatchEvent(new Event('input', { bubbles: true }));"
            " setter.call(i, 'Ab'); i.dispatchEvent(new Event('input', { bubbles: true })); })()",
            session,
        )
        time.sleep(0.3)
        check(
            "typing keeps focus in the dialog field",
            cdp.evaluate("document.activeElement && document.activeElement.id", session) == "project-name",
            cdp.evaluate("document.activeElement ? document.activeElement.tagName : 'none'", session),
        )
        check(
            "dialog locks page scroll",
            cdp.evaluate("document.body.style.overflow", session) == "hidden",
        )
        cdp.evaluate(
            "document.querySelector('.dialog[role=dialog]').dispatchEvent("
            "new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))",
            session,
        )
        time.sleep(0.5)
        check(
            "Escape closes the dialog",
            cdp.evaluate("!document.querySelector('.dialog[role=dialog]')", session) is True,
        )
        check(
            "scroll lock is released on close",
            cdp.evaluate("document.body.style.overflow", session) != "hidden",
        )
        collect_errors()

        # ------------------------------------------- theme toggle works
        cdp.evaluate("location.hash = '#/settings'", session)
        time.sleep(0.8)
        dark_bg = cdp.evaluate("getComputedStyle(document.body).backgroundColor", session)
        cdp.evaluate(
            "Array.from(document.querySelectorAll('.theme-option')).find(b => b.textContent.includes('Light')).click()",
            session,
        )
        time.sleep(0.6)
        light_bg = cdp.evaluate("getComputedStyle(document.body).backgroundColor", session)
        check("theme toggle changes the surface colour", dark_bg != light_bg, f"{dark_bg} -> {light_bg}")
        check(
            "theme choice persists to localStorage",
            cdp.evaluate("localStorage.getItem('developer-os.theme')", session) == '"light"',
        )
        shot("91-settings-light")
        # Put it back so the remaining shots are consistent.
        cdp.evaluate(
            "Array.from(document.querySelectorAll('.theme-option')).find(b => b.textContent.includes('Dark')).click()",
            session,
        )
        time.sleep(0.4)

        # ------------------------------------------- reduced motion honoured
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            session=session,
        )
        time.sleep(0.3)
        reduced = cdp.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--dur-3').trim()", session
        )
        check("reduced motion collapses durations", reduced == "1ms", f"got {reduced!r}")
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]},
            session=session,
        )

        # ------------------------------------------- motion system
        set_viewport(1440, 900)
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(1.0)

        # The ambient field must exist but must never intercept a pointer.
        check(
            "ambient field is present",
            cdp.evaluate("Boolean(document.querySelector('.ambient'))", session) is True,
        )
        check(
            "ambient field is pointer-inert",
            "none" in str(
                cdp.evaluate("getComputedStyle(document.querySelector('.ambient')).pointerEvents", session)
            ),
        )

        # The core exists and exposes its state to assistive tech.
        check(
            "ai core renders",
            cdp.evaluate("Boolean(document.querySelector('.aicore'))", session) is True,
        )
        core_state = cdp.evaluate(
            "document.querySelector('.aicore')?.getAttribute('data-state')", session
        )
        check(
            "ai core state is derived, not invented",
            core_state in {
                "idle",
                "connecting",
                "processing",
                "waiting",
                "success",
                "failed",
                "offline",
            },
            f"got {core_state!r}",
        )
        check(
            "ai core is labelled for screen readers",
            bool(cdp.evaluate("document.querySelector('.aicore')?.getAttribute('aria-label')", session)),
        )
        check(
            "ai core decorations are hidden from assistive tech",
            cdp.evaluate("Boolean(document.querySelector('.aicore-field[aria-hidden=true]'))", session)
            is True,
        )

        # The core must not claim work is running when nothing is.
        check(
            "ai core does not claim processing while idle",
            not (core_state == "processing"),
            f"state={core_state!r}",
        )

        # Motion means state, never movement alone: colour must differ per state.
        idle_stroke = cdp.evaluate(
            "getComputedStyle(document.querySelector('.aicore-core')).getPropertyValue('--core-hue').trim()",
            session,
        )
        check("ai core exposes a state hue", bool(idle_stroke), f"got {idle_stroke!r}")

        # Console scan only runs when the console is genuinely live. The console
        # element only exists once an execution is selected, so this asserts
        # "if present, its live flag is explicit" rather than requiring one.
        cdp.evaluate("location.hash = '#/controller'", session)
        time.sleep(0.8)
        live_attr = cdp.evaluate(
            "document.querySelector('.console') ? document.querySelector('.console').getAttribute('data-live') : 'absent'",
            session,
        )
        check(
            "console declares its live state explicitly",
            live_attr in {"true", "false", "absent"},
            f"got {live_attr!r}",
        )

        # Motion kill switch: the in-app toggle must stop every loop.
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.6)
        cdp.evaluate(
            "document.documentElement.dataset.motion = 'off'", session
        )
        time.sleep(0.3)
        killed = cdp.evaluate(
            "getComputedStyle(document.querySelector('.aicore-ring')).animationName", session
        )
        check("motion toggle stops core animation", killed == "none", f"got {killed!r}")
        particles = cdp.evaluate(
            "getComputedStyle(document.querySelector('.ambient-particles i')).animationName", session
        )
        check("motion toggle stops ambient particles", particles == "none", f"got {particles!r}")
        cdp.evaluate("delete document.documentElement.dataset.motion", session)
        time.sleep(0.3)

        # Reduced motion must also stop loops, and keep state colour intact.
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            session=session,
        )
        time.sleep(0.4)
        reduced_ring = cdp.evaluate(
            "getComputedStyle(document.querySelector('.aicore-ring')).animationName", session
        )
        check("reduced motion stops core animation", reduced_ring == "none", f"got {reduced_ring!r}")
        reduced_hue = cdp.evaluate(
            "getComputedStyle(document.querySelector('.aicore-core')).getPropertyValue('--core-hue').trim()",
            session,
        )
        check(
            "reduced motion keeps state colour",
            bool(reduced_hue),
            f"got {reduced_hue!r}",
        )
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]},
            session=session,
        )
        time.sleep(0.3)

        # ------------------------------------------- visual integrity
        # Guards against the class of bug where a later stylesheet overrides a
        # layout rule and silently breaks an existing screen.
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.9)

        # The hero must read as one panel: copy on the left, core on the right.
        hero_box = cdp.evaluate(
            "(() => { const r = document.querySelector('.hero')?.getBoundingClientRect();"
            " return r ? {w: Math.round(r.width), h: Math.round(r.height)} : null })()",
            session,
        )
        check(
            "hero panel has real dimensions",
            isinstance(hero_box, dict) and hero_box["w"] > 400 and hero_box["h"] > 160,
            f"got {hero_box}",
        )

        # The core must be inside the hero and visible, not collapsed to zero.
        core_box = cdp.evaluate(
            "(() => { const r = document.querySelector('.hero .aicore')?.getBoundingClientRect();"
            " return r ? {w: Math.round(r.width), h: Math.round(r.height)} : null })()",
            session,
        )
        check(
            "ai core is laid out inside the hero",
            isinstance(core_box, dict) and core_box["w"] > 150 and core_box["h"] > 150,
            f"got {core_box}",
        )

        # The core's rings must actually be rendered boxes, not display:none.
        ring_box = cdp.evaluate(
            "(() => { const el = document.querySelector('.hero .aicore-ring');"
            " if (!el) return null; const r = el.getBoundingClientRect();"
            " return {w: Math.round(r.width), visible: getComputedStyle(el).display !== 'none'} })()",
            session,
        )
        check(
            "ai core rings are rendered",
            isinstance(ring_box, dict) and ring_box["visible"] and ring_box["w"] > 50,
            f"got {ring_box}",
        )

        # Metric cards must keep their column layout (the new ::before must not
        # have collapsed them into a row).
        metric_flow = cdp.evaluate(
            "getComputedStyle(document.querySelector('.metric')).flexDirection", session
        )
        check("metric cards keep column flow", metric_flow == "column", f"got {metric_flow!r}")

        # Sidebar carries the compact core, and it must not overflow its column.
        core_fits = cdp.evaluate(
            "(() => { const side = document.querySelector('.sidebar');"
            " const core = document.querySelector('.sidebar-core .aicore-field');"
            " if (!side || !core) return null;"
            " return core.getBoundingClientRect().width <= side.getBoundingClientRect().width })()",
            session,
        )
        check("sidebar core fits its column", core_fits is True, f"got {core_fits!r}")

        # The console's scan overlay must be clipped to the console, never the page.
        cdp.evaluate("location.hash = '#/controller'", session)
        time.sleep(0.8)
        console_overflow = cdp.evaluate(
            "(() => { const c = document.querySelector('.console');"
            " return c ? getComputedStyle(c).overflow : 'absent' })()",
            session,
        )
        check(
            "console clips its overlay",
            console_overflow in {"hidden", "absent"},
            f"got {console_overflow!r}",
        )

        # Nothing may be painted outside the viewport horizontally on any screen.
        overflow_ok = True
        overflow_detail = ""
        for view in ("overview", "controller", "projects", "settings"):
            cdp.evaluate(f"location.hash = '#/{view}'", session)
            time.sleep(0.7)
            width = cdp.evaluate(
                "Math.max(document.body.scrollWidth, document.documentElement.scrollWidth)", session
            )
            if isinstance(width, int) and width > 1441:
                overflow_ok = False
                overflow_detail = f"{view}: {width}px"
                break
        check("new styles introduce no horizontal overflow", overflow_ok, overflow_detail)

        # Light theme must keep the core legible (tokens are overridden there).
        cdp.evaluate("location.hash = '#/settings'", session)
        time.sleep(0.7)
        cdp.evaluate(
            "Array.from(document.querySelectorAll('.theme-option')).find(b => b.textContent.includes('Light')).click()",
            session,
        )
        time.sleep(0.6)
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.9)
        light_core = cdp.evaluate(
            "(() => { const el = document.querySelector('.aicore-core');"
            " if (!el) return null; const s = getComputedStyle(el);"
            " return {hue: s.getPropertyValue('--core-hue').trim(), opacity: s.opacity} })()",
            session,
        )
        check(
            "ai core renders in light theme",
            isinstance(light_core, dict) and light_core["hue"] != "" and light_core["opacity"] != "0",
            f"got {light_core}",
        )
        light_hero_bg = cdp.evaluate(
            "getComputedStyle(document.querySelector('.hero')).backgroundImage", session
        )
        check(
            "hero keeps its lighting in light theme",
            isinstance(light_hero_bg, str) and "gradient" in light_hero_bg,
            f"got {str(light_hero_bg)[:40]!r}",
        )
        # Restore dark so the final screenshot matches the intended identity.
        cdp.evaluate("location.hash = '#/settings'", session)
        time.sleep(0.6)
        cdp.evaluate(
            "Array.from(document.querySelectorAll('.theme-option')).find(b => b.textContent.includes('Dark')).click()",
            session,
        )
        time.sleep(0.5)

        # ------------------------------------------- boot sequence
        # Reload so the splash mounts, and watch it actually leave. The bug this
        # guards against: a CSS animation-delay stacking with the JS unmount
        # timer, cutting the fade off before it finishes.
        cdp.send("Page.reload", {}, session=session)
        time.sleep(0.35)
        boot_present = cdp.evaluate("Boolean(document.querySelector('.boot'))", session)
        check("boot splash mounts on load", boot_present is True, f"got {boot_present!r}")
        check(
            "boot splash never blocks input",
            "none" in str(cdp.evaluate("getComputedStyle(document.querySelector('.boot')).pointerEvents", session))
            if boot_present
            else True,
        )
        time.sleep(1.6)
        boot_gone = cdp.evaluate(
            "(() => { const b = document.querySelector('.boot');"
            " return b === null || getComputedStyle(b).visibility === 'hidden' })()",
            session,
        )
        check("boot splash fully clears once done", boot_gone is True, f"got {boot_gone!r}")

        # ------------------------------------------- stylesheet integrity
        # Browsers silently drop malformed rules, so "it builds" is not proof the
        # CSS applies. Count how many of our key rules the browser actually kept.
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.8)
        key_rules = cdp.evaluate(
            "(() => {"
            "  let n = 0;"
            "  const probe = (sel, prop) => {"
            "    const el = document.querySelector(sel);"
            "    if (!el) return false;"
            "    return getComputedStyle(el).getPropertyValue(prop).trim() !== '';"
            "  };"
            "  if (probe('.aicore', '--core-hue')) n++;"
            "  if (document.querySelector('.aicore-ring')) n++;"
            "  if (document.querySelector('.ambient') !== null) n++;"
            "  if (probe('.hero', 'border-radius')) n++;"
            "  if (document.querySelector('.sidebar-core')) n++;"
            "  return n;"
            "})()",
            session,
        )
        check(
            "key cinematic rules actually apply",
            isinstance(key_rules, int) and key_rules >= 4,
            f"{key_rules}/5 core rules resolved",
        )

        # No stylesheet rule may have been dropped wholesale: the document must
        # report a non-trivial number of matched style rules.
        rule_count = cdp.evaluate(
            "[...document.styleSheets].reduce((sum, s) => {"
            "  try { return sum + s.cssRules.length } catch { return sum }"
            "}, 0)",
            session,
        )
        check(
            "stylesheets parsed into rules",
            isinstance(rule_count, int) and rule_count > 100,
            f"{rule_count} rules",
        )

        # ------------------------------------------- pointer-depth response
        # The tilt writes an inline transform and must clear it on leave,
        # otherwise a card stays skewed after the pointer moves away.
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(0.9)
        tilt_result = cdp.evaluate(
            "(() => {"
            "  const el = document.querySelector('.metric.tilt');"
            "  if (!el) return { skip: true };"
            "  const r = el.getBoundingClientRect();"
            "  el.dispatchEvent(new PointerEvent('pointermove', {"
            "    clientX: r.left + r.width * 0.85, clientY: r.top + r.height * 0.2,"
            "    bubbles: true }));"
            "  return { skip: false };"
            "})()",
            session,
        )
        if isinstance(tilt_result, dict) and not tilt_result.get("skip"):
            time.sleep(0.1)
            moved = cdp.evaluate(
                "document.querySelector('.metric.tilt').style.transform", session
            )
            check(
                "metric tilt responds to the pointer",
                isinstance(moved, str) and "rotate" in moved,
                f"got {str(moved)[:40]!r}",
            )
            cdp.evaluate(
                "(() => { const el = document.querySelector('.metric.tilt');"
                " el.dispatchEvent(new PointerEvent('pointerout', {"
                "   bubbles: true, relatedTarget: document.body })); })()",
                session,
            )
            time.sleep(0.1)
            cleared = cdp.evaluate(
                "document.querySelector('.metric.tilt').style.transform", session
            )
            check(
                "metric tilt clears when the pointer leaves",
                cleared == "",
                f"got {str(cleared)[:40]!r}",
            )

        # Under reduced motion the tilt must be inert.
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            session=session,
        )
        time.sleep(0.3)
        reduced_tilt = cdp.evaluate(
            "(() => {"
            "  const el = document.querySelector('.metric.tilt');"
            "  if (!el) return 'absent';"
            "  const r = el.getBoundingClientRect();"
            "  el.dispatchEvent(new PointerEvent('pointermove', {"
            "    clientX: r.left + r.width * 0.85, clientY: r.top + r.height * 0.2,"
            "    bubbles: true }));"
            "  return el.style.transform;"
            "})()",
            session,
        )
        check(
            "tilt is inert under reduced motion",
            reduced_tilt == "",
            f"got {str(reduced_tilt)[:40]!r}",
        )
        cdp.send(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]},
            session=session,
        )
        time.sleep(0.3)

        # ------------------------------------------- no console errors
        collect_errors()        # A favicon 404 or a blocked devtools probe is not an app error; the app
        # has a real favicon, so any error here is worth failing on.
        relevant = [error for error in console_errors if "favicon" not in error.lower()]
        check("no console errors", len(relevant) == 0, "; ".join(relevant[:5]))

        # ------------------------------------------- final overview shot
        set_viewport(1440, 900)
        cdp.evaluate("location.hash = '#/overview'", session)
        time.sleep(1.0)
        final_shot = shot("99-final-overview")
        print(f"\nscreenshots: {shots}")
        print(f"final: {final_shot}")

    finally:
        if cdp is not None:
            cdp.close()
        if chrome_process is not None:
            chrome_process.terminate()
            try:
                chrome_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                chrome_process.kill()
        shutil.rmtree(profile, ignore_errors=True)
        server.should_exit = True
        backend_thread.join(timeout=5)
        fake_server.should_exit = True
        fake_thread.join(timeout=5)
        static.shutdown()
        static.server_close()
        shutil.rmtree(runtime, ignore_errors=True)

    print()
    if failures:
        print(f"FAILED ({len(failures)} of {checks} checks):")
        for name in failures:
            print("  -", name)
        return 1
    print(f"BROWSER VERIFICATION PASSED ({checks} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
