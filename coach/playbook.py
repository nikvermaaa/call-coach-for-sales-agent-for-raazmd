"""Reviewed-style draft wording and price comparison checks for the prototype."""

from datetime import date

from .patterns import medicine_not_helping
from .pricing_context import price_context

PLAYBOOK = {
    "clarify_total_price": (
        "Confirm the checkout total",
        "Which plan duration are you looking at? I'll check the care price, any separately listed tests, and any payment fees so you have one total.",
    ),
    "acknowledge_affordability": (
        "Acknowledge the budget concern",
        "I understand. What total would fit your budget? I can check which care options are available and tell you what each covers.",
    ),
    "compare_offers": (
        "Clarify the comparison",
        "How many months does that price cover? Are doctor follow-ups, medicines, any tests, and fees included? I can check our checkout total for the same scope.",
    ),
    "offer_callback": (
        "Let them take time",
        "Of course. Take your time. If you'd like, I can call you back when it's convenient for you.",
    ),
    "acknowledge_customer_callback": (
        "Leave the next call to the customer", "Of course. You can call us whenever it's convenient for you.",
    ),
    "respect_decline": ("Close respectfully", "I understand. Thanks for your time."),
    "doctor_handoff": (
        "Offer a doctor handoff",
        "This needs a doctor's advice. Would you like me to help arrange a doctor follow-up? Please follow the doctor's advice before changing or stopping your medicine.",
    ),
    "explain_plan_value": (
        "Explain what the plan offers",
        "Raaz MD's ongoing care includes doctor follow-ups to review progress and a health coach you can reach between consultations. I can check what's included in the specific plan you're looking at.",
    ),
    "offer_alternative": (
        "Check another option", "What duration would you prefer? I'll check whether that option is available, what it includes, and its total cost.",
    ),
    "checkout_next_step": (
        "Guide checkout",
        "I can share the official checkout link. Let's confirm the plan you chose, the total, and what is due today before you place the order.",
    ),
}
MONEY = lambda amount: f"₹{amount:,}"
CARE_SOURCE = "https://www.raazmd.com/"
LEGACY_INCLUSIONS = {"डॉक्टर से फ़ॉलो-अप": "doctor follow-ups", "हेल्थ कोच": "health coaching"}


def english_inclusions(offer):
    if "inclusions_en" in offer:
        return offer["inclusions_en"]
    return [LEGACY_INCLUSIONS[item] for item in offer.get("inclusions_hi", []) if item in LEGACY_INCLUSIONS]


def plan_duration(offer):
    return f"{offer['duration_months']}-month"


