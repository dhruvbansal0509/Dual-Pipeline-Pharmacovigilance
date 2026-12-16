"""Offline end-to-end test of schema + base class using a local fake site. Run: python -m pytest -q  (or python tests/test_contract.py)"""
import json, os, sys, tempfile, threading, http.server, socketserver
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["PV_SALT"] = "test-salt"
os.environ.setdefault("PV_USER_AGENT", "pv-tests (contact: test@example.org)")   # live-request guard needs a real-looking contact
from bs4 import BeautifulSoup
from schema import RawDoc, author_hash, quarter_of
from base import Scraper

HITS = []
PAGES = {
 "/robots.txt": "User-agent: *\nDisallow: /private\nCrawl-delay: 0\n",
 "/drug/a-1": '<div class="r" id="r1" data-u="alice">Heart racing since taking it.<span class="d">2011-08-24</span></div>'
              '<div class="r" id="r2" data-u="bob">Fine drug.<span class="d">2011-09-01</span></div><a class="next" href="/drug/a-2">n</a>',
 "/drug/a-2": '<div class="r" id="r3" data-u="alice">   <span class="d">2012-01-05</span></div>'      # empty text -> must be rejected
              '<div class="r" id="r4" data-u="carol">Nausea.<span class="d">05/01/2012</span></div>',  # bad date -> rejected
 "/private/x": "secret",
}
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        HITS.append(self.path)
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404); self.end_headers()
        self.wfile.write((body or "").encode())
    def log_message(self, *a): pass

class Fake(Scraper):
    platform, version, min_delay = "askapatient", "t1", 0.0
    base = ""
    def discover(self):
        return [{"key": "drug:a", "url": self.base + "/drug/a-1", "drug": "A"}]
    def parse(self, body, t):
        s = BeautifulSoup(body, "lxml"); docs = []
        for r in s.select("div.r"):
            d = r.select_one(".d").text
            docs.append(RawDoc(doc_id=f"askapatient:{r['id']}", platform="askapatient", source_type="review",
                url=t["url"], text=r.find(string=True, recursive=False) or "", drug_hint=t["drug"],
                post_date=d, post_date_raw=d, author_hash=author_hash("askapatient", r["data-u"])))
        nxt = s.select_one("a.next")
        return docs, ([{"key": "p:" + nxt["href"], "url": self.base + nxt["href"], "drug": t["drug"]}] if nxt else [])

def test_all():
    srv = socketserver.TCPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Fake.base = f"http://127.0.0.1:{port}"
    tmp = tempfile.mkdtemp()
    out = Fake(tmp).run()
    rows = [json.loads(l) for l in open(out)]
    bad = [json.loads(l) for l in open(Path(tmp) / "askapatient" / "rejected.jsonl")]
    assert [r["doc_id"] for r in rows] == ["askapatient:r1", "askapatient:r2"], rows
    assert {b["doc_id"] for b in bad} == {"askapatient:r3", "askapatient:r4"}
    assert rows[0]["author_hash"] and "alice" not in json.dumps(rows)          # usernames never stored
    assert rows[0]["author_hash"] == author_hash("askapatient", "ALICE ")      # stable, case/space-insensitive
    n = len(HITS)
    Fake(tmp).run()                                                              # resume: checkpoint => no new fetches
    assert len(HITS) == n, "checkpoint/cache failed"
    assert quarter_of("2011-08-24") == "2011Q3"
    # robots.txt is enforced
    s = Fake(tmp).http
    try: s.get(Fake.base + "/private/x"); raise SystemExit("robots not enforced")
    except PermissionError: pass
    print("ALL CONTRACT TESTS PASSED; fetches:", n)

if __name__ == "__main__":
    test_all()
