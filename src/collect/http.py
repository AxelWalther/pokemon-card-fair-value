"""One polite HTTP client: identifies itself, pauses between calls, retries temporary errors."""

import time

import requests

RETRY_STATUS = {429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Client:
    def __init__(
        self, user_agent: str, pause_seconds: float, retries: int = 4, no_retry: set = frozenset()
    ):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.pause = pause_seconds
        self.retries = retries
        self.retry_status = RETRY_STATUS - no_retry
        self.n_requests = 0

    def get(self, url: str, **params) -> requests.Response:
        error, status = "no attempt made", None
        for attempt in range(self.retries):
            time.sleep(self.pause if attempt == 0 else 5 * 2**attempt)
            self.n_requests += 1
            try:
                response = self.session.get(url, params=params or None, timeout=90)
            except requests.RequestException as exc:
                error, status = repr(exc), None
                continue
            if response.status_code == 200:
                return response
            status = response.status_code
            error = f"HTTP {status}"
            if status not in self.retry_status:
                break
        raise FetchError(f"{url}: {error}", status)
