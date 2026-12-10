from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from portal_auth import PortalAuth, password_hash
from server import make_server


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db_path = Path(directory) / "test.sqlite3"
        self.server = self.start_server()

    def start_server(self, portal=None):
        server = self.enterContext(make_server(0, self.db_path, portal=portal))
        server.RequestHandlerClass.log_message = lambda *_: None
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def request(self, path, sample=None, method="POST", headers=None, redirect_to=None):
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)) as connection:
            if sample is None:
                connection.request("GET", path, headers=headers or {})
            else:
                connection.request(
                    method, path, json.dumps(sample), {"Content-Type": "application/json", **(headers or {})}
                )
            response = connection.getresponse()
            if redirect_to is not None:
                self.assertEqual(response.getheader("Location"), redirect_to)
            body = response.read()
            if response.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return response.status, body

    def sample(self, status="aman", second=0, device_id="esp32-01"):
        return {
            "device_id": device_id,
            "sampled_at": f"2026-12-07T09:00:{second:02d}+07:00",
            "simulation": True,
            "status": status,
            "sensors": {"soil_adc": 2500, "rain_adc": 3900, "gyro_dps": {"x": 0, "y": -1.2, "z": 0.5}},
        }

    def post(self, sample):
        return self.request("/api/telemetry", sample)

    def test_threshold_update_waits_for_device_confirmation(self):
        self.server.threshold_token = b"test-token"
        path = "/api/staff/thresholds"
        headers = {"Authorization": "Bearer test-token"}
        updated = {"warning_tenths": 25, "danger_tenths": 95}
        self.assertEqual(self.request(path, updated, "PUT")[0], 403)
        self.assertEqual(self.request(path, {**updated, "warning_tenths": 100}, "PUT", headers)[0], 400)
        code, state = self.request(path, updated, "PUT", headers)
        self.assertEqual(code, 200)
        desired = {**updated, "revision": 1}
        self.assertEqual(state["desired"], desired)
        self.assertIsNone(state["applied"])
        self.assertEqual(self.request(path, updated, "PUT", headers)[1]["desired"], desired)
        sample = self.sample(device_id="maket-wifi")
        sample["thresholds"] = {"warning_tenths": 20, "danger_tenths": 100, "revision": 0}
        self.assertEqual(self.post(sample)[1]["thresholds_desired"], desired)
        applied = {**self.sample(second=1, device_id="maket-wifi"), "thresholds": desired}
        self.assertNotIn("thresholds_desired", self.post(applied)[1])
        self.assertEqual(self.request(path)[1]["applied"], desired)

    def test_public_resident_dashboard_and_technician_login(self):
        origin = "https://iot-longsor.example"
        account_file = self.db_path.with_name("accounts.json")
        credentials = {}
        for role in ("warga", "teknisi"):
            salt = role.encode().ljust(16, b"0")
            credentials[role] = {"role": role, "salt": salt.hex(),
                                 "digest": password_hash(role + "-secret", salt).hex()}
        account_file.write_text(json.dumps(credentials))
        key = b"test-telemetry-key"
        app_dir = self.db_path.parent
        (app_dir / "index.html").write_text("<html><head></head><body>Dasbor teknisi</body></html>")
        self.server = self.start_server(PortalAuth(account_file, origin, app_dir, key))

        self.assertEqual(self.request("/admin")[0], 404)
        self.assertEqual(self.request("/api/staff/status")[0], 401)
        self.assertEqual(self.request("/api/resident/alerts")[0], 200)
        self.assertEqual(self.request("/", redirect_to="/page/warga")[0], 303)
        code, resident = self.request("/page/warga")
        self.assertEqual(code, 200)
        self.assertIn(b'href="/login">Masuk teknisi', resident)
        self.assertNotIn(b'aria-label="Tampilan pengguna"', resident)
        self.assertEqual(self.request("/portal-motion.css")[0], 200)
        self.assertEqual(self.request("/page", redirect_to="/login")[0], 303)
        self.assertEqual(self.request("/page/pengaturan", redirect_to="/login")[0], 303)
        self.assertEqual(self.request("/staff-responsive.css")[0], 200)
        self.assertEqual(self.request("/thresholds-link.js")[0], 200)
        self.assertEqual(self.post(self.sample())[0], 403)
        self.assertEqual(self.request("/login", {"username": "warga", "password": "warga-secret"},
                                      headers={"Origin": origin})[0], 401)

        def login(role):
            with closing(HTTPConnection("127.0.0.1", self.server.server_port)) as connection:
                connection.request("POST", "/login", json.dumps({"username": role, "password": role + "-secret"}),
                                   {"Content-Type": "application/json", "Origin": origin})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                cookie = response.getheader("Set-Cookie")
                self.assertIn("Secure; HttpOnly; SameSite=Lax", cookie)
                return {"Cookie": cookie.split(";", 1)[0], "Origin": origin}

        technician = login("teknisi")
        self.assertEqual(self.request("/", headers=technician, redirect_to="/page/warga")[0], 303)
        self.assertEqual(self.request("/login", headers=technician, redirect_to="/page")[0], 303)
        _, preview = self.request("/page/warga", headers=technician)
        self.assertIn(b'aria-label="Tampilan pengguna"', preview)
        self.assertIn(b'href="/page/warga" aria-current="page">Warga', preview)
        self.assertIn(b'href="/page">Teknisi', preview)
        self.assertNotIn(b'href="/login">Masuk teknisi', preview)
        code, settings = self.request("/page/pengaturan", headers=technician)
        self.assertEqual(code, 200)
        self.assertIn(b'data-auth="session"', settings)
        self.assertIn(b'href="/page/pengaturan" aria-current="page"', settings)
        self.assertIn(b'href="/page/warga">Warga', settings)
        self.assertIn(b'src="/thresholds-link.js"', settings)
        self.assertIn(b'href="/staff-responsive.css"', self.request("/page", headers=technician)[1])
        self.assertEqual(self.request("/staff-responsive.css", headers=technician)[0], 200)
        self.assertEqual(self.request("/admin", headers=technician)[0], 404)
        self.assertEqual(self.request("/api/staff/status", headers=technician)[0], 200)
        values = {"warning_tenths": 20, "danger_tenths": 100}
        self.assertEqual(self.request("/api/staff/thresholds", values, "PUT", {"Origin": origin})[0], 401)
        self.assertEqual(self.request("/api/staff/thresholds", values, "PUT",
                                      {**technician, "Origin": "https://example.net"})[0], 403)
        self.assertEqual(self.request("/api/staff/thresholds", values, "PUT", technician)[0], 200)

        for device_id in ("esp32-demo", "maket-wifi"):
            self.assertEqual(self.request("/api/telemetry", self.sample("bahaya", device_id=device_id),
                                          headers={"X-Maket-Telemetry": key.decode()})[0], 201)
        _, alerts = self.request("/api/resident/alerts")
        self.assertEqual([alert["device_id"] for alert in alerts["alerts"]], ["maket-wifi"])
        device = self.request("/api/resident/status")[1]["device"]
        self.assertEqual(device["status"], "bahaya")
        self.assertFalse(device["online"])
        self.assertNotIn("sensors", device)
        self.assertEqual(self.request("/logout", {}, "POST", technician, redirect_to="/page/warga")[0], 303)
        self.assertEqual(self.request("/api/staff/status", headers=technician)[0], 401)

    def test_status_and_alert_polling(self):
        self.assertEqual(self.request("/api/staff/status"), (200, {"simulation": True, "devices": []}))
        for second, status in enumerate(("aman", "waspada", "bahaya", "bahaya", "waspada", "bahaya")):
            with self.subTest(second=second, status=status):
                code, response = self.post(self.sample(status, second))
                self.assertEqual(code, 201)
                self.assertEqual(response["alert_created"], second in (2, 5))
        _, staff = self.request("/api/staff/status")
        self.assertEqual(staff["devices"][0]["sampled_at"], "2026-12-07T02:00:05.000000Z")
        self.assertEqual(staff["devices"][0]["sensors"]["soil_adc"], 2500)
        _, alerts = self.request("/api/resident/alerts?after=0")
        first_id, last_id = [alert["id"] for alert in alerts["alerts"]]
        self.assertLess(first_id, last_id)
        self.assertTrue(all(alert["status"] == "bahaya" for alert in alerts["alerts"]))
        self.assertTrue(all("sensors" not in alert for alert in alerts["alerts"]))
        self.assertEqual(alerts["next_after"], last_id)
        self.assertEqual(self.request(f"/api/resident/alerts?after={first_id}")[1]["alerts"][0]["id"], last_id)
        self.assertEqual(self.request(f"/api/resident/alerts?after={last_id}")[1]["alerts"], [])

    def test_resident_history_pages_and_filters_by_observed_signals(self):
        for second in range(13):
            sample = self.sample("bahaya" if second % 2 else "waspada", second, "maket-wifi")
            sample["thresholds"] = {"revision": 1, "warning_tenths": 20, "danger_tenths": 100}
            if second % 2:
                sample["sensors"]["gyro_dps"]["z"] = 12
            else:
                sample["sensors"]["rain_adc"] = 2000
                sample["sensors"]["soil_condition"] = "basah"
            self.assertEqual(self.post(sample)[0], 201)
        self.assertEqual(self.post(self.sample("bahaya", 13, "esp32-demo"))[0], 201)
        code, first = self.request("/api/resident/history")
        self.assertEqual((code, first["total"], first["pages"], len(first["alerts"])), (200, 13, 3, 5))
        _, second = self.request("/api/resident/history?page=2")
        self.assertGreater(first["alerts"][-1]["id"], second["alerts"][0]["id"])
        _, wet = self.request("/api/resident/history?status=waspada&signal=tanah_basah")
        self.assertEqual(wet["total"], 7)
        self.assertEqual(wet["alerts"][0]["context"]["signals"], ["pelat_basah", "tanah_basah"])
        _, danger = self.request("/api/resident/history?status=bahaya&signal=gerakan_kuat")
        self.assertEqual(danger["total"], 6)
        self.assertEqual(self.request("/api/resident/history?page=0")[0], 400)

    def test_alarm_command_and_end_angle(self):
        origin = "https://iot-longsor.example"
        account = self.db_path.with_name("alarm-accounts.json")
        salt = b"teknisi-alarm-01"
        account.write_text(json.dumps({"teknisi": {"role": "teknisi", "salt": salt.hex(),
                           "digest": password_hash("test-secret", salt).hex()}}))
        self.server = self.start_server(PortalAuth(account, origin, account.parent, b"test-ingest"))
        endpoint = "/api/staff/alarm"
        action = {"action": "senyapkan", "event": 1}
        self.assertEqual(self.request(endpoint, action, "PUT", {"Origin": origin})[0], 401)
        with closing(HTTPConnection("127.0.0.1", self.server.server_port)) as conn:
            conn.request("POST", "/login", json.dumps({"username": "teknisi", "password": "test-secret"}),
                         {"Content-Type": "application/json", "Origin": origin})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            cookie = response.getheader("Set-Cookie").split(";", 1)[0]
        staff = {"Origin": origin, "Cookie": cookie}
        self.assertEqual(self.request(endpoint, action, "PUT", {"Cookie": cookie})[0], 403)
        sample = self.sample("bahaya", device_id="maket-wifi")
        now = datetime.now(timezone.utc) - timedelta(seconds=2)
        sample["sampled_at"] = now.isoformat()
        sample["orientation"] = dict(current=[10, 0], reference=[5, 0], start=[5, 0], end=None,
                                     stable=True, active=True, muted=False, event=1,
                                     revision=0, result=0, accepted=False)
        ingest = {"X-Maket-Telemetry": "test-ingest"}
        self.assertEqual(self.request("/api/telemetry", sample, headers=ingest)[0], 201)
        code, state = self.request(endpoint, action, "PUT", staff)
        self.assertEqual(code, 202)
        revision = state["command"]["revision"]
        sample["sampled_at"] = (now + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.request("/api/telemetry", sample, headers=ingest)[1]["alarm_command"]["revision"], revision)
        sample["sampled_at"] = (now + timedelta(seconds=2)).isoformat()
        sample["orientation"].update(end=[10, 0], muted=True, revision=revision, result=revision, accepted=True)
        reply = self.request("/api/telemetry", sample, headers=ingest)[1]
        self.assertNotIn("alarm_command", reply)
        context = self.request("/api/resident/history")[1]["alerts"][0]["context"]["orientation"]
        self.assertEqual((context["start"], context["end"]), ([5, 0], [10, 0]))
        self.assertEqual(self.request("/api/resident/status")[1]["device"]["status"], "bahaya")

        # Kejadian berikutnya dapat ditutup saat buzzer masih berbunyi.
        sample["orientation"].update(event=2, end=None, active=True, muted=False, stable=False)
        sample["sampled_at"] = (now + timedelta(seconds=3)).isoformat()
        self.assertEqual(self.request("/api/telemetry", sample, headers=ingest)[0], 201)
        code, state = self.request(endpoint, {"action": "selesaikan", "event": 2}, "PUT", staff)
        self.assertEqual(code, 202)
        self.assertEqual(state["command"]["action"], 3)

    def test_first_danger_and_concurrent_duplicate(self):
        self.assertEqual(self.post(self.sample("aman"))[0], 201)
        danger = self.sample("bahaya", device_id="esp32-02")
        with ThreadPoolExecutor(max_workers=4) as executor:
            replies = list(executor.map(self.post, [danger] * 4))
        self.assertEqual(sorted(code for code, _ in replies), [200, 200, 200, 201])
        self.assertEqual(sum(response["alert_created"] for _, response in replies), 1)
        _, alerts = self.request("/api/resident/alerts")
        self.assertEqual([alert["device_id"] for alert in alerts["alerts"]], ["esp32-02"])

    def test_stale_and_conflicting_samples_are_rejected(self):
        self.assertEqual(self.post(self.sample("waspada", 2))[0], 201)
        self.assertEqual(self.post(self.sample("bahaya", 1))[0], 409)
        self.assertEqual(self.post(self.sample("bahaya", 2))[0], 409)
        same_sample = self.sample("waspada", 2)
        same_sample["sampled_at"] = "2026-12-07T02:00:02Z"
        code, response = self.post(same_sample)
        self.assertEqual(code, 200)
        self.assertTrue(response["duplicate"])
        self.assertEqual(self.request("/api/staff/status")[1]["devices"][0]["status"], "waspada")
        self.assertEqual(self.request("/api/resident/alerts")[1]["alerts"], [])

    def test_invalid_inputs_do_not_change_state(self):
        for key, value in [
            ("device_id", "esp32/01"), ("simulation", False), ("simulation", 1), ("status", "Bahaya"),
            ("sampled_at", "2026-12-07T02:00:00"), ("sampled_at", "2026-12-07T02:00:00+07:99"),
        ]:
            with self.subTest(key=key, value=value):
                self.assertEqual(self.post({**self.sample(), key: value})[0], 400)
        sample = self.sample()
        for field, value in [("soil_adc", True), ("rain_adc", 4096), ("gyro_dps", {"x": float("nan"), "y": 0, "z": 0})]:
            with self.subTest(field=field, value=value):
                sensors = {**sample["sensors"], field: value}
                self.assertEqual(self.post({**sample, "sensors": sensors})[0], 400)
        self.assertEqual(self.request("/api/resident/alerts?after=-1")[0], 400)
        self.assertEqual(self.request("/api/staff/status")[1]["devices"], [])

    def test_database_state_survives_server_restart(self):
        self.assertEqual(self.post(self.sample("bahaya"))[0], 201)
        self.server.shutdown()
        self.server.server_close()
        self.server = self.start_server()
        self.assertEqual(self.request("/api/staff/status")[1]["devices"][0]["status"], "bahaya")
        self.assertEqual(self.request("/api/resident/alerts")[1]["next_after"], 1)
        self.assertEqual(self.post(self.sample("bahaya", 1))[1]["alert_created"], False)

    @patch("server.HISTORY_LIMIT", 2)
    def test_history_keeps_recent_unique_samples_per_device(self):
        for second in range(3):
            self.assertEqual(self.post(self.sample(second=second))[0], 201)
        self.assertEqual(self.post(self.sample(second=2))[0], 200)
        self.assertEqual(self.post(self.sample(device_id="esp32-02"))[0], 201)
        path = "/api/staff/history?device_id=esp32-01"
        self.assertEqual(self.request(path)[0], 200)
        self.assertEqual(
            [sample["sampled_at"] for sample in self.request(path)[1]["samples"]],
            ["2026-12-07T02:00:01.000000Z", "2026-12-07T02:00:02.000000Z"],
        )
        self.assertEqual(self.request("/api/staff/history?device_id=esp32-02")[1]["samples"][0]["device_id"], "esp32-02")
        self.assertEqual(self.request("/api/staff/history?device_id=bad/id")[0], 400)
        _, limited = self.request("/api/staff/history?limit=1&device_id=esp32-01")
        self.assertEqual([sample["sampled_at"] for sample in limited["samples"]],
                         ["2026-12-07T02:00:02.000000Z"])
        self.assertEqual(self.request(path + "&limit=0")[0], 400)
        _, latest_history = self.request("/api/staff/history?limit=1")
        self.assertTrue(latest_history["simulation"])
        self.assertEqual(latest_history["next_after"], 0)
        self.assertEqual(latest_history["samples"][0]["sampled_at"], "2026-12-07T02:00:02.000000Z")
        self.assertEqual(self.request("/api/staff/history")[0], 400)

    def test_local_pages_are_served(self):
        for path in ("/", "/warga"):
            with self.subTest(path=path):
                code, body = self.request(path)
                self.assertEqual(code, 200)
                self.assertIn(b"Pemantauan Maket Longsor", body)


if __name__ == "__main__":
    unittest.main()