class PriceBook:
    def __init__(self, offers, checkout=None):
        self.offers = {offer["id"]: offer for offer in offers}
        self.checkout = checkout or {}

    @staticmethod
    def recent(checked_on):
        if not checked_on:
            return False
        try:
            age = (date.today() - date.fromisoformat(checked_on)).days
        except (TypeError, ValueError):
            return False
        return 0 <= age <= 30

    @classmethod
    def verified(cls, offer):
        return bool(offer and offer.get("source") and cls.recent(offer.get("verified_on"))
                and offer.get("fees_included") is True
                and type(offer.get("total_inr")) is int and offer["total_inr"] >= 0)

    def listings(self):
        return [dict(offer, current=self.verified(offer)) for offer in self.offers.values()]

    def care_offer(self, months, scope):
        candidates = [offer for offer in self.offers.values()
                      if offer["is_own"] and offer["duration_months"] == months
                      and offer.get("comparison_scope") == scope]
        verified = [offer for offer in candidates if self.verified(offer)]
        candidates = verified or candidates
        return candidates[0] if len(candidates) == 1 else None

    def reply(self, action, own_id=None, competitor_id=None, lines=(), preferred_moves=(), blocker_state=None):
        title, wording = PLAYBOOK[action]
        own = self.offers.get(own_id)
        other = self.offers.get(competitor_id)
        context = price_context(lines)
        diagnosis = blocker_state or {}
        blocker = diagnosis.get("blocker")
        prior_move = diagnosis.get("last_rep_move")
        previous_attempts = diagnosis.get("previous_attempts", 0)
        if action == "doctor_handoff" and medicine_not_helping(lines):
            return ("Arrange a doctor follow-up",
                    "Say: “I’m sorry the medicine hasn’t made a lasting difference. Would you like me to help arrange a doctor follow-up to review your symptoms and treatment? Please don’t change or stop the medicine without the doctor’s advice.”",
                    [])
        scope = own.get("comparison_scope") if own and own["is_own"] else "care_package"
        months = context["months"] or context["suggested_duration"]
        if months is not None and (not own or months != own["duration_months"]):
            # Prior conversation can guide a reference, but a comparison still needs explicit offers.
            if action != "compare_offers" or context["months"] is not None:
                own = self.care_offer(months, scope)
        if context["multiple_durations"]:
            own = None
        if action == "explain_plan_value":
            if blocker == "value_unclear":
                return ("Connect the plan to their need",
                        "Ask: “What are you hoping the plan will help you with? I can check whether those specific services are included in this option.”",
                        [CARE_SOURCE])
            if self.verified(own) and own["is_own"] and (inclusions := english_inclusions(own)):
                items = " and ".join(inclusions)
                return title, f"This plan includes {items}. Which would you like to hear more about?", [own["source"]]
            return title, wording, [CARE_SOURCE]
        if action == "compare_offers" and blocker == "price_comparison":
            if prior_move == "asked_scope":
                wording = ("Ask: “Could you share the exact quote or a breakdown, including its duration and what it covers? "
                           "I’ll compare those items with today’s Raaz checkout before comparing prices.”")
            else:
                wording = ("Ask: “How long does the other plan cover, and what does its price include? "
                           "I’ll check our current checkout for the same duration and items before comparing totals.”")
            return "Compare the same plan", wording, []
        if action == "acknowledge_affordability" and blocker == "affordability" and previous_attempts:
            if prior_move == "asked_budget":
                wording = ("You’ve already asked what budget would work. Don’t ask for it again. Say: "
                           "“Would you like me to check whether an available option fits the amount you mentioned? "
                           "I’ll confirm its full checkout total and inclusions first.”")
            elif prior_move in {"quoted_price", "explained_payment"}:
                wording = ("They have already heard the price details and still feel it is high. Say: "
                           "“Is the amount due now the main concern, or does the full plan total still feel too high?”")
            elif prior_move == "offered_option":
                wording = ("The other option did not resolve the concern. Say: “I don’t want to push a plan "
                           "that doesn’t fit. Would you like me to check what fits your budget, or leave it here?”")
            else:
                wording = ("The concern is still there after your last reply. Ask: “Is it the full total, "
                           "paying it at once, or what the plan includes that is making it feel too expensive?”")
            return "Respond to what remains", wording, []
        if action == "offer_callback" and preferred_moves and preferred_moves[0] == "offer_summary":
            return "Offer a summary", "Would a short summary of the plan and its total help you decide? I can share one if you'd like.", []
        if action in {"clarify_total_price", "acknowledge_affordability", "offer_alternative", "checkout_next_step"}:
            scoped = self.checkout_reply(context, months, own)
            if scoped:
                return scoped
        asked_for_option = action == "offer_alternative" or (
            action == "acknowledge_affordability" and context["requests_duration"]
        )
        if asked_for_option and context["months"] and not context["rejects_duration"]:
            if self.verified(own) and own["is_own"]:
                return title, f"The {plan_duration(own)} option is {MONEY(own['total_inr'])} total. Would you like to check what it includes?", [own["source"]]
            if own and own.get("snapshot"):
                return title, self.reference_wording(own), [own["source"]]
            return title, f"I'll check whether a {context['months']}-month option is available and confirm what's included and the total.", []
        if action == "acknowledge_affordability" and (
            context["budget"] is not None or self.verified(own) and own["is_own"]
        ):
            limit = context["budget"]
            alternatives = [
                offer for offer in self.offers.values()
                if offer["is_own"] and self.verified(offer) and scope
                and offer.get("comparison_scope") == scope
                and (limit is None or offer["total_inr"] <= limit)
                and (not own or offer["total_inr"] < own["total_inr"])
            ]
            if alternatives:
                option = min(alternatives, key=lambda offer: offer["total_inr"])
                duration = plan_duration(option)
                total = MONEY(option["total_inr"])
                return (title, f"There's a {duration} option for {total} total. Would you like to hear what's included?",
                        [option["source"]])
            if limit is not None:
                return title, f"I understand your budget is {MONEY(limit)}. I'll check which care options fit that amount and confirm what each includes.", []
        if action == "acknowledge_affordability" and preferred_moves:
            if preferred_moves[0] == "check_shorter_option":
                wording = "I understand the total feels high. Would you like me to check whether a shorter option is available and what the full price would be?"
            elif preferred_moves[0] in {"break_down_total", "explain_payment"}:
                wording = "I understand the total feels high. Let me break down the care, any separately listed tests, and payment fees. Is the full total or the amount due today the main concern?"
        if action == "acknowledge_affordability" and blocker == "affordability":
            wording = ("Say: “I understand the price feels high. Is the main issue the full total, "
                       "paying it at once, or whether the plan’s support is worth the price? I’ll focus on that.”")
            return "Find the real price concern", wording, []
        if action == "acknowledge_affordability" and own and own.get("snapshot") and scope == "care_package":
            shorter = self.care_offer(1, scope)
            if shorter and shorter.get("snapshot") and shorter["total_inr"] < own["total_inr"]:
                return (title,
                        f"I understand the upfront total feels high. The example listed one-month care at {MONEY(shorter['total_inr'])}. Would you like me to check whether that's available for you and confirm the full checkout price?",
                        [shorter["source"]])
        if action == "clarify_total_price" and self.verified(own) and own["is_own"]:
            wording = f"The total price for this {plan_duration(own)} plan is {MONEY(own['total_inr'])}."
            if preferred_moves and preferred_moves[0] == "explain_payment":
                wording += " I can also show what is due now and whether anything is due at delivery."
            elif preferred_moves and preferred_moves[0] in {"quote_price", "break_down_total"}:
                wording += " I can show you how that total is split on your checkout."
            elif preferred_moves and preferred_moves[0] == "explain_inclusions":
                if inclusions := english_inclusions(own):
                    wording += f" It includes {' and '.join(inclusions)}."
            return title, wording, [own["source"]]
        if action == "clarify_total_price" and context["multiple_durations"]:
            choices = [self.care_offer(duration, scope) for duration in context["mentioned_durations"]]
            if all(choice and choice.get("snapshot") for choice in choices):
                options = ", ".join(f"{MONEY(choice['total_inr'])} for {plan_duration(choice)} care" for choice in choices)
                return title, f"The example checkout shows {options}. I can confirm both current checkout totals so you can compare the amounts due.", list(dict.fromkeys(choice["source"] for choice in choices))
        if action == "clarify_total_price" and own and own.get("snapshot"):
            move = preferred_moves[0] if preferred_moves else None
            return title, self.reference_wording(own, move), [own["source"]]
        if action == "clarify_total_price" and not months and not context["multiple_durations"]:
            published = self.checkout.get("public_starting_price")
            if published and self.recent(published["checked_on"]):
                return title, f"Raaz MD advertises plans starting at {MONEY(published['inr'])}. {wording}", [published["source"]]
        if action == "clarify_total_price" and preferred_moves:
            if preferred_moves[0] == "explain_payment":
                wording = "I'll confirm the full checkout total and tell you what's due today and whether anything is due at delivery."
            elif preferred_moves[0] in {"quote_price", "break_down_total"} and months:
                wording = f"I'll check the {months}-month checkout and give you the total, with care, any separately listed tests, and payment fees shown separately."
        quoted = context["quote"]
        if action == "compare_offers" and quoted is not None and (
            not self.verified(other) or quoted != other["total_inr"]
        ):
            return title, f"For the {MONEY(quoted)} quote you were given, {wording[0].lower() + wording[1:]}", []
        if (action != "compare_offers" or not self.verified(own) or not self.verified(other)
                or not own["is_own"] or other["is_own"]
                or not own.get("comparison_scope")
                or own["comparison_scope"] != other.get("comparison_scope")
                or own["duration_months"] != other["duration_months"]
                or context["lab"] or context["payment"]):
            return title, wording, []
        ours, theirs = own["total_inr"], other["total_inr"]
        title = "Compare verified totals"
        wording = (f"For the {plan_duration(own)} plan, {other['provider']} charges {MONEY(theirs)} total "
                   f"and our total is {MONEY(ours)}.")
        if ours < theirs:
            wording += f" Our plan costs {MONEY(theirs - ours)} less overall."
        extras = [item for item in english_inclusions(own) if item not in english_inclusions(other)]
        if extras:
            wording += f" Our plan includes {' and '.join(extras)}."
        return title, wording, [own["source"], other["source"]]

    @staticmethod
    def reference_wording(offer, move=None):
        follow_up = "I'll confirm your care price and whether any tests or payment fees are listed separately."
        if move == "explain_payment":
            follow_up = "I'll confirm your full checkout total and what's due now or at delivery."
        elif move in {"quote_price", "break_down_total"}:
            follow_up = "I'll verify your care subtotal, separately listed tests, and any payment fees so you can see the full total."
        return (f"The example checkout showed {MONEY(offer['total_inr'])} for {plan_duration(offer)} care. "
                f"{follow_up}")

    def checkout_reply(self, context, months, own):
        if context["discount"]:
            return ("Confirm the price after the discount",
                    "I'll check whether the discount applies to this plan and confirm the final checkout total after any tests and payment fees.", [])
        if context["installments"]:
            return ("Check payment options",
                    "I'll check which payment options your checkout offers and what you'd pay now and later.", [])
        example = self.checkout.get("payment_example")
        if context["payment"] or context["combined"]:
            requested_months = months or (own["duration_months"] if own else None)
            if example and not context["multiple_durations"] and requested_months == example["duration_months"]:
                online = MONEY(example["online_inr"])
                care, labs = MONEY(example["care_inr"]), MONEY(example["labs_inr"])
                if context["payment"]:
                    upfront, door = MONEY(example["cod_upfront_inr"]), MONEY(example["cod_at_door_inr"])
                    total = MONEY(example["cod_upfront_inr"] + example["cod_at_door_inr"])
                    fee = MONEY(example["cod_fee_inr"])
                    return ("Explain the payment split",
                            f"The three-month care and tests example showed {online} online. Cash on delivery showed {upfront} upfront and {door} at the door, {total} total including the {fee} fee. I'll confirm what your checkout shows.",
                            [example["source"]])
                return ("Break down the example total",
                        f"The example checkout showed {care} for three-month care and {labs} for tests, or {online} together online. I'll check which items are in your checkout.",
                        [example["source"]])
            return ("Confirm the checkout breakdown",
                    "I'll check the care price, tests listed separately, and what you'd pay today and on delivery. Then I can confirm the full total.", [])
        lab = self.checkout.get("lab_example")
        if context["lab"] and lab:
            comprehensive, hormone = MONEY(lab["comprehensive_inr"]), MONEY(lab["hormone_inr"])
            return ("Explain the test price",
                    f"The example showed {comprehensive} for the comprehensive panel and {hormone} for the hormone panel, {MONEY(lab['combined_inr'])} together. I'll check which tests are listed for you and confirm your total.",
                    [lab["source"]])
        return None
