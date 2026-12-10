#!/usr/bin/env python3
"""MeteoStation relay — receives Bresser console uploads on the LAN and serves
them to MeteoStation over Tailscale.

The console pushes in the Weather Underground format (GET query, or POST form /
JSON on some firmwares). Every upload is stored as-is (raw params + server
receive time) in SQLite for 7 days; parsing stays in the app.

Read API (Tailscale / localhost clients; LAN too with METEORELAY_READ_LAN=1):
    GET /health
    GET /readings?after_id=<id>&limit=<n>&step=<seconds>
    GET /readings?since=<unix ts>&limit=<n>&step=<seconds>
        -> {"readings": [{"id": <int>, "t": <unix ts>, "p": {...}}], "more": bool, "now": <unix ts>}
        Readings after the cursor, in arrival order. Clients page with `after_id`
        (immune to clock jumps and float rounding); `since` is only for the first
        request. `step` > 0 keeps the last reading of each `step`-second bucket
        (catch-up after a gap).

    POST /sensors   (localhost only)
        rtl_433 JSON lines for the extra thermo-hygro sensors (see
        meteorelay_rf.py). The console does not upload its CH1-CH7 sensors, so
        their latest values are added to each console upload when it is stored,
        as temp<N>f / humidity<N>. They never create a reading on their own.

Any other request carrying weather fields is stored as a station upload and
answered `success`.

Standard library only. Configuration through environment variables:
    METEORELAY_PORT (8650), METEORELAY_DB (~/.local/share/meteorelay/readings.db),
    METEORELAY_RETENTION_DAYS (7), METEORELAY_READ_LAN (0),
    METEORELAY_STATION_ID (unset: any station ID accepted),
    METEORELAY_SENSOR_IDS (unset: any; else comma-separated rtl_433 sensor IDs),
    METEORELAY_SENSOR_MAX_AGE (600: seconds before a silent sensor is dropped)
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

PORT = int(os.environ.get("METEORELAY_PORT", "8650"))
DB_PATH = os.path.expanduser(
    os.environ.get("METEORELAY_DB", "~/.local/share/meteorelay/readings.db")
)
RETENTION = float(os.environ.get("METEORELAY_RETENTION_DAYS", "7")) * 86400
READ_LAN = os.environ.get("METEORELAY_READ_LAN", "0") == "1"
STATION_ID = os.environ.get("METEORELAY_STATION_ID", "").strip()
SENSOR_IDS = {
    s.strip().lower() for s in os.environ.get("METEORELAY_SENSOR_IDS", "").split(",") if s.strip()
}
SENSOR_MAX_AGE = float(os.environ.get("METEORELAY_SENSOR_MAX_AGE", "600"))
MAX_LIMIT = 5000
MAX_BODY = 64 * 1024
# Credentials the console sends with every upload; never re-served.
DROPPED_KEYS = {"password", "pass", "passkey", "key"}
# An upload must carry at least one weather field to be stored.
WEATHER_KEY = re.compile(
    r"^(tempf|humidity|dewptf|baromin|absbaromin|windspeedmph|windgustmph|winddir|rainin"
    r"|dailyrainin|uv|solarradiation|indoortempf|indoorhumidity|temp\d+f|humidity\d+"
    r"|soiltemp\d*f|soilmoist(ure)?\d*)$"
)
READ_NETWORKS = [
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale IPv4
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),  # Tailscale IPv6
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
]
LAN_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fc00::/7"),
]

log = logging.getLogger("meteorelay")


class Store:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._last_prune = 0.0
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS readings ("
                " id INTEGER PRIMARY KEY, received_at REAL NOT NULL, params TEXT NOT NULL)"
            )
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS readings_received_at ON readings(received_at)"
            )
            self._db.commit()

    def add(self, received_at: float, params: dict[str, str]) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO readings(received_at, params) VALUES (?, ?)",
                (received_at, json.dumps(params, separators=(",", ":"))),
            )
            if received_at - self._last_prune > 3600:
                self._db.execute(
                    "DELETE FROM readings WHERE received_at < ?", (received_at - RETENTION,)
                )
                self._last_prune = received_at
            self._db.commit()

    def page(
        self, after_id: int | None, since: float, limit: int, step: int
    ) -> tuple[list[dict], bool]:
        if after_id is not None:
            where, arg = "id > ?", after_id
        else:
            where, arg = "received_at > ?", since
        if step > 0:
            query = (
                "SELECT id, received_at, params FROM readings WHERE id IN ("
                f" SELECT MAX(id) FROM readings WHERE {where}"
                " GROUP BY CAST(received_at / ? AS INTEGER))"
                " ORDER BY id LIMIT ?"
            )
            args: tuple = (arg, step, limit + 1)
        else:
            query = (
                f"SELECT id, received_at, params FROM readings WHERE {where}"
                " ORDER BY id LIMIT ?"
            )
            args = (arg, limit + 1)
        with self._lock:
            rows = self._db.execute(query, args).fetchall()
        more = len(rows) > limit
        return [{"id": i, "t": t, "p": json.loads(p)} for i, t, p in rows[:limit]], more

    def count(self) -> tuple[int, float | None]:
        with self._lock:
            n, last = self._db.execute(
                "SELECT COUNT(*), MAX(received_at) FROM readings"
            ).fetchone()
        return n, last


class Sensors:
    """Latest value of each extra thermo-hygro sensor, keyed by channel (1-7)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: dict[int, dict] = {}

    def add(self, received_at: float, frame: dict) -> bool:
        """Store a decoded rtl_433 frame. Returns False if it is not one of our sensors."""
        # sensor_type 2 = thermo/hygro (1 = weather station, 3 = pool, 4 = soil).
        if frame.get("model") != "Bresser-6in1" or frame.get("sensor_type") != 2:
            return False
        channel, temp, humidity = (
            frame.get(k) for k in ("channel", "temperature_C", "humidity")
        )
        sensor_id = str(frame.get("id", "")).lower()
        if type(channel) is not int or not 1 <= channel <= 7:
            return False
        if type(temp) not in (int, float) or not -60 <= temp <= 80:
            return False
        if type(humidity) not in (int, float) or not 0 <= humidity <= 100:
            return False
        if SENSOR_IDS and sensor_id not in SENSOR_IDS:
            return False
        with self._lock:
            known = self._latest.get(channel)
            fresh = known is not None and received_at - known["t"] <= SENSOR_MAX_AGE
            if fresh and known["id"] != sensor_id:
                return False  # a neighbour's sensor on the same channel: first one wins
            if not fresh:
                log.info("channel %d: sensor %s", channel, sensor_id)
            self._latest[channel] = {
                "id": sensor_id,
                "t": received_at,
                "temperature_C": temp,
                "humidity": humidity,
                "battery_ok": frame.get("battery_ok"),
            }
        return True

    def fresh(self, now: float) -> dict[int, dict]:
        with self._lock:
            return {
                ch: dict(s)
                for ch, s in sorted(self._latest.items())
                if now - s["t"] <= SENSOR_MAX_AGE
            }

    def params(self, now: float) -> dict[str, str]:
        """Fresh channels as Weather Underground style parameters (imperial units)."""
        out: dict[str, str] = {}
        for ch, s in self.fresh(now).items():
            out[f"temp{ch}f"] = f"{s['temperature_C'] * 1.8 + 32:.2f}"
            out[f"humidity{ch}"] = f"{s['humidity']:g}"
        return out


