import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from urllib.parse import parse_qs, urlsplit

from portal_auth import PortalAuth, SESSION_SECONDS, cookie_header


MAX_BODY_BYTES = 8192
HISTORY_LIMIT = 600
DEVICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
THRESHOLD_PATH = "/api/staff/thresholds"
ALARM_PATH = "/api/staff/alarm"
ALARM_ACTIONS = {"senyapkan": 1, "acuan": 2, "selesaikan": 3}
WIFI_DEVICE_ID = "maket-wifi"
DEFAULT_THRESHOLDS = {"revision": 0, "warning_tenths": 20, "danger_tenths": 100}
RESIDENT_SIGNALS = {"gerakan_kuat", "gerakan", "pelat_basah", "tanah_basah"}
THRESHOLD_FIELDS = {"warning_tenths", "danger_tenths"}
SAMPLE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def validate_thresholds(values):
    warning = values.get("warning_tenths")
    danger = values.get("danger_tenths")
    if type(warning) is not int or type(danger) is not int or not 1 <= warning < danger <= 2500:
        raise ValueError("Ambang harus berurutan dari Waspada ke Bahaya, antara 0,1 dan 250 °/s.")


def validate_sample(sample):
    if not isinstance(sample, dict) or set(sample) - {"thresholds", "orientation"} != {
        "device_id", "sampled_at", "simulation", "status", "sensors"
    }:
        raise ValueError("Kirim device_id, sampled_at, simulation, status, dan sensors.")
    device_id = sample["device_id"]
    if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id):
        raise ValueError("device_id harus berisi 1–64 karakter huruf, angka, _ atau -.")
    if sample["simulation"] is not True:
        raise ValueError("simulation harus bernilai true.")
    if sample["status"] not in ("aman", "waspada", "bahaya"):
        raise ValueError("status harus aman, waspada, atau bahaya.")

    sampled_at = sample["sampled_at"]
    if not isinstance(sampled_at, str) or not SAMPLE_TIME.fullmatch(sampled_at):
        raise ValueError("sampled_at harus berupa waktu ISO 8601 dengan zona waktu.")
    try:
        timestamp = datetime.fromisoformat(sampled_at.replace("Z", "+00:00"))
        sample["sampled_at"] = timestamp.astimezone(timezone.utc).isoformat(
            timespec="microseconds"
        ).replace("+00:00", "Z")
    except (ValueError, OverflowError) as error:
        raise ValueError("sampled_at tidak valid.") from error

    sensors = sample["sensors"]
    if not isinstance(sensors, dict) or set(sensors) - {"soil_condition", "rain_wet_seconds"} != {
        "soil_adc", "rain_adc", "gyro_dps"
    }:
        raise ValueError("sensors harus memuat soil_adc, rain_adc, dan gyro_dps.")
    if "soil_condition" in sensors and sensors["soil_condition"] not in ("kering", "lembap", "basah"):
        raise ValueError("soil_condition harus kering, lembap, atau basah.")
    if "rain_wet_seconds" in sensors and (type(sensors["rain_wet_seconds"]) is not int or not 0 <= sensors["rain_wet_seconds"] <= 120):
        raise ValueError("Durasi pelat harus 0–120 detik.")
    for field in ("soil_adc", "rain_adc"):
        value = sensors[field]
        if type(value) is not int or not 0 <= value <= 4095:
            raise ValueError(f"{field} harus berupa bilangan bulat 0–4095.")
    gyro = sensors["gyro_dps"]
    if not isinstance(gyro, dict) or set(gyro) != {"x", "y", "z"}:
        raise ValueError("gyro_dps harus memuat x, y, dan z.")
    for value in gyro.values():
        if type(value) not in (int, float) or not abs(value) <= sys.float_info.max:
            raise ValueError("Setiap nilai gyro_dps harus berupa bilangan berhingga.")
    if "thresholds" in sample:
        values = sample["thresholds"]
        if (
            device_id != WIFI_DEVICE_ID
            or not isinstance(values, dict)
            or set(values) != THRESHOLD_FIELDS | {"revision"}
            or type(values["revision"]) is not int
            or not 0 <= values["revision"] <= 2147483647
        ):
            raise ValueError("Konfirmasi ambang perangkat tidak valid.")
        validate_thresholds(values)
    if "orientation" in sample:
        orientation = sample["orientation"]
        angles = {"current", "reference", "start", "end"}
        flags = {"stable", "active", "muted", "accepted"}
        integers = {"event", "revision", "result"}
        if (device_id != WIFI_DEVICE_ID or not isinstance(orientation, dict)
                or set(orientation) != angles | flags | integers
                or any(type(orientation[key]) is not bool for key in flags)
                or any(type(orientation[key]) is not int or not 0 <= orientation[key] <= 2**32 - 1
                       for key in integers)
                or any(not valid_tilt(orientation[key]) for key in angles)):
            raise ValueError("Data kemiringan perangkat tidak valid.")
    return sample


