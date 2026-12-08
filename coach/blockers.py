"""Lightweight diagnosis of the customer's unresolved reason for hesitating.

The action classifier says what kind of help may be useful. This module adds
the missing context: what the customer is concerned about and what the rep has
already tried. These are explicit, auditable rules rather than learned facts.
"""

from collections import Counter
import re


BLOCKERS = (
    "price_comparison", "payment_timing", "price_breakdown", "affordability",
    "value_unclear", "plan_fit", "clinical_question", "decision_time",
    "decline", "unclear",
)

SIGNALS = {
    "price_comparison": re.compile(
        r"(?:दूसरी जगह|दूसरे प्लेटफॉर्म|दूसरी कंपनी|elsewhere|another (?:provider|clinic)|competitor|"
        r"same plan).{0,65}(?:price|₹|सस्ता|सस्ती|कम दाम|कम कीमत|cheaper)|"
        r"(?:cheaper|सस्ता|सस्ती|कम दाम|कम कीमत).{0,45}(?:elsewhere|दूसरी जगह|another provider)|"
        r"(?:दूसरी जगह|दूसरी कंपनी).{0,60}(?:सस्ता|सस्ती|कम दाम|कम कीमत)", re.I),
    "payment_timing": re.compile(
        r"(?:upfront|due today|pay today|pay at once|cash on delivery|\bcod\b|installments?|\bemi\b|"
        r"advance|अभी देना|एक साथ|किस्त|एडवांस|डिलीवरी पर).{0,45}(?:price|pay|total|amount|cost|₹|"
        r"भुगतान|देना|कितना)|(?:price|total|amount|cost|₹|भुगतान|देना).{0,45}"
        r"(?:upfront|due today|pay today|pay at once|cash on delivery|\bcod\b|installments?|\bemi\b|"
        r"किस्त|एडवांस|एक साथ)", re.I),
    "price_breakdown": re.compile(
        r"(?:full|final|total|checkout|hidden|extra|separate|additional).{0,35}(?:price|cost|fee|charge|"
        r"test|lab|amount)|(?:price|cost|fee|charge|test|lab|amount).{0,35}"
        r"(?:full|final|total|checkout|extra|separate|additional)|(?:what|how much).{0,30}"
        r"(?:included|charge|cost|fee|test|total)|(?:how much|kitna|kitne|कितना|कितनी).{0,24}"
        r"(?:price|total|cost|लगेगा|पड़ेगा|होगा)|कुल|टोटल|अलग से.{0,20}(?:चार्ज|पैसा|टेस्ट)", re.I),
    "affordability": re.compile(
        r"(?:too expensive|too costly|can't afford|cannot afford|out of (?:my|our) budget|"
        r"price is (?:high|too much)|my budget|budget|महंगा|महँगा|महंगी|महँगी|बजट|अफोर्ड नहीं|"
        r"बहुत.{0,10}(?:महंगा|महँगा|महंगी|महँगी|ज्यादा|ज़्यादा)|मेरे पास इतना नहीं|"
        r"कम दाम|कम कीमत|price.{0,24}(?:बहुत|बहुत ही|ज़्यादा|ज्यादा|high|too much)|"
        r"price.{0,24}(?:bahut|zyada|zada|mehenga)|(?:bahut|zyada|zada).{0,18}price)", re.I),
    "value_unclear": re.compile(
        r"(?:what(?:'s| is) (?:the )?(?:benefit|point|use)|how (?:does|will) (?:this|it|the plan) help|"
        r"why (?:should i|is it worth)|what do i get|what is included|fayda|फायदा|मेरा क्या फायदा|"
        r"इससे मुझे क्या|इसमें क्या मिलेगा)", re.I),
    "plan_fit": re.compile(
        r"(?:one|single|1|shorter|different) [ -]?(?:month|plan|option)|(?:एक|दो|तीन) महीने|"
        r"(?:instead|only want|doesn't work for me|नहीं चाहिए|चाहिए क्या)", re.I),
    "clinical_question": re.compile(
        r"(?:side effects?|allerg(?:y|ic)|symptoms?|diagnos(?:is|e)|medical advice|"
        r"(?:dose|dosage).{0,25}(?:take|safe|should|increase|reduce)|"
        r"(?:can i|should i).{0,25}(?:take|stop|change).{0,20}(?:medicine|dose|it)|"
        r"is (?:it|this) safe|साइड इफेक्ट|एलर्जी|लक्षण|डोज़?.{0,25}(?:लूं|लेना|सुरक्षित)|"
        r"दवा.{0,25}(?:लूं|कब|बंद|सुरक्षित)|इलाज बताइए|बीमारी का इलाज)", re.I),
    "decision_time": re.compile(
        r"(?:let me think|need some time|call me later|think about it|decide later|not now|"
        r"सोच.{0,12}(?:लेता|लेती|करूं|करूँ|करके)|बाद में बात|अभी नहीं)", re.I),
    "decline": re.compile(
        r"(?:do not call|don't call|not interested|no thanks|don't want|nahi chahiye|नहीं चाहिए|"
        r"नहीं लेना|नहीं चाहिए|मत कॉल)", re.I),
}

