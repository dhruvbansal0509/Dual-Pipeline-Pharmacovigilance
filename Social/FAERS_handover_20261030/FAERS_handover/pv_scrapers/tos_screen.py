"""tos_screen.py - automate the FIRST PASS of the per-site permission check (Handoff_v3 s.8, class 1/2/3).

What it does, per site, with at most ~5 polite requests (honest User-Agent, robots obeyed, no retries):
  1. GET /robots.txt        -> verdict for the paths we need (urllib.robotparser) + any Crawl-delay
  2. GET homepage           -> find links that look like Terms / Legal / User agreement
  3. GET up to 3 of those    -> split into sentences, keep those that mention automated access,
                               scraping, crawling, robots, data mining, AI training, commercial use,
                               written permission, API
  4. write tos_records/<site>.md: verbatim sentences, robots lines, bot-wall evidence, and a SUGGESTED
     class. The file ends with a DECISION line that only a human fills in.

What it CANNOT do (by design):
  * It cannot grant authorization. A suggestion of "CANDIDATE" means "no ban sentence found by keyword
    matching"; the terms may still ban scraping in wording the keywords miss. Class 2 (silent) needs
    your supervisor's sign-off, as in Handoff_v3.
  * It does not touch a site that answered robots.txt with 401/403, or any path robots disallows.
  * No proxy rotation, no captcha bypass, no UA spoofing. A 401/403/429 or a captcha page = DROPPED.

Usage (from the project folder, with PV_USER_AGENT set to a real contact email):
    python tos_screen.py                  # all sites in SITES
    python tos_screen.py webmd healthboards
    python tos_screen.py medhelp=https://www.medhelp.org/<terms page you copied from your browser>
Never pass --help (the project convention).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
import urllib.robotparser
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

# site -> (base url, paths we would actually fetch if permitted). Edit after you have looked once in a browser.
SITES = {
    "webmd": ("https://www.webmd.com", ["/drugs/2/drug-1/citalopram-oral/details"]),
    "healthboards": ("https://www.healthboards.com", ["/boards/"]),
    "medhelp": ("https://www.medhelp.org", ["/forums/"]),
    "patientinfo": ("https://patient.info", ["/forums"]),
    "askapatient": ("https://www.askapatient.com", ["/"]),
    "drugscom": ("https://www.drugs.com", ["/comments/citalopram/"]),
    "mastodon": ("https://mastodon.social", ["/api/v1/timelines/tag/sertraline"]),
}

MAX_TERMS_PAGES = 3
TERMS_LINK_RE = re.compile(r"(terms|conditions|legal|user[-_ ]?agreement|tos\b|acceptable[-_ ]?use|disclaimer)", re.I)
TERMS_HREF_RE = re.compile(r"(terms-(and-)?conditions|terms-of-(use|service)|/terms|conditions-of-use|user-?agreement|/tos\b|/legal|acceptable-?use)", re.I)
MIN_TERMS_CHARS = 1500          # shorter text = a JavaScript shell or an index page, not the terms
AUTOMATED_RE = re.compile(
    r"(scrap|crawl|spider|robot|\bbots?\b|automated|automatic means|data[- ]mining|text and data mining|harvest|"
    r"machine learning|artificial intelligence|\bAI\b|extract)", re.I)
BAN_RE = re.compile(r"(prohibit|not permitted|must not|may not|shall not|forbidden|strictly|no right|unauthori[sz]ed|"
                    r"you agree not|do not|cannot|reserve[sd]? all rights)", re.I)
PERMISSION_RE = re.compile(r"(written (permission|consent)|prior consent|authori[sz]ed in writing|\bAPI\b|"
                           r"public api|developer|contact us)", re.I)
COMMERCIAL_RE = re.compile(r"(commercial|non-commercial|research|academic)", re.I)
USE_LIMIT_RE = re.compile(r"(personal,? non-?commercial|single copy|not expressly permitted|rights not expressly granted|"
                          r"all rights (are )?reserved|without (our |prior )?(written )?(permission|consent)|reproduce|redistribut)", re.I)
WALL_RE = re.compile(r"(captcha|access denied|are you a (robot|human)|unusual traffic|verify you are)", re.I)


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.;:!?])\s+(?=[A-Z\"'(])", text) if s.strip()]


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", unescape(html))


def find_terms_links(html: str, base: str) -> list[str]:
    out, seen = [], set()
    for m in re.finditer(r'(?is)<a\b[^>]*href\s*=\s*["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', html):
        href, label = m.group(1).strip(), html_to_text(m.group(2))
        if TERMS_HREF_RE.search(href) or (len(label) <= 40 and TERMS_LINK_RE.search(label) and not re.search(r"glossary|dictionary", href, re.I)):
            if href.lower().startswith(("mailto:", "javascript:")):
                continue
            u = urljoin(base + "/", href)
            if u.startswith(base) and u not in seen:      # same site only
                seen.add(u)
                out.append(u)
    # terms/conditions pages first, privacy pages last
    out.sort(key=lambda u: (0 if re.search(r"terms|conditions|tos|user-?agreement", u, re.I) else 1, len(u)))
    return out


def scan_terms(text: str) -> list[dict]:
    """Sentences that mention automated access/data mining/AI/commercial use, with flags. Verbatim."""
    hits = []
    for s in split_sentences(text):
        auto, lim = bool(AUTOMATED_RE.search(s)), bool(USE_LIMIT_RE.search(s))
        if (auto or lim) and len(s) < 700:
            hits.append({"sentence": s, "ban": auto and bool(BAN_RE.search(s)), "permission": bool(PERMISSION_RE.search(s)),
                         "commercial_word": bool(COMMERCIAL_RE.search(s)), "use_limit": lim})
    return hits


def robots_verdict(status: int | None, text: str, ua: str, base: str, paths: list[str]) -> dict:
    """status None = request failed. 401/403/failure => fail closed (site DROPPED)."""
    if status is None or status in (401, 403):
        return {"status": status, "blocked": True, "paths": {p: False for p in paths}, "crawl_delay": None, "lines": []}
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(text.splitlines() if status == 200 else [])          # 404 etc.: no rules published (still not a permission)
    lines = [l.strip() for l in text.splitlines()
             if re.match(r"(?i)\s*(user-agent|disallow|allow|crawl-delay|sitemap)\s*:", l)][:80]
    return {"status": status, "blocked": False, "paths": {p: rp.can_fetch(ua, base + p) for p in paths},
            "crawl_delay": rp.crawl_delay(ua), "lines": lines}


def classify(robots: dict, wall: str | None, term_hits: list[dict], terms_found: bool) -> tuple[str, str]:
    """Return (suggestion, reason). NEVER 'allowed': at best CANDIDATE, which still needs a human decision."""
    if robots["blocked"]:
        return "DROPPED", f"robots.txt unreachable or refused (status {robots['status']}): fail closed"
    if wall:
        return "DROPPED", f"bot-wall evidence: {wall}"
    if robots["paths"] and not all(robots["paths"].values()):
        no = [p for p, ok in robots["paths"].items() if not ok]
        return "DROPPED", f"robots.txt disallows: {', '.join(no)}"
    bans = [h for h in term_hits if h["ban"] and re.search(
        r"(scrap|crawl|spider|robot|\bbots?\b|automated|automatic means|data[- ]mining|harvest|extract)", h["sentence"], re.I)]
    if bans:
        return "CLASS 1 (ban found: do not use unless written permission)", f"{len(bans)} sentence(s) restrict automated access"
    if not terms_found:
        return "UNDECIDED (no terms page found by the script)", "open the site's terms by hand"
    limits = [h for h in term_hits if h.get("use_limit")]
    if limits and not any(h["permission"] for h in term_hits):
        return ("CLASS 2 DOUBTFUL (no automated-access sentence, but content use is limited to personal/single-copy use)",
                f"{len(limits)} use-limiting sentence(s): bulk collection is probably outside the grant; ask for written permission")
    if any(h["permission"] for h in term_hits):
        return "CLASS 3? (permission/API wording present: read it)", "wording mentions permission or an API"
    return ("CLASS 2 CANDIDATE (terms silent on automated access by keyword scan)",
            "needs supervisor sign-off; keyword scan can miss wording")


def render_record(site: str, base: str, when: str, ua: str, robots: dict, wall: str | None, terms_urls: list[str],
                  term_hits: dict[str, list[dict]], suggestion: str, reason: str) -> str:
    L = [f"# tos_records/{site}.md  (DRAFT written by tos_screen.py, {when})", "",
         f"- site: {base}", f"- user-agent used: {ua}",
         f"- SUGGESTED CLASS: **{suggestion}**", f"- reason: {reason}", "",
         "## robots.txt", f"- HTTP status: {robots['status']}", f"- crawl-delay for us: {robots['crawl_delay']}"]
    L += [f"- {p}: {'allowed' if ok else 'DISALLOWED'}" for p, ok in robots["paths"].items()]
    L += ["", "```"] + (robots["lines"] or ["(no rules retrieved)"]) + ["```", "", "## bot-wall check", f"- {wall or 'none seen'}",
                                                                         "", "## terms pages read"]
    L += [f"- {u}" for u in terms_urls] or ["- none found"]
    L += ["", "## sentences mentioning automated access, data mining, AI or commercial use (verbatim)"]
    any_hit = False
    for u, hits in term_hits.items():
        for h in hits:
            any_hit = True
            tag = "BAN-WORDING" if h["ban"] else ("PERMISSION-WORDING" if h["permission"] else ("USE-LIMIT" if h.get("use_limit") else "mention"))
            L.append(f"- [{tag}] ({u}) \"{h['sentence']}\"")
    if not any_hit:
        L.append("- none matched. This is NOT proof the terms allow scraping: read the page.")
    L += ["", "## HUMAN DECISION (the script never fills this)",
          "- read the terms yourself; confirm or overturn the suggestion", "- DECISION: ______   class: ______   date: ______   signed-off by: ______", ""]
    return "\n".join(L)


def default_getter(ua: str):
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = ua

    def get(url: str):
        try:
            r = s.get(url, timeout=30, allow_redirects=True)
            if (r.encoding or "").lower() == "iso-8859-1" and "charset" not in r.headers.get("content-type", "").lower():
                r.encoding = "utf-8"                  # requests' default guess garbles UTF-8 pages (Ã‚ in the record)
            return r.status_code, r.text
        except requests.RequestException as e:
            # status None is a NETWORK failure (DNS, TLS, timeout, proxy), not a site refusal: show which
            print(f"  [network error] {url}: {type(e).__name__}: {str(e)[:160]}")
            return None, ""
    return get


def wall_evidence(status: int | None, body: str) -> str | None:
    if status in (401, 403, 429):
        return f"HTTP {status}"
    if status == 200 and len(body) < 500:
        return f"tiny page ({len(body)} bytes)"
    if status == 200 and WALL_RE.search(html_to_text(body)[:3000]):
        return "captcha/verification wording on page"
    return None


def screen_site(site: str, base: str, paths: list[str], getter, ua: str, out_dir: Path, now: str | None = None,
                extra_terms: list[str] | None = None) -> dict:
    when = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    paths = list(dict.fromkeys(["/"] + list(paths)))          # the homepage is fetched too, so robots must allow it
    st, txt = getter(base + "/robots.txt")
    robots = robots_verdict(st, txt, ua, base, paths)
    wall, terms_urls, hits, thin = None, [], {}, []
    if not robots["blocked"] and robots["paths"]["/"]:
        hs, hb = getter(base + "/")
        wall = wall_evidence(hs, hb)
        if hs == 200 and not wall:
            given = [u for u in (extra_terms or []) if u.startswith(base)]       # you pasted these: read them first
            found = [u for u in find_terms_links(hb, base) if u not in given]
            for u in (given + found)[:max(MAX_TERMS_PAGES, len(given))]:
                ts, tb = getter(u)
                if ts == 200:
                    n = len(html_to_text(tb))
                    if n < MIN_TERMS_CHARS:
                        thin.append(f"{u}  ({n} chars: too short, probably JavaScript-rendered; read it in a browser)")
                        continue
                    terms_urls.append(f"{u}  ({n} chars of text read)")
                    hits[u] = scan_terms(html_to_text(tb))
    all_hits = [h for v in hits.values() for h in v]
    suggestion, reason = classify(robots, wall, all_hits, bool(terms_urls))
    if thin and not terms_urls:
        suggestion, reason = "UNDECIDED (terms page text too short to judge)", "; ".join(thin)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{site}.md").write_text(render_record(site, base, when, ua, robots, wall, terms_urls, hits, suggestion, reason),
                                        encoding="utf-8")
    return {"site": site, "suggestion": suggestion, "reason": reason, "terms_pages": len(terms_urls), "thin_pages": len(thin)}


def main(argv=None, getter=None, out_dir="tos_records") -> int:
    ua = os.environ.get("PV_USER_AGENT", "")
    if "@" not in ua or "SET_EMAIL_HERE" in ua:
        print("STOP: set PV_USER_AGENT with a real contact email first.")
        return 2
    raw = list(argv if argv is not None else sys.argv[1:])
    extra: dict[str, list[str]] = {}
    for a in raw:
        if "=" in a:                              # site=https://site/terms  (a Terms URL copied from your browser)
            k, v = a.split("=", 1)
            extra.setdefault(k, []).append(v)
    names = list(dict.fromkeys([a.split("=", 1)[0] for a in raw])) or list(SITES)
    bad = [n for n in names if n not in SITES]
    if bad:
        print("STOP: unknown site name(s):", ", ".join(bad), "| known:", ", ".join(SITES))
        return 2
    if getter is None:
        try:                                   # use the OS certificate store (certificate checking stays ON)
            import truststore
            truststore.inject_into_ssl()
        except ImportError:
            pass
    g = getter or default_getter(ua)
    for n in names:
        base, paths = SITES[n]
        r = screen_site(n, base, paths, g, ua, Path(out_dir), extra_terms=extra.get(n))
        print(f"{n:13s} {r['suggestion']}  [{r['reason']}]  terms pages read: {r['terms_pages']}")
    print("Drafts are in", out_dir, "- they are suggestions; the DECISION line is yours (class 2 needs supervisor sign-off).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
