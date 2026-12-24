from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import psycopg

import app as backend
import migrate


def fake_conn(fetchone=None, fetchall=None):
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = fetchone
    cursor.fetchall.return_value = fetchall if fetchall is not None else []
    conn.execute.return_value = cursor
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    return conn


def auth_headers(user_id=1, email="a@b.com"):
    token = backend.create_access_token(user_id, email)
    return {"Authorization": f"Bearer {token}"}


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
        self.env = patch.dict(
            os.environ, {"JWT_SECRET": "test-secret-for-unit-tests-only-32b+"}
        )
        self.env.start()
        backend.app.dependency_overrides[backend.get_current_user] = lambda: {
            "id": 1,
            "email": "a@b.com",
            "role": "user",
        }

    def tearDown(self):
        backend.app.dependency_overrides.clear()
        self.env.stop()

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

    def test_calculate_success_scopes_to_user(self):
        row = {
            "id": 1,
            "a": 12.0,
            "op": "/",
            "b": 4.0,
            "result": 3.0,
            "created_at": "2026-12-23T00:00:00+00:00",
        }
        conn = fake_conn(fetchone=row)
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.post("/api/calculate", json={"a": 12, "op": "/", "b": 4})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["result"], 3.0)
        args = conn.execute.call_args[0][1]
        self.assertEqual(args[0], 1)  # user_id

    def test_calculate_divide_by_zero(self):
        res = self.client.post("/api/calculate", json={"a": 5, "op": "/", "b": 0})
        self.assertEqual(res.status_code, 400)

    def test_calculate_invalid_op(self):
        res = self.client.post("/api/calculate", json={"a": 5, "op": "%", "b": 2})
        self.assertEqual(res.status_code, 422)

    def test_history_list_scopes_to_user(self):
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
        conn = MagicMock()
        cur_count = MagicMock()
        cur_count.fetchone.return_value = {"total": 1}
        cur_rows = MagicMock()
        cur_rows.fetchall.return_value = rows
        conn.execute.side_effect = [cur_count, cur_rows]
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.get("/api/history")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["limit"], 10)
        self.assertEqual(body["offset"], 0)
        self.assertFalse(body["has_more"])
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(conn.execute.call_args_list[0][0][1], (1,))
        self.assertEqual(conn.execute.call_args_list[1][0][1], (1, 10, 0))

    def test_history_pagination_and_operator_filter(self):
        conn = MagicMock()
        cur_count = MagicMock()
        cur_count.fetchone.return_value = {"total": 5}
        cur_rows = MagicMock()
        cur_rows.fetchall.return_value = [
            {
                "id": 3,
                "a": 6.0,
                "op": "/",
                "b": 2.0,
                "result": 3.0,
                "created_at": "2026-12-23T00:00:00+00:00",
            }
        ]
        conn.execute.side_effect = [cur_count, cur_rows]
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.get("/api/history?limit=1&offset=2&op=/")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["has_more"])
        self.assertEqual(conn.execute.call_args_list[0][0][1], (1, "/"))
        self.assertEqual(conn.execute.call_args_list[1][0][1], (1, "/", 1, 2))

        self.assertEqual(self.client.get("/api/history?op=%25").status_code, 422)
        self.assertEqual(self.client.get("/api/history?limit=101").status_code, 422)
        self.assertEqual(self.client.get("/api/history?offset=-1").status_code, 422)

    def test_request_id_generated_and_echoed(self):
        auto = self.client.get("/health")
        self.assertTrue(auto.headers.get("x-request-id"))
        echoed = self.client.get("/health", headers={"X-Request-ID": "trace-123"})
        self.assertEqual(echoed.headers.get("x-request-id"), "trace-123")

    def test_unhandled_exception_returns_safe_500_json(self):
        client = TestClient(backend.app, raise_server_exceptions=False)
        with patch.object(backend, "get_conn", side_effect=ZeroDivisionError("secret internal path")):
            res = client.get("/api/history", headers={"X-Request-ID": "err-42"})
        self.assertEqual(res.status_code, 500)
        self.assertEqual(
            res.json(), {"detail": "Internal server error", "request_id": "err-42"}
        )
        self.assertNotIn("secret internal path", res.text)
        self.assertEqual(res.headers.get("x-request-id"), "err-42")

    def test_delete_found_and_missing_or_unowned(self):
        conn_ok = fake_conn(fetchone={"id": 1})
        with patch.object(backend, "get_conn", return_value=conn_ok):
            res = self.client.delete("/api/history/1")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(conn_ok.execute.call_args[0][1], (1, 1))

        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=None)):
            res = self.client.delete("/api/history/999")
        self.assertEqual(res.status_code, 404)

    def test_calculator_routes_require_auth(self):
        backend.app.dependency_overrides.clear()
        self.assertEqual(self.client.get("/api/history").status_code, 401)
        self.assertEqual(
            self.client.post("/api/calculate", json={"a": 1, "op": "+", "b": 2}).status_code,
            401,
        )
        self.assertEqual(self.client.delete("/api/history/1").status_code, 401)

    def test_cors_header_allowed_origin(self):
        conn = MagicMock()
        cur_count = MagicMock()
        cur_count.fetchone.return_value = {"total": 0}
        cur_rows = MagicMock()
        cur_rows.fetchall.return_value = []
        conn.execute.side_effect = [cur_count, cur_rows]
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.get(
                "/api/history", headers={"Origin": "http://localhost:3000"}
            )
        self.assertEqual(
            res.headers.get("access-control-allow-origin"), "http://localhost:3000"
        )

    def test_cors_preflight_allows_patch_and_authorization(self):
        res = self.client.options(
            "/api/admin/users/2/role",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("PATCH", res.headers.get("access-control-allow-methods", ""))
        self.assertIn(
            "Authorization", res.headers.get("access-control-allow-headers", "")
        )


class AuthTests(unittest.TestCase):
    def setUp(self):
        backend._auth_hits.clear()
        self.client = TestClient(backend.app)
        self.env = patch.dict(
            os.environ, {"JWT_SECRET": "test-secret-for-unit-tests-only-32b+"}
        )
        self.env.start()

    def tearDown(self):
        backend._auth_hits.clear()
        backend.app.dependency_overrides.clear()
        self.env.stop()

    def test_register_success_hides_password(self):
        with patch.object(
            backend,
            "get_conn",
            return_value=fake_conn(fetchone={"id": 1, "email": "a@b.com", "role": "user"}),
        ):
            res = self.client.post(
                "/api/auth/register", json={"email": "A@B.com", "password": "secret"}
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json(), {"id": 1, "email": "a@b.com", "role": "user"})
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

    def test_login_sets_httponly_cookies_and_logout_clears_them(self):
        hashed = backend.password_hash.hash("secret")
        login_row = {"id": 7, "email": "a@b.com", "role": "user", "password_hash": hashed}
        conn = fake_conn(fetchone=login_row)
        with patch.object(backend, "get_conn", return_value=conn):
            ok = self.client.post(
                "/api/auth/login", json={"email": "a@b.com", "password": "secret"}
            )
            bad = self.client.post(
                "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
            )
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("access_token", ok.json())
        self.assertEqual(ok.json()["user"]["role"], "user")
        set_cookies = ok.headers.get_list("set-cookie")
        access_hdr = next(c for c in set_cookies if c.startswith("access_token="))
        refresh_hdr = next(c for c in set_cookies if c.startswith("refresh_token="))
        self.assertIn("HttpOnly", access_hdr)
        self.assertIn("Path=/", access_hdr)
        self.assertIn("HttpOnly", refresh_hdr)
        self.assertIn("Path=/api/auth", refresh_hdr)
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(bad.json()["detail"], "Invalid email or password")

        me_row = {"id": 7, "email": "a@b.com", "role": "admin"}
        token = ok.cookies.get("access_token")
        refresh_raw = ok.cookies.get("refresh_token")
        self.assertTrue(token)
        self.assertTrue(refresh_raw)
        self.client.cookies.set("access_token", token)
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=me_row)):
            me_ok = self.client.get("/api/auth/me")
        self.assertEqual(me_ok.status_code, 200)
        self.assertEqual(me_ok.json(), me_row)

        self.client.cookies.set("refresh_token", refresh_raw, path="/api/auth")
        with patch.object(backend, "get_conn", return_value=fake_conn()):
            out = self.client.post("/api/auth/logout")
        self.assertEqual(out.status_code, 200)
        out_cookies = out.headers.get_list("set-cookie")
        self.assertTrue(any(c.startswith("access_token=") and "Max-Age=0" in c for c in out_cookies))
        self.assertTrue(any(c.startswith("refresh_token=") and "Max-Age=0" in c for c in out_cookies))

    def test_refresh_rotates_and_detects_reuse(self):
        future = datetime.now(timezone.utc) + timedelta(days=5)
        valid_row = {
            "id": 10,
            "user_id": 7,
            "expires_at": future,
            "revoked_at": None,
            "email": "a@b.com",
            "role": "user",
        }
        conn_ok = fake_conn(fetchone=valid_row)
        self.client.cookies.set("refresh_token", "old-raw", path="/api/auth")
        with patch.object(backend, "get_conn", return_value=conn_ok):
            res = self.client.post("/api/auth/refresh")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["user"]["id"], 7)
        self.assertNotEqual(res.cookies.get("refresh_token"), "old-raw")
        self.assertEqual(conn_ok.execute.call_count, 3)

        reused_row = {**valid_row, "revoked_at": datetime.now(timezone.utc)}
        conn_reuse = fake_conn(fetchone=reused_row)
        self.client.cookies.set("refresh_token", "stolen-old", path="/api/auth")
        with patch.object(backend, "get_conn", return_value=conn_reuse):
            bad = self.client.post("/api/auth/refresh")
        self.assertEqual(bad.status_code, 401)
        self.assertIn("reused", bad.json()["detail"])
        self.assertIn("WHERE user_id = %s", conn_reuse.execute.call_args_list[1][0][0])

        expired_row = {**valid_row, "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=expired_row)):
            exp_res = self.client.post("/api/auth/refresh")
        self.assertEqual(exp_res.status_code, 401)
        self.assertIn("expired", exp_res.json()["detail"])

    def test_logout_all_requires_auth_and_revokes_all(self):
        self.assertEqual(self.client.post("/api/auth/logout-all").status_code, 401)
        backend.app.dependency_overrides[backend.get_current_user] = lambda: {
            "id": 7,
            "email": "a@b.com",
            "role": "user",
        }
        conn = fake_conn()
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.post("/api/auth/logout-all")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(conn.execute.call_args[0][1], (7,))
        out_cookies = res.headers.get_list("set-cookie")
        self.assertTrue(any(c.startswith("access_token=") and "Max-Age=0" in c for c in out_cookies))
        self.assertTrue(any(c.startswith("refresh_token=") and "Max-Age=0" in c for c in out_cookies))

    def test_auth_rate_limit_returns_429(self):
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=None)):
            for _ in range(backend.RATE_LIMIT_MAX):
                res = self.client.post(
                    "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
                )
                self.assertEqual(res.status_code, 401)
            blocked = self.client.post(
                "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
            )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

    def test_security_headers_present(self):
        res = self.client.get("/health")
        self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(res.headers.get("x-frame-options"), "DENY")
        self.assertEqual(res.headers.get("referrer-policy"), "no-referrer")

    def test_me_rejects_missing_tampered_or_deleted_user(self):
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get(
                "/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
            ).status_code,
            401,
        )
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=None)):
            res = self.client.get("/api/auth/me", headers=auth_headers(99, "gone@b.com"))
        self.assertEqual(res.status_code, 401)


class AdminRbacTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)

    def tearDown(self):
        backend.app.dependency_overrides.clear()

    def as_role(self, role, user_id=1):
        backend.app.dependency_overrides[backend.get_current_user] = lambda: {
            "id": user_id,
            "email": f"{role}@b.com",
            "role": role,
        }

    def test_regular_user_forbidden_on_admin_routes(self):
        self.as_role("user")
        self.assertEqual(self.client.get("/api/admin/stats").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 403)
        self.assertEqual(
            self.client.patch("/api/admin/users/2/role", json={"role": "admin"}).status_code,
            403,
        )
        self.assertEqual(self.client.delete("/api/admin/users/2").status_code, 403)

    def test_admin_stats_and_users(self):
        self.as_role("admin")
        stats = {
            "total_users": 3,
            "total_calculations": 12,
            "calculations_today": 4,
            "top_operator": "*",
        }
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=stats)):
            res = self.client.get("/api/admin/stats")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), stats)

        users = [
            {
                "id": 1,
                "email": "boss@b.com",
                "role": "superadmin",
                "created_at": "2026-12-24T00:00:00+00:00",
                "calc_count": 5,
            }
        ]
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchall=users)):
            res = self.client.get("/api/admin/users")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("password_hash", res.json()[0])

    def test_cannot_assign_superadmin_or_modify_self(self):
        self.as_role("superadmin", user_id=1)
        self.assertEqual(
            self.client.patch("/api/admin/users/2/role", json={"role": "superadmin"}).status_code,
            422,
        )
        self.assertEqual(
            self.client.patch("/api/admin/users/1/role", json={"role": "user"}).status_code,
            400,
        )
        self.assertEqual(self.client.delete("/api/admin/users/1").status_code, 400)

    def test_admin_cannot_demote_or_delete_superadmin_or_admin(self):
        self.as_role("admin", user_id=2)
        for target_role in ("superadmin", "admin"):
            with patch.object(
                backend,
                "get_conn",
                return_value=fake_conn(fetchone={"id": 1, "email": "x@b.com", "role": target_role}),
            ):
                self.assertEqual(
                    self.client.patch("/api/admin/users/1/role", json={"role": "user"}).status_code,
                    403,
                )
                self.assertEqual(self.client.delete("/api/admin/users/1").status_code, 403)

    def test_superadmin_can_demote_and_delete_admin_only(self):
        self.as_role("superadmin", user_id=1)
        conn = MagicMock()
        cur_find = MagicMock()
        cur_find.fetchone.return_value = {"id": 2, "email": "a@b.com", "role": "admin"}
        cur_upd = MagicMock()
        cur_upd.fetchone.return_value = {"id": 2, "email": "a@b.com", "role": "user"}
        conn.execute.side_effect = [cur_find, cur_upd, MagicMock()]
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.patch("/api/admin/users/2/role", json={"role": "user"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["role"], "user")

        with patch.object(
            backend,
            "get_conn",
            return_value=fake_conn(fetchone={"id": 3, "email": "s@b.com", "role": "superadmin"}),
        ):
            self.assertEqual(self.client.delete("/api/admin/users/3").status_code, 403)

    def test_audit_logged_on_role_change_and_delete(self):
        self.as_role("superadmin", user_id=1)
        conn = MagicMock()
        cur_find = MagicMock()
        cur_find.fetchone.return_value = {"id": 2, "email": "u@b.com", "role": "user"}
        cur_upd = MagicMock()
        cur_upd.fetchone.return_value = {"id": 2, "email": "u@b.com", "role": "admin"}
        cur_aud = MagicMock()
        conn.execute.side_effect = [cur_find, cur_upd, cur_aud]
        conn.__enter__.return_value = conn
        conn.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn):
            res = self.client.patch("/api/admin/users/2/role", json={"role": "admin"})
        self.assertEqual(res.status_code, 200)
        audit_sql = conn.execute.call_args_list[2][0][0]
        self.assertIn("INSERT INTO audit_logs", audit_sql)
        self.assertEqual(conn.execute.call_args_list[2][0][1][2], "role_changed")

        conn_del = MagicMock()
        cur_del_find = MagicMock()
        cur_del_find.fetchone.return_value = {"id": 2, "email": "u@b.com", "role": "user"}
        conn_del.execute.side_effect = [cur_del_find, MagicMock(), MagicMock()]
        conn_del.__enter__.return_value = conn_del
        conn_del.__exit__.return_value = False
        with patch.object(backend, "get_conn", return_value=conn_del):
            del_res = self.client.delete("/api/admin/users/2")
        self.assertEqual(del_res.status_code, 200)
        self.assertIn("INSERT INTO audit_logs", conn_del.execute.call_args_list[1][0][0])
        self.assertEqual(conn_del.execute.call_args_list[1][0][1][2], "user_deleted")

    def test_audit_endpoint_rbac_and_shape(self):
        self.as_role("user")
        self.assertEqual(self.client.get("/api/admin/audit").status_code, 403)

        self.as_role("admin")
        audit_rows = [
            {
                "id": 1,
                "actor_id": 1,
                "actor_email": "boss@b.com",
                "action": "role_changed",
                "target_id": 2,
                "target_email": "u@b.com",
                "details": {"from": "user", "to": "admin"},
                "created_at": "2026-12-24T00:00:00+00:00",
            }
        ]
        with patch.object(backend, "get_conn", return_value=fake_conn(fetchall=audit_rows)):
            res = self.client.get("/api/admin/audit")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()[0]["action"], "role_changed")

    def test_structured_json_request_log_skips_health(self):
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            self.client.get("/health")
            self.client.get("/api/admin/audit", headers={"X-Request-ID": "log-7"})
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["event"], "http_request")
        self.assertEqual(entry["request_id"], "log-7")
        self.assertEqual(entry["path"], "/api/admin/audit")
        self.assertIn("duration_ms", entry)


