#!/usr/bin/python3
"""Sanctuary Notch: a Dynamic-Island-style widget at the top of the screen (X11 / Cinnamon).

A transparent, click-through GTK window hosts a WebKit view (ui/). This process is the bridge:
  - media: MPRIS over D-Bus (Spotify, Brave/YouTube, anything), album art, transport controls
  - agent: talks to the Sanctuary backend (REST + the SSE event stream)
  - window: input shape follows the visible island, so everything else clicks through

Run:  notch/notch.py            start (single instance; --debug shows web console, --utility = normal-window type)
      notch/notch.py --toggle   expand/collapse the running notch (bind this to a hotkey)
      notch/notch.py --quit     stop it
      notch/notch.py --notify KIND "Title" ["Body"]   fire a notification (kinds: reply approval error warning
                                                       success reminder progress music info)
      notch/notch.py --demo [tour|chat|KIND]          play the notification showcase / expanded chat demo
"""

import base64
import fcntl
import hashlib
import json
import mimetypes
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
LOCK = RUN / "sanctuary-notch.lock"
PIDFILE = RUN / "sanctuary-notch.pid"
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "sanctuary-notch"
CONF = CONF_DIR / "config.json"
DEFAULTS = {"api": "http://127.0.0.1:4000", "token": "", "app": "http://localhost:3100", "width": 780, "height": 480}


def signal_running(sig: int) -> bool:
    try:
        os.kill(int(PIDFILE.read_text()), sig)
        return True
    except (OSError, ValueError):
        return False


SOCK = RUN / "sanctuary-notch.sock"


def send_ctl(obj: dict) -> bool:
    import socket

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2)
            c.connect(str(SOCK))
            c.sendall(json.dumps(obj).encode() + b"\n")
        return True
    except OSError:
        print("Sanctuary Notch isn't running. Start it with notch/notch.py")
        return False


def _arg(i: int, default: str = "") -> str:
    return sys.argv[i] if len(sys.argv) > i and not sys.argv[i].startswith("--") else default


if "--notify" in sys.argv:
    i = sys.argv.index("--notify")
    sys.exit(0 if send_ctl({"type": "notify", "kind": _arg(i + 1, "info"), "title": _arg(i + 2), "body": _arg(i + 3)}) else 1)
if "--demo" in sys.argv:
    i = sys.argv.index("--demo")
    sys.exit(0 if send_ctl({"type": "demo", "name": _arg(i + 1, "tour")}) else 1)
if "--toggle" in sys.argv:
    sys.exit(0 if signal_running(signal.SIGUSR1) else 1)
if "--quit" in sys.argv:
    sys.exit(0 if signal_running(signal.SIGTERM) else 1)

# WebKit's GPU compositor can drop window transparency on some X11/NVIDIA setups.
os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
import cairo  # noqa: E402
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # noqa: E402

lock_fh = open(LOCK, "w")
try:
    fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    print("Sanctuary Notch is already running (use --toggle or --quit).")
    sys.exit(0)
PIDFILE.write_text(str(os.getpid()))

CONF_DIR.mkdir(parents=True, exist_ok=True)
cfg = dict(DEFAULTS)
if CONF.exists():
    try:
        cfg.update(json.loads(CONF.read_text()))
    except ValueError:
        pass
else:
    CONF.write_text(json.dumps(DEFAULTS, indent=2))
cfg["token"] = os.environ.get("SANCTUARY_API_TOKEN", cfg["token"])
PREFS = CONF_DIR / "prefs.json"


def load_prefs() -> dict:
    try:
        return json.loads(PREFS.read_text())
    except (OSError, ValueError):
        return {}


pool = ThreadPoolExecutor(max_workers=6)
view: WebKit2.WebView | None = None
ui_ready = False
pending: list[str] = []


def push(obj: dict) -> None:
    """Send a message to the page (thread-safe)."""
    payload = json.dumps(obj, default=str).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    GLib.idle_add(_eval, f"window.notch&&window.notch.recv({payload})")


def _eval(js: str) -> bool:
    if view is None:
        return False
    if not ui_ready:
        pending.append(js)
        del pending[:-200]  # bounded: a page that never loads must not grow memory forever
        return False
    view.evaluate_javascript(js, -1, None, None, None, None)
    return False


# --------------------------------------------------------------------------- agent API bridge


