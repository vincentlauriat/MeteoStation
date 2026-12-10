"""Relay tests: python3 -m unittest discover -s Relay   (standard library only)"""

import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UPLOAD = (
    "/weatherstation/updateweatherstation.php?ID=Test&PASSWORD=secret&action=updateraww"
    "&baromin=29.61&tempf=62.6&humidity=61&indoortempf=66.2&indoorhumidity=55"
)


def frame(channel=1, temp=20.5, humidity=48, **extra):
    # Field names and types as printed by rtl_433 (bresser_6in1.c).
    return {"time": "2026-12-10 15:00:00", "model": "Bresser-6in1", "id": "3a1b0c22",
            "channel": channel, "battery_ok": 1, "temperature_C": temp,
            "humidity": humidity, "sensor_type": 2, "flags": 0, "mic": "CRC", **extra}


class RelayTest(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.tmp = tempfile.TemporaryDirectory()
        self.start()

    def start(self, **env):
        self.full_env = {**os.environ, "METEORELAY_PORT": str(self.port),
                         "METEORELAY_DB": os.path.join(self.tmp.name, "r.db"),
                         "METEORELAY_READ_LAN": "1", **env}
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "meteorelay.py")],
            env=self.full_env, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                self.get("/health")
                return
            except OSError:
                time.sleep(0.05)
        self.fail("relay did not start")

    def stop(self):
        self.process.terminate()
        self.process.wait()

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def get(self, path, host="127.0.0.1"):
        with urllib.request.urlopen(f"http://{host}:{self.port}{path}", timeout=5) as r:
            body = r.read()
        return json.loads(body) if body.startswith(b"{") else body

    def post(self, *frames, host="127.0.0.1"):
        data = "\n".join(json.dumps(f) for f in frames).encode()
        with urllib.request.urlopen(f"http://{host}:{self.port}/sensors", data, 5) as r:
            return json.loads(r.read())["accepted"]

    def last(self):
        self.assertEqual(self.get(UPLOAD), b"success")
        return self.get("/readings?after_id=0")["readings"][-1]["p"]

    def test_upload_without_sensors_is_unchanged(self):
        p = self.last()
        self.assertEqual(p["tempf"], "62.6")
        self.assertNotIn("PASSWORD", p)
        self.assertFalse([k for k in p if k.startswith("temp") and k != "tempf"])

    def test_channels_are_merged_into_uploads(self):
        self.assertEqual(self.post(frame(1), frame(2, -3.2, 80), frame(3, 18, 55)), 3)
        p = self.last()
        self.assertEqual((p["temp1f"], p["humidity1"]), ("68.90", "48"))
        self.assertEqual((p["temp2f"], p["humidity2"]), ("26.24", "80"))
        self.assertEqual((p["temp3f"], p["humidity3"]), ("64.40", "55"))
        self.assertEqual((p["tempf"], p["humidity"]), ("62.6", "61"))

    def test_sensor_frames_never_create_a_reading(self):
        self.post(frame())
        health = self.get("/health")
        self.assertEqual(health["count"], 0)
        self.assertEqual(health["channels"]["1"]["id"], "3a1b0c22")

    def test_foreign_or_invalid_frames_are_ignored(self):
        no_temp = frame()
        del no_temp["temperature_C"]
        self.assertEqual(self.post(
            frame(sensor_type=1), frame(sensor_type=4), frame(model="Other"), frame(0),
            frame(8), frame(temp="20"), frame(temp=200), frame(humidity=170), no_temp), 0)
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/sensors", b"not json\n[1]\n\n{", method="POST")
        with urllib.request.urlopen(request, timeout=5) as r:
            self.assertEqual(json.loads(r.read()), {"accepted": 0})

    def test_neighbour_on_same_channel_does_not_replace_ours(self):
        self.post(frame(1, 20))
        self.assertEqual(self.post(frame(1, 5, id="ffffffff")), 0)
        self.assertEqual(self.last()["temp1f"], "68.00")

    def test_pinned_sensor_ids(self):
        self.stop()
        self.start(METEORELAY_SENSOR_IDS="3A1B0C22, 00000002")
        self.assertEqual(self.post(frame(1, id="ffffffff")), 0)
        self.assertEqual(self.post(frame(1), frame(2, id="00000002")), 2)

    def test_silent_sensor_is_dropped(self):
        self.stop()
        self.start(METEORELAY_SENSOR_MAX_AGE="1")
        self.post(frame())
        self.assertIn("temp1f", self.last())
        time.sleep(1.2)
        self.assertNotIn("temp1f", self.last())
        self.assertEqual(self.get("/health")["channels"], {})

    def test_sensors_refused_from_the_network(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect(("192.0.2.1", 9))  # no packet sent: only picks the local address
            except OSError:
                self.skipTest("no network")
            lan = s.getsockname()[0]
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(frame(), host=lan)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()
        self.assertEqual(self.get("/health")["channels"], {})

    def test_receiver_forwards_rtl_433_output(self):
        script = f"print('rtl_433 version'); print({json.dumps(json.dumps(frame(5)))})"
        result = subprocess.run(
            [sys.executable, os.path.join(HERE, "meteorelay_rf.py")], timeout=20,
            stderr=subprocess.DEVNULL,
            env={**self.full_env, "METEORELAY_RTL433": shlex.join([sys.executable, "-c", script])})
        self.assertEqual(result.returncode, 1)  # rtl_433 ended: systemd restarts the service
        self.assertIn("5", self.get("/health")["channels"])


if __name__ == "__main__":
    unittest.main()
