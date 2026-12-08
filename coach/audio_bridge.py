"""Stream a call through Deepgram Nova-3 and send diarized turns to Call Coach."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import time
from threading import Lock, Thread
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from .deepgram_transcription import API_ERRORS, Word, streaming_url
from .env import load_dotenv
from .role_resolver import PROVIDERS, ResolverError, resolve_roles
from .speaker_replay import Segment, Turn, identify_partial_role, identify_roles, infer_turn_role

RATE = 16000
FRAME_SAMPLES = 480
FRAME_BYTES = FRAME_SAMPLES * 2
NO_AUDIO_TRACK = 31
UNREADABLE_FILE = 33
EMPTY_AUDIO = 34
AUDIO_ERRORS = {
    NO_AUDIO_TRACK: "This file has no audio track. Choose a recording that contains sound.",
    UNREADABLE_FILE: "This recording could not be decoded. Check that it plays, or export it again as MP4, M4A, or WAV.",
    EMPTY_AUDIO: "The audio track is empty. Check that the recording plays and has sound.",
}


def websocket_close_detail(error):
    close = getattr(error, "rcvd", None) or getattr(error, "sent", None)
    if close is None:
        return f"{type(error).__name__} (no close frame)"
    reason = " ".join(str(getattr(close, "reason", "") or "").split())[:140]
    suffix = f": {reason}" if reason else ""
    return f"{type(error).__name__} (close {close.code}{suffix})"


class RecordingInputError(ValueError):
    def __init__(self, code):
        super().__init__(AUDIO_ERRORS[code])
        self.code = code


def pcm_frames(args):
    if args.file:
        try:
            import av
            import numpy
        except ImportError:
            raise RecordingInputError(UNREADABLE_FILE) from None
        try:
            with av.open(str(args.file)) as container:
                if not container.streams.audio:
                    raise RecordingInputError(NO_AUDIO_TRACK)
                stream = container.streams.audio[0]
                resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
                buffer = bytearray()
                for frame in container.decode(stream):
                    for converted in resampler.resample(frame):
                        values = converted.to_ndarray().reshape(-1).astype("<i2", copy=False)
                        buffer.extend(values.tobytes())
                        while len(buffer) >= FRAME_BYTES:
                            yield bytes(buffer[:FRAME_BYTES])
                            del buffer[:FRAME_BYTES]
                for converted in resampler.resample(None):
                    values = converted.to_ndarray().reshape(-1).astype("<i2", copy=False)
                    buffer.extend(values.tobytes())
                while len(buffer) >= FRAME_BYTES:
                    yield bytes(buffer[:FRAME_BYTES])
                    del buffer[:FRAME_BYTES]
                if buffer:
                    yield bytes(buffer)
        except RecordingInputError:
            raise
        except Exception as error:
            if error.__class__.__module__.startswith("av"):
                raise RecordingInputError(UNREADABLE_FILE) from None
            raise
    else:
        while data := sys.stdin.buffer.read(FRAME_BYTES):
            yield data


def split_turns(words):
    turns = []
    current = []

    def append():
        if current:
            sentences = []
            sentence = []
            for word in current:
                sentence.append(word)
                if re.search(r"[.!?।॥][\"'”’)}\]]*$", word.text):
                    sentences.append(sentence)
                    sentence = []
            if sentence:
                sentences.append(sentence)

            group = []
            group_role = "unknown"

            def append_group():
                if group:
                    text = " ".join(word.text for word in group)
                    turns.append(Turn(Segment(group[0].start, max(word.end for word in group),
                                              group[0].speaker), text))

            for sentence_words in sentences:
                text = " ".join(word.text for word in sentence_words)
                role = infer_turn_role(text)
                if (group and role in {"rep", "customer"} and group_role in {"rep", "customer"}
                        and role != group_role):
                    append_group()
                    group = []
                    group_role = "unknown"
                group.extend(sentence_words)
                if role in {"rep", "customer"}:
                    group_role = role
            append_group()

    for word in words:
        if current and (word.speaker != current[-1].speaker or word.start - current[-1].end > 0.8
                        or (word.start - current[0].start > 14
                            and re.search(r"[.!?।॥][\"'”’)}\]]*$", current[-1].text))):
            append()
            current = []
        current.append(word)
    append()
    return turns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="stream a recording at its original pace")
    source.add_argument("--pcm", action="store_true", help="read live mono 16 kHz signed 16-bit PCM from stdin")
    parser.add_argument("--session", required=True, help="session ID shown in the workspace")
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--role-provider", choices=tuple(sorted(PROVIDERS)), default="gemini")
    args = parser.parse_args()
    if args.pcm:
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    address = urlsplit(args.url)
    if address.scheme != "http" or address.hostname not in {"127.0.0.1", "localhost"}:
        parser.error("--url must point to the local workspace.")
    if len(args.session) != 32 or any(char not in "0123456789abcdef" for char in args.session):
        parser.error("Use the session ID displayed by the workspace.")
    if args.file and (not args.file.is_file() or not args.file.stat().st_size):
        parser.error("Choose a nonempty audio or MP4 recording.")
    deepgram_key = os.environ.get("DEEPGRAM_API_KEY", "")
    role_key = os.environ.get("ROLE_API_KEY", "") or os.environ.get(f"{args.role_provider.upper()}_API_KEY", "")
    if not deepgram_key:
        parser.error("Set DEEPGRAM_API_KEY in the project .env file, then restart the server.")

    try:
        frames = iter(pcm_frames(args))
        first_frame = next(frames)
    except RecordingInputError as error:
        parser.exit(error.code, f"{error}\n")
    except StopIteration:
        parser.exit(EMPTY_AUDIO, f"{AUDIO_ERRORS[EMPTY_AUDIO]}\n")
    frames = _prepend(first_frame, frames)

    endpoint = f"{args.url.rstrip('/')}/api/sessions/{args.session}"

    def request(route, payload):
        req = Request(endpoint + route, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=15) as response:
            response.read()

    state = {"turn_id": None, "start": None, "buffer": [], "turns": [], "roles": {},
             "role_ready": False, "role_pending": [], "role_job": False, "error": None,
             "diagnostic": None, "close_requested": False,
             "role_attempted_single": False, "rep_active": False, "labels": {}}
    lock = Lock()
    label_lock = Lock()
    publish_lock = Lock()
    epoch_ms = 0

    def speaker_label(speaker):
        if speaker is None:
            return "Speaker"
        # The transcript handler may assign a display label while holding the state lock.
        with label_lock:
            labels = state["labels"]
            if speaker not in labels:
                labels[speaker] = f"Speaker {len(labels) + 1}"
            return labels[speaker]

    def publish_turn(turn, turn_id):
        role = infer_turn_role(turn.text, state["roles"].get(turn.segment.speaker, "unknown"))
        if role == "rep":
            started = epoch_ms + round(turn.segment.start * 1000)
            request("/rep-activity", {"active": True, "started_ms": started})
        line = {"id": turn_id, "speaker": role, "sec": turn.segment.start, "text": turn.text,
                "final": True, "speech_end_ms": epoch_ms + round(turn.segment.end * 1000)}
        if role == "unknown":
            line["speaker_label"] = speaker_label(turn.segment.speaker)
        request("/turn", line)
        if role == "rep":
            request("/rep-activity", {"active": False})

    def flush_roles():
        with publish_lock:
            with lock:
                if not state["role_ready"] or not state["role_pending"]:
                    return
                pending = list(state["role_pending"])
                state["role_pending"].clear()
            for turn_id, turn in pending:
                publish_turn(turn, turn_id)

    def resolve_background(snapshot):
        try:
            roles = resolve_roles(snapshot, args.role_provider, role_key)
        except ResolverError:
            roles = identify_roles(snapshot, "auto")
        with lock:
            speakers = {turn.segment.speaker for turn in state["turns"] if turn.segment.speaker is not None}
            if len(speakers) == 2 and len(roles) == 1:
                known = next(iter(roles))
                missing = next(speaker for speaker in speakers if speaker != known)
                roles[missing] = "customer" if roles[known] == "rep" else "rep"
            elif len(speakers) == 2 and not roles:
                roles = identify_roles(state["turns"], "auto")
            state["roles"] = roles
            state["role_ready"] = len(speakers) == 2 or len(roles) == 1
            state["role_job"] = False
        if len(roles) == 2:
            request("/recording-status", {"stage": "assigned"})
        elif state["role_ready"]:
            request("/recording-status", {"stage": "unassigned"})
        flush_roles()

    def completed_utterance(words):
        turns = split_turns(words)
        if not turns:
            return
        stage = None
        resolve = False
        with lock:
            state["turns"].extend(turns)
            snapshot = list(state["turns"])
            state["role_pending"].extend((state["turn_id"] if index == 1 else f"{state['turn_id']}-{index}", turn)
                                          for index, turn in enumerate(turns, 1))
            speakers = {turn.segment.speaker for turn in snapshot if turn.segment.speaker is not None}
            if args.role_provider == "rules":
                roles = identify_roles(snapshot, "auto")
                if roles:
                    state["roles"] = roles
                    state["role_ready"] = True
                    stage = "assigned"
                elif len(speakers) == 1:
                    partial = identify_partial_role(snapshot)
                    if partial:
                        state["roles"] = partial
                        state["role_ready"] = True
                        stage = "partial"
                elif len(speakers) >= 2:
                    state["role_ready"] = True
                    stage = "unassigned"
            elif len(speakers) == 2 and len(state["roles"]) == 1:
                known = next(iter(state["roles"]))
                missing = next(speaker for speaker in speakers if speaker != known)
                state["roles"][missing] = "customer" if state["roles"][known] == "rep" else "rep"
                state["role_ready"] = True
                stage = "assigned"
            elif len(speakers) == 2 and not state["role_job"]:
                resolve = True
            elif len(speakers) == 1 and not state["roles"]:
                partial = identify_partial_role(snapshot)
                if partial:
                    state["roles"] = partial
                    state["role_ready"] = True
                    stage = "partial"
                elif not state["role_job"] and not state["role_attempted_single"]:
                    state["role_attempted_single"] = True
                    resolve = True
            if resolve:
                state["role_job"] = True
            state["buffer"] = []
            state["start"] = None
            state["turn_id"] = None
        if stage:
            request("/recording-status", {"stage": stage})
        if resolve:
            Thread(target=resolve_background, args=(snapshot,), daemon=True).start()
        flush_roles()

    def handle_result(payload):
        if payload.get("type") == "Error":
            provider_code = payload.get("err_code") or payload.get("code") or "unspecified"
            state["diagnostic"] = f"Deepgram returned error code {str(provider_code)[:80]}"
            state["error"] = RuntimeError("Deepgram provider error")
            return
        if payload.get("type") != "Results":
            return
        try:
            alternative = payload["channel"]["alternatives"][0]
        except (KeyError, IndexError, TypeError):
            return
        transcript = alternative.get("transcript", "").strip()
        raw_words = alternative.get("words", [])
        words = []
        for item in raw_words:
            try:
                start, end, text = float(item["start"]), float(item["end"]), item.get("punctuated_word") or item["word"]
                speaker = item.get("speaker")
                if speaker is not None and type(speaker) is not int:
                    speaker = None
                if text and start >= 0 and end >= start:
                    words.append(Word(start, end, speaker, str(text)))
            except (KeyError, TypeError, ValueError):
                continue
        if not transcript and not words:
            if payload.get("speech_final") and state["buffer"]:
                finish_utterance()
            return
        with lock:
            if state["turn_id"] is None:
                state["start"] = words[0].start if words else float(payload.get("start", 0))
                state["turn_id"] = f"nova-{uuid4().hex}"
            turn_id = state["turn_id"]
            if payload.get("is_final") and words:
                state["buffer"].extend(words)
            display_text = " ".join(word.text for word in state["buffer"])
            if not payload.get("is_final"):
                display_text = " ".join(part for part in (display_text, transcript) if part)
            if words:
                speakers = Counter(word.speaker for word in words if word.speaker is not None)
                speaker_id = speakers.most_common(1)[0][0] if speakers else None
            else:
                speaker_id = None
            partial_words = (list(state["buffer"]) if payload.get("is_final")
                             else [*state["buffer"], *words])
            partial_turns = split_turns(partial_words)
            partial_lines = []
            for index, turn in enumerate(partial_turns, 1):
                role = infer_turn_role(turn.text, state["roles"].get(turn.segment.speaker, "unknown"))
                partial_id = turn_id if index == 1 else f"{turn_id}-{index}"
                line = {"id": partial_id, "speaker": role, "sec": turn.segment.start,
                        "text": turn.text, "final": False}
                if role == "unknown":
                    line["speaker_label"] = speaker_label(turn.segment.speaker)
                partial_lines.append(line)
            if not partial_lines and display_text:
                role = infer_turn_role(display_text, state["roles"].get(speaker_id, "unknown"))
                partial_lines.append({"id": turn_id, "speaker": role, "sec": state["start"],
                                      "text": display_text, "final": False})
        if display_text:
            for partial in partial_lines:
                if partial["speaker"] == "rep" and transcript and not state["rep_active"]:
                    state["rep_active"] = True
                    request("/rep-activity", {"active": True,
                                              "started_ms": epoch_ms + round(partial["sec"] * 1000)})
                elif partial["speaker"] != "rep" and state["rep_active"]:
                    state["rep_active"] = False
                    request("/rep-activity", {"active": False})
                request("/turn", partial)
        if payload.get("is_final") and payload.get("speech_final"):
            finish_utterance()

    def finish_utterance():
        completed_utterance(list(state["buffer"]))
        if state["rep_active"]:
            state["rep_active"] = False
            request("/rep-activity", {"active": False})

    request("/recording-status", {"stage": "transcribing"})
    try:
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect
        ws = connect(streaming_url(), additional_headers={"Authorization": f"Token {deepgram_key}"},
                     open_timeout=20, close_timeout=5, max_size=2 * 1024 * 1024)
    except ImportError:
        parser.exit(46, "Install websockets 15 in .coach/audio-deps and restart the workspace.\n")
    except Exception as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        code = 41 if status in (401, 403) else 42 if status in (402, 429) else 43
        detail = f"Deepgram diagnostic: handshake failed ({type(error).__name__}"
        if status is not None:
            detail += f", HTTP {status}"
        print(detail + ")", file=sys.stderr, flush=True)
        parser.exit(code, f"{API_ERRORS[code]}\n")

    def receive():
        try:
            while True:
                try:
                    message = ws.recv(timeout=0.5)
                except TimeoutError:
                    continue
                except ConnectionClosed as error:
                    close = getattr(error, "rcvd", None)
                    if not state["close_requested"] or close is None or close.code != 1000:
                        state["diagnostic"] = "Deepgram closed midstream: " + websocket_close_detail(error)
                        state["error"] = RuntimeError("Deepgram closed the stream")
                    break
                if isinstance(message, str):
                    try:
                        handle_result(json.loads(message))
                    except (ValueError, TypeError):
                        continue
        except Exception as error:
            state["diagnostic"] = f"Deepgram receive failed ({type(error).__name__})"
            state["error"] = RuntimeError("Deepgram receive failed")

    origin = time.monotonic()
    epoch_ms = int(time.time() * 1000)
    reader = Thread(target=receive, daemon=True)
    reader.start()
    print("Deepgram Nova-3 stream active.", flush=True)
    try:
        for index, frame in enumerate(frames):
            if state["error"]:
                raise state["error"]
            if not frame:
                continue
            if args.file:
                deadline = origin + (index * FRAME_SAMPLES / RATE)
                pause = deadline - time.monotonic()
                if pause > 0:
                    time.sleep(pause)
            ws.send(frame)
        state["close_requested"] = True
        ws.send(json.dumps({"type": "CloseStream"}))
        reader.join(timeout=10)
        if reader.is_alive():
            state["diagnostic"] = "Timed out waiting for the final Deepgram results"
            raise TimeoutError
        if state["error"]:
            raise state["error"]
        if state["buffer"]:
            finish_utterance()
    except KeyboardInterrupt:
        try:
            ws.send(json.dumps({"type": "CloseStream"}))
        except Exception:
            pass
    except Exception as error:
        detail = websocket_close_detail(error) if isinstance(error, ConnectionClosed) else type(error).__name__
        state["diagnostic"] = state["diagnostic"] or f"Deepgram audio stream failed ({detail})"
        try:
            ws.close()
        except Exception:
            pass
        print(f"Deepgram diagnostic: {state['diagnostic']}", file=sys.stderr, flush=True)
        parser.exit(43, f"{API_ERRORS[43]}\n")
    finally:
        if ws:
            try:
                ws.close()
            except Exception:
                pass

    if not state["turns"]:
        parser.exit(44, f"{API_ERRORS[44]}\n")
    with lock:
        state["role_ready"] = True
    flush_roles()
    request("/recording-status", {"stage": "assigned" if len(state["roles"]) == 2 else "unassigned"})
    request("/end", {})


def _prepend(first, iterator):
    yield first
    yield from iterator


if __name__ == "__main__":
    main()
