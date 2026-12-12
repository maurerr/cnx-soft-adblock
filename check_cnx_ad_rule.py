#!/usr/bin/env python3
"""
check_cnx_ad_rule.py

Fetches the latest article on cnx-software.com using curl_cffi (Chrome TLS /
HTTP/2 impersonation) and verifies that the cosmetic-filter selectors in
cnx-software.txt are still present on the page.

If the existing rule is missing or stale, detects the active AdRotate marker
and updates cnx-software.txt. Detection covers:

* Client-side loader (current): randomized apiClass on placeholder divs
  (e.g. <div class="xsussryb" data-gid="1">) from dynSettings / DOM.
* Legacy server-rendered wrappers: .<prefix>-single from inline CSS or DOM.

Exit codes: 0 = OK (unchanged or updated), 1 = error.
"""

import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Callable

from curl_cffi import requests as curl_requests

DOMAIN = "cnx-software.com"
HOME_URL = f"https://www.{DOMAIN}/"
WP_API_URL = f"{HOME_URL}wp-json/wp/v2/posts?per_page=1&_fields=link"
FEED_URL = f"{HOME_URL}feed/"
RULES_FILE = Path(__file__).resolve().parent / "cnx-software.txt"

IMPERSONATE_PROFILES = ("chrome", "chrome124", "safari", "firefox")
RETRYABLE_STATUSES = {403, 429, 500, 502, 503, 504}
REQUEST_TIMEOUT_S = 30
MAX_RETRIES = 4
BASE_BACKOFF_S = 5.0

CSS_IDENT = re.compile(r"^-?[A-Za-z_][\w\-]*$")
RULE_RE = re.compile(r"^\s*[\w.\-,]*##(?P<sel>[#.][\w\-]+)\s*$")
ARTICLE_URL_RE = re.compile(
    r"https://www\.cnx-software\.com/20\d{2}/\d{2}/\d{2}/[^/?#\"'<>]+/?"
)

