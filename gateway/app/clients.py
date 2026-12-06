"""HTTP adapters for the File and Analysis services."""
from __future__ import annotations

import logging
import time
from typing import Any

import requests

from common.errors import AppError
from common.logging_utils import current_correlation_id, current_request_id, log_event


class UpstreamError(AppError):
    """An error returned by (or while calling) an internal service."""


class ServiceClient:
    service_name = "upstream"
    code_prefix = "UPSTREAM"

    def __init__(self, base_url: str, token: str, timeout: int, health_timeout: int = 3):
        self.base_url = base_url.rstrip("/")
        self.internal_token = token
        self.timeout = timeout
        self.health_timeout = health_timeout
        self.session = requests.Session()
        # Internal Docker hostnames must never go through a host HTTP proxy.
        self.session.trust_env = False

    def _headers(self) -> dict[str, str]:
        headers = {
            "X-Internal-Token": self.internal_token,
            "Accept": "application/json",
        }
        request_id = current_request_id()
        correlation_id = current_correlation_id()
        if request_id:
            headers["X-Request-ID"] = request_id
        if correlation_id:
            headers["X-Correlation-ID"] = correlation_id
        return headers

    def _error_from_response(self, response: requests.Response) -> UpstreamError:
        code = f"{self.code_prefix}_ERROR"
        message = f"{self.service_name} returned HTTP {response.status_code}"
        service = self.service_name
        retryable = response.status_code >= 500
        try:
            payload = response.json()
            error = payload.get("error") or {}
            code = error.get("code") or code
            message = error.get("message") or message
            service = error.get("service") or service
            retryable = bool(error.get("retryable", retryable))
        except ValueError:
            pass

        if response.status_code == 404:
            status = 404
        elif response.status_code in {410, 503, 504}:
            status = response.status_code
        else:
            # Unexpected 5xx and internal contract violations are bad gateway.
            status = 502
        return UpstreamError(
            code,
            message,
            status,
            service=service,
            retryable=retryable,
        )

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        url = f"{self.base_url}{path}"
        try:
            response = self.session.request(
                method,
                url,
                headers=self._headers(),
                timeout=self.timeout,
                **kwargs,
            )
        except requests.Timeout as error:
            log_event(
                "upstream_timeout",
                level=logging.WARNING,
                upstream=self.service_name,
                error_code=f"{self.code_prefix}_TIMEOUT",
            )
            raise UpstreamError(
                f"{self.code_prefix}_TIMEOUT",
                f"{self.service_name} did not respond in time",
                504,
                service=self.service_name,
                retryable=True,
            ) from error
        except requests.ConnectionError as error:
            raise UpstreamError(
                f"{self.code_prefix}_UNAVAILABLE",
                f"{self.service_name} is unavailable",
                503,
                service=self.service_name,
                retryable=True,
            ) from error
        except requests.RequestException as error:
            raise UpstreamError(
                f"{self.code_prefix}_CALL_FAILED",
                f"Could not call {self.service_name}",
                502,
                service=self.service_name,
                retryable=True,
            ) from error

        if response.status_code >= 400:
            raise self._error_from_response(response)
        return response

    def health(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            response = self.session.get(
                f"{self.base_url}/health/ready",
                timeout=self.health_timeout,
                headers={"Accept": "application/json"},
            )
            latency = round((time.perf_counter() - started) * 1000, 2)
            return {
                "status": "up" if response.status_code == 200 else "down",
                "http_status": response.status_code,
                "latency_ms": latency,
            }
        except requests.RequestException as error:
            return {
                "status": "down",
                "error": type(error).__name__,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            }


class FileClient(ServiceClient):
    service_name = "file-service"
    code_prefix = "FILE_SERVICE"

    def upload(self, filename: str, data: bytes, content_type: str) -> dict:
        response = self._request(
            "POST",
            "/internal/artifacts",
            files={"file": (filename, data, content_type)},
        )
        payload = response.json()
        if not payload.get("artifact_id"):
            raise UpstreamError(
                "FILE_SERVICE_BAD_RESPONSE",
                "File service returned an invalid artifact response",
                502,
                service=self.service_name,
                retryable=True,
            )
        return payload

    def get_metadata(self, artifact_id: str) -> dict:
        return self._request("GET", f"/internal/artifacts/{artifact_id}").json()

    def get_url(self, artifact_id: str, ttl: int = 900) -> dict:
        return self._request(
            "GET", f"/internal/artifacts/{artifact_id}/url", params={"ttl": ttl}
        ).json()

    def delete(self, artifact_id: str) -> None:
        self._request("DELETE", f"/internal/artifacts/{artifact_id}")

    def download(self, artifact_id: str) -> requests.Response:
        url = f"{self.base_url}/internal/artifacts/{artifact_id}/download"
        try:
            response = self.session.get(
                url,
                headers=self._headers(),
                timeout=self.timeout,
                stream=True,
            )
        except requests.Timeout as error:
            raise UpstreamError(
                "FILE_SERVICE_TIMEOUT",
                "File service did not respond in time",
                504,
                service=self.service_name,
                retryable=True,
            ) from error
        except requests.ConnectionError as error:
            raise UpstreamError(
                "FILE_SERVICE_UNAVAILABLE",
                "File service is unavailable",
                503,
                service=self.service_name,
                retryable=True,
            ) from error
        except requests.RequestException as error:
            raise UpstreamError(
                "FILE_SERVICE_CALL_FAILED",
                "Could not call file service",
                502,
                service=self.service_name,
                retryable=True,
            ) from error
        if response.status_code != 200:
            try:
                error = self._error_from_response(response)
            finally:
                response.close()
            raise error
        return response


class AnalysisClient(ServiceClient):
    service_name = "analysis"
    code_prefix = "ANALYSIS"

    def analyze(
        self,
        submission_id: str,
        assignment_id: str,
        artifact_url: str,
        language: str,
        force: bool = False,
    ) -> dict:
        response = self._request(
            "POST",
            "/internal/analyses",
            json={
                "submission_id": submission_id,
                "assignment_id": assignment_id,
                "artifact_url": artifact_url,
                "profile": {"language": language},
                "force": force,
            },
        )
        payload = response.json()
        report = payload.get("report")
        if not isinstance(report, dict):
            raise UpstreamError(
                "ANALYSIS_BAD_RESPONSE",
                "Analysis service returned an invalid report",
                502,
                service=self.service_name,
                retryable=True,
            )
        return report

    def get_report(self, submission_id: str) -> dict:
        payload = self._request(
            "GET", f"/internal/reports/{submission_id}"
        ).json()
        report = payload.get("report")
        if not isinstance(report, dict):
            raise UpstreamError(
                "ANALYSIS_BAD_RESPONSE",
                "Analysis service returned an invalid report",
                502,
                service=self.service_name,
                retryable=True,
            )
        return report

    def list_reports(self, assignment_id: str) -> list[dict]:
        payload = self._request(
            "GET",
            "/internal/reports",
            params={"assignment_id": assignment_id},
        ).json()
        reports = payload.get("reports")
        if not isinstance(reports, list):
            raise UpstreamError(
                "ANALYSIS_BAD_RESPONSE",
                "Analysis service returned an invalid report list",
                502,
                service=self.service_name,
                retryable=True,
            )
        return reports
