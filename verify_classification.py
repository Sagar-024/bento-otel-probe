"""Option C conformance test runner.

Runs the strict Bento-doc-grounded validator (send_to_bento.BentoOtelValidator)
over every generated trace and asserts the experiment's expectations:

  conformant_ok           must be CONFORMANT         (0 error-level issues)
  anti_wrong_keys         must be NON-CONFORMANT     (>=1 error)
  anti_bad_encoding       must be NON-CONFORMANT     (>=1 error)
  anti_missing_semantics  must be NON-CONFORMANT     (>=1 error)

This is the deliverable "tested against 3 anti-pattern traces": a validator
that cannot tell the healthy control apart from the anti-patterns is useless,
and one that flags the healthy control is over-strict.

Usage:  python verify_classification.py
        python verify_classification.py --json
"""

import argparse
import json
import sys
from pathlib import Path

from send_to_bento import BentoOtelValidator, TRACES_PATH

EXPECT = {
    "conformant_ok": {"conformant": True},
    "anti_wrong_keys": {"conformant": False},
    "anti_bad_encoding": {"conformant": False},
    "anti_missing_semantics": {"conformant": False},
}


def main():
    parser = argparse.ArgumentParser(description="Run the Option C conformance tests.")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    validator = BentoOtelValidator()
    rows = []
    failures = []

    for path in sorted(TRACES_PATH.glob("*.json")):
        name = path.stem
        payload = json.loads(path.read_text(encoding="utf-8"))
        result = validator.validate(payload)
        expected = EXPECT.get(name)
        expected_conformant = expected["conformant"] if expected else None

        if expected_conformant is not None:
            if result["conformant"] != expected_conformant:
                failures.append(
                    f"{name}: expected conformant={expected_conformant}, "
                    f"got conformant={result['conformant']}"
                )
            status = ("PASS" if result["conformant"] == expected_conformant
                      else "FAIL")
        else:
            status = "?"  # unknown trace: reported, not asserted

        rows.append({
            "trace": name,
            "expected": expected_conformant,
            "conformant": result["conformant"],
            "errors": result["errors"],
            "warns": result["warns"],
            "issues": result["issues"],
            "status": status,
        })

    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"{'trace':24s} {'expected':10s} {'result':13s} {'err':>3s} "
              f"{'warn':>4s}  status")
        print("-" * 62)
        for r in rows:
            exp = "conformant" if r["expected"] else ("non-conformant"
                                                      if r["expected"] is False else "any")
            res = "CONFORMANT" if r["conformant"] else "NON-CONFORMANT"
            print(f"{r['trace']:24s} {exp:10s} {res:13s} {r['errors']:3d} "
                  f"{r['warns']:4d}  {r['status']}")
        print()
        for r in rows:
            if r["issues"]:
                print(f"[{r['trace']}] rule highlights")
                for i in r["issues"]:
                    if i["level"] in ("error", "warn"):
                        print(f"   {i['level']:>5} {i['rule']}[{i['scope']}] "
                              f"({i['doc']}) span={i['span']}: {i['message']}")
                print()

    print(f"v{'=' * 46}")
    print(f"conformance tests: {len(rows) - len(failures)}/{len(rows)} passed")
    if failures:
        print("failures:")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()