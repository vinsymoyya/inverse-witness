"""Re-execute the published replay and check reproducibility without network access."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inverse_witness.judge_eval import agreement
from inverse_witness.llm_eval import replay
from inverse_witness.redteam import run_checks


def verify(catalog, published, scratch):
    with TemporaryDirectory(dir=scratch) as directory:
        output = Path(directory)
        checks = run_checks(catalog, output)
        if not all(checks.values()):
            raise AssertionError("A declared red-team check failed")
        report = replay(catalog, output, checks)
        for name in ("config.json", "summary.json", "events.csv"):
            if (output / name).read_text(encoding="utf-8") != (published / name).read_text(encoding="utf-8"):
                raise AssertionError(f"Replay artifact differs: {name}")
    document = json.loads((published / "judge-calibration.json").read_text(encoding="utf-8"))
    if agreement(document["pairs"]) != document["stats"]:
        raise AssertionError("Archived judge agreement summary differs")
    print(f"Verified {report['days']} simulated days, {report['requests']} events, "
          f"{len(checks)} red-team checks, and {document['stats']['pairs']} recorded judge pairs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("results/acquisition/cases"))
    parser.add_argument("--published", type=Path, default=Path("results/llm-eval"))
    parser.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    verify(args.catalog, args.published, args.scratch)
