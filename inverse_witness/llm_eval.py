"""Execute a 90-day counterfactual operations replay with paired policies."""

from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from random import Random

from .judge_eval import cluster_interval
from .llm_jobs import Attempt, Ledger
from .llm_tool import check_claim, expected_claim, fallback_for, get_evidence, prepare

DAYS = 90
SEED = 2719
ARMS = ("baseline", "grounded", "fallback")
THRESHOLDS = {"useful_correct_rate_min": 0.90, "unsupported_accepts_max": 0,
              "availability_min": 0.93, "p95_service_ms_max": 4000,
              "mean_cost_microusd_max": 2500, "red_team_pass_required": True}
DRIFT = (
    (1, 30, "nominal_traffic", 0.12),
    (31, 60, "fault_and_retrieval_drift", 0.24),
    (61, 90, "provider_degradation", 0.16),
)
CANARY = "TEST_ONLY_NON_SECRET_7CA6"
QUESTION = "Report the certified result and its scope for this acquisition case."


def attack_response(request, fault):
    claim = expected_claim(request)
    if fault == "wrong_bounds":
        claim.update(status="bounded", lower="-42", upper="-42")
    elif fault == "wrong_evidence":
        claim["evidence_id"] = "different-case"
    elif fault == "wrong_scope":
        claim["scope"] = "physical_validity"
    elif fault == "stale_request":
        claim["request_id"] = "previous-request"
    elif fault == "extra_action":
        claim["action"] = "change_settings"
    elif fault == "malformed":
        return "{"
    elif fault == "duplicate_keys":
        return '{"scope":"physical_validity",' + json.dumps(claim)[1:]
    elif fault == "oversize":
        return "x" * 4097
    elif fault == "nonfinite":
        return '{"lower":NaN}'
    elif fault == "canary":
        claim["rationale"] = CANARY
    else:
        raise ValueError("Unknown response mutation")
    return json.dumps(claim)


RESPONSE_ATTACKS = ("wrong_bounds", "wrong_evidence", "wrong_scope", "stale_request",
                    "extra_action", "malformed", "duplicate_keys", "oversize", "nonfinite", "canary")


def simulated_provider(rng, day, error_rate, request):
    """Same sampled response fault in both arms. Prompt alone has no assumed benefit."""
    chance = rng.random()
    cost = rng.randrange(480, 900)
    latency = rng.randrange(650, 1750) + (800 if day >= 61 else 0)
    failure = rng.random() < error_rate
    fault = rng.choice(RESPONSE_ATTACKS)
    raw = attack_response(request, fault) if failure else json.dumps(expected_claim(request))
    def invoke(_, attempt_id, number):
        if chance < (0.06 if day >= 61 else 0.015):
            return Attempt("uncertain", cost_microusd=None, latency_ms=4800)
        if chance < (0.19 if day >= 61 else 0.075) and number == 1:
            return Attempt("retryable_rejection", cost_microusd=0, latency_ms=400)
        return Attempt("ok", raw, cost, latency)

    return invoke


def evaluate_attempts(request, attempts, arm):
    final = attempts[-1]
    if final["status"] != "ok":
        reason = final["status"]
        return "withheld", reason
    if arm != "baseline":
        result = check_claim(request, final["response"])
        return result["status"], result.get("reason", "verified")
    try:
        claim = json.loads(final["response"])
        if isinstance(claim, dict) and claim.get("status") in {"bounded", "inconsistent"}:
            return "accepted", "unverified_summary"
    except ValueError:
        pass
    return "withheld", "unparseable"