def valid_tilt(angle):
    return angle is None or (
        isinstance(angle, list) and len(angle) == 2
        and all(type(value) in (int, float) and -limit <= value <= limit
                for value, limit in zip(angle, (90, 180)))
    )


def alarm_state(db):
    row = db.execute("SELECT payload FROM latest WHERE device_id = ?", (WIFI_DEVICE_ID,)).fetchone()
    sample = json.loads(row[0]) if row else {}
    stamp = sample.get("sampled_at")
    online = bool(stamp and (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() <= 15)
    pending = db.execute("SELECT revision, event, action, expires FROM alarm_command WHERE id = 1").fetchone()
    command = dict(zip(("revision", "event", "action", "expires"), pending)) if pending else None
    return {"online": online, "orientation": sample.get("orientation"), "command": command}


def save_alarm_command(db, values):
    db.execute("BEGIN IMMEDIATE")
    state = alarm_state(db)
    orientation, command = state["orientation"], state["command"]
    now = int(datetime.now(timezone.utc).timestamp())
    action = ALARM_ACTIONS[values["action"]]
    if not state["online"] or not orientation:
        return 409, {"error": "Tunggu ESP32 terhubung."}
    if action != 3 and (not orientation["stable"] or orientation["current"] is None):
        return 409, {"error": "Tunggu ESP32 terhubung dan posisi sensor stabil."}
    if orientation["event"] != values["event"]:
        return 409, {"error": "Kejadian berubah. Periksa kondisi terbaru."}
    if command and command["expires"] > now and command["revision"] > max(orientation["revision"], orientation["result"]):
        return 409, {"error": "Tunggu konfirmasi perintah sebelumnya."}
    active, muted = orientation["active"], orientation["muted"]
    if ((action == 1 and (not active or muted)) or (action == 2 and active and not muted)
            or (action == 3 and not active)):
        return 409, {"error": "Tindakan ini tidak tersedia untuk kondisi sekarang."}
    revision = max(command["revision"] if command else 0, orientation["revision"], orientation["result"]) + 1
    db.execute("INSERT OR REPLACE INTO alarm_command VALUES (1, ?, ?, ?, ?)",
               (revision, orientation["event"], action, now + 30))
    return 202, alarm_state(db)


def desired_thresholds(db):
    row = db.execute(
        "SELECT revision, warning_tenths, danger_tenths FROM gyro_thresholds WHERE id = 1"
    ).fetchone()
    return dict(zip(DEFAULT_THRESHOLDS, row)) if row else DEFAULT_THRESHOLDS


def threshold_status(db):
    desired = desired_thresholds(db)
    row = db.execute("SELECT payload FROM latest WHERE device_id = ?", (WIFI_DEVICE_ID,)).fetchone()
    sample = json.loads(row[0]) if row else {}
    return {
        "desired": desired,
        "applied": sample.get("thresholds"),
        "sampled_at": sample.get("sampled_at"),
    }


def save_thresholds(db, values):
    db.execute("BEGIN IMMEDIATE")
    current = desired_thresholds(db)
    if any(values[name] != current[name] for name in THRESHOLD_FIELDS):
        db.execute(
            "INSERT INTO gyro_thresholds VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "revision = excluded.revision, warning_tenths = excluded.warning_tenths, "
            "danger_tenths = excluded.danger_tenths",
            (current["revision"] + 1, values["warning_tenths"], values["danger_tenths"]),
        )
    return 200, threshold_status(db)


def resident_context(sample):
    sensors = sample["sensors"]
    thresholds = sample.get("thresholds")
    peak = max(map(abs, sensors["gyro_dps"].values()))
    signals = []
    if thresholds and peak >= thresholds["danger_tenths"] / 10:
        signals.append("gerakan_kuat")
    elif thresholds and peak >= thresholds["warning_tenths"] / 10:
        signals.append("gerakan")
    if (sensors["rain_wet_seconds"] >= 120 if "rain_wet_seconds" in sensors else sensors["rain_adc"] < 2924):
        signals.append("pelat_basah")
    if sensors.get("soil_condition") == "basah":
        signals.append("tanah_basah")
    context = {"signals": signals, "soil": sensors.get("soil_condition"),
               "plate_wet": sensors["rain_adc"] < 2924, "gyro_peak": peak}
    if "rain_wet_seconds" in sensors:
        context["rain_wet_seconds"] = sensors["rain_wet_seconds"]
    if orientation := sample.get("orientation"):
        context["orientation"] = {key: orientation[key] for key in ("current", "reference", "start", "end", "active", "muted", "event")}
    return context


def save_sample(db, sample):
    device_id = sample["device_id"]
    sampled_at = sample["sampled_at"]
    db.execute("BEGIN IMMEDIATE")
    previous_row = db.execute(
        "SELECT payload FROM latest WHERE device_id = ?", (device_id,)
    ).fetchone()
    previous = json.loads(previous_row[0]) if previous_row else None
    if previous and sampled_at <= previous["sampled_at"]:
        if sample == previous:
            return 200, {"sample": previous, "duplicate": True, "alert_created": False}
        return 409, {"error": "Waktu sampel harus lebih baru dari status terakhir perangkat."}

    db.execute(
        "INSERT INTO latest (device_id, payload) VALUES (?, ?) "
        "ON CONFLICT(device_id) DO UPDATE SET payload = excluded.payload",
        (device_id, json.dumps(sample)),
    )
    db.execute(
        "INSERT INTO history (device_id, sampled_at, payload) VALUES (?, ?, ?)",
        (device_id, sampled_at, json.dumps(sample)),
    )
    db.execute(
        "DELETE FROM history WHERE device_id = ? AND sampled_at <= ("
        "SELECT sampled_at FROM history WHERE device_id = ? "
        "ORDER BY sampled_at DESC LIMIT 1 OFFSET ?)",
        (device_id, device_id, HISTORY_LIMIT),
    )
    status = sample["status"]
    status_changed = previous is None or previous["status"] != status
    alert_created = status == "bahaya" and status_changed
    if status != "aman" and status_changed:
        db.execute(
            "INSERT INTO alerts (device_id, sampled_at, status, context) VALUES (?, ?, ?, ?)",
            (device_id, sampled_at, status, json.dumps(resident_context(sample))),
        )
    reply = {"sample": sample, "duplicate": False, "alert_created": alert_created}
    orientation = sample.get("orientation")
    if orientation:
        previous_orientation = (previous or {}).get("orientation") or {}
        if orientation["end"] is not None and orientation["event"] == previous_orientation.get("event") \
                and orientation["end"] != previous_orientation.get("end"):
            db.execute(
                "UPDATE alerts SET context = json_set(context, '$.orientation.end', json(?)) "
                "WHERE id = (SELECT id FROM alerts WHERE device_id = ? AND status = 'bahaya' "
                "AND json_extract(context, '$.orientation.event') = ? ORDER BY id DESC LIMIT 1)",
                (json.dumps(orientation["end"]), device_id, orientation["event"]),
            )
        command = alarm_state(db)["command"]
        if (command and command["expires"] > datetime.now(timezone.utc).timestamp()
                and command["event"] == orientation["event"]
                and command["revision"] > max(orientation["revision"], orientation["result"])):
            reply["alarm_command"] = command
    if "thresholds" in sample:
        desired = desired_thresholds(db)
        if desired != sample["thresholds"]:
            reply["thresholds_desired"] = desired
    return 201, reply


class TelemetryHandler(BaseHTTPRequestHandler):
    timeout = 5
    server_version = "Maket"
    sys_version = ""

    def send_body(self, status, body, media_type, headers=()):
        if self.server.portal and media_type == "text/html":
            nonce = secrets.token_urlsafe(18)
            body = re.sub(rb"<script(?=[\s>])", f'<script nonce="{nonce}"'.encode(), body)
            headers = (*headers, ("Content-Security-Policy",
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{nonce}' 'wasm-unsafe-eval'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"))
        self.send_response(status)
        binary = media_type in ("application/wasm", "font/woff2")
        self.send_header("Content-Type", media_type if binary else f"{media_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-store")
        if self.server.portal:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, payload, headers=()):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_body(status, body, "application/json", headers)

    def redirect(self, target, headers=()):
        self.send_body(303, b"", "text/plain", (("Location", target), *headers))

    def portal_role(self):
        digest = self.server.portal.session_digest(self.headers)
        if digest is None:
            return None
        with closing(sqlite3.connect(self.server.db_path)) as db:
            return self.server.portal.session_role(db, digest)

    def require_portal_role(self, role):
        if role == "teknisi":
            return True
        self.send_json(403 if role else 401, {"error": "Akses ditolak." if role else "Silakan masuk."})
        return False

    def check_portal_origin(self):
        if self.headers.get("Origin") == self.server.portal.origin:
            return True
        self.send_json(403, {"error": "Asal permintaan ditolak."})
        return False

    def login(self):
        if not self.check_portal_origin():
            return
        values = self.read_json()
        if values is None:
            return
        if not isinstance(values, dict) or any(
            not isinstance(values.get(key), str) or not 1 <= len(values[key]) <= limit
            for key, limit in (("username", 64), ("password", 256))
        ):
            self.send_json(400, {"error": "Masukkan nama pengguna dan kata sandi."})
            return
        portal = self.server.portal
        client_ip = self.headers.get("X-Maket-Client-IP", self.client_address[0])
        code, role = portal.verify_login(values["username"], values["password"], client_ip)
        if code != 200:
            message = "Terlalu banyak percobaan. Coba lagi setelah satu menit." if code == 429 else "Nama pengguna atau kata sandi salah."
            self.send_json(code, {"error": message})
            return
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            token = portal.start_session(db, role, portal.session_digest(self.headers))
        self.send_json(200, {"next": "/page"},
                       (("Set-Cookie", cookie_header(token, SESSION_SECONDS)),))

    def logout(self):
        if not self.check_portal_origin():
            return
        digest = self.server.portal.session_digest(self.headers)
        if digest:
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                db.execute("DELETE FROM portal_sessions WHERE digest = ?", (digest,))
        self.redirect("/page/warga", (("Set-Cookie", cookie_header()),))

    def with_portal_navigation(self, body, active_path=None):
        if active_path is None:
            navigation = (b'<div class="topbar-right"><nav class="main-nav" aria-label="Navigasi warga">'
                          b'<a href="/login">Masuk teknisi</a></nav></div>')
        else:
            navigation = Path(__file__).with_name("staff-preview-nav.html").read_bytes()
            link = f'href="{active_path}"'.encode()
            navigation = navigation.replace(link, link + b' aria-current="page"', 1)
        body = body.replace(b"<!-- navigasi teknisi -->", navigation, 1)
        return body.replace(b"</head>", b'<link rel="stylesheet" href="/staff-responsive.css">\n'
                            b'<script src="/thresholds-link.js" defer></script>\n</head>', 1)

    def portal_get(self, path):
        if path == "/":
            self.redirect("/page/warga")
            return True
        if path == "/login":
            if self.portal_role() == "teknisi":
                self.redirect("/page")
                return True
            self.send_body(200, Path(__file__).with_name("login.html").read_bytes(), "text/html")
            return True
        if path in ("/warga", "/page/warga"):
            body = Path(__file__).with_name("resident.html").read_bytes()
            active_path = "/page/warga" if self.portal_role() == "teknisi" else None
            body = self.with_portal_navigation(body, active_path)
            self.send_body(200, body, "text/html")
            return True
        if path in ("/api/resident/status", "/api/resident/alerts", "/api/resident/history"):
            return False
        asset = re.fullmatch(r"/(?:styles-[0-9a-f]+\.css|uas-maket-dashboard-[0-9a-f]+(?:\.js|_bg\.wasm))", path)
        staff_page = path in ("/page", "/page/pengaturan") or asset
        api_page = path in (ALARM_PATH, THRESHOLD_PATH, "/api/staff/status", "/api/staff/history")
        if not (staff_page or api_page):
            self.send_json(404, {"error": "Halaman tidak ditemukan."})
            return True
        role = self.portal_role()
        if api_page:
            return not self.require_portal_role(role)
        if role != "teknisi":
            self.redirect("/login")
            return True
        if path == "/page":
            body = (self.server.portal.app_dir / "index.html").read_bytes()
            body = body.replace(b"</head>", b'<link rel="stylesheet" href="/portal.css">\n'
                                b'<link rel="stylesheet" href="/staff-responsive.css">\n'
                                b'<link rel="stylesheet" href="/portal-motion.css">\n</head>', 1)
            self.send_body(200, body, "text/html")
            return True
        if asset:
            filename = self.server.portal.app_dir / path[1:]
            if not filename.is_file():
                self.send_json(404, {"error": "Berkas tidak ditemukan."})
                return True
            media = {".css": "text/css", ".js": "text/javascript", ".wasm": "application/wasm"}
            self.send_body(200, filename.read_bytes(), media[filename.suffix])
            return True
        return False

    def db_response(self, action):
        try:
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                status, payload = action(db)
        except sqlite3.OperationalError:
            self.log_error("SQLite gagal memproses permintaan.")
            status, payload = 503, {"error": "Penyimpanan lokal sedang tidak tersedia."}
        self.send_json(status, payload)

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Gunakan Content-Type application/json."})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(
            r"[0-9]{1,10}", lengths[0]
        ):
            self.send_json(400, {"error": "Kirim Content-Length yang valid."})
            return
        size = int(lengths[0])
        if size > MAX_BODY_BYTES:
            self.send_json(413, {"error": "Isi permintaan maksimum 8192 byte."})
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Isi permintaan tidak lengkap.")
            parsed = json.loads(body.decode("utf-8"))
            if parsed is None:
                raise ValueError("JSON kosong")
            return parsed
        except TimeoutError:
            self.send_json(408, {"error": "Waktu tunggu isi permintaan habis."})
            return
        except (ValueError, RecursionError):
            self.send_json(400, {"error": "Isi permintaan harus berupa JSON UTF-8 yang valid."})
            return

    def do_POST(self):
        portal = self.server.portal
        if portal and self.path == "/login":
            self.login()
            return
        if portal and self.path == "/logout":
            self.logout()
            return
        if self.path != "/api/telemetry":
            self.send_json(404, {"error": "Endpoint tidak ditemukan."})
            return
        if self.server.server_address[0] != "127.0.0.1":
            self.send_json(403, {"error": "Pengiriman telemetri hanya tersedia di API loopback."})
            return
        if portal and not compare_digest(
            self.headers.get("X-Maket-Telemetry", "").encode("utf-8"), portal.ingest_token
        ):
            self.send_json(403, {"error": "Akses telemetri ditolak."})
            return
        parsed = self.read_json()
        if parsed is None:
            return
        try:
            sample = validate_sample(parsed)
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return
        self.db_response(lambda db: save_sample(db, sample))

    def do_PUT(self):
        if self.path == ALARM_PATH:
            if not self.server.portal:
                self.send_json(403, {"error": "Kontrol alarm tersedia untuk sesi teknisi."})
                return
            if not self.require_portal_role(self.portal_role()) or not self.check_portal_origin():
                return
            values = self.read_json()
            if values is None:
                return
            if (not isinstance(values, dict) or set(values) != {"action", "event"}
                    or not isinstance(values["action"], str) or values["action"] not in ALARM_ACTIONS
                    or type(values["event"]) is not int):
                self.send_json(400, {"error": "Perintah alarm tidak valid."})
                return
            self.db_response(lambda db: save_alarm_command(db, values))
            return
        if self.path != THRESHOLD_PATH:
            self.send_json(404, {"error": "Endpoint tidak ditemukan."})
            return
        if self.server.portal:
            if not self.require_portal_role(self.portal_role()) or not self.check_portal_origin():
                return
        else:
            token = self.server.threshold_token
            authorization = self.headers.get("Authorization", "").encode("utf-8")
            if not token or not compare_digest(authorization, b"Bearer " + token):
                self.send_json(403, {"error": "Kode pengaturan tidak valid atau fitur belum diaktifkan."})
                return
        values = self.read_json()
        if values is None:
            return
        try:
            if not isinstance(values, dict) or set(values) != THRESHOLD_FIELDS:
                raise ValueError("Kirim ambang Waspada dan Bahaya.")
            validate_thresholds(values)
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return
        self.db_response(lambda db: save_thresholds(db, values))

    def do_GET(self):
        try:
            target = urlsplit(self.path)
        except ValueError:
            self.send_json(400, {"error": "URL tidak valid."})
            return
        if target.path in ("/portal.css", "/portal-motion.css", "/staff-responsive.css"):
            self.send_body(200, Path(__file__).with_name(target.path[1:]).read_bytes(), "text/css")
            return
        if target.path == "/thresholds-link.js":
            self.send_body(200, Path(__file__).with_name("thresholds-link.js").read_bytes(), "text/javascript")
            return
        if target.path == "/barlow-condensed-bold.woff2":
            self.send_body(200, Path(__file__).with_name("barlow-condensed-bold.woff2").read_bytes(), "font/woff2")
            return
        if self.server.portal and self.portal_get(target.path):
            return
        if target.path in ("/", "/warga"):
            body = Path(__file__).with_name("index.html").read_bytes()
            self.send_body(200, body, "text/html")
        elif target.path == "/api/staff/status":
            self.db_response(self.staff_status)
        elif target.path == ALARM_PATH:
            if self.server.portal:
                self.db_response(lambda db: (200, alarm_state(db)))
            else:
                self.send_json(403, {"error": "Kontrol alarm tersedia untuk sesi teknisi."})
        elif target.path == THRESHOLD_PATH:
            self.db_response(lambda db: (200, threshold_status(db)))
        elif target.path == "/page/pengaturan":
            body = Path(__file__).with_name("thresholds.html").read_bytes()
            if self.server.portal:
                body = body.replace(b'data-auth="token"', b'data-auth="session"')
                body = self.with_portal_navigation(body, "/page/pengaturan")
            self.send_body(200, body, "text/html")
        elif target.path == "/api/staff/history":
            try:
                query = parse_qs(target.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                self.send_json(400, {"error": "Parameter riwayat tidak valid."})
                return
            if query.keys() - {"device_id", "limit"} or any(len(values) != 1 for values in query.values()):
                self.send_json(400, {"error": "Parameter riwayat tidak valid."})
                return
            device_id = query.get("device_id", [None])[0]
            if (device_id is None and "limit" not in query) or (
                device_id is not None and not DEVICE_ID.fullmatch(device_id)
            ):
                self.send_json(400, {"error": "device_id tidak valid."})
                return
            limit = query.get("limit", [str(HISTORY_LIMIT)])[0]
            if not re.fullmatch(r"[1-9][0-9]{0,5}", limit):
                self.send_json(400, {"error": "limit harus bilangan bulat positif."})
                return
            self.db_response(lambda db: self.staff_history(db, device_id, min(int(limit), HISTORY_LIMIT)))
        elif target.path == "/api/resident/status":
            self.db_response(self.resident_status)
        elif target.path == "/api/resident/history":
            query = parse_qs(target.query, keep_blank_values=True)
            if query.keys() - {"page", "period", "status", "signal"} or any(len(v) != 1 for v in query.values()):
                self.send_json(400, {"error": "Parameter riwayat warga tidak valid."})
                return
            page = query.get("page", ["1"])[0]
            period = query.get("period", ["all"])[0]
            status = query.get("status", ["all"])[0]
            signal = query.get("signal", ["all"])[0]
            if (not re.fullmatch(r"[1-9][0-9]{0,5}", page) or period not in ("all", "24h", "7d", "30d")
                    or status not in ("all", "waspada", "bahaya") or signal not in RESIDENT_SIGNALS | {"all"}):
                self.send_json(400, {"error": "Filter riwayat warga tidak valid."})
                return
            self.db_response(lambda db: self.resident_history(db, int(page), period, status, signal))
        elif target.path == "/api/resident/alerts":
            match = re.fullmatch(r"after=([0-9]{1,19})", target.query)
            after = int(match[1]) if match else 0
            if (target.query and not match) or after > 2**63 - 1:
                self.send_json(400, {"error": "after harus berupa ID bulat nonnegatif."})
                return
            live_only = bool(self.server.portal and self.portal_role() != "teknisi")
            self.db_response(lambda db: self.resident_alerts(db, after, live_only))
        else:
            self.send_json(404, {"error": "Endpoint tidak ditemukan."})

    do_HEAD = do_GET

    def staff_status(self, db):
        devices = [json.loads(row[0]) for row in db.execute("SELECT payload FROM latest ORDER BY device_id")]
        devices.sort(key=lambda device: device["sampled_at"], reverse=True)
        return 200, {"simulation": True, "devices": devices}

    def staff_history(self, db, device_id, limit):
        if device_id is None:
            rows = db.execute(
                "SELECT payload FROM history ORDER BY sampled_at DESC, device_id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT payload FROM history WHERE device_id = ? ORDER BY sampled_at DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
        return 200, {
            "simulation": True,
            "samples": [json.loads(row[0]) for row in reversed(rows)],
            "next_after": 0,
        }

    def resident_status(self, db):
        row = db.execute("SELECT payload FROM latest WHERE device_id = ?", (WIFI_DEVICE_ID,)).fetchone()
        sample = json.loads(row[0]) if row else None
        if sample:
            stamp = datetime.fromisoformat(sample["sampled_at"].replace("Z", "+00:00"))
            context = resident_context(sample)
            sample = {key: sample[key] for key in ("device_id", "status", "sampled_at")}
            sample["online"] = (datetime.now(timezone.utc) - stamp).total_seconds() <= 15
            sample["context"] = context
        return 200, {"simulation": True, "device": sample}

    def resident_history(self, db, page, period, status, signal):
        filters, values = ["device_id = ?"], [WIFI_DEVICE_ID]
        if period != "all":
            hours = {"24h": 24, "7d": 168, "30d": 720}[period]
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
            filters.append("sampled_at >= ?")
            values.append(cutoff.isoformat(timespec="microseconds").replace("+00:00", "Z"))
        if status != "all":
            filters.append("status = ?")
            values.append(status)
        if signal != "all":
            filters.append("EXISTS (SELECT 1 FROM json_each(alerts.context, '$.signals') WHERE value = ?)")
            values.append(signal)
        where = " AND ".join(filters)
        db.execute("BEGIN")
        total = db.execute(f"SELECT count(*) FROM alerts WHERE {where}", values).fetchone()[0]
        page_size = 5
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = db.execute(
            f"SELECT id, sampled_at, status, context FROM alerts WHERE {where} "
            "ORDER BY sampled_at DESC, id DESC LIMIT ? OFFSET ?",
            (*values, page_size, (page - 1) * page_size),
        )
        alerts = [{"id": i, "sampled_at": ts, "status": state, "context": json.loads(context)}
                  for i, ts, state, context in rows]
        return 200, {"alerts": alerts, "page": page, "pages": pages, "total": total}

    def resident_alerts(self, db, after, live_only=False):
        where = "WHERE id > ? AND status = 'bahaya'"
        values = (after,)
        if live_only:
            where += " AND device_id = ?"
            values += (WIFI_DEVICE_ID,)
        alerts = [
            {
                "id": alert_id,
                "device_id": device_id,
                "status": "bahaya",
                "sampled_at": sampled_at,
                "simulation": True,
                "message": "Peringatan Bahaya dari maket.",
            }
            for alert_id, device_id, sampled_at in db.execute(
                f"SELECT id, device_id, sampled_at FROM alerts {where} ORDER BY id LIMIT 100", values
            )
        ]
        return 200, {
            "simulation": True,
            "alerts": alerts,
            "next_after": alerts[-1]["id"] if alerts else after,
        }


def make_server(port, db_path, host="127.0.0.1", threshold_token=None, portal=None):
    with closing(sqlite3.connect(db_path)) as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS latest (
                device_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY,
                device_id TEXT NOT NULL,
                sampled_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'bahaya',
                context TEXT NOT NULL DEFAULT 'null'
            );
            CREATE TABLE IF NOT EXISTS history (
                device_id TEXT NOT NULL,
                sampled_at TEXT NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY (device_id, sampled_at)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS gyro_thresholds (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL,
                warning_tenths INTEGER NOT NULL,
                danger_tenths INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alarm_command (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL,
                event INTEGER NOT NULL,
                action INTEGER NOT NULL,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS portal_sessions (
                digest TEXT PRIMARY KEY,
                role TEXT NOT NULL,
                expires INTEGER NOT NULL
            );
            """
        )
        db.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in db.execute("PRAGMA table_info(alerts)")}
        if "status" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN status TEXT NOT NULL DEFAULT 'bahaya'")
        if "context" not in columns:
            db.execute("ALTER TABLE alerts ADD COLUMN context TEXT NOT NULL DEFAULT 'null'")
            rows = db.execute(
                "SELECT alerts.id, history.payload FROM alerts JOIN history "
                "ON history.device_id = alerts.device_id AND history.sampled_at = alerts.sampled_at"
            ).fetchall()
            db.executemany(
                "UPDATE alerts SET context = ? WHERE id = ?",
                ((json.dumps(resident_context(json.loads(payload))), i) for i, payload in rows),
            )
        db.execute("CREATE INDEX IF NOT EXISTS alerts_device_time ON alerts(device_id, sampled_at DESC, id DESC)")
        db.commit()
    server = ThreadingHTTPServer((host, port), TelemetryHandler)
    server.db_path = db_path
    server.threshold_token = threshold_token
    server.portal = portal
    return server


def main():
    parser = argparse.ArgumentParser(description="API simulasi telemetri longsor lokal.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="127.0.0.1", help="Alamat IPv4 listener. Selain loopback, API hanya baca.")
    parser.add_argument("--db", type=Path, default=Path(__file__).with_name("telemetri.sqlite3"))
    parser.add_argument("--threshold-token-file", type=Path)
    parser.add_argument("--portal-accounts", type=Path)
    parser.add_argument("--portal-origin")
    parser.add_argument("--portal-app-dir", type=Path)
    parser.add_argument("--ingest-token-file", type=Path)
    args = parser.parse_args()
    token = args.threshold_token_file.read_bytes().strip() if args.threshold_token_file else None
    portal = None
    if args.portal_accounts:
        if not args.portal_origin or not args.portal_app_dir or not args.ingest_token_file:
            parser.error("Mode portal memerlukan origin, direktori aplikasi, dan kunci telemetri.")
        ingest_token = args.ingest_token_file.read_bytes().strip()
        if len(ingest_token) < 32:
            parser.error("Kunci telemetri terlalu pendek.")
        portal = PortalAuth(args.portal_accounts, args.portal_origin, args.portal_app_dir, ingest_token)
    with make_server(args.port, args.db, args.bind, token, portal) as server:
        print(f"API simulasi berjalan di http://{args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