REP_MOVES = {
    "asked_budget": re.compile(r"(?:what|which|how much).{0,28}(?:budget|comfortable|afford|spend)|"
                               r"(?:budget|बजट).{0,25}(?:क्या|कितना|बताइए|बताइये)|what total would fit", re.I),
    "quoted_price": re.compile(r"₹\s*\d[\d,]*|\b\d[\d,]{2,}\b|\brupees\b|रुपये|रुपए", re.I),
    "explained_payment": re.compile(r"(?:upfront|due today|at the door|delivery|cash on delivery|\bcod\b|"
                                    r"installment|\bemi\b|अभी|डिलीवरी|किस्त|एडवांस)", re.I),
    "explained_inclusions": re.compile(r"(?:includes?|included|follow.?ups?|medicine|medicines|health coach|"
                                      r"doctor|app support|शामिल|दवा|डॉक्टर|कोच)", re.I),
    "offered_option": re.compile(r"(?:shorter|one.month|1.month|alternative|another option|option available|"
                                r"एक महीने|दूसरा विकल्प|कम अवधि)", re.I),
    "asked_scope": re.compile(r"(?:how many months|what does it include|what is included|same scope|"
                             r"कितने महीने|क्या शामिल)", re.I),
    "generic_reassurance": re.compile(r"(?:understand|समझ गया|समझती हूं|don't worry|कोई बात नहीं)", re.I),
}

ACTION_BLOCKER = {
    "clarify_total_price": "price_breakdown",
    "acknowledge_affordability": "affordability",
    "compare_offers": "price_comparison",
    "explain_plan_value": "value_unclear",
    "offer_alternative": "plan_fit",
    "offer_callback": "decision_time",
    "acknowledge_customer_callback": "decision_time",
    "respect_decline": "decline",
    "doctor_handoff": "clinical_question",
}


def classify_text(text):
    text = text or ""
    for label in ("decline", "clinical_question", "price_comparison", "payment_timing",
                  "value_unclear", "price_breakdown", "affordability", "plan_fit", "decision_time"):
        pattern = SIGNALS.get(label)
        if pattern and pattern.search(text):
            return label
    return "unclear"


def _rep_move(text):
    hits = [name for name, pattern in REP_MOVES.items() if pattern.search(text or "")]
    # Prefer a concrete action over a reassurance that may have appeared in
    # the same sentence.
    for move in ("explained_payment", "quoted_price", "offered_option", "explained_inclusions",
                 "asked_scope", "asked_budget", "generic_reassurance"):
        if move in hits:
            return move
    return "no_clear_answer"


