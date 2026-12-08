"""Train and audit the local coaching model."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import median

from prepare_coaching_rows import coaching_rows
from .blockers import audit_blockers
from .evidence import before_purchase, collect_evidence, opening_counts
from .model import ACTIONS, MODEL_VERSION, Classifier, fit
from .patterns import turn_intent

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "rep_customer_calls.json"
MODEL_PATH = ROOT / ".coach" / "model.json"
LABEL_PATH = ROOT / ".coach" / "labels.json"


def cohort(customer):
    bucket = int.from_bytes(sha256(customer.encode()).digest()[:2], "big") % 10
    return "train" if bucket < 8 else "evaluation"


def inventory(pairs):
    calls = [call for pair in pairs for call in pair["calls"]]
    return {
        "pairs": len(pairs), "customers": len({pair["customer_id"] for pair in pairs}),
        "calls": len(calls), "transcribed_calls": sum(bool(call["lines"]) for call in calls),
        "lines": sum(len(call["lines"]) for call in calls),
        "bought_pairs": sum(pair["customer_bought"] for pair in pairs),
        "call_types": dict(Counter(call["call_type"] for call in calls)),
    }


def journeys(pairs):
    results = []
    for bought in (True, False):
        for call_type in ("rep_dialled", "ai_handoff"):
            group = [pair for pair in pairs if pair["customer_bought"] == bought
                     and pair["calls"] and pair["calls"][0]["call_type"] == call_type]
            delays = [
                next((line["sec"] for line in pair["calls"][0]["lines"] if line["speaker"] == "rep"), None)
                for pair in group
            ]
            observed = [delay for delay in delays if delay is not None]
            results.append({
                "bought": bought, "first_call_type": call_type, "pairs": len(group),
                "followed_up": sum(len(pair["calls"]) > 1 for pair in group),
                "median_first_talk": median([pair["calls"][0]["talk_seconds"] for pair in group]) if group else None,
                "median_first_rep_offset": round(median(observed), 1) if observed else None,
                "first_call_opening_signals": opening_counts(group),
            })
    return results


def reviewed_labels():
    draft = json.loads((ROOT / "coaching_label_examples.json").read_text(encoding="utf-8"))
    reviewed = {(row["pair_id"], row["call_no"], row["line_no"]): row["draft_action"] for row in draft}
    if LABEL_PATH.exists():
        annotations = json.loads(LABEL_PATH.read_text(encoding="utf-8"))
        reviewed.update({(row["pair_id"], row["call_no"], row["line_no"]): row["action"] for row in annotations})
    return reviewed


def examples(pairs, reviewed):
    eligible = {
        (pair["pair_id"], call["call_no"])
        for pair in pairs for call in pair["calls"] if before_purchase(pair, call)
    }
    groups = defaultdict(list)
    counts = Counter()
    for row in coaching_rows(pairs, 6):
        source, inputs = row["source"], row["inputs"]
        key = source["pair_id"], source["call_no"], source["line_no"]
        is_reviewed = key in reviewed
        line = inputs["recent_lines"][-1]
        if (key[:2] not in eligible or line["speaker"] != "customer"
                or (inputs["call_type"] == "ai_handoff" and inputs["first_rep_line_at_sec"] is None)):
            continue
        action = reviewed.get(key) if is_reviewed else turn_intent(inputs["recent_lines"])
        if action is None:
            continue
        customer = source["customer_id"]
        if not is_reviewed and counts[customer, action] >= 4:
            continue
        counts[customer, action] += 1
        groups[cohort(customer), action].append((inputs, action, is_reviewed, customer))

    rng = random.Random(107)
    chosen = defaultdict(list)
    for (split, _), group in groups.items():
        rng.shuffle(group)
        group.sort(key=lambda example: not example[2])
        chosen[split].extend(group[:(250 if split == "train" else 95)])
    return chosen


def train(pairs):
    reviewed = reviewed_labels()
    reply_moves, audit = collect_evidence(pairs, reviewed, cohort)
    blocker_audit = audit_blockers(pairs, before_purchase)
    selected = examples(pairs, reviewed)
    training, evaluation = selected["train"], selected["evaluation"]
    weights = fit([(inputs, action) for inputs, action, _, _ in training])
    artifact = {"version": MODEL_VERSION, "weights": weights, "threshold": 0.48,
                "reply_moves": reply_moves, "report": {}}
    classifier = Classifier(artifact)
    predicted = Counter()
    hits = Counter()
    expected = Counter(action for _, action, _, _ in evaluation)
    for inputs, action, _, _ in evaluation:
        result, _ = classifier.predict(inputs)
        predicted[result] += 1
        if result == action:
            hits[action] += 1
    artifact["report"] = {
        "inventory": inventory(pairs),
        "journeys": journeys(pairs),
        "training_rows": len(training), "evaluation_rows": len(evaluation),
        "training_customers": len({row[3] for row in training}),
        "evaluation_customers": len({row[3] for row in evaluation}),
        "draft_review_rows": sum(row[2] for row in training + evaluation),
        "available_draft_and_saved_labels": len(reviewed),
        "evaluation_correct": sum(hits.values()),
        "label_basis": "Phrase matches and draft or saved labels. Held-out customers measure agreement with these labels. Historical reply patterns describe associations with purchase.",
        "blocker_basis": "Blockers are weak phrase-based tags, separate from the 11 response actions. Counts show where these phrases appear before purchase or no purchase; they are descriptive and do not prove why a customer decided.",
        "blocker_coverage": blocker_audit["coverage"],
        "blocker_reply_patterns": blocker_audit["reply_patterns"],
        "coaching_audit": audit,
        "actions": [{
            "action": action,
            "train": sum(row[1] == action for row in training),
            "evaluated": expected[action], "predicted": predicted[action], "correct": hits[action],
        } for action in ACTIONS],
    }
    return artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DATA_PATH)
    parser.add_argument("--output", type=Path, default=MODEL_PATH)
    args = parser.parse_args()
    pairs = json.loads(args.input.read_text(encoding="utf-8"))
    artifact = train(pairs)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
    temporary.replace(args.output)
    print(json.dumps(artifact["report"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
