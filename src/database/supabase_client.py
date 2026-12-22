"""Supabase PostgreSQL client and PostgREST gateway for SnapClass.

Reads SUPABASE_URL and SUPABASE_KEY / SUPABASE_SERVICE_ROLE_KEY strictly from
environment variables. Never inserts fake data and never exposes credentials.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

# Supabase PostgreSQL tables defined in src/database/schema.sql
SUPABASE_TABLES = (
    "students",
    "admins",
    "teachers",
    "classes",
    "attendance",
    "biometric_profiles",
)


class DatabaseNotConfiguredError(RuntimeError):
    """Raised when Supabase credentials are missing or invalid."""


class DatabaseConnectionError(RuntimeError):
    """Raised when the Supabase server cannot be reached or times out."""


class DatabasePermissionError(RuntimeError):
    """Raised when Supabase rejects credentials or RLS blocks access."""


class DatabaseSchemaError(RuntimeError):
    """Raised when required Supabase tables/columns have not been created yet."""


class DuplicateRecordError(ValueError):
    """Raised when inserting a record violates a unique constraint."""


@dataclass
class SupabaseGateway:
    """Secure REST & SDK gateway to Supabase PostgreSQL."""

    url: str
    key: str
    timeout_seconds: float = 10.0
    http_client: httpx.Client | None = None
    _sdk_client: Any = field(default=None, repr=False)

    @property
    def is_configured(self) -> bool:
        """Return True if SUPABASE_URL and SUPABASE_KEY are present and valid."""
        if not (self.url and self.key):
            return False
        parsed = urlparse(self.url)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    @property
    def rest_base_url(self) -> str:
        """Return normalized PostgREST base URL."""
        return f"{self.url.rstrip('/')}/rest/v1"

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def connect(self) -> Any:
        """Create and cache a Supabase Python SDK client when installed."""
        if not self.is_configured:
            raise DatabaseNotConfiguredError(
                "Supabase credentials (SUPABASE_URL, SUPABASE_KEY) are missing or invalid."
            )
        if self._sdk_client is not None:
            return self._sdk_client

        try:
            from supabase import create_client  # type: ignore

            self._sdk_client = create_client(self.url, self.key)
            return self._sdk_client
        except ImportError:
            # PostgREST HTTP client remains available without extra packages.
            return self

    def _request(
        self,
        method: str,
        table: str,
        params: dict[str, str] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Execute an authenticated PostgREST request with structured error mapping."""
        if not self.is_configured:
            raise DatabaseNotConfiguredError(
                "Supabase credentials (SUPABASE_URL, SUPABASE_KEY) are not configured."
            )

        url = f"{self.rest_base_url}/{table}"
        headers = self._headers(extra_headers)

        try:
            if self.http_client is not None:
                response = self.http_client.request(
                    method, url, params=params, json=json_body, headers=headers
                )
            else:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    response = client.request(
                        method, url, params=params, json=json_body, headers=headers
                    )
        except httpx.HTTPError as exc:
            raise DatabaseConnectionError(f"Could not connect to Supabase: {exc}") from exc

        if response.status_code < 400:
            return response

        self._raise_mapped_error(response, table)
        return response  # pragma: no cover

    @staticmethod
    def _raise_mapped_error(response: httpx.Response, table: str) -> None:
        payload: dict[str, Any] = {}
        try:
            parsed = response.json()
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            pass

        code = str(payload.get("code", ""))
        message = str(payload.get("message") or response.text or f"HTTP {response.status_code}")

        if response.status_code in {401, 403}:
            raise DatabasePermissionError(f"Supabase authorization failed: {message}")
        if response.status_code == 409 or code == "23505":
            raise DuplicateRecordError(message)
        if response.status_code == 404 or code in {"42P01", "PGRST205"}:
            raise DatabaseSchemaError(
                f"Supabase table '{table}' was not found. Apply src/database/schema.sql first."
            )
        raise DatabaseConnectionError(f"Supabase error ({response.status_code}): {message}")

    def select(
        self,
        table: str,
        columns: str = "*",
        filters: dict[str, str] | None = None,
        or_filter: str | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Query rows from a Supabase table via PostgREST."""
        params: dict[str, str] = {"select": columns}
        if filters:
            params.update(filters)
        if or_filter:
            params["or"] = f"({or_filter})"
        if order:
            params["order"] = order
        if limit is not None:
            params["limit"] = str(limit)

        response = self._request("GET", table, params=params)
        data = response.json()
        return data if isinstance(data, list) else []

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        """Insert a row and return the persisted record."""
        response = self._request(
            "POST",
            table,
            json_body=row,
            extra_headers={"Prefer": "return=representation"},
        )
        data = response.json()
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else {}

    def upsert(self, table: str, row: dict[str, Any], on_conflict: str) -> dict[str, Any]:
        """Insert or update a row on conflict columns."""
        response = self._request(
            "POST",
            table,
            params={"on_conflict": on_conflict},
            json_body=row,
            extra_headers={"Prefer": "return=representation,resolution=merge-duplicates"},
        )
        data = response.json()
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else {}

    def delete(self, table: str, filters: dict[str, str]) -> None:
        """Delete matching rows from a Supabase table."""
        self._request("DELETE", table, params=filters)

    def count(self, table: str, filters: dict[str, str] | None = None) -> int:
        """Count rows in a Supabase table using exact Content-Range header."""
        params: dict[str, str] = {"select": "id", "limit": "1"}
        if filters:
            params.update(filters)

        response = self._request(
            "GET",
            table,
            params=params,
            extra_headers={"Prefer": "count=exact"},
        )
        content_range = response.headers.get("Content-Range", "")
        if "/" in content_range:
            total_part = content_range.split("/", 1)[1]
            if total_part.isdigit():
                return int(total_part)
        rows = response.json()
        return len(rows) if isinstance(rows, list) else 0

    def test_connection(self) -> dict[str, Any]:
        """Verify Supabase reachability and presence of all SnapClass tables."""
        if not self.is_configured:
            return {
                "configured": False,
                "reachable": False,
                "ready": False,
                "mode": "local_sqlite_fallback",
                "tables": {name: "not_checked" for name in SUPABASE_TABLES},
                "error": "SUPABASE_URL and SUPABASE_KEY are not configured.",
            }

        table_status: dict[str, str] = {}
        reachable = False
        first_error: str | None = None

        for table in SUPABASE_TABLES:
            try:
                self.select(table, columns="id", limit=1)
                table_status[table] = "ready"
                reachable = True
            except DatabaseSchemaError as exc:
                table_status[table] = "missing"
                reachable = True
                if not first_error:
                    first_error = str(exc)
            except (DatabasePermissionError, DatabaseConnectionError) as exc:
                table_status[table] = "error"
                if not first_error:
                    first_error = str(exc)

        all_ready = all(status == "ready" for status in table_status.values())
        return {
            "configured": True,
            "reachable": reachable,
            "ready": all_ready,
            "mode": "supabase",
            "tables": table_status,
            "error": first_error,
        }

    def status_summary(self) -> dict[str, Any]:
        """Return non-sensitive Supabase integration readiness metadata."""
        return {
            "configured": self.is_configured,
            "tables_planned": list(SUPABASE_TABLES),
            "mode": "supabase" if self.is_configured else "local_sqlite_fallback",
        }
