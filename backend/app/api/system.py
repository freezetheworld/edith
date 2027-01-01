"""This machine's vitals for the navbar: CPU, memory, GPU, disk, network, temperatures, and a health check of every part
Sanctuary runs on.

A sampler thread reads the machine once a second into a two-minute ring, so the panel opens with full history instead
of an empty chart. It starts on the first request and stops itself after a minute nobody asked, so a closed dashboard
costs nothing.
"""

import platform
import shutil
import socket
import subprocess
import threading
import time
from collections import deque

import psutil
from fastapi import APIRouter
from sqlalchemy import text

from app.agent import live_bus as bus
from app.agent import runner
from app.features.browser.engine import browser
from app.foundation.db import engine

router = APIRouter(tags=["system"])

HISTORY = 120  # seconds of samples kept
IDLE_STOP = 60  # the sampler stops this long after the last request
UNITS = ("sanctuary-backend", "sanctuary-frontend", "sanctuary-notch", "sanctuary-voice")
STARTED = time.time()


def _cpu_name() -> str:
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "CPU"


def _temps() -> dict:
    """The hottest reading per sensor family we care about: the CPU package and the NVMe drive."""
    out: dict[str, float] = {}
    try:
        readings = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return out
    for chip, rows in readings.items():
        if not rows:
            continue
        key = "cpu" if chip in ("k10temp", "coretemp", "zenpower", "cpu_thermal") else "nvme" if chip.startswith("nvme") else None
        if key:
            out[key] = round(max(r.current for r in rows), 1)
    return out