def api_call(method: str, path: str, body: object | None) -> dict:
    url = cfg["api"].rstrip("/") + "/api/v1" + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if cfg["token"]:
        req.add_header("Authorization", f"Bearer {cfg['token']}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return {"ok": True, "status": r.status, "data": json.loads(raw) if raw else None}
    except urllib.error.HTTPError as e:
        try:
            body_json = json.loads(e.read())
        except ValueError:
            body_json = None
        return {"ok": False, "status": e.code, "data": body_json}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "status": 0, "data": {"error": {"message": str(e)}}}


def handle_api(msg: dict) -> None:
    res = api_call(msg.get("method", "GET"), msg["path"], msg.get("body"))
    push({"type": "api", "id": msg["id"], **res})


def sse_loop() -> None:
    """Forward the backend's event stream; reconnect forever."""
    delay = 1.0
    while True:
        url = cfg["api"].rstrip("/") + "/api/v1/agent/events"
        if cfg["token"]:
            url += f"?token={cfg['token']}"
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                push({"type": "conn", "ok": True})
                delay = 1.0
                for line in r:
                    line = line.decode("utf-8", "replace").strip()
                    if line.startswith("data:"):
                        try:
                            push({"type": "event", "event": json.loads(line[5:])})
                        except ValueError:
                            pass
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        push({"type": "conn", "ok": False})
        time.sleep(delay)
        delay = min(delay * 1.7, 10)


# --------------------------------------------------------------------------- media (MPRIS)

MPRIS = "org.mpris.MediaPlayer2."
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
last_playing: dict[str, float] = {}
current_player: str | None = None
art_cache: dict[str, str] = {}
art_sent = ""
last_media_json = ""


def _unpack(v):
    return v.unpack() if isinstance(v, GLib.Variant) else v


def players() -> list[str]:
    try:
        r = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames",
            None, GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE, 300, None,
        )
        return [n for n in r.unpack()[0] if n.startswith(MPRIS)]
    except GLib.Error:
        return []


def get_all(name: str) -> dict | None:
    try:
        r = bus.call_sync(
            name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "GetAll",
            GLib.Variant("(s)", (MPRIS + "Player",)), GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 300, None,
        )
        return r.unpack()[0]
    except GLib.Error:
        return None


def identity(name: str) -> str:
    try:
        r = bus.call_sync(
            name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (MPRIS + "MediaPlayer2", "Identity")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE, 300, None,
        )
        return r.unpack()[0]
    except GLib.Error:
        return ""


def pick_player() -> tuple[str, dict] | None:
    global current_player
    infos = {}
    for n in players():
        props = get_all(n)
        if not props:
            continue
        meta = props.get("Metadata") or {}
        if not meta.get("xesam:title"):
            continue
        infos[n] = props
        if props.get("PlaybackStatus") == "Playing":
            last_playing[n] = time.time()
    if not infos:
        current_player = None
        return None
    playing = [n for n, p in infos.items() if p.get("PlaybackStatus") == "Playing"]
    if current_player in playing:
        pick = current_player
    elif playing:
        pick = max(playing, key=lambda n: last_playing.get(n, 0))
    elif current_player in infos:
        pick = current_player
    else:
        pick = max(infos, key=lambda n: last_playing.get(n, 0))
    current_player = pick
    return pick, infos[pick]


def source_label(name: str, meta: dict) -> str:
    url = str(meta.get("xesam:url") or "")
    ident = identity(name)
    if "spotify" in name:
        return "Spotify"
    if "youtube" in url or "youtu.be" in url:
        return "YouTube"
    if "chromium" in name or "brave" in name or "firefox" in name:
        return f"{ident or 'Browser'}"
    return ident or name.removeprefix(MPRIS).split(".")[0].title()


