import io
import ipaddress
import json
import socket
import ssl
import struct
import threading
import unittest
import urllib.error
from unittest import mock

import app
import sources
from app_test import OWNER, Base

PUBLIC = "93.184.216.34"


def addresses(ip):
    """getaddrinfo that resolves every name to ip; an address stays itself."""
    def resolve(host, port, *args, **kwargs):
        try:
            found = str(ipaddress.ip_address(host))
        except ValueError:
            found = ip
        family = socket.AF_INET6 if ":" in found else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (found, port))]
    return resolve


class FakeHomeAssistant:
    def __init__(self):
        self.state = {"state": "12345.6", "attributes": {"unit_of_measurement": "km"}, "last_updated": "2026-11-29T10:00:00.123+00:00"}
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append((req.full_url, req.get_header("Authorization")))
        if getattr(self, "forbidden", None) is not None:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(self.forbidden))
        if req.get_header("Authorization") != "Bearer ha-token":
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        if not req.full_url.endswith("/api/states/sensor.model_y_odometer"):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(self.state).encode())


class FakeBroker(threading.Thread):
    """One MQTT 3.1.1 session on 127.0.0.1: CONNECT with a login, SUBSCRIBE,
    the retained message of the topic, if any."""

    def __init__(self, retained):
        super().__init__(daemon=True)
        self.retained = retained
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.port = self.server.getsockname()[1]
        self.login = None
        self.disconnected = False

    def run(self):
        with self.server:
            conn, _ = self.server.accept()
        with conn:
            head, body = sources.read_packet(conn)
            assert head == 0x10 and body[2:6] == b"MQTT" and body[6] == 4
            flags, rest = body[7], body[10:]
            fields = []
            while rest:
                length = struct.unpack("!H", rest[:2])[0]
                fields.append(rest[2:2 + length].decode())
                rest = rest[2 + length:]
            self.login = (fields[1] if flags & 0x80 else "", fields[2] if flags & 0x40 else "")
            if self.login != ("car", "pass"):
                conn.sendall(b"\x20\x02\x00\x05")
                return
            conn.sendall(b"\x20\x02\x00\x00")
            head, body = sources.read_packet(conn)
            assert head == 0x82
            topic = body[4:4 + struct.unpack("!H", body[2:4])[0]].decode()
            conn.sendall(b"\x90\x03" + body[:2] + b"\x00")
            if topic in self.retained:
                name = topic.encode()
                conn.sendall(sources.packet(0x31, struct.pack("!H", len(name)) + name + self.retained[topic]))
            try:
                head, _ = sources.read_packet(conn)
                self.disconnected = head == 0xE0
            except sources.SourceError:
                pass


