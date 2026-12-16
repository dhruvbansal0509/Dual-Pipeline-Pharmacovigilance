"""
Single entry point.  Examples (always set PV_SALT and PV_USER_AGENT first):
  python run.py drugscom --limit 3          # smoke test: 3 targets
  python run.py askapatient
  python run.py mastodon --tags sertraline,citalopram
  python run.py structure data/*/raw_docs*.jsonl --out structured.csv
"""
import sys
from importlib import import_module

REG = {"drugscom": ("drugscom", "DrugsCom"), "askapatient": ("askapatient", "AskAPatient"), "mastodon": ("mastodon", "Mastodon")}

def main(a):
    if not a or a[0] not in REG | {"structure": 0}:
        sys.exit(__doc__)
    if a[0] == "structure":
        from structure import run
        out = a[a.index("--out") + 1] if "--out" in a else "structured.csv"
        ins = [x for x in a[1:] if not x.startswith("--") and x != out]
        return run(ins, out)
    mod, cls = REG[a[0]]
    C = getattr(import_module(mod), cls)
    lim = int(a[a.index("--limit") + 1]) if "--limit" in a else None
    if a[0] == "mastodon":
        C.tags = a[a.index("--tags") + 1].split(",") if "--tags" in a else []
    print("wrote", C(limit_targets=lim).run())

if __name__ == "__main__":
    main(sys.argv[1:])