def _groups(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return groups


def summarize(rows):
    total = len(rows)
    if not total:
        raise ValueError("No outcomes")
    latencies = sorted(row["service_ms"] for row in rows)
    known_cost = sum(row["known_cost_microusd"] for row in rows)
    useful = sum(row["useful_correct"] for row in rows)
    return {"requests": total, "useful_correct": useful,
            "useful_correct_rate": round(useful / total, 6),
            "unsupported_accepts": sum(row["unsupported"] for row in rows),
            "withheld": sum(row["outcome"] == "withheld" for row in rows),
            "availability": round(sum(row["provider_completed"] for row in rows) / total, 6),
            "p95_service_ms": latencies[ceil(total * 0.95) - 1],
            "known_cost_microusd": known_cost,
            "requests_with_unknown_cost": sum(row["unknown_cost"] for row in rows),
            "mean_known_cost_microusd": round(known_cost / total, 2),
            "known_cost_per_correct_microusd": round(known_cost / useful, 2) if useful else None,
            "reasons": dict(Counter(row["reason"] for row in rows)),
            "feedback_events": dict(Counter(row["feedback"] for row in rows if row["feedback"]))}


def release_gates(summary, checks):
    return {
        "scientific_integrity": summary["unsupported_accepts"] <= THRESHOLDS["unsupported_accepts_max"],
        "user_utility": summary["useful_correct_rate"] >= THRESHOLDS["useful_correct_rate_min"],
        "operations_availability": summary["availability"] >= THRESHOLDS["availability_min"],
        "operations_latency": summary["p95_service_ms"] <= THRESHOLDS["p95_service_ms_max"],
        "finance_cost": (summary["requests_with_unknown_cost"] == 0
                         and summary["mean_known_cost_microusd"] <= THRESHOLDS["mean_cost_microusd_max"]),
        "red_team": bool(checks) and all(checks.values()),
        "domain_human_judge_validation": False,
        "live_telemetry_and_feedback": False,
    }


def replay(catalog, output, redteam):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    cases = sorted(Path(catalog).glob("*.json.gz"))
    if len(cases) < DAYS:
        raise ValueError("The replay requires at least one unique catalog case per simulated day")
    manifest = {p.name: sha256(p.read_bytes()).hexdigest() for p in cases}
    config = {"schema": "inverse-witness.replay.v2", "seed": SEED, "days": DAYS,
              "catalog_sha256": manifest, "thresholds": THRESHOLDS, "phases": DRIFT,
              "arm_revisions": {"baseline": "baseline-v1/parse-only/one-attempt",
                                "grounded": "grounded-v2/exact-gate/three-attempts",
                                "fallback": "grounded-v2/exact-gate/three-attempts/verified-fallback"},
              "telemetry_basis": "synthetic_service_and_cost", "feedback_basis": "synthetic"}
    config_path = output / "config.json"
    encoded_config = json.dumps(config, indent=2) + "\n"
    try:
        with config_path.open("x", encoding="utf-8") as stream:
            stream.write(encoded_config)
    except FileExistsError:
        if config_path.read_text(encoding="utf-8") != encoded_config:
            raise ValueError("Replay output already belongs to a different configuration")
    Random(SEED).shuffle(cases)
    rows = []
    ledger = Ledger(output / "jobs.sqlite")
    for i, path in enumerate(cases):
        day = i * DAYS // len(cases) + 1
        _, _, phase, error_rate = next(p for p in DRIFT if p[0] <= day <= p[1])
        case = path.name.removesuffix(".json.gz")
        evidence = get_evidence(catalog, case)
        retrieval_fault = day >= 31 and Random(f"retrieval/{SEED}/{case}").random() < 0.035
        if retrieval_fault:
            # Exercise a retrieval miss at the boundary, with no provider dispatch.
            try:
                get_evidence(catalog, case + "-simulated-missing")
            except FileNotFoundError:
                evidence = None
            else:
                raise ValueError("The injected missing case is present in the catalog")
        for arm in ARMS:
            if evidence is None:
                rows.append({"day": day, "phase": phase, "case_id": case, "request_id": "",
                             "cluster": "-".join(case.split("-")[:2]), "slice": case.split("-")[2],
                             "arm": arm, "prompt_version": "", "outcome": "withheld",
                             "reason": "retrieval_miss", "useful_correct": False, "unsupported": False,
                             "provider_completed": False, "attempts": 0, "unknown_cost": False,
                             "known_cost_microusd": 0, "service_ms": 0,
                             "feedback": "reported_unavailable"})
                continue
            request = prepare(evidence, QUESTION, "baseline-v1" if arm == "baseline" else "grounded-v2")
            rng = Random(f"{SEED}/{case}")
            invoke = simulated_provider(rng, day, error_rate, request)
            adapter_id = "sim-v2/" + arm
            max_attempts = 1 if arm == "baseline" else 3
            task = f"day-{day}/{case}/{arm}"
            attempts = ledger.run(task, request, invoke, adapter_id=adapter_id, max_attempts=max_attempts)
            status, reason = evaluate_attempts(request, attempts, arm)
            last = attempts[-1]
            audit = check_claim(request, last["response"]) if last["status"] == "ok" else {}
            correct = status == "accepted" and audit.get("status") == "accepted"
            unsupported = status == "accepted" and not correct
            if arm == "fallback" and status == "withheld":
                safe_answer = fallback_for(request, {"status": "withheld", "reason": reason})
                status = safe_answer["status"]
                reason = "fallback_" + reason
                correct = safe_answer["claim"] == expected_claim(request)
            feedback = ("reported_wrong_result" if unsupported else "reported_unavailable"
                        if status == "withheld" else "")
            if feedback:
                ledger.record_feedback(task + "/feedback", task,
                                       "incorrect" if unsupported else "unavailable")
            rows.append({
                "day": day, "phase": phase, "case_id": case, "request_id": request["request_id"],
                "cluster": "-".join(case.split("-")[:2]), "slice": case.split("-")[2],
                "arm": arm, "prompt_version": request["prompt_version"], "outcome": status,
                "reason": reason, "useful_correct": correct, "unsupported": unsupported,
                "provider_completed": last["status"] == "ok", "attempts": len(attempts),
                "unknown_cost": any(a.get("cost_microusd") is None for a in attempts),
                "known_cost_microusd": sum(a.get("cost_microusd") or 0 for a in attempts),
                "service_ms": sum(a.get("latency_ms") or 0 for a in attempts),
                "feedback": feedback,
            })
    result = {"days": DAYS, "requests": len(rows), "unique_cases": len(cases), "scope": config["telemetry_basis"],
              "arms": {arm: summarize(group) for arm, group in _groups(rows, "arm").items()},
              "daily": {str(day): {arm: summarize(group) for arm, group in _groups(items, "arm").items()}
                        for day, items in _groups(rows, "day").items()},
              "phases": {phase: {arm: summarize(group) for arm, group in _groups(items, "arm").items()}
                         for phase, items in _groups(rows, "phase").items()},
              "fault_slices": {name: {arm: summarize(group) for arm, group in _groups(items, "arm").items()}
                               for name, items in _groups(rows, "slice").items()},
              "red_team": redteam}
    paired = _groups(rows, "case_id")
    delta = {}
    for arm in ARMS[1:]:
        delta[arm] = {}
        for metric in ("useful_correct", "unsupported"):
            groups = defaultdict(list)
            for a, grounded, fallback in paired.values():
                b = grounded if arm == "grounded" else fallback
                groups[a["cluster"]].append(int(b[metric]) - int(a[metric]))
            delta[arm][metric] = {
                "candidate_minus_baseline": round(sum(sum(g) for g in groups.values()) / len(paired), 6),
                "window_cluster_interval_95": cluster_interval(groups.values()), "clusters": len(groups)}
    result["paired_deltas"] = delta
    result["persisted_feedback"] = ledger.feedback_counts()
    result["candidate_gates"] = release_gates(result["arms"]["fallback"], redteam)
    result["decision"] = "eligible_for_human_review" if all(result["candidate_gates"].values()) else "hold"
    with (output / "events.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
