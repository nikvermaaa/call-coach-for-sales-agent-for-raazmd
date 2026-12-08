"""Small sparse multinomial logistic regression using only the standard library."""

from collections import Counter
import math
import random
import re
import unicodedata

from .transcript_text import transcript_display_text

MODEL_VERSION = 2
ACTIONS = (
    "stay_quiet", "clarify_total_price", "acknowledge_affordability", "compare_offers",
    "offer_callback", "acknowledge_customer_callback", "respect_decline", "doctor_handoff",
    "explain_plan_value", "offer_alternative", "checkout_next_step",
)
MARKUP = re.compile(r"\[[^\]]+\]|\d+|[^\w\s\u0900-\u097f]", re.UNICODE)


def normalize(text):
    return " ".join(MARKUP.sub(" ", unicodedata.normalize("NFKC", text).casefold()).split())


def features(inputs):
    lines = inputs["recent_lines"]
    text = lines[-1]["text"]
    current = normalize(text)
    last_rep = next((normalize(line["text"]) for line in reversed(lines[:-1])
                     if line["speaker"] == "rep"), "")
    result = {"bias", "speaker:" + lines[-1]["speaker"], "type:" + inputs["call_type"]}
    result.add("call:first" if inputs["call_no"] == 1 else "call:repeat")
    result.add("prior-calls:" + str(min(inputs["previous_calls_with_this_rep"], 3)))
    result.add("ai-lines:" + str(min(inputs["ai_lines_so_far"], 8) // 2))
    result.add("ai:heard" if inputs["ai_lines_so_far"] else "ai:none")
    result.add("rep:present" if inputs["first_rep_line_at_sec"] is not None else "rep:waiting")
    if inputs["first_rep_line_at_sec"] is not None:
        result.add("first-rep-offset:" + str(min(int(inputs["first_rep_line_at_sec"] // 10), 6)))
    if inputs["first_ai_line_at_sec"] is not None:
        result.add("first-ai-offset:" + str(min(int(inputs["first_ai_line_at_sec"] // 5), 6)))
    result.add("previous:" + (inputs["previous_call_type"] or "none"))
    result.add("elapsed:" + str(min(int(inputs["current_line_at_sec"] // 60), 5)))
    result.add("previous-talk:" + str(min(int(inputs["previous_talk_seconds_with_this_rep"] // 120), 4)))
    words = current.split()[:65]
    result.update("word:" + word for word in words)
    result.update("bigram:" + a + " " + b for a, b in zip(words, words[1:]))
    result.update("rep:" + word for word in last_rep.split()[:40])
    roman_words = normalize(transcript_display_text(text)).split()[:65]
    result.update("roman:" + word for word in roman_words)
    for word in words:
        word = "^" + word + "$"
        for width in (3, 4):
            result.update("char:" + word[i:i + width] for i in range(len(word) - width + 1))
    return result


def probabilities(weights, active):
    factor = 1 / math.sqrt(max(1, len(active) / 18))
    scores = [factor * sum(table.get(feature, 0) for feature in active) for table in weights]
    peak = max(scores)
    exps = [math.exp(value - peak) for value in scores]
    total = sum(exps)
    return [value / total for value in exps]


def fit(examples):
    label_counts = Counter(label for _, label in examples)
    raw = [(features(inputs), ACTIONS.index(label)) for inputs, label in examples]
    frequency = Counter(feature for active, _ in raw for feature in active)
    vocabulary = {feature for feature, count in frequency.most_common(6500) if count >= 2}
    rows = [(sorted(active & vocabulary), index) for active, index in raw]
    weights = [{} for _ in ACTIONS]
    rng = random.Random(71)
    for epoch in range(32):
        rng.shuffle(rows)
        rate = 0.28 / (1 + epoch * 0.055)
        for active, target in rows:
            scores = probabilities(weights, active)
            balance = min(2.2, math.sqrt(max(label_counts.values()) / label_counts[ACTIONS[target]]))
            step = rate * balance / math.sqrt(max(1, len(active) / 18))
            for index, table in enumerate(weights):
                update = step * ((index == target) - scores[index])
                for feature in active:
                    table[feature] = table.get(feature, 0) * 0.9995 + update
    return [{feature: round(value, 6) for feature, value in table.items() if abs(value) > 0.0001}
            for table in weights]


class Classifier:
    def __init__(self, data):
        self.weights = data["weights"]
        self.vocabulary = set().union(*self.weights)
        self.minimum = data["threshold"]
        self.report = data["report"]
        self.reply_moves = data.get("reply_moves", {})

    def predict(self, inputs):
        scores = probabilities(self.weights, sorted(features(inputs) & self.vocabulary))
        ranking = sorted(zip(ACTIONS, scores), key=lambda item: item[1], reverse=True)
        action, confidence = ranking[0]
        if confidence < self.minimum or confidence - ranking[1][1] < 0.10:
            action = "stay_quiet"
        return action, confidence