def _gpu() -> dict | None:
    if not shutil.which("nvidia-smi"):
        return None
    fields = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed"
    try:
        line = subprocess.run(
            ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.strip().splitlines()[0]
    except (subprocess.SubprocessError, OSError, IndexError):
        return None

    def num(v: str) -> float | None:
        try:
            return float(v)
        except ValueError:
            return None

    name, util, used, total, temp, power, limit, fan = [p.strip() for p in line.split(",")]
    return {
        "name": name.replace("NVIDIA GeForce ", ""),
        "util": num(util),
        "mem_used": (num(used) or 0) * 1024 * 1024,
        "mem_total": (num(total) or 0) * 1024 * 1024,
        "temp": num(temp),
        "power": num(power),
        "power_limit": num(limit),
        "fan": num(fan),
    }


class Sampler:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.history: deque[dict] = deque(maxlen=HISTORY)
        self.last_asked = 0.0
        self.thread: threading.Thread | None = None
        self.latest: dict = {}
        self.gpu: dict | None = None

    def touch(self) -> None:
        self.last_asked = time.monotonic()
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.thread = threading.Thread(target=self._run, name="system-sampler", daemon=True)
            self.thread.start()

    def _run(self) -> None:
        psutil.cpu_percent(percpu=True)  # primes the counters; the first real reading comes a second later
        net0, disk0, t0 = psutil.net_io_counters(), psutil.disk_io_counters(), time.monotonic()
        tick = 0
        while time.monotonic() - self.last_asked < IDLE_STOP:
            time.sleep(1)
            now = time.monotonic()
            dt = max(now - t0, 0.001)
            cores = psutil.cpu_percent(percpu=True)
            mem = psutil.virtual_memory()
            swap = psutil.swap_memory()
            net, disk = psutil.net_io_counters(), psutil.disk_io_counters()
            if tick % 2 == 0:
                self.gpu = _gpu()
            temps = _temps() if tick % 3 == 0 else self.latest.get("temps", {})
            freq = psutil.cpu_freq()
            sample = {
                "t": time.time(),
                "cpu": round(sum(cores) / len(cores), 1) if cores else 0,
                "cores": [round(c) for c in cores],
                "freq_mhz": round(freq.current) if freq else None,
                "mem": round(mem.percent, 1),
                "mem_used": mem.total - mem.available,
                "mem_total": mem.total,
                "mem_cached": getattr(mem, "cached", 0) + getattr(mem, "buffers", 0),
                "swap": round(swap.percent, 1),
                "swap_used": swap.used,
                "swap_total": swap.total,
                "net_rx": max(0, (net.bytes_recv - net0.bytes_recv) / dt),
                "net_tx": max(0, (net.bytes_sent - net0.bytes_sent) / dt),
                "disk_read": max(0, (disk.read_bytes - disk0.read_bytes) / dt) if disk and disk0 else 0,
                "disk_write": max(0, (disk.write_bytes - disk0.write_bytes) / dt) if disk and disk0 else 0,
                "gpu": self.gpu["util"] if self.gpu else None,
                "gpu_mem": round(self.gpu["mem_used"] / self.gpu["mem_total"] * 100, 1) if self.gpu and self.gpu["mem_total"] else None,
                "temps": temps,
            }
            net0, disk0, t0 = net, disk, now
            self.latest = sample
            self.history.append(sample)
            tick += 1


sampler = Sampler()


def _processes(limit: int = 6) -> list[dict]:
    rows = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        info = p.info
        if not info.get("memory_info"):
            continue
        rows.append({"pid": info["pid"], "name": info["name"] or "?", "cpu": info["cpu_percent"] or 0, "rss": info["memory_info"].rss})
    cores = psutil.cpu_count() or 1
    by_mem = sorted(rows, key=lambda r: r["rss"], reverse=True)[:limit]
    by_cpu = sorted(rows, key=lambda r: r["cpu"], reverse=True)[:limit]
    for r in by_cpu + by_mem:
        r["cpu"] = round(r["cpu"] / cores, 1)
    return [*{r["pid"]: r for r in by_cpu + by_mem}.values()]


@router.get("/system/stats")
def stats() -> dict:
    sampler.touch()
    disk = psutil.disk_usage("/")
    boot = psutil.boot_time()
    try:
        load = [round(x, 2) for x in psutil.getloadavg()]
    except OSError:
        load = []
    return {
        "data": {
            "host": socket.gethostname(),
            "os": f"{platform.system()} {platform.release()}",
            "cpu_name": _cpu_name(),
            "cores_logical": psutil.cpu_count(),
            "cores_physical": psutil.cpu_count(logical=False),
            "uptime_s": int(time.time() - boot),
            "load": load,
            "disk": {"used": disk.used, "total": disk.total, "percent": disk.percent},
            "gpu": sampler.gpu,
            "latest": sampler.latest or None,
            "history": list(sampler.history),
            "processes": _processes(),
        }
    }


def _check(name: str, fn, soft: bool = False) -> dict:
    """`soft`: an optional part (camera relay, voice, notch) being down is a warning, not an outage."""
    started = time.monotonic()
    try:
        state, detail = fn()
    except Exception as exc:  # a check that crashes is a failed check, not a failed endpoint
        state, detail = "down", str(exc)[:160] or type(exc).__name__
    if soft and state == "down":
        state = "warn"
    return {"name": name, "state": state, "detail": detail, "ms": round((time.monotonic() - started) * 1000, 1)}


def _db():
    with engine.connect() as conn:
        conn.execute(text("select 1"))
        size = conn.execute(text("select pg_database_size(current_database())")).scalar() or 0
    return "ok", f"Postgres · {size / 1024 / 1024:.0f} MB"


def _browser():
    s = browser.status()
    if not s.get("running"):
        return "idle", "Agent browser asleep (starts on demand)"
    return "ok", f"{s.get('tabs', 0)} tabs · in Docker"


def _agent():
    q = runner.queue_depth()
    subs = bus.subscriber_count()
    return ("warn" if q > 3 else "ok"), f"{q} queued · {subs} live streams"


def _units():
    def check(unit: str):
        def inner():
            r = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True, timeout=2)
            state = r.stdout.strip() or "unknown"
            return ("ok" if state == "active" else "down"), state
        return inner
    return [(u.removeprefix("sanctuary-").title(), check(u)) for u in UNITS]


def _pressure():
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    worst = "ok"
    notes = []
    if mem.percent > 90:
        worst = "down"
    elif mem.percent > 80:
        worst = "warn"
    notes.append(f"RAM {mem.percent:.0f}%")
    if disk.percent > 95:
        worst = "down"
    elif disk.percent > 85 and worst == "ok":
        worst = "warn"
    notes.append(f"disk {disk.percent:.0f}%")
    t = _temps().get("cpu")
    if t:
        if t > 90:
            worst = "down"
        elif t > 82 and worst == "ok":
            worst = "warn"
        notes.append(f"CPU {t:.0f}°C")
    return worst, " · ".join(notes)


@router.get("/system/health")
def health() -> dict:
    checks = [
        _check("Database", _db),
        _check("Agent runner", _agent),
        _check("Agent browser", _browser),
        *[_check(name, fn, soft=name in ("Notch", "Voice")) for name, fn in _units()],
        _check("Resources", _pressure),
    ]
    states = [c["state"] for c in checks]
    overall = "down" if "down" in states else "warn" if "warn" in states else "ok"
    return {"data": {"overall": overall, "checks": checks, "backend_uptime_s": int(time.time() - STARTED)}}


@router.get("/system/accounts")
async def accounts(refresh: bool = False) -> dict:
    """Balances on API keys and usage windows on subscriptions, for every AI account (app/providers/accounts.py)."""
    from app.providers import accounts as ai_accounts

    return {"data": await ai_accounts.collect(refresh)}
