import argparse
import json
from pathlib import Path

from .exact import verify


def main():
    parser = argparse.ArgumentParser(description="Inverse Witness research CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("verify", help="Check a certificate without NumPy or SciPy")
    check.add_argument("file", type=Path)
    check.add_argument("--max-gap", default=None, help="Exact rational maximum gap")
    demo = sub.add_parser("demo", help="Generate a physics ambiguity and measurement-choice example")
    demo.add_argument("--output", type=Path, default=Path("results/demo"))
    acquisition = sub.add_parser("acquisition", help="Replay measured thermal acquisitions and injected failures")
    acquisition.add_argument("--output", type=Path, required=True)
    acquisition.add_argument("--data", type=Path, default=Path("data/tclab_apmonitor"))
    for command in ("llm-prepare", "llm-check"):
        tool = sub.add_parser(command, help="Prepare or check a provider-neutral, proof-bound LLM claim")
        tool.add_argument("case_id")
        tool.add_argument("question")
        tool.add_argument("--catalog", type=Path, default=Path("results/acquisition/cases"))
        if command == "llm-check":
            tool.add_argument("response", type=Path)
    replay = sub.add_parser("llm-replay", help="Execute the 90-day simulated deployment and red-team checks")
    replay.add_argument("--catalog", type=Path, default=Path("results/acquisition/cases"))
    replay.add_argument("--output", type=Path, required=True)
    sub.add_parser("llm-schema", help="Emit the provider-neutral tool definition")
    args = parser.parse_args()
    if args.command == "verify":
        print(json.dumps(verify(json.loads(args.file.read_text(encoding="utf-8")), args.max_gap), indent=2))
    elif args.command == "demo":
        from .experiment import run_demo
        print(json.dumps(run_demo(args.output), indent=2))
    elif args.command == "acquisition":
        from .acquisition_experiment import run_acquisition
        print(json.dumps(run_acquisition(args.output, args.data), indent=2))
    elif args.command == "llm-replay":
        from tempfile import TemporaryDirectory
        from .llm_eval import replay
        from .redteam import run_checks
        args.output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output) as scratch:
            checks = run_checks(args.catalog, scratch)
        report = replay(args.catalog, args.output, checks)
        print(json.dumps({key: report[key] for key in
                          ("days", "requests", "arms", "red_team", "candidate_gates", "decision")}, indent=2))
        if not all(checks.values()):
            raise SystemExit(1)
    elif args.command == "llm-schema":
        from .llm_tool import tool_definition
        print(json.dumps(tool_definition(), indent=2))
    else:
        from .llm_tool import MAX_RESPONSE_BYTES, check_claim, get_evidence, prepare
        request = prepare(get_evidence(args.catalog, args.case_id), args.question)
        if args.command == "llm-prepare":
            print(json.dumps(request, indent=2))
        else:
            with args.response.open("rb") as stream:
                result = check_claim(request, stream.read(MAX_RESPONSE_BYTES + 1))
            print(json.dumps(result, indent=2))
            if result["status"] != "accepted":
                raise SystemExit(1)


if __name__ == "__main__":
    main()
