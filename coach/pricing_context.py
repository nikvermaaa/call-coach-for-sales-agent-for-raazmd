"""Read the scope of a price question from the conversation so far."""

import re

DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
MONTH_WORDS = {"one": 1, "a": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
               "ek": 1, "do": 2, "teen": 3, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "छह": 6}
MONTHS = re.compile(r"(\d{1,2}|one|two|three|four|five|six|a|ek|do|teen|एक|दो|तीन|चार|छह)"
                    r"\s*[- ]?\s*(?:months?\b|mahin[ae]\b|maheen[ae]\b|माह|महीन[ाेें])", re.I)
LAB = re.compile(r"blood test|lab (?:test|panel)|hormone panel|comprehensive panel|ब्लड टेस्ट|खून की जाँच|खून की जांच", re.I)
PAYMENT = re.compile(r"cash on delivery|\bcod\b|pay (?:online|upfront|at the door)|delivery (?:fee|charge)|advance payment|एडवांस|किस्त|installments?|\bemi\b", re.I)
INSTALLMENTS = re.compile(r"किस्त|installments?|\bemi\b", re.I)
DISCOUNT = re.compile(r"discount|coupon|promo code|offer code|डिस्काउंट|छूट|कूपन", re.I)
COMBINED = re.compile(r"together|both|with (?:the )?(?:blood|lab|tests)|दोनों|के साथ|plus|जोड़", re.I)
AMOUNT = re.compile(r"(?:₹|\b(?:rs\.?|inr)\s*)([0-9][0-9,]{0,8})|([0-9][0-9,]{0,8})\s*(?:rupees\b|रुपये|रुपए)", re.I)
BUDGET = re.compile(r"budget|बजट|can spend|can only pay|at most|under\s+₹|तक ही", re.I)
DECLINED = re.compile(r"नहीं चाहिए|nahi chahiye|don.t want|declin|मत", re.I)
REQUESTS_DURATION = re.compile(r"can (?:i|we)|could (?:i|we)|do you have|available|instead|i (?:only )?want|(?:है|मिलता) क्या|क्या.{0,20}(?:मिलेगा|है)|चाहिए", re.I)


def durations(text):
    return {int(word) if word.isdigit() else MONTH_WORDS[word]
            for word in MONTHS.findall(text.translate(DIGITS).replace("‑", "-").casefold())}


def price_context(lines):
    text = lines[-1]["text"].translate(DIGITS) if lines else ""
    matches = durations(text)
    # A question about "that plan" can refer to an unambiguous duration just mentioned by the rep.
    if not matches and not LAB.search(text):
        prior = next((line["text"] for line in reversed(lines[:-1]) if line["speaker"] == "rep"), "")
        inferred = durations(prior)
    else:
        inferred = set()
    amounts = {int((left or right).replace(",", "")) for left, right in AMOUNT.findall(text)}
    amount = next(iter(amounts)) if len(amounts) == 1 else None
    duration_clauses = [clause for clause in re.split(r"[.!?।]", text) if durations(clause)]
    return {
        "text": text, "months": next(iter(matches)) if len(matches) == 1 else None,
        "mentioned_durations": sorted(matches),
        "suggested_duration": next(iter(inferred)) if len(inferred) == 1 else None,
        "multiple_durations": len(matches) > 1,
        "lab": bool(LAB.search(text)), "combined": bool(LAB.search(text) and COMBINED.search(text)),
        "payment": bool(PAYMENT.search(text)), "installments": bool(INSTALLMENTS.search(text)),
        "discount": bool(DISCOUNT.search(text)),
        "quote": amount, "budget": amount if BUDGET.search(text) else None,
        "rejects_duration": bool(duration_clauses and all(DECLINED.search(clause) for clause in duration_clauses)),
        "requests_duration": any(REQUESTS_DURATION.search(clause) and not DECLINED.search(clause)
                                 for clause in duration_clauses),
    }
