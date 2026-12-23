import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import psycopg

import app as backend


def fake_conn(fetchone=None, fetchall=None):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = fetchone
    cursor.fetchall.return_value = fetchall if fetchall is not None else []
    conn.execute.return_value = cursor
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    return conn


class CalculatorLogicTests(unittest.TestCase):
    def test_operations(self):
        self.assertEqual(backend.compute(2, "+", 3), 5)
        self.assertEqual(backend.compute(7, "-", 4), 3)
        self.assertEqual(backend.compute(6, "*", 5), 30)
        self.assertEqual(backend.compute(12, "/", 4), 3)

    def test_divide_by_zero(self):
        with self.assertRaises(ValueError):
            backend.compute(5, "/", 0)

    def test_bad_operator(self):
        with self.assertRaises(ValueError):
            backend.compute(5, "%", 2)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)

    def test_health_ok(self):
        with patch.object(backend, "get_conn") as mock_conn:
            res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok"})
        mock_conn.assert_not_called()

    def test_ready_ok(self):
        with patch.object(backend, "get_conn", return_value=fake_conn()):
            res = self.client.get("/ready")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok", "database": "connected"})

    def test_ready_unavailable(self):
        with patch.object(backend, "get_conn", side_effect=RuntimeError("no db")):
            res = self.client.get("/ready")
        self.assertEqual(res.status_code, 503)

    def test_calculate_success(self):
        row = {
            "id": 1,
            "a": 12.0,
            "op": "/",
            "b": 4.0,
            "result": 3.0,
            "created_at": "2026-12-23T00:00:00+00:00",
        }
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=row)):
            res = self.client.post("/api/calculate", json={"a": 12, "op": "/", "b": 4})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["result"], 3.0)

    def test_calculate_divide_by_zero(self):
        res = self.client.post("/api/calculate", json={"a": 5, "op": "/", "b": 0})
        self.assertEqual(res.status_code, 400)

    def test_calculate_invalid_op(self):
        res = self.client.post("/api/calculate", json={"a": 5, "op": "%", "b": 2})
        self.assertEqual(res.status_code, 422)

    def test_history_list(self):
        rows = [
            {
                "id": 1,
                "a": 2.0,
                "op": "+",
                "b": 3.0,
                "result": 5.0,
                "created_at": "2026-12-23T00:00:00+00:00",
            }
        ]
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchall=rows)):
            res = self.client.get("/api/history")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.json()), 1)

    def test_delete_found_and_missing(self):
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone={"id": 1})):
            res = self.client.delete("/api/history/1")
        self.assertEqual(res.status_code, 200)
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=None)):
            res = self.client.delete("/api/history/999")
        self.assertEqual(res.status_code, 404)

    def test_cors_header_allowed_origin(self):
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchall=[])):
            res = self.client.get(
                "/api/history", headers={"Origin": "http://localhost:3000"}
            )
        self.assertEqual(
            res.headers.get("access-control-allow-origin"), "http://localhost:3000"
        )

    def test_cors_preflight_allows_authorization(self):
        res = self.client.options(
            "/api/auth/me",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(
            "Authorization", res.headers.get("access-control-allow-headers", "")
        )


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)
        self.env = patch.dict(os.environ, {"JWT_SECRET": "test-secret-for-unit-tests-only-32b+"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_register_success_hides_password(self):
        with patch.object(
            backend, "get_conn", return_value=fake_conn(fetchone={"id": 1, "email": "a@b.com"})
        ):
            res = self.client.post(
                "/api/auth/register", json={"email": "A@B.com", "password": "secret"}
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json(), {"id": 1, "email": "a@b.com"})
        self.assertNotIn("password", res.json())
        self.assertNotIn("password_hash", res.json())

    def test_register_invalid_email_and_duplicate(self):
        bad = self.client.post(
            "/api/auth/register", json={"email": "not-an-email", "password": "secret"}
        )
        self.assertEqual(bad.status_code, 400)

        conn = MagicMock()
        conn.execute.side_effect = psycopg.errors.UniqueViolation("dup")
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            dup = self.client.post(
                "/api/auth/register", json={"email": "a@b.com", "password": "secret"}
            )
        self.assertEqual(dup.status_code, 409)

    def test_login_and_me_flow(self):
        hashed = backend.password_hash.hash("secret")
        user_row = {"id": 7, "email": "a@b.com", "password_hash": hashed}
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=user_row)):
            ok = self.client.post(
                "/api/auth/login", json={"email": "a@b.com", "password": "secret"}
            )
            bad = self.client.post(
                "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
            )
        self.assertEqual(ok.status_code, 200)
        token = ok.json()["access_token"]
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(bad.json()["detail"], "Invalid email or password")

        me_ok = self.client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(me_ok.status_code, 200)
        self.assertEqual(me_ok.json(), {"id": 7, "email": "a@b.com"})

    def test_me_rejects_missing_or_tampered_token(self):
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get(
                "/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
            ).status_code,
            401,
        )


if __name__ == "__main__":
    unittest.main()
