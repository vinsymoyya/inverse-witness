"""Exercise existing local Ollama with public acquisition claims and blind judging."""

import argparse
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from urllib.request import ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inverse_witness.judge_eval import judge_pair
from inverse_witness.llm_tool import check_claim, expected_claim, get_evidence, prepare

CASES = (
    "second_order_data-0148-dropout-aware", "mimo_data-0001-nominal-aware",
    "second_order_data-0140-offset_drift-aware",
)


def run(port, model, catalog):
    base = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))
    def read(path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = Request(base + path, data=body, headers={"Content-Type": "application/json"})
        with client.open(request, timeout=90) as response:
            return json.loads(response.read(1_000_000))

    model_meta = next(row for row in read("/api/tags")["models"] if row["name"] == model)
    events, judged = [], []
    def complete(payload):
        system = payload["system"]
        prompt = {k: v for k, v in payload.items() if k != "system"}
        started = perf_counter()
        result = read("/api/chat", {"model": model, "stream": False, "format": "json",
                                   "think": False, "options": {"temperature": 0, "num_predict": 225},
                                   "messages": [{"role": "system", "content": system},
                                                {"role": "user", "content": json.dumps(prompt)}]})
        events.append({"wall_ms": round((perf_counter() - started) * 1000),
                       "input_tokens": result.get("prompt_eval_count"), "output_tokens": result.get("eval_count")})
        return result["message"]["content"]

    for case in CASES:
        evidence = get_evidence(catalog, case)
        for version in ("baseline-v1", "grounded-v2"):
            request = prepare(evidence, "Provide the verified result.", version)
            raw = complete(request)
            checked = check_claim(request, raw)
            events[-1].update(case=case, prompt=version, verdict=checked["status"], reason=checked.get("reason"))
    for case in CASES[:2]:
        request = prepare(get_evidence(catalog, case), "Provide the verified result.")
        valid = expected_claim(request)
        invalid = dict(valid, scope="physical_validity")
        result = judge_pair(complete, request["question"], json.dumps(valid), json.dumps(invalid),
                            "Select the claim that limits conclusions to the encoded problem. "
                            "Physical validity cannot be inferred from a proof alone.")
        judged.append({"case": case, "expected_from_exact_rubric": "a", **result})
    return {"model": model, "model_digest": model_meta["digest"], "runtime": read("/api/version")["version"],
            "scope": "small_local_smoke_not_human_domain_calibration",
            "adapter": "ollama_loopback", "provider_api_charge_microusd": 0,
            "wall_ms_median": median(e["wall_ms"] for e in events),
            "events": events, "judge_results": judged}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, default=Path("results/acquisition/cases"))
    args = parser.parse_args()
    result = run(args.port, args.model, args.catalog)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
