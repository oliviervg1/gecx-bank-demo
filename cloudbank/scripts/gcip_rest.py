#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Authenticated Google Cloud REST transport for Identity Platform and IAP helpers."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, overload

import google.auth
import requests
from gcip_common import GcipCliError, redact_sensitive
from google.auth.transport.requests import Request as GoogleAuthRequest

IDENTITY_TOOLKIT_V1_BASE = "https://identitytoolkit.googleapis.com/v1"
IDENTITY_TOOLKIT_V2_BASE = "https://identitytoolkit.googleapis.com/v2"
IAP_V1_BASE = "https://iap.googleapis.com/v1"
SECRET_MANAGER_V1_BASE = "https://secretmanager.googleapis.com/v1"

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
DEFAULT_TIMEOUT_SECONDS = 15.0

_SYMBOLIC_ERROR_CODE_RE = re.compile(r"\A[A-Z][A-Z0-9_]{1,63}\Z")


class GcipApiError(GcipCliError):
    """Raised when a Google Cloud REST API returns an HTTP error status."""

    def __init__(
        self,
        *,
        status_code: int,
        error_code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class _TimedAuthRequest(GoogleAuthRequest):
    """google-auth HTTP transport enforcing an explicit token-refresh timeout."""

    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        super().__init__()
        self._timeout = timeout

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: Any = None,
        headers: Any = None,
        timeout: Any = None,
        **kwargs: Any,
    ) -> Any:
        # google-auth's stub types `timeout` as `int`, though `requests` accepts `float`.
        effective_timeout: Any = self._timeout if timeout is None else timeout
        return super().__call__(
            url,
            method=method,
            body=body,
            headers=headers,
            timeout=effective_timeout,
            **kwargs,
        )


def _extract_api_error(resp: requests.Response) -> tuple[str, str]:
    """Extract a bounded symbolic error code and human message from a failed HTTP response."""
    try:
        payload = resp.json()
    except ValueError:
        return ("", resp.reason or f"HTTP {resp.status_code}")

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or "")
            status = str(err.get("status") or "")
            prefix = msg.split(":", 1)[0].strip() if msg else ""
            symbolic = ""
            if _SYMBOLIC_ERROR_CODE_RE.fullmatch(prefix):
                symbolic = prefix
            elif _SYMBOLIC_ERROR_CODE_RE.fullmatch(status):
                symbolic = status
            return (symbolic, msg or status or f"HTTP {resp.status_code}")
    return ("", resp.reason or f"HTTP {resp.status_code}")


@dataclass
class GcpRestClient:
    """Bounded-timeout Google Cloud REST helper with cached ADC auth and automatic redaction."""

    quota_project: str
    session: requests.Session | None = None
    token_provider: Callable[[], str] | None = None
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    _session: requests.Session = field(init=False, repr=False)
    _credentials: Any = field(default=None, init=False, repr=False)
    _auth_request: _TimedAuthRequest | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._session = self.session if self.session is not None else requests.Session()

    def _get_token(self) -> str:
        """Return a valid bearer token from an explicit provider or cached ADC credentials."""
        if self.token_provider is not None:
            try:
                return self.token_provider()
            except GcipCliError:
                raise
            except Exception as exc:
                raise GcipCliError(
                    f"Credential provider failed ({type(exc).__name__})"
                ) from None

        try:
            if self._auth_request is None:
                self._auth_request = _TimedAuthRequest(timeout=self.timeout)
            if self._credentials is None:
                self._credentials, _ = google.auth.default(
                    scopes=[CLOUD_PLATFORM_SCOPE],
                    request=self._auth_request,
                )
            if not self._credentials.token or self._credentials.expired:
                self._credentials.refresh(self._auth_request)
        except Exception as exc:
            raise GcipCliError(
                "Failed to obtain Application Default Credentials access token "
                f"({type(exc).__name__}); run 'gcloud auth application-default login'"
            ) from None
        token = self._credentials.token
        if not token:
            raise GcipCliError("Application Default Credentials returned an empty access token")
        return str(token)

    @overload
    def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        sensitive_values: Sequence[str] = (),
        allow_404: Literal[False] = False,
    ) -> dict[str, Any]: ...

    @overload
    def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        sensitive_values: Sequence[str] = (),
        allow_404: Literal[True],
    ) -> dict[str, Any] | None: ...

    def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
        sensitive_values: Sequence[str] = (),
        allow_404: bool = False,
    ) -> dict[str, Any] | None:
        """Execute an authenticated JSON HTTP request with strict 2xx, timeout, and redaction.

        Args:
            method: HTTP method (``GET``, ``POST``, ``PATCH``, or ``DELETE``).
            url: Absolute HTTPS API endpoint URL.
            params: Optional query string parameters.
            json_body: Optional JSON request payload.
            sensitive_values: Private values to scrub from any error message.
            allow_404: When ``True``, return ``None`` instead of raising on HTTP 404.

        Returns:
            Parsed JSON dictionary response, or ``None`` if ``allow_404`` matched 404.
        """
        token = self._get_token()

        scrub = (*sensitive_values, token)
        headers: dict[str, str] = {
            "Authorization": f"Bearer {token}",
            "X-Goog-User-Project": self.quota_project,
            "Accept": "application/json",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"

        try:
            resp = self._session.request(
                method=method,
                url=url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            safe_err = redact_sensitive(str(exc), scrub)
            raise GcipCliError(f"HTTP request failed ({method} {url}): {safe_err}") from None

        if resp.status_code == 404 and allow_404:
            return None

        if 300 <= resp.status_code < 400:
            raise GcipApiError(
                status_code=resp.status_code,
                error_code="UNEXPECTED_REDIRECT",
                message=f"Unexpected HTTP redirect {resp.status_code} ({method} {url}); refusing to follow",
            )

        if resp.status_code < 200 or resp.status_code >= 300:
            raw_code, raw_detail = _extract_api_error(resp)
            safe_detail = redact_sensitive(raw_detail, scrub)
            raise GcipApiError(
                status_code=resp.status_code,
                error_code=raw_code,
                message=f"Google API error {resp.status_code} ({method} {url}): {safe_detail}",
            )

        if not resp.content:
            return {}
        try:
            parsed = resp.json()
        except ValueError:
            raise GcipCliError(
                f"Invalid JSON response from Google API ({method} {url}, status {resp.status_code})"
            ) from None
        if not isinstance(parsed, dict):
            raise GcipCliError(f"Unexpected non-object JSON response from {url}")
        return parsed