class SourcesTest(Base):
    def setUp(self):
        super().setUp()
        self.ha = FakeHomeAssistant()
        for target, fake in (("urllib.request.urlopen", self.ha), ("socket.getaddrinfo", addresses(PUBLIC))):
            patcher = mock.patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def secret(self, car):
        return self.table.get_item(Key={"pk": "USER#" + OWNER, "sk": "SOURCE#" + car["id"]}).get("Item")

    def test_home_assistant(self):
        car = self.car()
        body = {"kind": "ha", "url": "https://ha.example.com/", "entity": "sensor.model_y_odometer", "token": "ha-token"}
        status, saved = self.call("PUT", f"/api/cars/{car['id']}/source", body)
        self.assertEqual(saved["source"], {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.model_y_odometer", "unit": "auto", "secret_set": True})
        # The token stays in the table, apart from the car.
        self.assertEqual(self.secret(car)["token"], "ha-token")
        self.assertNotIn("ha-token", json.dumps(self.call("GET", f"/api/cars/{car['id']}")[1]))
        status, reading = self.call("GET", f"/api/cars/{car['id']}/odometer")
        self.assertEqual((status, reading), (200, {"km": 12346, "at": "2026-11-29T10:00:00Z", "cached": False, "source": "ha"}))
        # Miles, from the entity or the settings.
        self.ha.state["attributes"]["unit_of_measurement"] = "mi"
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}/odometer")[1]["km"], 19868)
        # Saved again without a token: the stored one stays.
        self.call("PUT", f"/api/cars/{car['id']}/source", {**body, "token": "", "unit": "km"})
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}/odometer")[1]["km"], 12346)
        self.ha.state["state"] = "unavailable"
        status, error = self.call("GET", f"/api/cars/{car['id']}/odometer")
        self.assertEqual((status, error["code"], error["detail"]), (502, "source_failed", "no value"))
        self.call("PUT", f"/api/cars/{car['id']}/source", {**body, "token": "wrong"})
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}/odometer")[1]["detail"], "token refused")

    def test_home_assistant_forbidden(self):
        car = self.car()
        self.call("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.model_y_odometer", "token": "ha-token"})
        # Home Assistant's own ban (ip_bans.yaml), or a Cloudflare in front of it.
        for body, detail in ((b"403: Forbidden", "address banned"),
                             (b"<!DOCTYPE html><title>Attention Required! | Cloudflare</title>", "blocked by Cloudflare")):
            self.ha.forbidden = body
            status, error = self.call("GET", f"/api/cars/{car['id']}/odometer")
            self.assertEqual((status, error["detail"]), (502, detail))

    def test_log_names_a_known_reason_only(self):
        car = self.car()
        self.call("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.model_y_odometer", "token": "wrong"})
        with self.assertLogs(level="WARNING") as logged:
            self.call("GET", f"/api/cars/{car['id']}/odometer")
        self.assertTrue(logged.output[0].endswith(f"odometer of {car['id']} from ha: token refused"), logged.output)
        self.assertNotIn("wrong", "".join(logged.output))
        self.assertEqual(sources.REASONS.get("answered 500", "other"), "other")

    def test_home_assistant_fields(self):
        car = self.car()
        body = {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.odometer", "token": "t"}
        for change, field in (({"url": "ftp://ha.example.com"}, "url"), ({"url": "https://user:pw@ha.example.com"}, "url"),
                              ({"entity": "odometer"}, "entity"), ({"token": ""}, "token"), ({"unit": "furlong"}, "unit"),
                              ({"kind": "pigeon"}, "kind")):
            status, error = self.call("PUT", f"/api/cars/{car['id']}/source", {**body, **change})
            self.assertEqual((status, error["detail"]), (400, field), change)

    def test_private_addresses_are_refused(self):
        car = self.car()
        self.call("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha", "url": "http://ha.example.com:8123", "entity": "sensor.odometer", "token": "t"})
        for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"):
            with mock.patch("socket.getaddrinfo", addresses(ip)):
                status, error = self.call("GET", f"/api/cars/{car['id']}/odometer")
            self.assertEqual((status, error["detail"]), (502, "address not public"), ip)
        self.assertEqual(self.ha.calls, [])

    def mqtt_car(self, retained, **fields):
        broker = FakeBroker(retained)
        broker.start()
        car = self.car()
        body = {"kind": "mqtt", "url": f"mqtt://broker.example.com:{broker.port}", "topic": "cars/model-y/odometer",
                "username": "car", "password": "pass", **fields}
        status, saved = self.call("PUT", f"/api/cars/{car['id']}/source", body)
        self.assertEqual(status, 200, saved)
        return car, broker

    def read(self, car):
        # The broker of the test listens on 127.0.0.1, which a source may not name.
        with mock.patch("sources.public_addresses", lambda host, port: ["127.0.0.1"]):
            return self.call("GET", f"/api/cars/{car['id']}/odometer")

    def test_mqtt(self):
        car, broker = self.mqtt_car({"cars/model-y/odometer": b"12345.6"})
        self.assertNotIn("password", json.dumps(self.call("GET", f"/api/cars/{car['id']}")[1]))
        status, reading = self.read(car)
        broker.join(5)
        self.assertEqual((status, reading["km"], reading["source"]), (200, 12346, "mqtt"))
        self.assertEqual(broker.login, ("car", "pass"))
        self.assertTrue(broker.disconnected)

    def test_mqtt_tries_every_address(self):
        car, broker = self.mqtt_car({"cars/model-y/odometer": b"100"})
        # The first address takes no connection: nothing listens there.
        with mock.patch("sources.public_addresses", lambda host, port: ["127.0.0.2", "127.0.0.1"]), mock.patch("sources.TIMEOUT", 1):
            status, reading = self.call("GET", f"/api/cars/{car['id']}/odometer")
        broker.join(5)
        self.assertEqual((status, reading.get("km")), (200, 100))

    def test_mqtt_untrusted_certificate(self):
        car, broker = self.mqtt_car({}, url="mqtts://broker.example.com:8883")

        class Refusing:
            def wrap_socket(self, sock, server_hostname=None):
                raise ssl.SSLCertVerificationError("certificate verify failed")

        with mock.patch("sources.tls_context", Refusing), mock.patch("sources.connect_any", lambda addresses, port: socket.socket()):
            status, error = self.call("GET", f"/api/cars/{car['id']}/odometer")
        self.assertEqual((status, error["detail"]), (502, "certificate not trusted"))

    def test_mqtt_tls_is_1_2_at_least(self):
        context = sources.tls_context()
        self.assertEqual((context.minimum_version, context.verify_mode, context.check_hostname), (ssl.TLSVersion.TLSv1_2, ssl.CERT_REQUIRED, True))

    def test_mqtt_json_in_miles(self):
        car, broker = self.mqtt_car({"cars/model-y/odometer": json.dumps({"vehicle": {"odometer": 12345.6}}).encode()},
                                    json_key="vehicle.odometer", unit="mi")
        self.assertEqual(self.read(car)[1]["km"], 19868)

    def test_mqtt_without_retained_message(self):
        car, broker = self.mqtt_car({})
        with mock.patch("sources.TIMEOUT", 0.5):
            status, error = self.read(car)
        self.assertEqual((status, error["detail"]), (502, "no retained message"))

    def test_mqtt_login_refused(self):
        car, broker = self.mqtt_car({}, password="nope")
        self.assertEqual(self.read(car)[1]["detail"], "login refused")

    def test_mqtt_fields(self):
        car = self.car()
        body = {"kind": "mqtt", "url": "mqtts://broker.example.com", "topic": "cars/odometer"}
        self.assertEqual(self.call("PUT", f"/api/cars/{car['id']}/source", {**body, "topic": "cars/#"})[1]["detail"], "topic")
        self.assertEqual(self.call("PUT", f"/api/cars/{car['id']}/source", {**body, "url": "https://broker.example.com"})[1]["detail"], "url")
        status, saved = self.call("PUT", f"/api/cars/{car['id']}/source", body)
        self.assertEqual((status, saved["source"]["secret_set"]), (200, False))
        self.assertIsNone(self.secret(car))

    def anonymous(self, path, headers=None):
        event = {"rawPath": path, "requestContext": {"http": {"method": "GET", "sourceIp": "130.176.0.1"}},
                 "headers": headers or {}, "queryStringParameters": {}, "body": None}
        result = app.handler(event, None)
        return result["statusCode"], json.loads(result["body"])

    def test_no_source(self):
        car = self.car()
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}/odometer")[1]["code"], "no_source")
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}/source")[1], {"source": None})
        # The odometer is read, never written.
        self.assertEqual(self.call("PUT", f"/api/cars/{car['id']}/odometer", {"kind": "ha"})[0], 404)

    def test_who_may_ask(self):
        friend = "friend@example.com"
        self.fakes["cognito-idp"].add(friend)
        car = self.car()
        self.call("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.model_y_odometer", "token": "ha-token"})
        as_friend = lambda method, path, body=None: self.call(method, path, body, {"owner": OWNER}, email=friend)  # noqa: E731
        # The odometer for whoever may add events; the source for the owner.
        self.call("POST", "/api/grants", {"car": car["id"], "email": friend, "role": "read"})
        self.assertEqual(as_friend("GET", f"/api/cars/{car['id']}/odometer")[0], 403)
        self.call("POST", "/api/grants", {"car": car["id"], "email": friend, "role": "write"})
        self.assertEqual(as_friend("GET", f"/api/cars/{car['id']}/odometer")[1]["km"], 12346)
        self.assertEqual(as_friend("GET", f"/api/cars/{car['id']}/source")[0], 403)
        self.assertEqual(as_friend("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha"})[0], 403)
        # Neither an API key nor a share link reaches the odometer or the source.
        _, key = self.call("POST", "/api/keys", {"name": "HA", "scope": "write"})
        _, share = self.call("POST", "/api/shares", {"name": "Друг", "car": car["id"], "days": 7})
        for rest in ("odometer", "source"):
            self.assertEqual(self.anonymous(f"/api/v1/cars/{car['id']}/{rest}", {"X-Api-Key": key["key"]})[0], 404)
            self.assertEqual(self.anonymous(f"/api/share/{share['token']}/cars/{car['id']}/{rest}")[0], 404)

    def test_deleted_car_takes_its_secret(self):
        car = self.car()
        self.call("PUT", f"/api/cars/{car['id']}/source", {"kind": "ha", "url": "https://ha.example.com", "entity": "sensor.odometer", "token": "t"})
        self.call("DELETE", f"/api/cars/{car['id']}")
        self.assertIsNone(self.secret(car))


if __name__ == "__main__":
    unittest.main()
