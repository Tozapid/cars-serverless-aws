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
        for cars, code in (([{"car": "zzzzzz", "role": "read"}], "car_not_found"), ([{"car": car["id"], "role": "owner"}], "bad_field"),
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


if __name__ == "__main__":
    unittest.main()
