"""Audit what reps did after common concerns, grouped by recorded outcome."""

from collections import Counter, defaultdict
import re

from .patterns import turn_intent

REPLY_MOVES = {
    "quote_price": re.compile(r"₹|\b\d[\d,.]{2,5}\b|रुप[यएे]|\brupees?\b|हज़?ार|हजार", re.I),
    "break_down_total": re.compile(
        r"(?:upfront|advance|अभी|एडवांस).{0,80}(?:बाकी|balance|at the door|on delivery)"
        r"|(?:separately|अलग से|अलग का).{0,28}(?:test|टेस्ट|charge|दवा|medicine|price)"
        r"|(?:test|टेस्ट|medicine|दवा).{0,45}(?:अलग से|separately)"
        r"|(?:₹\s*\d[\d,]+|रुपये|हज़?ार).{0,60}(?:and|plus|और|बाकी).{0,60}(?:₹\s*\d[\d,]+|रुपये|हज़?ार)",
        re.I,
    ),
    "explain_inclusions": re.compile(
        r"(?:plan|प्लान|इसमें|उसमें|package|included).{0,70}(?:supplement|medicine|दवा|doctor|डॉक्टर|coach|कोच|follow.?up|test|टेस्ट)",
        re.I,
    ),
    "check_shorter_option": re.compile(r"(?:one|single|1|एक)[ -]*(?:month|महीन[ाे]).{0,45}(?:plan|प्लान|option|ले|price|पड़ेगा)|(?:shorter|lower.cost) option", re.I),
    "explain_payment": re.compile(r"cash on delivery|\bcod\b|online pay|pay online|advance|एडवांस|cash.{0,15}delivery|बाकी.{0,45}देने", re.I),
    "guide_checkout": re.compile(r"(?:payment|order|checkout|पेमेंट|ऑर्डर).{0,32}(?:link|लिंक|select|click|कर दीजिए)|(?:app|application|ऐप).{0,30}(?:login|open|select|click|खोल)", re.I),
    "schedule_callback": re.compile(r"(?:call|कॉल|फोन|फ़ोन).{0,30}(?:कल|बजे|tomorrow|later|टाइम|time)|(?:कल|बजे|tomorrow).{0,30}(?:call|कॉल|फोन|फ़ोन)", re.I),
    "offer_summary": re.compile(r"(?:whatsapp|व्हाट्सऐप|message|मैसेज).{0,30}(?:भेज|send|details)|(?:भेज|send).{0,25}(?:link|लिंक|message|मैसेज|details)", re.I),
}

# These are the concerns for which a historical response may inform the next sentence.
EVIDENCE_ACTIONS = {
    "clarify_total_price", "acknowledge_affordability", "compare_offers",
    "explain_plan_value", "offer_alternative", "offer_callback", "checkout_next_step",
}
OPENING_SIGNALS = {
    "identifies_raaz": re.compile(r"raaz|ra[ajz]+\s*md|राज़?|राज़", re.I),
    "asks_for_time": re.compile(r"(?:अभी|abhi).{0,22}(?:बात|time|baat)|good time|time to talk|बात कर सकते|baat kar sakte", re.I),
    "references_prior_contact": re.compile(r"follow.?up|last time|previous|inquiry|enquiry|पिछली|पहले.{0,20}बात|पूछा था", re.I),
}


def before_purchase(pair, call):
    limit = pair["calls_before_order"]
    return not pair["customer_bought"] or limit is None or call["call_no"] <= limit


def following_rep_reply(lines, index):
    """Use only the nearby reply, including adjacent rep fragments."""
    started = lines[index]["sec"]
    parts = []
    for line in lines[index + 1:index + 9]:
        if line["sec"] - started > 40 or line["speaker"] in {"doctor", "ai"}:
            break
        if line["speaker"] == "customer" and len(line["text"].split()) > 4:
            break
        if line["speaker"] == "rep":
            parts.append(line["text"])
            if len(parts) == 3:
                break
    return " ".join(parts)


def opening_counts(pairs):
    counts = Counter()
    for pair in pairs:
        first_call = min(pair["calls"], key=lambda call: call["call_no"], default=None)
        if first_call is None:
            continue
        turns = [line for line in first_call["lines"] if line["speaker"] == "rep"]
        if not turns:
            continue
        first = turns[0]["sec"]
        opening = " ".join(turn["text"] for turn in turns[:4] if turn["sec"] - first <= 25)
        counts["with_rep_opening"] += 1
        for name, pattern in OPENING_SIGNALS.items():
            counts[name] += bool(pattern.search(opening))
    return dict(counts)


def collect_evidence(pairs, labels, cohort):
    opportunities = defaultdict(set)
    moves = defaultdict(set)
    label_counts = defaultdict(Counter)
    eligible_calls = Counter()
    for pair in pairs:
        bought = pair["customer_bought"]
        customer = pair["customer_id"]
        groups = ("all", cohort(customer))
        for call in pair["calls"]:
            lines = call["lines"]
            if not lines or not before_purchase(pair, call):
                continue
            eligible_calls[bought] += 1
            heard_rep = False
            for index, line in enumerate(lines):
                if line["speaker"] == "rep":
                    heard_rep = True
                if line["speaker"] != "customer" or not heard_rep:
                    continue
                key = (pair["pair_id"], call["call_no"], index + 1)
                action = labels.get(key) or turn_intent(lines[max(0, index - 5):index + 1])
                label_counts[bought][action or "unlabeled"] += 1
                if action not in EVIDENCE_ACTIONS:
                    continue
                reply = following_rep_reply(lines, index)
                if len(reply.split()) < 5:
                    continue
                found = [move for move, pattern in REPLY_MOVES.items() if pattern.search(reply)]
                for group in groups:
                    opportunities[group, bought, action].add(customer)
                    for move in found:
                        moves[group, bought, action, move].add(customer)

    preferred = {}
    report = {}
    for action in sorted(EVIDENCE_ACTIONS):
        positive, negative = [len(opportunities["train", outcome, action]) for outcome in (True, False)]
        ranked = []
        breakdown = {}
        for move in REPLY_MOVES:
            pos, neg = [len(moves["train", outcome, action, move]) for outcome in (True, False)]
            all_pos, all_neg = [len(moves["all", outcome, action, move]) for outcome in (True, False)]
            if all_pos or all_neg:
                breakdown[move] = {"purchase": all_pos, "no_purchase": all_neg}
            # Shrink small samples towards the same prior and require distinct customers.
            difference = (pos + 1) / (positive + 4) - (neg + 1) / (negative + 4)
            if min(positive, negative) >= 5 and pos >= 4 and difference >= 0.10:
                ranked.append((difference, pos, move))
        preferred[action] = [move for _, _, move in sorted(ranked, reverse=True)]
        report[action] = {
            "purchase": len(opportunities["all", True, action]),
            "no_purchase": len(opportunities["all", False, action]),
            "moves": breakdown,
            "preferred_from_training": preferred[action],
        }
    return preferred, {
        "eligible_transcribed_calls": {"purchase": eligible_calls[True], "no_purchase": eligible_calls[False]},
        "customer_turn_labels": {"purchase": dict(label_counts[True]), "no_purchase": dict(label_counts[False])},
        "reply_patterns_by_distinct_customer": report,
    }
