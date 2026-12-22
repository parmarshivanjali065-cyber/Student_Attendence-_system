"""CLI helper to verify Supabase connectivity and apply or inspect schema.sql."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from src.database.config import AppConfig
from src.database.supabase_client import SupabaseGateway

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def apply_schema_via_postgres(db_url: str) -> bool:
    """Optionally apply schema.sql directly when SUPABASE_DB_URL and psycopg are present."""
    if not db_url:
        return False

    sql_text = SCHEMA_PATH.read_text(encoding="utf-8")
    for mod_name in ("psycopg", "psycopg2"):
        try:
            driver = __import__(mod_name)
            with driver.connect(db_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(sql_text)
                conn.commit()
            print(f"[OK] Applied schema.sql using {mod_name}.")
            return True
        except ImportError:
            continue
        except Exception as exc:
            print(f"[WARN] Could not apply schema via {mod_name}: {exc}")
            return False

    print("[INFO] Install 'psycopg[binary]' or run src/database/schema.sql in the Supabase SQL Editor.")
    return False


def main() -> int:
    """Test Supabase configuration, apply schema if SUPABASE_DB_URL is set, and print status."""
    config = AppConfig.from_env()
    gateway = SupabaseGateway(url=config.supabase_url, key=config.supabase_key)

    if not gateway.is_configured:
        print("[ERROR] SUPABASE_URL and SUPABASE_KEY (or SUPABASE_SERVICE_ROLE_KEY) are not set in .env.")
        print("Copy .env.example to .env, add your Supabase project URL and Service Role Key, and re-run.")
        return 1

    if config.supabase_db_url:
        apply_schema_via_postgres(config.supabase_db_url)

    report = gateway.test_connection()
    print(json.dumps(report, indent=2))

    if not report["ready"]:
        print("\nNext step: Open your Supabase Dashboard -> SQL Editor and run src/database/schema.sql.")
        return 2

    print("\n[SUCCESS] Supabase database connection and all SnapClass tables are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
