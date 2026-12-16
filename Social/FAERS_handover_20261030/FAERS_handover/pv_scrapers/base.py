"""
Polite HTTP + scraper skeleton shared by every site wrapper.

Design rules (why):
 1. fetch and parse are SEPARATE. fetch() saves raw responses to disk; parse() is a pure
    function of (raw text, target). So a parser can be fixed from a saved HTML sample
    with no network -- essential when helpers work in free-tier chats without web access.
 2. Honest identification, robots.txt obeyed, rate-limited, Retry-After honoured.
    NO proxy rotation, NO captcha bypass, NO UA spoofing. If a site blocks us, we drop
    the site (documented in the brief), we do not circumvent.
 3. Resumable: a checkpoint file remembers finished targets.
 4. Output is validated against schema.RawDoc before it is written.
"""
from __future__ import annotations
import gzip, hashlib, json, os, random, time, urllib.robotparser
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import urlparse

import requests

from schema import RawDoc, SCRAPER_SCHEMA_VERSION, now_utc

# EDIT: put a real project contact so site owners can reach us.
USER_AGENT = os.environ.get(
    "PV_USER_AGENT",
    "NMIMS-DDA3-PV-Research/0.1 (academic, non-commercial; contact: SET_EMAIL_HERE)",
)


class PoliteSession:
    def __init__(self, cache_dir: Path, min_delay: float = 3.0, jitter: float = 1.5,
                 max_retries: int = 4, timeout: int = 30, respect_robots: bool = True):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_delay, self.jitter = min_delay, jitter
        self.max_retries, self.timeout = max_retries, timeout
        self.respect_robots = respect_robots
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
        self._last = 0.0
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    # ---- robots.txt -------------------------------------------------
    def _rp(self, url: str) -> urllib.robotparser.RobotFileParser:
        host = "{0.scheme}://{0.netloc}".format(urlparse(url))
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.s.get(host + "/robots.txt", timeout=self.timeout)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
                if r.status_code in (401, 403):      # robots unreachable-by-policy => treat as disallow
                    rp.parse(["User-agent: *", "Disallow: /"])
            except requests.RequestException:
                rp.parse(["User-agent: *", "Disallow: /"])   # fail closed
            self._robots[host] = rp
        return self._robots[host]

    def allowed(self, url: str) -> bool:
        return (not self.respect_robots) or self._rp(url).can_fetch(USER_AGENT, url)

    def crawl_delay(self, url: str) -> float:
        d = self._rp(url).crawl_delay(USER_AGENT)
        return float(d) if d else 0.0

    # ---- cache ------------------------------------------------------
    def _path(self, url: str, params: dict | None) -> Path:
        key = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
        return self.cache_dir / key[:2] / f"{key}.gz"

    def get(self, url: str, params: dict | None = None, use_cache: bool = True,
            headers: dict | None = None) -> tuple[str, Path]:
        """Return (body_text, cache_path). Raises PermissionError if robots disallows."""
        p = self._path(url, params)
        if use_cache and p.exists():
            return gzip.decompress(p.read_bytes()).decode("utf-8", "replace"), p
        if "SET_EMAIL_HERE" in USER_AGENT or "@" not in USER_AGENT:
            raise PermissionError("Set PV_USER_AGENT with a REAL contact email before any live request (see LAPTOP_CHECKPOINT.md, blocker B1).")
        if not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        wait = max(self.min_delay, self.crawl_delay(url)) + random.uniform(0, self.jitter)
        for attempt in range(self.max_retries + 1):
            gap = time.time() - self._last
            if gap < wait:
                time.sleep(wait - gap)
            self._last = time.time()
            try:
                r = self.s.get(url, params=params, headers=headers, timeout=self.timeout)
            except requests.RequestException:
                if attempt == self.max_retries:
                    raise
                time.sleep(2 ** attempt * 5)
                continue
            if r.status_code == 200:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(gzip.compress(r.text.encode("utf-8")))
                return r.text, p
            if r.status_code in (403, 401):
                raise PermissionError(f"{r.status_code} from {url}: blocked. Do NOT circumvent; report it.")
            if r.status_code == 404:
                raise FileNotFoundError(url)
            if r.status_code in (429, 500, 502, 503, 504):
                ra = r.headers.get("Retry-After")
                time.sleep(float(ra) if ra and ra.isdigit() else 2 ** attempt * 10)
                continue
            r.raise_for_status()
        raise RuntimeError(f"gave up on {url}")


