import os
from pathlib import Path
import unittest
from uuid import uuid4

from dotenv import load_dotenv
from fastapi.testclient import TestClient
import psycopg
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row

import app as backend
import migrate

load_dotenv(Path(__file__).parent / ".env")
TEST_DB_URL = os.getenv("TEST_DATABASE_URL", "").strip()
PROD_DB_URL = os.getenv("DATABASE_URL", "").strip()


@unittest.skipUnless(TEST_DB_URL, "TEST_DATABASE_URL is not set; skipping live DB tests")
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if PROD_DB_URL and TEST_DB_URL == PROD_DB_URL:
            raise RuntimeError("Refusing to run integration tests against DATABASE_URL (prod)!")
        if not os.getenv("JWT_SECRET"):
            os.environ["JWT_SECRET"] = "integration-test-jwt-secret-minimum-32-bytes"
        backend.COOKIE_SECURE = False

        with psycopg.connect(TEST_DB_URL, prepare_threshold=None) as conn:
            migrate.apply_migrations(conn)
            second_run = migrate.apply_migrations(conn)
            assert second_run == [], f"Migrations were not idempotent: {second_run}"

        cls.pool = ConnectionPool(
            TEST_DB_URL,
            min_size=1,
            max_size=3,
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
            open=False,
        )
        cls.pool.open()
        backend.pool = cls.pool

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "pool") and cls.pool is not None:
            cls.pool.close()
            backend.pool = None

    def setUp(self):
        backend._auth_hits.clear()
        self.suffix = uuid4().hex[:8]
        self.email_a = f"int_a_{self.suffix}@test.local"
        self.email_b = f"int_b_{self.suffix}@test.local"
        self.created_emails = [self.email_a, self.email_b]

    def tearDown(self):
        backend._auth_hits.clear()
        with backend.get_conn() as conn:
            conn.execute(
                "DELETE FROM audit_logs WHERE actor_email = ANY(%s) OR target_email = ANY(%s)",
                (self.created_emails, self.created_emails),
            )
            conn.execute("DELETE FROM users WHERE email = ANY(%s)", (self.created_emails,))

    def test_end_to_end_sql_auth_rbac_refresh_and_audit(self):
        client_a = TestClient(backend.app)
        client_b = TestClient(backend.app)

        # 1. Register two users + verify Argon2 hash & duplicate 409
        reg_a = client_a.post(
            "/api/auth/register", json={"email": self.email_a, "password": "password123"}
        )
        self.assertEqual(reg_a.status_code, 201)
        user_a_id = reg_a.json()["id"]

        dup = client_a.post(
            "/api/auth/register", json={"email": self.email_a, "password": "password123"}
        )
        self.assertEqual(dup.status_code, 409)

        reg_b = client_b.post(
            "/api/auth/register", json={"email": self.email_b, "password": "password123"}
        )
        self.assertEqual(reg_b.status_code, 201)
        user_b_id = reg_b.json()["id"]

        with backend.get_conn() as conn:
            pw_hash = conn.execute(
                "SELECT password_hash FROM users WHERE id = %s", (user_a_id,)
            ).fetchone()["password_hash"]
        self.assertTrue(pw_hash.startswith("$argon2id$"))

        # 2. Login both & verify row ownership isolation
        login_a = client_a.post(
            "/api/auth/login", json={"email": self.email_a, "password": "password123"}
        )
        login_b = client_b.post(
            "/api/auth/login", json={"email": self.email_b, "password": "password123"}
        )
        self.assertEqual(login_a.status_code, 200)
        self.assertEqual(login_b.status_code, 200)

        calc = client_a.post("/api/calculate", json={"a": 12, "op": "/", "b": 4})
        self.assertEqual(calc.status_code, 201)
        calc_id = calc.json()["id"]

        self.assertEqual(client_b.get("/api/history").json()["total"], 0)
        self.assertEqual(client_b.delete(f"/api/history/{calc_id}").status_code, 404)

        # 3. Refresh rotation + reuse detection revokes all sessions
        old_refresh = login_a.cookies.get("refresh_token")
        ref = client_a.post("/api/auth/refresh")
        self.assertEqual(ref.status_code, 200)
        self.assertNotEqual(ref.cookies.get("refresh_token"), old_refresh)

        client_a.cookies.set("refresh_token", old_refresh, path="/api/auth")
        reused = client_a.post("/api/auth/refresh")
        self.assertEqual(reused.status_code, 401)
        with backend.get_conn() as conn:
            active = conn.execute(
                "SELECT COUNT(*)::int AS n FROM refresh_tokens "
                "WHERE user_id = %s AND revoked_at IS NULL",
                (user_a_id,),
            ).fetchone()["n"]
        self.assertEqual(active, 0)

        # 4. RBAC + audit log survives actor deletion (ON DELETE SET NULL)
        login_a2 = client_a.post(
            "/api/auth/login", json={"email": self.email_a, "password": "password123"}
        )
        self.assertEqual(login_a2.status_code, 200)
        self.assertEqual(client_b.get("/api/admin/stats").status_code, 403)

        with backend.get_conn() as conn:
            conn.execute("UPDATE users SET role = 'superadmin' WHERE id = %s", (user_a_id,))

        promo = client_a.patch(f"/api/admin/users/{user_b_id}/role", json={"role": "admin"})
        self.assertEqual(promo.status_code, 200)

        with backend.get_conn() as conn:
            audit = conn.execute(
                "SELECT actor_id, actor_email, action, details FROM audit_logs "
                "WHERE target_id = %s ORDER BY id DESC LIMIT 1",
                (user_b_id,),
            ).fetchone()
            self.assertEqual(audit["action"], "role_changed")
            self.assertEqual(audit["details"], {"from": "user", "to": "admin"})
            conn.execute("DELETE FROM users WHERE id = %s", (user_a_id,))
            kept = conn.execute(
                "SELECT actor_id, actor_email FROM audit_logs "
                "WHERE target_id = %s ORDER BY id DESC LIMIT 1",
                (user_b_id,),
            ).fetchone()
            self.assertIsNone(kept["actor_id"])
            self.assertEqual(kept["actor_email"], self.email_a)


if __name__ == "__main__":
    unittest.main()
