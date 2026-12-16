"""
Run this FIRST, on your own laptop (the Claude sandbox cannot reach these sites).
For each site it prints: robots.txt verdict for the paths we need, crawl-delay,
and saves 2-3 sample pages to ./recon/<site>/ so the parser can be written from real HTML.
Usage:  python recon.py                      (uses SITES below)
        python recon.py https://x.com /path1 /path2
Then paste the printed report + (if short) one saved page back into the chat.
"""
import sys, urllib.robotparser, requests, pathlib, re
from base import USER_AGENT

SITES = {
    # fill the sample paths after opening the site in a browser once
    "askapatient": ("https://www.askapatient.com", ["/", "/searchterm.asp"]),
    "drugscom":    ("https://www.drugs.com", ["/", "/comments/citalopram/"]),
    "webmd":       ("https://www.webmd.com", ["/", "/drugs/2/drug-1/citalopram-oral/details"]),
}

def check(name, base, paths):
    print(f"\n=== {name} ({base}) ===")
    rp = urllib.robotparser.RobotFileParser()
    r = requests.get(base + "/robots.txt", headers={"User-Agent": USER_AGENT}, timeout=30)
    print("robots.txt status:", r.status_code)
    rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    print("crawl-delay for us:", rp.crawl_delay(USER_AGENT))
    for l in r.text.splitlines():
        if re.search(r"(?i)^(sitemap|crawl-delay)", l): print("  ", l)
    outdir = pathlib.Path("recon") / name; outdir.mkdir(parents=True, exist_ok=True)
    for p in paths:
        ok = rp.can_fetch(USER_AGENT, base + p) if r.status_code == 200 else None
        print(f"  {p}: robots_allows={ok}")
        if ok is False: continue
        g = requests.get(base + p, headers={"User-Agent": USER_AGENT}, timeout=30)
        print(f"    GET -> {g.status_code}, {len(g.text)} bytes", "(possible bot-wall/captcha)" if g.status_code in (403, 429) or "captcha" in g.text.lower() else "")
        (outdir / (re.sub(r'\W+', '_', p).strip('_') or 'home') ).with_suffix(".html").write_text(g.text, encoding="utf-8")
    print("  ToS: open the site's Terms page and note any 'automated/scraping/robots' clause here:  ______")

if __name__ == "__main__":
    if len(sys.argv) > 2:
        check("custom", sys.argv[1], sys.argv[2:])
    else:
        for n, (b, ps) in SITES.items(): check(n, b, ps)
