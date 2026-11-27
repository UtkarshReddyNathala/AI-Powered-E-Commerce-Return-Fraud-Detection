"""Runs every check script in order (`make smoke`) and prints a pass/fail summary.
Pass part of a name to run only some checks: python scripts/smoke.py pipeline
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
CHECKS = [
    "verify_services.py",  # 1. every service is running and healthy
    "verify_return_flow.py",  # 2. a customer can order and return an item
    "verify_frontend.py",  # 3. the shop website and login work
    "verify_ai_call.py",  # 4. one real AI call is made, traced and saved
    "verify_retries.py",  # 5. a crashing case goes to a human after 3 tries
    "verify_pipeline.py",  # 6. the full 10-step agent review works
    "verify_audit_chain.py",  # 7. nobody has changed the audit log
    "verify_security.py",  # 8. prompt injection cannot trick the agents
    "verify_reviewer.py",  # 9. the human reviewer workflow works
]


def main() -> None:
    """Run the checks one by one and print a summary."""
    only = sys.argv[1:]
    results = {}
    for name in CHECKS:
        if only and not any(o in name for o in only):
            continue
        print(f"\n{'=' * 60}\n{name}\n{'=' * 60}")
        t0 = time.time()
        rc = subprocess.run([sys.executable, str(HERE / name)]).returncode
        results[name] = (rc == 0, round(time.time() - t0, 1))

    print(f"\n{'=' * 60}\nSMOKE SUMMARY\n{'=' * 60}")
    ok = True
    for name, (passed, secs) in results.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name:26} {secs:>6}s")
        ok = ok and passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
