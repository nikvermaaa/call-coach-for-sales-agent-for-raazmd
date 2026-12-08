"""Identify the two speakers of a mixed recording and replay labeled turns."""

from collections import Counter
from dataclasses import dataclass
from itertools import groupby
import re
import time

from .patterns import seed_label

ROLE_CUES = {
    "intro": re.compile(
        r"(?:calling|speaking)\s+from\s+.{0,18}(?:raaz|raj|raz|large\s*md)|"
        r"(?:i(?:'m| am)\s+from\s+.{0,12}(?:raaz|raj|raz|large\s*md))|"
        r"(?:i(?:'m| am)\s+[\w .'-]{1,30}\s+from\s+.{0,12}(?:raaz|raj|raz|large\s*md))|"
        r"(?:raaz|raazmd|raj\s*md|raz\s*md|large\s*md|राज़?|रा[ज़ज]|राज़?\s*एमडी).{0,35}"
        r"(?:se\s+(?:bol|baat)|से\s+(?:बोल|बात)|speaking|calling)",
        re.IGNORECASE,
    ),
    "rep": re.compile(
        r"(?:i can|let me|i.ll)\s+(?:explain|check|clarify|confirm|help)|"
        r"(?:main|mein|मैं).{0,28}(?:bata deta|samjha deta|check kar|confirm kar|बता दे|समझा दे|चेक कर|कन्फर्म कर)|"
        r"(?:समझ गया|samajh gaya).{0,70}(?:आप चाहें|अगर आप चाहते|हम देख सकते|बता दूँ|विकल्प)|"
        r"(?:मैं|हम).{0,35}(?:checkout|price|कीमत|दोनों option|दोनों विकल्प).{0,35}(?:देख|confirm|बता)|"
        r"(?:उस price|उस कीमत).{0,60}(?:दोनों option|दोनों विकल्प|total|कुल खर्च)|"
        r"दोनों option.{0,45}(?:total|देख लेते)|"
        r"(?:doctor|डॉक्टर).{0,32}(?:follow.?up|फ़ॉलो.?अप).{0,60}(?:health coach|हेल्थ कोच|support|सपोर्ट)|"
        r"(?:समझ गया|समझ गई).{0,35}(?:अपने|आपके) time.{0,20}(?:धन्यवाद|शुक्रिया)|"
        r"aap.{0,18}(?:enquiry ki|baat kar sakte hain)|आपने.{0,45}(?:इंक्वायरी|पूछा था|पूछा)",
        re.IGNORECASE,
    ),
    "customer": re.compile(
        r"\b(?:mereko|mere ko|mera fayda|what do i get|can i get|too expensive|can.t afford)\b|"
        r"(?:मेरे\s*को|मेरा\s*फ[़]?ायदा|मुझे\s*नहीं\s*चाहिए|मेरे\s*बजट|"
        r"(?:हाँ|हां|जी).{0,24}(?:अभी|abhi).{0,24}(?:बात कर सकते|बताइए|बताइये))",
        re.IGNORECASE,
    ),
}


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    speaker: int | None


@dataclass(frozen=True)
class Turn:
    segment: Segment
    text: str


def identify_roles(turns, first_speaker):
    speakers = list(dict.fromkeys(turn.segment.speaker for turn in turns if turn.segment.speaker is not None))
    if len(speakers) != 2:
        return {}
    first, second = speakers
    if first_speaker != "auto":
        return {first: first_speaker, second: "customer" if first_speaker == "rep" else "rep"}
    scores = Counter()
    for turn in turns:
        speaker, text = turn.segment.speaker, turn.text
        if speaker is None:
            continue
        if ROLE_CUES["intro"].search(text):
            scores[speaker] += 7
        elif ROLE_CUES["rep"].search(text):
            scores[speaker] += 3
        elif ROLE_CUES["customer"].search(text) or seed_label(text) in {
            "clarify_total_price", "explain_plan_value", "acknowledge_affordability",
            "offer_alternative", "compare_offers", "respect_decline",
        }:
            scores[speaker] -= 2
    margin = scores[first] - scores[second]
    if abs(margin) < 4:
        return {}
    rep, customer = (first, second) if margin > 0 else (second, first)
    return {rep: "rep", customer: "customer"}