class MigrationAndPoolTests(unittest.TestCase):
    def test_get_conn_raises_when_pool_missing(self):
        with patch.object(backend, "pool", None):
            with self.assertRaises(RuntimeError):
                with backend.get_conn():
                    pass

    def test_apply_migrations_orders_and_skips_applied(self):
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchall.return_value = [("001_init.sql",)]
        conn.execute.return_value = cur
        conn.transaction.return_value.__enter__.return_value = None
        conn.transaction.return_value.__exit__.return_value = False

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "002_auth.sql").write_text("CREATE TABLE u (id INT);", encoding="utf-8")
            (d / "001_init.sql").write_text("CREATE TABLE c (id INT);", encoding="utf-8")
            (d / "003_role.sql").write_text("ALTER TABLE u ADD r TEXT;", encoding="utf-8")
            ran = migrate.apply_migrations(conn, d)

        self.assertEqual(ran, ["002_auth.sql", "003_role.sql"])

    def test_apply_migrations_stops_on_failure(self):
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchall.return_value = []

        def side_effect(sql, *args):
            if "BROKEN SQL" in sql:
                raise RuntimeError("boom")
            return cur

        conn.execute.side_effect = side_effect
        conn.transaction.return_value.__enter__.return_value = None
        conn.transaction.return_value.__exit__.return_value = False

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "001_bad.sql").write_text("BROKEN SQL;", encoding="utf-8")
            (d / "002_never.sql").write_text("SELECT 1;", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                migrate.apply_migrations(conn, d)
            conn.transaction.return_value.__exit__.assert_called_once()


class RedisStateTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)
        backend._auth_hits.clear()
        backend.app.dependency_overrides[backend.get_current_user] = lambda: {
            "id": 1,
            "email": "admin@b.com",
            "role": "admin",
        }

    def tearDown(self):
        backend.app.dependency_overrides.clear()
        backend._auth_hits.clear()

    def test_admin_stats_cache_miss_then_hit_and_invalidation(self):
        store = {}
        fake_r = MagicMock()
        fake_r.get.side_effect = lambda k: store.get(k)
        fake_r.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
        fake_r.delete.side_effect = lambda k: store.pop(k, None)

        stats = {
            "total_users": 2,
            "total_calculations": 5,
            "calculations_today": 3,
            "top_operator": "+",
        }
        with patch.object(backend, "redis_client", fake_r):
            with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=stats)) as mock_db:
                first = self.client.get("/api/admin/stats")
                second = self.client.get("/api/admin/stats")
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.headers.get("x-cache"), "MISS")
            self.assertEqual(second.status_code, 200)
            self.assertEqual(second.headers.get("x-cache"), "HIT")
            self.assertEqual(second.json(), stats)
            self.assertEqual(mock_db.call_count, 1)

            calc_row = {
                "id": 1,
                "a": 2.0,
                "op": "+",
                "b": 3.0,
                "result": 5.0,
                "created_at": "2026-12-24T00:00:00+00:00",
            }
            with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=calc_row)):
                self.assertEqual(
                    self.client.post("/api/calculate", json={"a": 2, "op": "+", "b": 3}).status_code,
                    201,
                )
            self.assertNotIn(backend.STATS_CACHE_KEY, store)

    def test_redis_rate_limiter_blocks_after_limit(self):
        counts = {}
        fake_r = MagicMock()

        def incr(key):
            counts[key] = counts.get(key, 0) + 1
            return counts[key]

        fake_r.incr.side_effect = incr
        fake_r.ttl.return_value = 45
        with patch.object(backend, "redis_client", fake_r):
            with patch.object(backend, "get_conn", return_value=fake_conn(fetchone=None)):
                for _ in range(backend.RATE_LIMIT_MAX):
                    res = self.client.post(
                        "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
                    )
                    self.assertEqual(res.status_code, 401)
                blocked = self.client.post(
                    "/api/auth/login", json={"email": "a@b.com", "password": "wrong1"}
                )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.headers.get("retry-after"), "45")
        fake_r.expire.assert_called_once()


if __name__ == "__main__":
    unittest.main()
