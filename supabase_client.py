"""Zero-dependency Supabase Auth, PostgREST, and Storage client for Campus OS.

Uses only Python stdlib (urllib.request) + the Supabase publishable key and the
authenticated student's own JWT access token so Postgres RLS and Storage RLS
enforce strict per-user isolation inside Supabase itself. No service_role key required.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_BUCKET = "campus-os-documents"


def get_supabase_config() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = (
        os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
        or os.environ.get("SUPABASE_ANON_KEY", "").strip()
    )
    if not url or not key:
        raise RuntimeError("Missing SUPABASE_URL or SUPABASE_PUBLISHABLE_KEY environment variable.")
    return url, key


class SupabaseError(Exception):
    def __init__(self, message: str, status: int = 500, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _http_json(
    method: str,
    full_url: str,
    headers: dict[str, str],
    body: dict[str, Any] | list[Any] | None = None,
    timeout: int = 20,
) -> tuple[int, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req_headers = dict(headers)
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(full_url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return resp.status, None
            ct = resp.headers.get("Content-Type", "")
            if "application/json" in ct:
                return resp.status, json.loads(raw.decode("utf-8"))
            return resp.status, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        msg = f"Supabase request failed ({e.code})"
        code = None
        try:
            payload = json.loads(raw.decode("utf-8"))
            if isinstance(payload, dict):
                msg = (
                    payload.get("msg")
                    or payload.get("error_description")
                    or payload.get("message")
                    or payload.get("error")
                    or msg
                )
                code = payload.get("code") or payload.get("error_code")
        except Exception:
            if raw:
                msg = raw.decode("utf-8", errors="replace")[:300]
        raise SupabaseError(str(msg), status=e.code, code=code)


class SupabaseClient:
    """Thin wrapper scoping every DB & Storage call to the caller's JWT."""

    def __init__(self, access_token: str | None = None) -> None:
        self.url, self.api_key = get_supabase_config()
        self.access_token = access_token

    def _base_headers(self, use_user_jwt: bool = True) -> dict[str, str]:
        h = {"apikey": self.api_key}
        if use_user_jwt and self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    # ---------- Auth ----------
    def auth_signup(self, name: str, email: str, password: str, redirect_to: str | None = None) -> dict[str, Any]:
        qs = f"?redirect_to={urllib.parse.quote(redirect_to, safe='')}" if redirect_to else ""
        _, payload = _http_json(
            "POST",
            f"{self.url}/auth/v1/signup{qs}",
            headers=self._base_headers(use_user_jwt=False),
            body={
                "email": email.strip().lower(),
                "password": password,
                "data": {"full_name": name.strip()},
            },
        )
        return payload if isinstance(payload, dict) else {}

    def auth_resend_confirmation(self, email: str, redirect_to: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"type": "signup", "email": email.strip().lower()}
        qs = f"?redirect_to={urllib.parse.quote(redirect_to, safe='')}" if redirect_to else ""
        _, payload = _http_json(
            "POST",
            f"{self.url}/auth/v1/resend{qs}",
            headers=self._base_headers(use_user_jwt=False),
            body=body,
        )
        return payload if isinstance(payload, dict) else {}

    def auth_reset_password(self, email: str, redirect_to: str | None = None) -> dict[str, Any]:
        qs = f"?redirect_to={urllib.parse.quote(redirect_to, safe='')}" if redirect_to else ""
        _, payload = _http_json(
            "POST",
            f"{self.url}/auth/v1/recover{qs}",
            headers=self._base_headers(use_user_jwt=False),
            body={"email": email.strip().lower()},
        )
        return payload if isinstance(payload, dict) else {}

    def auth_update_password(self, new_password: str) -> dict[str, Any]:
        _, payload = _http_json(
            "PUT",
            f"{self.url}/auth/v1/user",
            headers=self._base_headers(use_user_jwt=True),
            body={"password": new_password},
        )
        return payload if isinstance(payload, dict) else {}

    def auth_login(self, email: str, password: str) -> dict[str, Any]:
        _, payload = _http_json(
            "POST",
            f"{self.url}/auth/v1/token?grant_type=password",
            headers=self._base_headers(use_user_jwt=False),
            body={"email": email.strip().lower(), "password": password},
        )
        return payload if isinstance(payload, dict) else {}

    def auth_refresh(self, refresh_token: str) -> dict[str, Any]:
        _, payload = _http_json(
            "POST",
            f"{self.url}/auth/v1/token?grant_type=refresh_token",
            headers=self._base_headers(use_user_jwt=False),
            body={"refresh_token": refresh_token},
        )
        return payload if isinstance(payload, dict) else {}

    def auth_get_user(self, access_token: str) -> dict[str, Any] | None:
        try:
            _, payload = _http_json(
                "GET",
                f"{self.url}/auth/v1/user",
                headers={"apikey": self.api_key, "Authorization": f"Bearer {access_token}"},
            )
            return payload if isinstance(payload, dict) and payload.get("id") else None
        except SupabaseError as exc:
            if exc.status in (401, 403):
                return None
            raise

    def auth_logout(self) -> None:
        if not self.access_token:
            return
        try:
            _http_json("POST", f"{self.url}/auth/v1/logout", headers=self._base_headers(True))
        except Exception:
            pass

    # ---------- PostgREST ----------
    def select(
        self,
        table: str,
        columns: str = "*",
        filters: dict[str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        params: list[tuple[str, str]] = [("select", columns)]
        for k, v in (filters or {}).items():
            params.append((k, v))
        if order:
            params.append(("order", order))
        if limit is not None:
            params.append(("limit", str(limit)))
        qs = urllib.parse.urlencode(params)
        _, payload = _http_json(
            "GET",
            f"{self.url}/rest/v1/{table}?{qs}",
            headers=self._base_headers(True),
        )
        return payload if isinstance(payload, list) else []

    def insert(
        self,
        table: str,
        rows: dict[str, Any] | list[dict[str, Any]],
        upsert: bool = False,
        on_conflict: str | None = None,
    ) -> list[dict[str, Any]]:
        headers = self._base_headers(True)
        prefer = ["return=representation"]
        if upsert:
            prefer.append("resolution=merge-duplicates")
        headers["Prefer"] = ",".join(prefer)
        qs = f"?on_conflict={urllib.parse.quote(on_conflict)}" if (upsert and on_conflict) else ""
        _, payload = _http_json(
            "POST",
            f"{self.url}/rest/v1/{table}{qs}",
            headers=headers,
            body=rows,
        )
        if isinstance(payload, list):
            return payload
        return [payload] if isinstance(payload, dict) else []

    def update(
        self,
        table: str,
        values: dict[str, Any],
        filters: dict[str, str],
    ) -> list[dict[str, Any]]:
        headers = self._base_headers(True)
        headers["Prefer"] = "return=representation"
        qs = urllib.parse.urlencode(list(filters.items()))
        _, payload = _http_json(
            "PATCH",
            f"{self.url}/rest/v1/{table}?{qs}",
            headers=headers,
            body=values,
        )
        return payload if isinstance(payload, list) else []

    def delete(self, table: str, filters: dict[str, str]) -> list[dict[str, Any]]:
        headers = self._base_headers(True)
        headers["Prefer"] = "return=representation"
        qs = urllib.parse.urlencode(list(filters.items()))
        _, payload = _http_json(
            "DELETE",
            f"{self.url}/rest/v1/{table}?{qs}",
            headers=headers,
        )
        return payload if isinstance(payload, list) else []

    # ---------- Storage ----------
    def storage_upload(
        self,
        object_path: str,
        raw_bytes: bytes,
        content_type: str = "application/octet-stream",
        bucket: str = DEFAULT_BUCKET,
    ) -> None:
        safe_path = urllib.parse.quote(object_path.lstrip("/"), safe="/")
        headers = self._base_headers(True)
        headers["Content-Type"] = content_type or "application/octet-stream"
        headers["x-upsert"] = "true"
        req = urllib.request.Request(
            f"{self.url}/storage/v1/object/{bucket}/{safe_path}",
            data=raw_bytes,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            raise SupabaseError(f"Storage upload failed ({e.code}): {raw[:240]}", status=e.code)

    def storage_download(self, object_path: str, bucket: str = DEFAULT_BUCKET) -> bytes:
        safe_path = urllib.parse.quote(object_path.lstrip("/"), safe="/")
        req = urllib.request.Request(
            f"{self.url}/storage/v1/object/authenticated/{bucket}/{safe_path}",
            headers=self._base_headers(True),
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            raise SupabaseError(f"Storage download failed ({e.code}): {raw[:240]}", status=e.code)

    def storage_delete(self, object_path: str, bucket: str = DEFAULT_BUCKET) -> None:
        try:
            _http_json(
                "DELETE",
                f"{self.url}/storage/v1/object/{bucket}",
                headers=self._base_headers(True),
                body={"prefixes": [object_path.lstrip("/")]},
            )
        except Exception:
            pass