def resolve_art(url: str) -> str | None:
    """Turn an MPRIS artUrl into a data: URL the sandboxed page can show."""
    if url in art_cache:
        return art_cache[url]
    data = None
    try:
        if url.startswith("file://"):
            p = Path(urllib.request.url2pathname(url[7:]))
            if p.stat().st_size < 8_000_000:
                data = p.read_bytes()
        elif url.startswith("data:"):
            art_cache[url] = url
            return url
        elif url.startswith(("http://", "https://")):
            req = urllib.request.Request(url, headers={"User-Agent": "sanctuary-notch"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = r.read(8_000_000)
    except (OSError, ValueError):
        return None
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif data[:4] == b"\x89PNG":
        mime = "image/png"
    elif data[:4] == b"RIFF":
        mime = "image/webp"
    else:
        mime = mimetypes.guess_type(url)[0] or "image/jpeg"
    out = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    if len(art_cache) > 24:
        art_cache.pop(next(iter(art_cache)))
    art_cache[url] = out
    # File art from browsers is a temp file that gets deleted/reused; key by content too.
    return out


def fetch_art(url: str, key: str) -> None:
    data = resolve_art(url)
    push({"type": "art", "key": key, "url": data})


def position(name: str) -> float:
    try:
        r = bus.call_sync(
            name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (MPRIS + "Player", "Position")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE, 300, None,
        )
        return r.unpack()[0] / 1e6
    except GLib.Error:
        return 0.0


def media_tick() -> bool:
    global art_sent, last_media_json
    picked = pick_player()
    if not picked:
        snap = {"type": "media", "media": None}
    else:
        name, props = picked
        meta = props.get("Metadata") or {}
        artists = meta.get("xesam:artist") or []
        if isinstance(artists, str):
            artists = [artists]
        art_url = str(meta.get("mpris:artUrl") or "")
        key = hashlib.md5(f"{name}|{meta.get('xesam:title')}|{art_url}".encode()).hexdigest()[:12]
        length = (meta.get("mpris:length") or 0) / 1e6
        snap = {
            "type": "media",
            "media": {
                "player": name,
                "source": source_label(name, meta),
                "title": str(meta.get("xesam:title") or ""),
                "artist": ", ".join(artists),
                "album": str(meta.get("xesam:album") or ""),
                "length": length,
                "playing": props.get("PlaybackStatus") == "Playing",
                "pos": position(name),
                "rate": float(props.get("Rate") or 1.0),
                "key": key,
                "can_next": bool(props.get("CanGoNext", True)),
                "can_prev": bool(props.get("CanGoPrevious", True)),
                "can_seek": bool(props.get("CanSeek", False)),
            },
        }
        if key != art_sent and art_url:
            art_sent = key
            pool.submit(fetch_art, art_url, key)
    snap["t"] = time.time()
    # Position drifts every second; only push when something changed or every few seconds for resync.
    sig = json.dumps(snap["media"] and {k: v for k, v in snap["media"].items() if k != "pos"}, sort_keys=True)
    now = time.time()
    if sig != last_media_json or now - getattr(media_tick, "last_push", 0) > 4:
        last_media_json = sig
        media_tick.last_push = now
        push(snap)
    return True


_debounce = 0


def media_changed(*_args) -> None:
    global _debounce
    if _debounce:
        return

    def run():
        global _debounce
        _debounce = 0
        media_tick()
        return False

    _debounce = GLib.timeout_add(60, run)


def media_cmd(msg: dict) -> None:
    name = current_player
    if not name:
        return
    act = msg.get("action")
    iface = MPRIS + "Player"
    try:
        if act in ("PlayPause", "Next", "Previous", "Play", "Pause"):
            bus.call(name, "/org/mpris/MediaPlayer2", iface, act, None, None, Gio.DBusCallFlags.NONE, 500, None, None)
        elif act == "Seek":
            delta = int((float(msg["to"]) - position(name)) * 1e6)
            bus.call(
                name, "/org/mpris/MediaPlayer2", iface, "Seek", GLib.Variant("(x)", (delta,)),
                None, Gio.DBusCallFlags.NONE, 500, None, None,
            )
    except (GLib.Error, KeyError, ValueError):
        pass
    GLib.timeout_add(120, lambda: (media_tick(), False)[1])


# --------------------------------------------------------------------------- calendar (Cinnamon calendar server)

CALSRV = "org.cinnamon.CalendarServer"
cal_events: dict[str, dict] = {}
_cal_push = 0


def cal_changed(*args) -> None:
    """EventsAddedOrUpdated(a(sssbxxx)) / EventsRemoved: keep a dict, push a debounced snapshot to the page."""
    global _cal_push
    sig, params = args[4], args[5]
    try:
        if sig == "EventsAddedOrUpdated":
            for ev in params.unpack()[0]:
                cal_events[ev[0]] = {"id": ev[0], "title": ev[1], "color": ev[2], "allDay": bool(ev[3]),
                                     "start": ev[4], "end": ev[5]}
        elif sig == "EventsRemoved":
            for uid in params.unpack():
                for u in ([uid] if isinstance(uid, str) else uid):
                    cal_events.pop(u, None)
    except (ValueError, IndexError, TypeError):
        return
    if not _cal_push:
        def run():
            global _cal_push
            _cal_push = 0
            push_calendar()
            return False
        _cal_push = GLib.timeout_add(300, run)


def push_calendar() -> None:
    push({"type": "cal", "events": sorted(cal_events.values(), key=lambda e: (e["start"], e["title"]))})


def cal_range(*_a) -> bool:
    """Ask the calendar server for today + the next 14 days (also re-run so the window rolls forward)."""
    lt = time.localtime()
    since = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    try:
        bus.call(CALSRV, "/org/cinnamon/CalendarServer", CALSRV, "SetTimeRange",
                 GLib.Variant("(xxb)", (since, since + 15 * 86400, True)), None, Gio.DBusCallFlags.NONE, 2000, None, None)
    except GLib.Error:
        pass
    return True


bus.signal_subscribe(None, CALSRV, None, None, None, Gio.DBusSignalFlags.NONE, cal_changed)
GLib.timeout_add_seconds(3, lambda: (cal_range(), False)[1])
GLib.timeout_add_seconds(1800, cal_range)


# --------------------------------------------------------------------------- window

win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
win.set_title("Sanctuary Notch")
win.set_decorated(False)
win.set_skip_taskbar_hint(True)
win.set_skip_pager_hint(True)
win.set_keep_above(True)
win.set_accept_focus(True)
win.set_app_paintable(True)
win.set_resizable(False)
win.set_type_hint(Gdk.WindowTypeHint.UTILITY if "--utility" in sys.argv else Gdk.WindowTypeHint.DOCK)
screen = win.get_screen()
rgba = screen.get_rgba_visual()
if rgba:
    win.set_visual(rgba)

display = Gdk.Display.get_default()
mon = display.get_primary_monitor() or display.get_monitor(0)
geo = mon.get_geometry()
W, H = int(cfg["width"]), int(cfg["height"])
win.set_default_size(W, H)
win.set_size_request(W, H)
win.move(geo.x + (geo.width - W) // 2, geo.y)
win.stick()


def on_draw(_w, cr):
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    return False


win.connect("draw", on_draw)


cur_rects: list[dict] = []
pointer_in = False


def pointer_poll() -> bool:
    """Hover detection: WebKit's leave events are unreliable on a shaped window, so test the pointer ourselves."""
    global pointer_in
    gw = win.get_window()
    if not gw or not cur_rects:
        return True
    _, px, py = display.get_default_seat().get_pointer().get_position()
    ox, oy = gw.get_origin()[1:]
    x, y = px - ox, py - oy
    inside = any(r["x"] <= x < r["x"] + r["w"] and r["y"] - 4 <= y < r["y"] + r["h"] for r in cur_rects)
    if inside != pointer_in:
        pointer_in = inside
        push({"type": "hover", "in": inside})
    return True


def set_shape(rects: list[dict]) -> None:
    global cur_rects
    cur_rects = rects
    gw = win.get_window()
    if not gw:
        return
    region = cairo.Region()
    for r in rects:
        region.union(cairo.RectangleInt(int(r["x"]), int(r["y"]), max(1, int(r["w"])), max(1, int(r["h"]))))
    gw.input_shape_combine_region(region, 0, 0)


def grab_focus() -> None:
    gw = win.get_window()
    if not gw:
        return
    ts = Gtk.get_current_event_time() or Gdk.CURRENT_TIME
    win.present_with_time(ts)
    try:  # run() reaps the child (Popen left zombies) and the timeout stops a hung X call piling up
        pool.submit(
            subprocess.run, ["xdotool", "windowfocus", str(gw.get_xid())],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False,
        )
    except (OSError, RuntimeError):
        pass
    if view:
        view.grab_focus()


def on_message(_ucm, result) -> None:
    try:
        msg = json.loads(result.get_js_value().to_json(0))
    except (ValueError, TypeError):
        return
    cmd = msg.get("cmd")
    if cmd == "ready":
        global ui_ready
        ui_ready = True
        for js in pending:
            view.evaluate_javascript(js, -1, None, None, None, None)
        pending.clear()
        push({"type": "init", "prefs": load_prefs(), "app": cfg["app"], "w": W, "h": H})
        media_tick()
        push_calendar()
    elif cmd == "shape":
        set_shape(msg["rects"])
    elif cmd == "api":
        pool.submit(handle_api, msg)
    elif cmd == "media":
        media_cmd(msg)
    elif cmd == "focus":
        grab_focus()
    elif cmd == "pref":
        prefs = load_prefs()
        prefs[msg["key"]] = msg["value"]
        PREFS.write_text(json.dumps(prefs))
    elif cmd == "open":
        url = str(msg.get("url", ""))
        if url.startswith(("http://", "https://")):
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif cmd == "quit":
        Gtk.main_quit()


ucm = WebKit2.UserContentManager()
ucm.register_script_message_handler("notch")
ucm.connect("script-message-received::notch", on_message)
view = WebKit2.WebView.new_with_user_content_manager(ucm)
view.set_background_color(Gdk.RGBA(0, 0, 0, 0))
settings = view.get_settings()
settings.set_property("enable-developer-extras", "--debug" in sys.argv)
settings.set_property("enable-smooth-scrolling", True)
settings.set_property("enable-write-console-messages-to-stdout", True)
# GPU compositing on a transparent window hung the NVIDIA driver (UI froze, a driver thread spun at 100%).
# Software rendering is stable; opt back in with --gpu.
settings.set_property(
    "hardware-acceleration-policy",
    WebKit2.HardwareAccelerationPolicy.ALWAYS if "--gpu" in sys.argv else WebKit2.HardwareAccelerationPolicy.NEVER,
)
view.connect("context-menu", lambda *a: "--debug" not in sys.argv)


def reload_ui(*_a) -> None:
    """The WebKit web process crashed or hung: the window would stay blank/frozen forever. Reload it."""
    global ui_ready
    print("web view died, reloading", flush=True)
    ui_ready = False
    view.load_uri("data:text/html,<body style=background:red>hi")


view.connect("web-process-terminated", reload_ui)
view.connect("decide-policy", lambda v, d, t: False)
win.add(view)
view.load_uri("data:text/html,<body style=background:red>hi")
win.connect("destroy", Gtk.main_quit)
win.show_all()
GLib.idle_add(lambda: (set_shape([{"x": W // 2 - 100, "y": 0, "w": 200, "h": 40}]), False)[1])

# Media: react to any player's property change, plus a slow poll for new/closed players.
bus.signal_subscribe(
    None, "org.freedesktop.DBus.Properties", "PropertiesChanged", "/org/mpris/MediaPlayer2",
    None, Gio.DBusSignalFlags.NONE, media_changed,
)
bus.signal_subscribe(
    "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus",
    None, Gio.DBusSignalFlags.NONE, media_changed,
)
GLib.timeout_add_seconds(2, media_tick)
GLib.timeout_add(70, pointer_poll)

threading.Thread(target=sse_loop, daemon=True).start()


def ctl_server() -> None:
    """Tiny unix-socket server: the CLI (--notify/--demo) and, tomorrow, other local tools can push into the notch."""
    import socket

    SOCK.unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK))
    os.chmod(SOCK, 0o600)
    srv.listen(4)
    while True:
        conn, _ = srv.accept()
        with conn:
            conn.settimeout(2)
            try:
                for line in conn.makefile("rb"):
                    obj = json.loads(line)
                    if obj.get("type") in ("notify", "demo"):
                        push(obj)
            except (OSError, ValueError):
                pass


threading.Thread(target=ctl_server, daemon=True).start()

# Watchdog: if the GTK main loop stops answering for 6s, exit hard and let systemd restart us
# (the old os.execv restart left orphaned WebKit processes holding the GPU and the lock).
heartbeat = [time.monotonic()]
GLib.timeout_add(500, lambda: (heartbeat.__setitem__(0, time.monotonic()), True)[1])

# Web-process liveness: the main loop can be fine while the page's JS is wedged. Ping it; no answer for 20s -> reload.
ui_pong = [time.monotonic()]


def _pong(*_a) -> None:
    ui_pong[0] = time.monotonic()


def ui_ping() -> bool:
    if ui_ready:
        view.evaluate_javascript("1", -1, None, None, None, _pong, None)
        if time.monotonic() - ui_pong[0] > 20:
            ui_pong[0] = time.monotonic()
            reload_ui()
    else:
        ui_pong[0] = time.monotonic()
    return True


GLib.timeout_add_seconds(5, ui_ping)


def watchdog() -> None:
    while True:
        time.sleep(2)
        if time.monotonic() - heartbeat[0] > 6:
            print("main loop stalled, exiting for restart", flush=True)
            import faulthandler
            faulthandler.dump_traceback(all_threads=True)
            PIDFILE.unlink(missing_ok=True)
            os._exit(70)


threading.Thread(target=watchdog, daemon=True).start()

GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: (push({"type": "toggle"}), True)[1])
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (Gtk.main_quit(), False)[1])
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (Gtk.main_quit(), False)[1])

try:
    Gtk.main()
finally:
    PIDFILE.unlink(missing_ok=True)
    SOCK.unlink(missing_ok=True)