def diagnose(lines, action=None):
    """Return a transparent blocker label and a short history of rep attempts."""
    current = lines[-1] if lines else {}
    blocker = classify_text(current.get("text", ""))
    if blocker == "unclear" and action in ACTION_BLOCKER:
        blocker = ACTION_BLOCKER[action]

    previous = []
    for index, line in enumerate(lines[:-1]):
        if line.get("speaker") != "customer":
            continue
        earlier = classify_text(line.get("text", ""))
        if earlier == blocker:
            reply = " ".join(item.get("text", "") for item in lines[index + 1:-1]
                             if item.get("speaker") == "rep")
            previous.append(_rep_move(reply))

    counts = Counter(previous)
    last_move = previous[-1] if previous else None
    return {
        "blocker": blocker,
        "previous_attempts": len(previous),
        "last_rep_move": last_move,
        "rep_moves_seen": dict(counts),
        "confidence": "rule_match" if blocker != "unclear" else "unclear",
    }


def audit_blockers(pairs, before_purchase):
    """Count inferred blockers and the immediate rep move and customer reaction."""
    result = {name: {"purchase_pairs": set(), "no_purchase_pairs": set(),
                     "purchase_calls": set(), "no_purchase_calls": set()}
              for name in BLOCKERS}
    reply_pairs = {}
    accept = re.compile(r"^(?:yes|yeah|yep|okay|ok|sure|ठीक|ठीक है|हां|हाँ|जी|कर दीजिए|भेज दीजिए)\b|"
                        r"(?:send (?:it|the link)|let's do it|i'll take|i want to proceed|order it|"
                        r"भेज दीजिए|कर दीजिए|ले लूंगा|ले लूंगी)", re.I)
    for pair in pairs:
        bought = bool(pair["customer_bought"])
        for call in pair["calls"]:
            if not call["lines"] or not before_purchase(pair, call):
                continue
            heard_rep = False
            call_hits = set()
            lines = call["lines"]
            for index, line in enumerate(lines):
                if line["speaker"] == "rep":
                    heard_rep = True
                elif line["speaker"] == "customer" and heard_rep:
                    blocker = classify_text(line.get("text", ""))
                    if blocker != "unclear":
                        result[blocker]["purchase_pairs" if bought else "no_purchase_pairs"].add(pair["pair_id"])
                        call_hits.add((blocker, pair["pair_id"], call["call_no"]))
                        reply_lines = []
                        next_customer = None
                        for later in lines[index + 1:]:
                            if later["speaker"] == "customer":
                                next_customer = later
                                break
                            if later["speaker"] == "rep":
                                reply_lines.append(later.get("text", ""))
                        reply = " ".join(reply_lines)
                        move = _rep_move(reply)
                        if next_customer is None:
                            reaction = "no_next_customer_turn"
                        else:
                            next_text = next_customer.get("text", "").strip()
                            next_blocker = classify_text(next_text)
                            if next_blocker == "decline":
                                reaction = "declined"
                            elif next_blocker == blocker:
                                reaction = "same_concern_repeated"
                            elif accept.search(next_text):
                                reaction = "agreed_or_took_next_step"
                            elif "?" in next_text or "कितना" in next_text or "क्या" in next_text:
                                reaction = "asked_a_follow_up"
                            else:
                                reaction = "other_response"
                        key = (blocker, bought, move, reaction)
                        reply_pairs.setdefault(key, set()).add(pair["pair_id"])
            for blocker, pair_id, call_no in call_hits:
                result[blocker]["purchase_calls" if bought else "no_purchase_calls"].add((pair_id, call_no))
    coverage = {name: {key: len(values) for key, values in counts.items()} for name, counts in result.items()}
    reply_patterns = [
        {"blocker": blocker, "outcome": "purchase" if bought else "no_purchase",
         "rep_move": move, "next_customer_response": reaction, "distinct_pairs": len(customers)}
        for (blocker, bought, move, reaction), customers in sorted(reply_pairs.items())
    ]
    return {"coverage": coverage, "reply_patterns": reply_patterns}
