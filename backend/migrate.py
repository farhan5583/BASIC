import os
from pathlib import Path
import sys

from dotenv import load_dotenv
import psycopg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def apply_migrations(conn: psycopg.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT PRIMARY KEY, "
        "applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
        ")"
    )
    applied = {
        row[0] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    ran: list[str] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name in applied:
            print(f"skip {path.name}")
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)",
                (path.name,),
            )
        print(f"applied {path.name}")
        ran.append(path.name)
    return ran


def main() -> int:
    load_dotenv(Path(__file__).parent / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        print("Error: DATABASE_URL is not set", file=sys.stderr)
        return 1
    with psycopg.connect(url, prepare_threshold=None) as conn:
        ran = apply_migrations(conn)
    print(f"Done ({len(ran)} new migration(s) applied).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