# Legacy AdRotate Pro: inline responsive rule + nested wrapper divs, e.g.:
#   .grampeg-col, .grampeg-dyn, .grampeg-single { width:100%; ... }
#   <div class="grampeg grampeg-1"><div class="grampeg-single arampeg-72">
ADROTATE_CSS_RE = re.compile(
    r"\.([a-z][a-z0-9_-]*)-col,\s*\.\1-dyn,\s*\.\1-single\b"
)
ADROTATE_DOM_RE = re.compile(
    r'class="([a-z][a-z0-9_-]*)\s+\1-\d+"[^>]*>\s*<div\s+class="\1-single\b'
)
# Current AdRotate Pro: client-side loader. Placeholders are empty divs with a
# randomized apiClass (from dynSettings) and data-gid / data-aid attributes.
# Hiding that class removes ad slots before content is injected.
DYNSETTINGS_RE = re.compile(
    r"""var\s+dynSettings\s*=\s*\{[^}]*"apiClass"\s*:\s*"([a-zA-Z_][\w\-]*)"[^}]*\}""",
    re.DOTALL,
)
DYNSETTINGS_RE_ALT = re.compile(
    r"""var\s+dynSettings\s*=\s*\{[^}]*'apiClass'\s*:\s*'([a-zA-Z_][\w\-]*)'[^}]*\}""",
    re.DOTALL,
)
PLACEHOLDER_CLASS_RE = re.compile(
    r"""<div\s+[^>]*\bclass=["']([a-zA-Z_][\w\-]*)["'][^>]*\bdata-(?:gid|aid)=["']\d+["']""",
    re.IGNORECASE,
)
PLACEHOLDER_CLASS_RE_REV = re.compile(
    r"""<div\s+[^>]*\bdata-(?:gid|aid)=["']\d+["'][^>]*\bclass=["']([a-zA-Z_][\w\-]*)["']""",
    re.IGNORECASE,
)
ATTR_RE = re.compile(r'\b(id|class)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _format_failure_details(resp) -> str:
    headers = {k.lower(): v for k, v in getattr(resp, "headers", {}).items()}
    parts = [f"HTTP {resp.status_code}"]
    for hdr in ("server", "cf-mitigated", "cf-ray"):
        if hdr in headers:
            parts.append(f"{hdr}={headers[hdr]}")
    snippet = " ".join((getattr(resp, "text", "") or "").split())[:200]
    if snippet:
        parts.append(f"body={snippet!r}")
    return ", ".join(parts)


class HttpFetcher:
    def __init__(
        self,
        *,
        retries: int = MAX_RETRIES,
        base_backoff: float = BASE_BACKOFF_S,
        timeout: int = REQUEST_TIMEOUT_S,
        proxy_url: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        session_factory=curl_requests.Session,
    ) -> None:
        self.retries = retries
        self.base_backoff = base_backoff
        self.timeout = timeout
        self.proxy_url = proxy_url if proxy_url is not None else os.environ.get("PROXY_URL")
        self.sleep_fn = sleep_fn
        self.session_factory = session_factory
        self._sessions: dict[str, object] = {}

    def _get_session(self, profile: str):
        if profile not in self._sessions:
            kwargs = {"impersonate": profile}
            if self.proxy_url:
                kwargs["proxies"] = {"http": self.proxy_url, "https": self.proxy_url}
            self._sessions[profile] = self.session_factory(**kwargs)
        return self._sessions[profile]

    def close(self) -> None:
        for session in self._sessions.values():
            close = getattr(session, "close", None)
            if callable(close):
                close()
        self._sessions.clear()

    def fetch(self, url: str) -> str:
        last_err = "unknown error"
        for attempt in range(1, self.retries + 1):
            profile = IMPERSONATE_PROFILES[(attempt - 1) % len(IMPERSONATE_PROFILES)]
            session = self._get_session(profile)
            try:
                resp = session.get(
                    url,
                    timeout=self.timeout,
                    headers={
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                log(f"Attempt {attempt}/{self.retries} ({profile}) failed for {url}: {last_err}")
            else:
                if resp.status_code == 200:
                    return resp.text
                last_err = _format_failure_details(resp)
                log(f"Attempt {attempt}/{self.retries} ({profile}) failed for {url}: {last_err}")
                if resp.status_code not in RETRYABLE_STATUSES:
                    break

            if attempt < self.retries:
                delay = self.base_backoff * (2 ** (attempt - 1)) + random.uniform(0, 2.0)
                self.sleep_fn(delay)

        raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def latest_article_url(fetch_fn: Callable[[str], str]) -> str:
    # 1. WordPress REST API (lightweight JSON)
    try:
        raw = fetch_fn(WP_API_URL)
        posts = json.loads(raw)
        if isinstance(posts, list) and posts:
            link = posts[0].get("link", "")
            m = ARTICLE_URL_RE.fullmatch(link)
            if m:
                return m.group(0)
    except Exception as exc:  # noqa: BLE001
        log(f"WP API lookup failed ({exc}); falling back to RSS feed.")

    # 2. RSS feed fallback
    try:
        feed = fetch_fn(FEED_URL)
        m = re.search(rf"<link>\s*({ARTICLE_URL_RE.pattern})\s*</link>", feed)
        if m:
            return m.group(1)
    except Exception as exc:  # noqa: BLE001
        log(f"RSS feed lookup failed ({exc}); falling back to homepage.")

    # 3. Homepage HTML fallback
    home_html = fetch_fn(HOME_URL)
    m = re.search(
        rf'href="({ARTICLE_URL_RE.pattern})"\s+rel="bookmark"',
        home_html,
    )
    if m:
        return m.group(1)
    m = ARTICLE_URL_RE.search(home_html)
    if m:
        return m.group(0)

    raise RuntimeError("Could not locate latest article URL")


def all_selectors_in_html(html: str) -> set[str]:
    found: set[str] = set()
    for attr_type, dq_val, sq_val in ATTR_RE.findall(html):
        values = dq_val or sq_val
        prefix = "#" if attr_type.lower() == "id" else "."
        for token in values.split():
            if CSS_IDENT.match(token):
                found.add(f"{prefix}{token}")
    return found


def detect_adrotate_selectors(html: str) -> set[str]:
    """Return cosmetic selectors that hide current AdRotate ad slots.

    Prefers the client-side loader apiClass (placeholder divs). Falls back to
    legacy .<prefix>-single markers from inline CSS or nested DOM wrappers.
    """
    selectors: set[str] = set()

    # 1) dynSettings.apiClass (authoritative for current loader)
    for pattern in (DYNSETTINGS_RE, DYNSETTINGS_RE_ALT):
        m = pattern.search(html)
        if m:
            cls = m.group(1)
            if CSS_IDENT.match(cls):
                selectors.add(f".{cls}")
            break

    # 2) Placeholder divs with data-gid / data-aid (same class as apiClass)
    if not selectors:
        classes: set[str] = set()
        for pattern in (PLACEHOLDER_CLASS_RE, PLACEHOLDER_CLASS_RE_REV):
            classes.update(pattern.findall(html))
        for cls in classes:
            if CSS_IDENT.match(cls):
                selectors.add(f".{cls}")

    # 3) Legacy server-rendered .<prefix>-single wrappers
    if not selectors:
        prefixes = set(ADROTATE_CSS_RE.findall(html))
        if not prefixes:
            prefixes = set(ADROTATE_DOM_RE.findall(html))
        for prefix in prefixes:
            sel = f".{prefix}-single"
            if CSS_IDENT.match(f"{prefix}-single"):
                selectors.add(sel)

    return selectors


def read_current_rules(path: Path) -> set[str]:
    rules: set[str] = set()
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("!"):
                continue
            m = RULE_RE.match(line)
            if m:
                rules.add(m.group("sel"))
    except FileNotFoundError:
        pass
    return rules


def write_rules(path: Path, selectors: set[str]) -> None:
    content = "".join(f"{DOMAIN}##{sel}\n" for sel in sorted(selectors))
    path.write_text(content, encoding="utf-8")


def run_check(rules_file: Path = RULES_FILE, fetcher: HttpFetcher | None = None) -> int:
    owns_fetcher = fetcher is None
    if fetcher is None:
        fetcher = HttpFetcher()
    try:
        article_url = latest_article_url(fetcher.fetch)
        log(f"Latest article: {article_url}")

        article_html = fetcher.fetch(article_url)
        present = all_selectors_in_html(article_html)
        detected = detect_adrotate_selectors(article_html)
        current = read_current_rules(rules_file)

        log(f"Current rule selectors: {sorted(current)}")
        log(f"Detected AdRotate selectors: {sorted(detected)}")

        if current and current <= present:
            log("Existing rules still valid, no change needed.")
            return 0

        if not detected:
            log(f"ERROR: existing rules missing/stale and no AdRotate selectors detected; leaving {rules_file.name} unchanged.")
            return 1

        log(f"Existing rules missing or stale, rewriting {rules_file.name}")
        write_rules(rules_file, detected)
        return 0
    except Exception as exc:  # noqa: BLE001
        log(f"ERROR: {type(exc).__name__}: {exc}")
        return 1
    finally:
        if owns_fetcher:
            fetcher.close()


def main() -> int:
    return run_check()


if __name__ == "__main__":
    raise SystemExit(main())
