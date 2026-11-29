import json
import unittest

import app
from app_test import OWNER, Base

FRIEND = "friend@example.com"


class PeopleTest(Base):
    def invite(self, **fields):
        return self.call("POST", "/api/admin/users", {"email": FRIEND, **fields}, admin=True)

    def test_invite_with_access_and_no_cars_of_their_own(self):
        car, other = self.car(), self.car(name="Touran")
        status, created = self.invite(own_cars=False, cars=[{"car": car["id"], "role": "write"}, {"car": other["id"], "role": "read"}])
        self.assertEqual(status, 201, created)
        self.assertEqual(created["cars"], [{"car": car["id"], "role": "write"}, {"car": other["id"], "role": "read"}])
        self.assertTrue(created["temporary_password"])
        # The new user opens both cars, as given.
        status, shared = self.call("GET", "/api/shared", email=FRIEND)
        self.assertEqual(sorted((item["id"], item["access"]) for item in shared["items"]), sorted([(car["id"], "write"), (other["id"], "read")]))
        # And may not add a car of their own, through the page or a key.
        self.assertFalse(self.call("GET", "/api/me", email=FRIEND)[1]["own_cars"])
        status, error = self.call("POST", "/api/cars", {"name": "Mine"}, email=FRIEND)
        self.assertEqual((status, error["code"]), (403, "no_own_cars"))
        _, key = self.call("POST", "/api/keys", {"name": "script", "scope": "write"}, email=FRIEND)
        event = {"rawPath": "/api/v1/cars", "requestContext": {"http": {"method": "POST", "sourceIp": "130.176.0.1"}},
                 "headers": {"X-Api-Key": key["key"]}, "queryStringParameters": {}, "body": json.dumps({"name": "Mine"})}
        self.assertEqual(app.handler(event, None)["statusCode"], 403)
        # The list of users says so; the administrator allows it again.
        users = {user["email"]: user for user in self.call("GET", "/api/admin/users", admin=True)[1]["items"]}
        self.assertEqual((users[FRIEND]["own_cars"], users[OWNER]["own_cars"]), (False, True))
        self.assertEqual(self.call("PUT", "/api/admin/users", {"email": FRIEND, "own_cars": True}, admin=True)[0], 200)
        self.assertEqual(self.call("POST", "/api/cars", {"name": "Mine"}, email=FRIEND)[0], 201)

    def test_invite_without_cars_may_add_their_own(self):
        status, created = self.invite()
        self.assertEqual((status, created["cars"]), (201, []))
        self.assertTrue(self.call("GET", "/api/me", email=FRIEND)[1]["own_cars"])
        self.assertEqual(self.call("POST", "/api/cars", {"name": "Mine"}, email=FRIEND)[0], 201)

    def test_invite_checks_the_cars_first(self):
        car = self.car()
        for cars, code in (([{"car": "zzzzzz", "role": "read"}], "car_not_found"), ([{"car": car["id"], "role": "admin"}], "bad_field"),
                           ("all", "bad_field")):
            status, error = self.invite(cars=cars)
            self.assertEqual(error["code"], code, cars)
            # Nobody was made.
            self.assertNotIn(FRIEND, [user["email"] for user in self.call("GET", "/api/admin/users", admin=True)[1]["items"]])
        self.assertEqual(self.invite(own_cars="no")[1]["detail"], "own_cars")

    def test_own_cars_of_yourself_and_of_nobody(self):
        self.assertEqual(self.call("PUT", "/api/admin/users", {"email": OWNER, "own_cars": False}, admin=True)[1]["code"], "not_yourself")
        self.assertEqual(self.call("PUT", "/api/admin/users", {"email": "nobody@example.com", "own_cars": False}, admin=True)[1]["code"], "user_not_found")
        self.assertEqual(self.call("PUT", "/api/admin/users", {"email": FRIEND, "own_cars": "no"}, admin=True)[1]["code"], "bad_flag")
        # Only administrators set it.
        self.invite()
        self.assertEqual(self.call("PUT", "/api/admin/users", {"email": FRIEND, "own_cars": False})[0], 403)

    def test_roles(self):
        self.fakes["cognito-idp"].add(FRIEND)
        car = self.car()
        as_friend = lambda method, path, body=None: self.call(method, path, body, {"owner": OWNER}, email=FRIEND)  # noqa: E731
        source = {"kind": "mqtt", "url": "mqtt://broker.example.com", "topic": "car/odometer"}
        event = {"kind": "expense", "date": "2026-10-01T10:00"}
        cases = {
            # role: (add an event, change the car, set its source, read the source)
            "read": (403, 403, 403, 403),
            "write": (201, 403, 403, 403),
            "owner": (201, 200, 200, 200),
        }
        for role, expected in cases.items():
            self.assertEqual(self.call("POST", "/api/grants", {"car": car["id"], "email": FRIEND, "role": role})[0], 201)
            got = (as_friend("POST", f"/api/cars/{car['id']}/events", event)[0],
                   as_friend("PUT", f"/api/cars/{car['id']}", {"name": "Model X", "unit": "kWh"})[0],
                   as_friend("PUT", f"/api/cars/{car['id']}/source", source)[0],
                   as_friend("GET", f"/api/cars/{car['id']}/source")[0])
            self.assertEqual(got, expected, role)
        # Even an owner by grant neither deletes the car, nor imports into it.
        self.assertEqual(as_friend("DELETE", f"/api/cars/{car['id']}")[0], 403)
        self.assertEqual(as_friend("POST", f"/api/cars/{car['id']}/import/json", {"format": "cars-export-1", "events": []})[0], 403)
        self.assertEqual(self.call("GET", f"/api/cars/{car['id']}")[1]["name"], "Model X")
        # Nor changes its photo: it stays as it was.
        photo = {"path": f"/files/{app.files.user_key(OWNER)}/{'ab' * 16}.jpg", "name": "x.jpg", "type": "image/jpeg", "size": 10}
        self.assertEqual(as_friend("PUT", f"/api/cars/{car['id']}", {"name": "Model X", "unit": "kWh", "photo": photo})[0], 200)
        self.assertNotIn("photo", self.call("GET", f"/api/cars/{car['id']}")[1])
        # The same photo from the owner is taken.
        self.assertEqual(self.call("PUT", f"/api/cars/{car['id']}", {"name": "Model X", "unit": "kWh", "photo": photo})[1]["photo"]["path"], photo["path"])
        self.assertEqual(self.call("POST", "/api/grants", {"car": car["id"], "email": FRIEND, "role": "admin"})[0], 400)


if __name__ == "__main__":
    unittest.main()
