"""Environment and application configuration loader for SnapClass."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def load_env_file(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    target = env_path or (BASE_DIR / ".env")
    if not target.is_file():
        return

    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=target, override=False)
        return
    except ImportError:
        pass

    # Lightweight fallback when python-dotenv is not installed.
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class AppConfig:
    """Runtime configuration populated exclusively from environment variables."""

    secret_key: str
    debug: bool
    port: int
    admin_invite_code: str
    supabase_url: str
    supabase_key: str
    local_db_path: Path
    supabase_db_url: str = ""

    @property
    def supabase_configured(self) -> bool:
        """Return True when both SUPABASE_URL and SUPABASE_KEY are set."""
        return bool(self.supabase_url and self.supabase_key)

    @classmethod
    def from_env(cls, db_path_override: Path | None = None) -> "AppConfig":
        """Build an AppConfig instance from environment variables."""
        load_env_file()
        secret = os.environ.get("FLASK_SECRET_KEY", "").strip()
        if not secret:
            # Generate an ephemeral per-process secret for local runs when unset.
            secret = secrets.token_hex(32)

        supabase_key = (
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            or os.environ.get("SUPABASE_KEY", "").strip()
        )
        default_db = BASE_DIR / "instance" / "snapclass_auth.sqlite3"

        return cls(
            secret_key=secret,
            debug=os.environ.get("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"},
            port=int(os.environ.get("FLASK_PORT", "5000")),
            admin_invite_code=os.environ.get("ADMIN_INVITE_CODE", "").strip(),
            supabase_url=os.environ.get("SUPABASE_URL", "").strip(),
            supabase_key=supabase_key,
            local_db_path=db_path_override or default_db,
            supabase_db_url=os.environ.get("SUPABASE_DB_URL", "").strip(),
        )
