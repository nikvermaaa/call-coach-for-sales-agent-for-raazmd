"""Call state shared by transcript replay and streamed audio transcripts."""

from collections import deque
from threading import Condition
from uuid import uuid4
import time

from .blockers import diagnose
from .patterns import turn_intent
from .transcript_text import transcript_display_text


class Session:
    def __init__(self, classifier, prices, metadata, lines=None):
        self.id = uuid4().hex
        self.classifier = classifier
        self.prices = prices
        self.metadata = metadata
        self.lines = lines
        self.position = 0
        self.history = deque(maxlen=6)
        self.events = deque(maxlen=5000)
        self.condition = Condition()
        self.sequence = 0
        self.ai_lines = 0
        self.first_ai = None
        self.first_rep = None
        self.declined = False
        self.card = None
        self.last_prompt = None
        self.partials = {}
        self.final_ids = set()
        self.rep_speaking = False
        self.rep_started_ms = None
        self.end_offset = 0
        self.closed = False
        self.updated = time.monotonic()

    def publish(self, kind, **data):
        self.updated = time.monotonic()
        self.sequence += 1
        event = {"sequence": self.sequence, "kind": kind, **data}
        self.events.append(event)
        self.condition.notify_all()
        return event

    def step(self, replay_timing=None):
        with self.condition:
            if self.closed:
                raise ValueError("This session has ended.")
            if self.lines is None or self.position == len(self.lines):
                return self.close()
            self.position += 1
            line = self.lines[self.position - 1]
            event = self.receive(
                {**line, "id": f"replay-{self.position}", "final": True}, replay_timing)
            return {**event, "next_sec": (self.lines[self.position]["sec"]
                                         if self.position < len(self.lines) else None)}

    def receive(self, line, replay_timing=None):
        with self.condition:
            if self.closed:
                raise ValueError("This session has ended.")
            started = time.perf_counter()
            speaker, offset = line["speaker"], line["sec"]
            if line["id"] in self.final_ids:
                raise ValueError("This turn has already been finalized.")
            if line["final"]:
                self.partials.pop(line["id"], None)
                self.final_ids.add(line["id"])
                self.history.append(line)
                self.end_offset = max(self.end_offset, offset)
                if speaker == "ai":
                    self.ai_lines += 1
                    if self.first_ai is None:
                        self.first_ai = offset
                if speaker == "rep" and self.first_rep is None:
                    self.first_rep = offset
            else:
                self.partials[line["id"]] = line

            action, confidence = "stay_quiet", 0.0
            explicit_action = False
            blocker_state = None
            if speaker == "customer" and (self.metadata["call_type"] != "ai_handoff" or self.first_rep is not None):
                recent = list(self.history)
                if not line["final"]:
                    recent = (recent + [line])[-6:]
                inputs = {
                    **self.metadata,
                    "recent_lines": recent,
                    "current_line_at_sec": offset,
                    "ai_lines_so_far": self.ai_lines,
                    "first_ai_line_at_sec": self.first_ai,
                    "first_rep_line_at_sec": self.first_rep,
                }
                explicit = turn_intent(recent)
                if explicit is not None:
                    action, confidence, explicit_action = explicit, None, True
                elif line["final"]:
                    action, confidence = self.classifier.predict(inputs)
                blocker_state = diagnose(recent, action if action != "stay_quiet" else explicit)
                if self.declined and action != "doctor_handoff":
                    action = "stay_quiet"
                cue_ready = line["final"] or explicit_action
                if cue_ready and offset >= self.end_offset and action != "stay_quiet":
                    if action == "respect_decline" and explicit_action and line["final"]:
                        self.declined = True
                    rep_in_progress = self.rep_speaking or any(
                        part["speaker"] in {"rep", "doctor"} for part in self.partials.values())
                    rep_already_started = (line.get("speech_end_ms") and self.rep_started_ms
                                           and self.rep_started_ms >= line["speech_end_ms"])
                    if not (rep_in_progress or rep_already_started):
                        title, wording, sources = self.prices.reply(
                            action, self.metadata.get("own_offer"), self.metadata.get("competitor_offer"),
                            lines=recent, preferred_moves=getattr(self.classifier, "reply_moves", {}).get(action, ()),
                            blocker_state=blocker_state)
                        repeated = (self.last_prompt and self.last_prompt[:2] == (action, wording)
                                    and offset - self.last_prompt[2] < 12)
                        if not repeated:
                            self.card = {"action": action, "title": title, "wording": wording,
                                         "sources": sources, "confidence": confidence, "trigger": line["id"],
                                         "revision": self.sequence + 1, "diagnosis": blocker_state}
                            self.last_prompt = action, wording, offset
            display_line = {**line, "display_text": transcript_display_text(line["text"])}
            return self.publish("line", line=display_line, card=self.card,
                                position=self.position, predicted=action,
                                replay_timing=replay_timing,
                                decision_ms=round((time.perf_counter() - started) * 1_000, 2))

    def advance_to(self, position):
        with self.condition:
            if type(position) is not int or not self.position < position <= len(self.lines):
                raise ValueError("Choose a later line in this call.")
            while self.position < position:
                result = self.step()
            return result

    def close(self, reason=None):
        with self.condition:
            if self.closed:
                return self.events[-1]
            self.closed = True
            return self.publish("ended", card=self.card, position=self.position, reason=reason)

    def discard(self, turn_id):
        with self.condition:
            self.partials.pop(turn_id, None)
            return self.publish("discarded", id=turn_id, card=self.card, position=self.position)

    def rep_activity(self, active, started_ms):
        with self.condition:
            if self.closed:
                raise ValueError("This session has ended.")
            self.rep_speaking = active
            if active:
                self.rep_started_ms = started_ms
            return self.publish("rep_activity", active=active, started_ms=started_ms, card=self.card)

    def audio_notice(self, message, retry=False):
        with self.condition:
            if not self.closed:
                self.publish("audio_notice", message=message, retry=retry)

    def recording_status(self, stage):
        with self.condition:
            if self.closed:
                raise ValueError("This session has ended.")
            return self.publish("recording_status", stage=stage)

    def wait_after(self, cursor):
        with self.condition:
            self.condition.wait_for(lambda: self.sequence > cursor or self.closed, timeout=12)
            return [event for event in self.events if event["sequence"] > cursor], self.closed