class Checkpoint:
    """Append-only (one key per line). The old version rewrote the whole JSON list on every add():
    O(n^2) disk writes, ~GBs at the 20k-target scale of an all-drugs crawl."""
    def __init__(self, path: Path):
        self.path = Path(path)
        self.done: set[str] = set()
        if self.path.exists():
            txt = self.path.read_text(encoding="utf-8")
            if txt.lstrip().startswith("["):                  # legacy format
                self.done = set(json.loads(txt))
            else:
                self.done = {l for l in txt.splitlines() if l}

    def __contains__(self, k: str) -> bool:
        return k in self.done

    def add(self, k: str):
        if k in self.done:
            return
        self.done.add(k)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(k.replace("\n", " ") + "\n")


class Scraper(ABC):
    """Subclass per site. Implement discover() and parse(); fetch logic comes free."""
    platform: str = ""
    version: str = "0.1"
    min_delay: float = 3.0

    def __init__(self, out_dir: str | Path = "data", limit_targets: int | None = None):
        self.out = Path(out_dir) / self.platform
        self.out.mkdir(parents=True, exist_ok=True)
        self.http = PoliteSession(self.out / "raw_cache", min_delay=self.min_delay)
        self.ckpt = Checkpoint(self.out / "checkpoint.json")
        self.limit_targets = limit_targets

    @abstractmethod
    def discover(self) -> Iterable[dict]:
        """Yield targets, e.g. {'key': 'drug:citalopram', 'url': ..., 'params': {...}}.
        Targets must come from the SITE's own index (A-Z lists, tag pages), never from FAERS:
        the two pipelines must stay independent."""

    @abstractmethod
    def parse(self, body: str, target: dict) -> tuple[list[RawDoc], list[dict]]:
        """PURE function. Return (docs, follow_up_targets) e.g. next-page links."""

    # ------------------------------------------------------------------
    max_blocked = 5          # consecutive 401/403/robots refusals before we abandon the site

    def run(self) -> Path:
        out_file = self.out / "raw_docs.jsonl"
        bad_file = self.out / "rejected.jsonl"
        blk_file = self.out / "blocked.jsonl"
        # resume safety: a crash between writing docs and checkpointing must not duplicate rows
        seen: set[str] = set()
        for f in (out_file, bad_file):
            if f.exists():
                seen |= {r["doc_id"] for r in iter_jsonl(f)}
        queue = list(self.discover())
        n_done = blocked = 0
        with out_file.open("a", encoding="utf-8") as fo, bad_file.open("a", encoding="utf-8") as fb, \
                blk_file.open("a", encoding="utf-8") as fk:
            while queue:
                t = queue.pop(0)
                if t["key"] in self.ckpt:
                    continue
                if self.limit_targets and n_done >= self.limit_targets:
                    break
                try:
                    body, cpath = self.http.get(t["url"], t.get("params"), headers=t.get("headers"))
                except FileNotFoundError:
                    self.ckpt.add(t["key"]); continue
                except PermissionError as e:             # robots / 401 / 403: log, never circumvent
                    fk.write(json.dumps({"key": t["key"], "url": t["url"], "why": str(e)}) + "\n"); fk.flush()
                    blocked += 1
                    if blocked >= self.max_blocked:
                        raise PermissionError(f"{self.platform}: {blocked} consecutive refusals; stopping. "
                                              "Drop this site and report it (see blocked.jsonl).") from e
                    continue                              # not checkpointed: retried only after a human fixes it
                blocked = 0
                docs, more = self.parse(body, t)
                for d in docs:
                    if d.doc_id in seen:
                        continue
                    seen.add(d.doc_id)
                    d.scraped_at, d.scraper_version, d.raw_path = now_utc(), f"{self.version}/s{SCRAPER_SCHEMA_VERSION}", str(cpath)
                    errs = d.validate()
                    (fb if errs else fo).write(json.dumps({**d.to_row(), **({"_errors": errs} if errs else {})}, ensure_ascii=False) + "\n")
                fo.flush(); fb.flush()
                queue = more + queue            # depth-first: finish a drug before the next
                self.ckpt.add(t["key"])
                n_done += 1
        return out_file


def iter_jsonl(path: Path) -> Iterator[dict]:
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)