def identify_partial_role(turns):
    """Use an explicit sales introduction or customer objection before both voices appear."""
    speakers = list(dict.fromkeys(turn.segment.speaker for turn in turns if turn.segment.speaker is not None))
    if len(speakers) != 1:
        return {}
    speaker = speakers[0]
    score = 0
    for turn in turns:
        if turn.segment.speaker != speaker:
            continue
        if ROLE_CUES["intro"].search(turn.text):
            score += 7
        elif ROLE_CUES["rep"].search(turn.text):
            score += 3
        elif ROLE_CUES["customer"].search(turn.text) or seed_label(turn.text) in {
            "clarify_total_price", "explain_plan_value", "acknowledge_affordability",
            "offer_alternative", "compare_offers", "respect_decline",
        }:
            score -= 3
    if score >= 4:
        return {speaker: "rep"}
    if score <= -3:
        return {speaker: "customer"}
    return {}


def infer_turn_role(text, fallback="unknown"):
    """Correct a turn-level role when diarization merges the two voices."""
    if ROLE_CUES["intro"].search(text) or ROLE_CUES["rep"].search(text):
        return "rep"
    action = seed_label(text)
    if action in {
        "clarify_total_price", "explain_plan_value", "acknowledge_affordability",
        "compare_offers", "offer_alternative", "respect_decline", "offer_callback",
    } or ROLE_CUES["customer"].search(text):
        return "customer"
    return fallback


def non_overlapping(segments):
    """Assign simultaneous voices to an unknown segment rather than either role."""
    events = [(point, segment.speaker, delta) for segment in segments
              for point, delta in ((segment.start, 1), (segment.end, -1))]
    active = Counter()
    merged = []
    previous = 0.0
    for point, changes in groupby(sorted(events), key=lambda event: event[0]):
        if active and point > previous:
            speaker = next(iter(active)) if len(active) == 1 else None
            if merged and merged[-1].speaker == speaker and previous - merged[-1].end <= 0.12:
                merged[-1] = Segment(merged[-1].start, point, speaker)
            else:
                merged.append(Segment(previous, point, speaker))
        for _, speaker, delta in changes:
            active[speaker] += delta
            if not active[speaker]:
                del active[speaker]
        previous = point
    return [part for part in merged if part.end - part.start >= 0.22]


def speech_segments(samples, model_dir):
    import sherpa_onnx

    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(model_dir / "segmentation.onnx"), window_shift_ratio=0.2,
            ),
            num_threads=2,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_dir / "embedding.onnx"), num_threads=2,
        ),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=2),
        min_duration_on=0.18,
        min_duration_off=0.18,
    )
    if not config.validate():
        raise ValueError("Local speaker models are unavailable.")
    engine = sherpa_onnx.OfflineSpeakerDiarization(config)
    return engine.process(samples).sort_by_start_time()


def analyze_recording(samples, model_dir, rate, transcribe, numpy):
    segments = non_overlapping(speech_segments(samples, model_dir))
    turns = []
    for segment in segments:
        start = round(segment.start * rate)
        end = min(len(samples), round(segment.end * rate))
        while start < end:
            boundary = min(end, start + rate * 8)
            if boundary < end:
                # Near the max window size, prefer a quiet boundary over a cut mid-word.
                candidates = range(boundary - rate, boundary + 1, rate // 10)
                boundary = min(candidates, key=lambda offset: float(
                    numpy.mean(samples[offset - rate // 20:offset + rate // 20] ** 2)))
            if boundary - start >= rate * 0.18:
                text = transcribe(samples[start:boundary])
                if text:
                    turns.append(Turn(Segment(start / rate, boundary / rate, segment.speaker), text))
            start = boundary
    return turns


def replay_turns(turns, roles, request):
    speakers = list(dict.fromkeys(turn.segment.speaker for turn in turns if turn.segment.speaker is not None))
    schedule = []
    for index, turn in enumerate(turns):
        role = roles.get(turn.segment.speaker, "unknown")
        if role == "rep":
            schedule.append((turn.segment.start, 1, index, "rep_start"))
        schedule.append((turn.segment.end, 0, index, "turn"))
    origin = time.monotonic()
    for offset, _, index, kind in sorted(schedule):
        delay = origin + offset - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        turn = turns[index]
        role = roles.get(turn.segment.speaker, "unknown")
        if kind == "rep_start":
            request("/rep-activity", {"active": True, "started_ms": round(time.time() * 1000)})
            continue
        line = {
            "id": f"prepared-{index}", "speaker": role, "sec": turn.segment.start,
            "text": turn.text, "final": True,
        }
        if role == "unknown" and turn.segment.speaker is not None:
            line["speaker_label"] = f"Speaker {speakers.index(turn.segment.speaker) + 1}"
        request("/turn", line)
        if role == "rep":
            request("/rep-activity", {"active": False})
