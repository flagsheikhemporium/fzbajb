# free signals: https://194-242-56-10.sslip.io/m/gh
"""HTTP layer: shared Session + timeout + retry/backoff.

A long fetch sends dozens of requests to velo.xyz; a single transient failure (timeout,
dropped connection, 429/5xx) must not throw away the whole job. This module retries
requests with exponential backoff.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from tenacity import (
    RetryCallState,
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

# (connect, read) seconds
DEFAULT_TIMEOUT: tuple[float, float] = (10.0, 30.0)
DEFAULT_MAX_ATTEMPTS = 5
# Cap on how long we'll honor a server's Retry-After (avoid an absurd value hanging us).
MAX_RETRY_AFTER_SECONDS = 120.0

_EXPONENTIAL_WAIT = wait_exponential(multiplier=1, min=1, max=30)


class RetryableHTTPError(requests.HTTPError):
    """Transient HTTP errors such as 429 or 5xx — should be retried."""


def _wait_with_retry_after(retry_state: RetryCallState) -> float:
    """Honor a numeric ``Retry-After`` header on 429/5xx; otherwise exponential backoff."""
    outcome = retry_state.outcome
    exc = outcome.exception() if outcome is not None else None
    if isinstance(exc, RetryableHTTPError) and exc.response is not None:
        header = exc.response.headers.get("Retry-After")
        if header is not None and header.strip().isdigit():
            return min(float(header), MAX_RETRY_AFTER_SECONDS)
    return _EXPONENTIAL_WAIT(retry_state)


def make_session(headers: dict[str, str] | None = None) -> requests.Session:
    """Create a ``requests.Session`` that reuses connections."""
    session = requests.Session()
    if headers:
        session.headers.update(headers)
    return session


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def get_json(
    session: requests.Session,
    url: str,
    params: dict[str, Any],
    *,
    timeout: tuple[float, float] = DEFAULT_TIMEOUT,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> Any:
    """Send a GET request and return the parsed JSON (a dict or a list).

    On transient failures (timeout, connection error, 429/5xx) it retries up to
    ``max_attempts`` times with exponential backoff. Permanent 4xx errors are raised
    immediately.
    """

    @retry(
        retry=retry_if_exception_type(
            (requests.Timeout, requests.ConnectionError, RetryableHTTPError)
        ),
        wait=_wait_with_retry_after,
        stop=stop_after_attempt(max_attempts),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _do_request() -> Any:
        response = session.get(url, params=params, timeout=timeout)
        if _is_retryable_status(response.status_code):
            raise RetryableHTTPError(
                f"Transient HTTP {response.status_code}: {response.url}",
                response=response,
            )
        response.raise_for_status()  # permanent 4xx -> raise without retrying
        try:
            return response.json()
        except ValueError as exc:  # includes requests' JSONDecodeError
            raise ValueError(
                f"Non-JSON response from {response.url}: {response.text[:200]!r}"
            ) from exc

    return _do_request()
