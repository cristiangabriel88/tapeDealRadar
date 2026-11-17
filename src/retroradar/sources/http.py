"""The only way adapters talk to the network.

- Identifies itself honestly (no browser impersonation, no proxies, no CAPTCHA handling).
- Checks robots.txt before every request and refuses disallowed paths.
- Waits a polite, jittered interval between requests to the same host.
- Retries only network errors and plain 5xx; a block or challenge stops immediately.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from retroradar import __version__
from retroradar.sources.robots import RobotsRules

log = logging.getLogger(__name__)

USER_AGENT = f"RetroRadar/{__version__} (personal vintage-audio deal finder; low-frequency; respects robots.txt)"

# Text that identifies a bot-protection page rather than real content.
CHALLENGE_MARKERS = (
    "cf-chl",
    "challenge-platform",
    "just a moment...",
    "captcha-delivery.com",
    "datadome",
    "px-captcha",
    "_incapsula_resource",
    "please verify you are a human",
)


class SourceError(Exception):
    """Base class for errors that stop a source's run or a single request."""


class RobotsDisallowed(SourceError):
    pass


class AccessBlocked(SourceError):
    def __init__(self, url: str, status: int, reason: str):
        super().__init__(f"access blocked ({status}, {reason}) for {url}")
        self.status = status
        self.reason = reason


def detect_block(response: httpx.Response) -> str | None:
    """Return a reason if the response is an access block/challenge, not real content."""
    if response.status_code == 429:
        return "rate limited (429)"
    # AWS WAF (Marktplaats, 2dehands) answers with a 202/405 JavaScript challenge page.
    if response.status_code in (202, 405) and "awswaf" in response.text[:20000].lower():
        return "bot challenge (AWS WAF)"
    # ShieldSquare (Bolha, Njuškalo) redirects to its validation page instead of answering.
    if response.is_redirect and "perfdrive.com" in response.headers.get("location", ""):
        return "bot challenge (ShieldSquare)"
    if response.status_code in (401, 403, 503):
        head = response.text[:20000].lower()
        for marker in CHALLENGE_MARKERS:
            if marker in head:
                return f"bot challenge ({marker})"
        if response.status_code in (401, 403):
            return f"forbidden ({response.status_code})"
    return None


class PoliteClient:
    def __init__(
        self,
        *,
        min_interval: float = 4.0,
        jitter: float = 2.0,
        timeout: float = 30.0,
        retries: int = 2,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.min_interval = min_interval
        self.jitter = jitter
        self.retries = retries
        self.sleep = sleep
        self.requests_made = 0
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotsRules | None] = {}
        self._http = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "ro-RO,ro;q=0.9,en;q=0.6"},
            timeout=timeout,
            follow_redirects=False,  # redirects are evidence (e.g. LaJumate removed ad -> homepage)
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- politeness -------------------------------------------------------------------------------------------

    def _wait_turn(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            wait = self.min_interval + random.uniform(0, self.jitter) - (time.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self._last_request[host] = time.monotonic()

    def _rules_for(self, scheme: str, host: str) -> RobotsRules | None:
        if host not in self._robots:
            self._wait_turn(host)
            self.requests_made += 1
            resp = self._http.get(f"{scheme}://{host}/robots.txt")
            if resp.status_code == 200:
                self._robots[host] = RobotsRules(resp.text, USER_AGENT)
            elif 400 <= resp.status_code < 500 and not detect_block(resp):
                self._robots[host] = None  # no robots.txt: everything allowed
            else:
                reason = detect_block(resp) or f"robots.txt unavailable ({resp.status_code})"
                raise AccessBlocked(f"{scheme}://{host}/robots.txt", resp.status_code, reason)
        return self._robots[host]

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        rules = self._rules_for(parts.scheme, parts.netloc)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        return rules is None or rules.allowed(path)

    # -- requests ---------------------------------------------------------------------------------------------

    def get(self, url: str) -> httpx.Response:
        """GET a page. Raises RobotsDisallowed or AccessBlocked; returns other statuses (404/410/3xx) as-is."""
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        host = urlsplit(url).netloc
        attempt = 0
        while True:
            self._wait_turn(host)
            self.requests_made += 1
            try:
                resp = self._http.get(url)
            except httpx.TransportError as exc:
                if attempt >= self.retries:
                    raise SourceError(f"network error for {url}: {exc}") from exc
                attempt += 1
                self.sleep(5 * attempt)
                continue
            reason = detect_block(resp)
            if reason:
                raise AccessBlocked(url, resp.status_code, reason)
            if resp.status_code >= 500 and attempt < self.retries:
                attempt += 1
                log.warning("server error, retrying", extra={"url": url, "status": resp.status_code})
                self.sleep(5 * attempt)
                continue
            return resp
