"""Find and download schedule PDFs from winnipeg.ca.

The City's site links each facility's schedule from that facility's page.
Schedule links usually point at ``/media/<id>`` (no ``.pdf`` extension) and
carry link text like "Fall September 8 - December 19, 2026 (PDF, 41KB)".

Crawl: start pages (config.json) -> every recreation page linked from their
main content -> schedule PDF links on those pages.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag

import requests
from bs4 import BeautifulSoup

USER_AGENT = "wpg-rec-schedule/1.0 (community schedule viewer; +https://github.com/)"
ALLOWED_HOSTS = {"www.winnipeg.ca", "winnipeg.ca", "legacy.winnipeg.ca"}


@dataclass
class ScheduleLink:
    url: str
    text: str


@dataclass
class FacilityPage:
    url: str
    name: str
    address: str | None = None
    schedules: list[ScheduleLink] = field(default_factory=list)


class Fetcher:
    def __init__(self, delay: float = 1.0, timeout: float = 30):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0

    def get(self, url: str) -> requests.Response:
        for attempt in range(3):
            wait = self.delay - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = self.s.get(url, timeout=self.timeout)
                if r.status_code < 500:
                    r.raise_for_status()
                    return r
            except requests.RequestException:
                if attempt == 2:
                    raise
            time.sleep(2 ** (attempt + 1))
        r.raise_for_status()
        return r


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _abs(base: str, href: str) -> str | None:
    if not href or href.startswith(("mailto:", "tel:", "javascript:")):
        return None
    url = urldefrag(urljoin(base, href))[0]
    if urlparse(url).hostname not in ALLOWED_HOSTS:
        return None
    return url


def _main(soup: BeautifulSoup):
    return soup.select_one("main") or soup.select_one("#main-content") or soup.select_one("article") or soup.body or soup


def is_schedule_link(url: str, text: str, cfg: dict) -> bool:
    path = urlparse(url).path.lower()
    t = text.lower()
    looks_pdf = bool(re.search(r"/media/\d+", path)) or path.endswith(".pdf") or "pdf" in t
    if not looks_pdf:
        return False
    if any(re.search(p, t) for p in cfg.get("exclude_link_patterns", [])):
        return False
    include = cfg.get("include_link_patterns")
    return not include or any(re.search(p, t) for p in include) or path.endswith(".pdf")


def _nearest_heading(a) -> str | None:
    h = a.find_previous(["h2", "h3", "h4"])
    return h.get_text(" ", strip=True) if h else None


def _address(main) -> str | None:
    """Best effort: first text that looks like a Winnipeg street address."""
    text = main.get_text("\n", strip=True)
    m = re.search(r"\d{1,5}\s+[A-Z][\w.' -]{2,40}\s(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Way|Crescent|Cres\.?|Place|Pl\.?)\b", text)
    return m.group(0) if m else None


def crawl(cfg: dict, fetcher: Fetcher | None = None, log=print) -> list[FacilityPage]:
    f = fetcher or Fetcher(delay=cfg.get("request_delay_seconds", 1.0))
    facilities: dict[str, FacilityPage] = {}
    to_visit: list[str] = []
    seen: set[str] = set()
    prefix = cfg.get("facility_path_prefix", "/recreation-leisure/")
    excluded_pages = [re.compile(p) for p in cfg.get("exclude_page_patterns", [])]

    def visit(url: str, discover: bool):
        if url in seen:
            return
        seen.add(url)
        try:
            r = f.get(url)
        except requests.RequestException as exc:
            log(f"  ! {url}: {exc}")
            return
        if "html" not in r.headers.get("content-type", "html"):
            return
        soup = BeautifulSoup(r.text, "html.parser")
        main = _main(soup)
        h1 = soup.find("h1")
        page_name = h1.get_text(" ", strip=True) if h1 else urlparse(url).path.rsplit("/", 1)[-1]
        for a in main.find_all("a", href=True):
            link = _abs(url, a["href"])
            if not link:
                continue
            text = a.get_text(" ", strip=True)
            if is_schedule_link(link, text, cfg):
                # On a facility page the facility is the page itself; on a
                # listing page, the heading the link sits under.
                name = page_name if not discover else (_nearest_heading(a) or page_name)
                fac = facilities.setdefault(name, FacilityPage(url=url, name=name, address=_address(main)))
                if link not in {s.url for s in fac.schedules}:
                    fac.schedules.append(ScheduleLink(link, text))
            elif discover:
                path = urlparse(link).path
                if path.startswith(prefix) and link not in seen and not any(p.search(path) for p in excluded_pages):
                    to_visit.append(link)

    for start in cfg["start_pages"]:
        log(f"start page: {start}")
        visit(start, discover=True)
    for url in cfg.get("extra_facility_pages", []):
        to_visit.append(url)
    limit = cfg.get("max_pages", 80)
    for url in to_visit[:limit]:
        visit(url, discover=False)
    if len(to_visit) > limit:
        log(f"  (stopped after {limit} pages; raise max_pages in config.json)")
    return [fac for fac in facilities.values() if fac.schedules]


def download(url: str, dest_dir: Path, fetcher: Fetcher, max_bytes: int = 15_000_000) -> Path | None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha1(url.encode()).hexdigest()[:12] + ".pdf"
    path = dest_dir / name
    r = fetcher.get(url)
    body = r.content
    if not body.startswith(b"%PDF") or len(body) > max_bytes:
        return None
    path.write_bytes(body)
    return path