def parse_upload(target: str, method: str, body: bytes) -> dict[str, str]:
    params = dict(parse_qsl(urlsplit(target).query, keep_blank_values=True))
    if method == "POST" and body:
        text = body.decode("utf-8", errors="replace").strip()
        if text.startswith("{"):
            try:
                obj = json.loads(text)
            except ValueError:
                obj = {}
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, bool):
                        params[k] = "1" if v else "0"
                    elif isinstance(v, (str, int, float)):
                        params[k] = str(v)
        else:
            params.update(parse_qsl(text, keep_blank_values=True))
    return {k: v for k, v in params.items() if k.lower() not in DROPPED_KEYS}


def is_station_upload(params: dict[str, str]) -> bool:
    if not any(WEATHER_KEY.match(k.lower()) for k in params):
        return False
    if STATION_ID:
        sent = next((v for k, v in params.items() if k.lower() == "id"), "")
        return sent == STATION_ID
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "MeteoRelay/1.1"
    timeout = 10  # a client announcing more body than it sends must not pin a thread
    store: Store  # set on the class at startup
    sensors = Sensors()

    def log_message(self, fmt: str, *args) -> None:  # quiet: one upload every 5 s
        log.debug("%s %s", self.address_string(), fmt % args)

    def _client_ip(self) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        try:
            ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return None
        if ip.version == 6 and ip.ipv4_mapped:
            return ip.ipv4_mapped
        return ip

    def _client_may_read(self) -> bool:
        ip = self._client_ip()
        if ip is None:
            return False
        networks = READ_NETWORKS + LAN_NETWORKS if READ_LAN else READ_NETWORKS
        return any(ip in net for net in networks)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

    def _handle(self, method: str) -> None:
        path = urlsplit(self.path).path
        if method == "GET" and path in ("/health", "/readings"):
            if not self._client_may_read():
                self._json(403, {"error": "read API is not served to this network"})
                return
            if path == "/health":
                n, last = self.store.count()
                now = time.time()
                channels = self.sensors.fresh(now)
                self._json(
                    200,
                    {"ok": True, "count": n, "last": last, "now": now, "channels": channels},
                )
                return
            self._readings()
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(400, b"bad Content-Length", "text/plain")
            return
        body = self.rfile.read(min(length, MAX_BODY)) if length > 0 else b""
        if path == "/sensors":
            self._sensors(method, body)
            return
        params = parse_upload(self.path, method, body)
        if is_station_upload(params):
            now = time.time()
            # The console's own values win if a firmware ever sends its channels.
            self.store.add(now, {**self.sensors.params(now), **params})
        self._send(200, b"success", "text/plain")

    def _sensors(self, method: str, body: bytes) -> None:
        ip = self._client_ip()
        if ip is None or not ip.is_loopback:
            self._json(403, {"error": "sensor frames are accepted from localhost only"})
            return
        if method != "POST":
            self._json(405, {"error": "POST rtl_433 JSON lines"})
            return
        accepted = 0
        for line in body.splitlines():
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if isinstance(frame, dict) and self.sensors.add(time.time(), frame):
                accepted += 1
        self._json(200, {"accepted": accepted})

    def _readings(self) -> None:
        query = dict(parse_qsl(urlsplit(self.path).query))
        try:
            after_id = int(query["after_id"]) if "after_id" in query else None
            since = float(query.get("since", "0"))
            limit = max(1, min(int(query.get("limit", "2000")), MAX_LIMIT))
            step = max(0, int(query.get("step", "0")))
        except ValueError:
            self._json(400, {"error": "after_id, since, limit and step must be numbers"})
            return
        readings, more = self.store.page(after_id, since, limit, step)
        self._json(200, {"readings": readings, "more": more, "now": time.time()})

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")


class DualStackServer(ThreadingHTTPServer):
    daemon_threads = True
    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class IPv4Server(ThreadingHTTPServer):
    daemon_threads = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    Handler.store = Store(DB_PATH)
    try:
        server: ThreadingHTTPServer = DualStackServer(("::", PORT), Handler)
    except OSError:  # IPv6 disabled on this host
        server = IPv4Server(("0.0.0.0", PORT), Handler)
    log.info(
        "listening on port %d, db %s, LAN reads %s, station ID filter %s",
        PORT, DB_PATH, "on" if READ_LAN else "off", STATION_ID or "off",
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
