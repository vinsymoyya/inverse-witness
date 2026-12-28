"""Recompute GPT-4 pairwise agreement using pinned MT-Bench expert judgments."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inverse_witness.judge_eval import agreement, flip

SOURCE = "https://huggingface.co/datasets/lmsys/mt_bench_human_judgments/tree/3705e25d43fc7cc8bfb1793e76f0e10d61aa9c14"


def normalize(row):
    model_a, model_b = row["model_a"], row["model_b"]
    label = {"model_a": "a", "model_b": "b", "tie": "tie",
             "tie (inconsistent)": "abstain"}[row["winner"]]
    if model_b < model_a:
        model_b, model_a, label = model_a, model_b, flip(label)
    return (row["question_id"], row["turn"], model_a, model_b), label


def calibrate(human_path, judge_path):
    human_bytes, judge_bytes = human_path.read_bytes(), judge_path.read_bytes()
    humans, judges = json.loads(human_bytes), json.loads(judge_bytes)
    voters = defaultdict(dict)
    for vote in humans:
        if vote["judge"].startswith("expert"):
            key, label = normalize(vote)
            if vote["judge"] in voters[key]:
                raise ValueError("Duplicate expert opinion on one pair")
            voters[key][vote["judge"]] = label
    gpt = {}
    for vote in judges:
        if not isinstance(vote["judge"], list) or len(vote["judge"]) != 2 or vote["judge"][0] != "gpt-4" or not vote["judge"][1].startswith("pair"):
            raise ValueError("Unexpected judge")
        key, label = normalize(vote)
        if key in gpt:
            raise ValueError("Duplicate GPT-4 vote")
        gpt[key] = label
    matched, split = [], Counter()
    for key, labels in sorted(voters.items()):
        if key not in gpt:
            split["missing_judge"] += 1
            continue
        counts = Counter(labels.values())
        label, n = counts.most_common(1)[0]
        if n * 2 <= len(labels):
            split["no_strict_expert_majority"] += 1
            continue
        matched.append({"case_id": "/".join(map(str, key)), "cluster": str(key[0]),
                        "label": label, "winner": gpt[key], "expert_votes": dict(counts)})
    return {"source": SOURCE, "license": "CC-BY-4.0", "judge": "archived GPT-4 pairwise prompts",
            "human_rows": len(humans), "judge_rows": len(judges), "expert_pairs": len(voters),
            "exclusions": dict(split), "human_sha256": sha256(human_bytes).hexdigest(),
            "judge_sha256": sha256(judge_bytes).hexdigest(),
            "method": "Strict majority of expert votes. Position inconsistency counts as abstention.",
            "stats": agreement(matched), "pairs": matched}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("human", type=Path)
    parser.add_argument("judge", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = calibrate(args.human, args.judge)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["stats"], indent=2))
