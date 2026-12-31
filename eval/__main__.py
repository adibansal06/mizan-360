"""python -m eval run --suite extraction --split dev --tag NAME [--replay]
python -m eval run --suite retrieval --split dev [--replay]
python -m eval run --suite investigation --split dev --prompt v1 [--replay]
python -m eval run --suite email_draft --split dev --prompt v1 [--replay]
python -m eval run --suite ask --split dev --prompt v1 [--replay]

From the repo root: uv run --project backend python -m eval run ...
"""

import argparse
import json
import sys
from dataclasses import replace
from decimal import Decimal

from eval import ask, email_draft, extraction, investigation, retrieval
from mizan.ai import ai_from
from mizan.config import AiSettings
from mizan.llm import RecordingProvider, ReplayProvider
from mizan.prices import PRICES

ANSWERS = extraction.ROOT / "eval" / "answers" / "extraction"
RESULTS = extraction.ROOT / "eval" / "results" / "extraction"


def _case_range(text: str) -> tuple[str, str]:
    first, _, last = text.partition("-")
    return first, last or first


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="eval")
    run = parser.add_subparsers(required=True).add_parser("run")
    suites = ["extraction", "retrieval", "investigation", "email_draft", "ask"]
    run.add_argument("--suite", choices=suites, required=True)
    splits = ["dev", "practice", "practice-exam", "practice-scans", "eval", "final"]
    run.add_argument("--split", choices=splits, default="dev")
    run.add_argument("--cases", type=_case_range, help="such as D01-D10")
    run.add_argument("--model", choices=sorted(PRICES), help="default: LLM_MODEL")
    run.add_argument("--effort", choices=["low", "medium", "high"], default="low")
    run.add_argument("--tag", help="names the result and the stored answers. Not for retrieval")
    run.add_argument("--max-cost", type=Decimal, default=Decimal("1.00"), help="US dollars")
    run.add_argument("--max-calls", type=int, help="real calls, failed ones too")
    run.add_argument("--pause", type=float, default=5, help="seconds between real calls")
    run.add_argument("--replay", action="store_true", help="use the stored answers; no calls")
    run.add_argument("--save-as", help="with --replay: save the result under this new name")
    run.add_argument("--estimate", action="store_true", help="print the highest cost and stop")
    run.add_argument("--prompt", default="v1", help="for investigation, email_draft and ask")
    run.add_argument("--embed-questions", action="store_true", help="only for investigation")
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    if args.suite == "retrieval":
        return retrieval.command(args.split, args.replay, args.max_calls or retrieval.MAX_CALLS)
    if args.suite == "investigation":
        if args.embed_questions:
            return investigation.embed_questions()
        most = args.max_calls or investigation.MAX_CALLS
        return investigation.command(
            args.split, args.prompt, args.replay, most, args.pause, args.save_as
        )
    if args.suite == "email_draft":
        most = args.max_calls or email_draft.MAX_CALLS
        return email_draft.command(args.split, args.prompt, args.replay, most, args.pause)
    if args.suite == "ask":
        most = args.max_calls or ask.MAX_CALLS
        return ask.command(args.split, args.prompt, args.replay, most, args.pause)
    if args.tag is None:
        sys.exit("The extraction suite needs --tag")
    if args.split == "eval" and args.cases:
        sys.exit("The scoring half is always run whole")
    if args.save_as and (not args.replay or (RESULTS / f"{args.save_as}.json").exists()):
        sys.exit("--save-as needs --replay and a name that isn't used yet")
    result_file = RESULTS / f"{args.save_as or args.tag}.json"
    if not args.replay and not args.estimate and result_file.exists():
        if not json.loads(result_file.read_text("utf-8"))["stopped"]:
            sys.exit(f"{result_file.name} exists. Use another --tag")
        print("Continuing a run that stopped early. Stored answers aren't asked for again")
    settings = AiSettings()
    ai = replace(ai_from(settings), effort=args.effort)
    ai = replace(ai, model=args.model or ai.model)
    if ai.model is None:
        sys.exit("Choose a model with --model or LLM_MODEL")
    if not args.replay and not args.estimate and PRICES[ai.model].provider != settings.llm_provider:
        sys.exit(f"{ai.model} isn't a model of LLM_PROVIDER={settings.llm_provider}")
    cases = extraction.cases_of(args.split, args.cases)
    uploads = list(extraction.uploads_of(cases))
    if args.estimate:
        most = extraction.estimate(uploads, ai)
        print(f"{len(uploads)} documents with {ai.model}: at most ${most:.4f} with one call each")
        return 0
    if args.replay:
        ai = replace(ai, provider=ReplayProvider(ANSWERS / args.tag))
    elif ai.provider is None:
        sys.exit(f"No {settings.llm_provider.upper()}_API_KEY. Use --replay for stored answers")
    else:
        ai = replace(ai, provider=RecordingProvider(ai.provider, ANSWERS / args.tag))

    collecting = args.split == "practice-exam" and not args.replay
    result = extraction.run(
        uploads, ai, args.max_cost, pause=args.pause, max_calls=args.max_calls,
        progress=lambda d: print(
            d.where if collecting else f"{d.where} {d.status} ${d.cost_usd:.5f} {d.seconds:.1f}s"
        ),
    )  # fmt: skip
    if collecting:  # its flags are looked at once, by --replay, when the checks are finished
        calls = sum(not call["stored"] for d in result.documents for call in d.calls)
        print(f"{len(result.documents)} answers stored, {calls} calls. {result.stopped or ''}")
        return 1 if result.stopped else 0
    found = extraction.report(result, ai, cases, args.save_as or args.tag)
    print(extraction.as_text(found))
    if not args.replay or args.save_as:
        RESULTS.mkdir(parents=True, exist_ok=True)
        text = json.dumps(found, indent=1, ensure_ascii=False, default=str) + "\n"
        result_file.write_text(text, "utf-8", newline="\n")
        print(f"Saved {result_file.relative_to(extraction.ROOT)}")
    return 1 if result.stopped else 0


if __name__ == "__main__":
    sys.exit(main())
