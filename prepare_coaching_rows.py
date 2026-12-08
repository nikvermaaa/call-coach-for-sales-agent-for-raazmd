"""Write JSONL coaching snapshots from the call dataset to standard output."""

import argparse
import json
from pathlib import Path


def coaching_rows(pairs, context_lines):
    for pair in pairs:
        previous_calls = []
        for call in sorted(pair["calls"], key=lambda item: item["call_no"]):
            ai_lines = 0
            first_ai_line_at_sec = None
            first_rep_line_at_sec = None
            prior_talk_seconds = sum(item["talk_seconds"] for item in previous_calls)
            previous_call_type = previous_calls[-1]["call_type"] if previous_calls else None

            # The export preserves speaker order, including lines with the same offset.
            lines = call["lines"]
            for index, line in enumerate(lines):
                speaker = line["speaker"]
                offset = line["sec"]
                if speaker == "ai":
                    ai_lines += 1
                    if first_ai_line_at_sec is None:
                        first_ai_line_at_sec = offset
                elif speaker == "rep" and first_rep_line_at_sec is None:
                    first_rep_line_at_sec = offset

                if speaker not in {"customer", "rep"}:
                    continue

                yield {
                    "source": {
                        "pair_id": pair["pair_id"],
                        "customer_id": pair["customer_id"],
                        "call_no": call["call_no"],
                        "line_no": index + 1,
                    },
                    "inputs": {
                        "call_no": call["call_no"],
                        "call_type": call["call_type"],
                        "previous_calls_with_this_rep": len(previous_calls),
                        "previous_talk_seconds_with_this_rep": prior_talk_seconds,
                        "previous_call_type": previous_call_type,
                        "current_line_at_sec": offset,
                        "ai_lines_so_far": ai_lines,
                        "first_ai_line_at_sec": first_ai_line_at_sec,
                        "first_rep_line_at_sec": first_rep_line_at_sec,
                        "recent_lines": lines[max(0, index - context_lines + 1):index + 1],
                    },
                    "action": None,
                }

            previous_calls.append(call)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path(__file__).with_name("rep_customer_calls.json"),
        help="path to the pair-level JSON export",
    )
    parser.add_argument("--pair", help="limit output to one pair ID for review")
    parser.add_argument("--context-lines", type=int, default=6, help="include up to this many lines")
    args = parser.parse_args()
    if args.context_lines < 1:
        parser.error("--context-lines must be at least one")

    with args.input.open(encoding="utf-8") as source:
        pairs = json.load(source)
    if args.pair:
        pairs = [pair for pair in pairs if pair["pair_id"] == args.pair]
        if not pairs:
            parser.error(f"pair not found: {args.pair}")

    for row in coaching_rows(pairs, args.context_lines):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
