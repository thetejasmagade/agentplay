# SPDX-License-Identifier: MIT
"""CI's check of the web benchmark's reference agent (SPEC-032 WEB-015).

    python scripts/web_bench_ci.py runs/agentplay-web-basics-1.0.0/web-reference/submission.json

Exits 0 when the submission verifies against its logs and the suite's lock (site hashes
included) and scores exactly 1 on every task and seed; prints what differs otherwise.
"""

import json
import sys
from pathlib import Path

from agentplaykit import bench


def main(argv: list) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    path = Path(argv[1])
    problems = bench.verify(path)
    sub = json.loads(path.read_text(encoding="utf-8"))
    if sub["partial"] or not sub["score"] or sub["score"]["value"] != 1.0:
        problems.append(f"combined score {sub['score']}, expected exactly 1")
    for task in sub["tasks"]:
        for run in task["runs"]:
            if run["value"] != 1.0:
                problems.append(f"{task['id']} seed {run['seed']}: {run['value']}, expected 1")
    for p in problems:
        print(p)
    if not problems:
        runs = sum(len(t["runs"]) for t in sub["tasks"])
        print(f"ok: the reference scores 1 on all {runs} runs of {sub['suite']['name']}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
