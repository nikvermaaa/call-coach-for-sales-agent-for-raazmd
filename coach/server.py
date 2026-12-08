"""Local HTTP server for the coaching workspace and transcript input."""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

from .audio_bridge import AUDIO_ERRORS
from .deepgram_transcription import API_ERRORS as DEEPGRAM_ERRORS, valid_api_key as valid_deepgram_key
from .env import load_dotenv
from .model import ACTIONS, MODEL_VERSION, Classifier
from .playbook import PriceBook
from .role_resolver import PROVIDERS, valid_api_key as valid_role_key
from .session import Session
from .train import DATA_PATH, LABEL_PATH, MODEL_PATH, ROOT, train

STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}
SPEAKERS = {"customer", "rep", "ai", "doctor", "unknown"}
AUDIO_STATE = ROOT / ".coach"
AUDIO_DEPS = AUDIO_STATE / "audio-deps"
RECORDING_LIMIT = 250 * 1024 * 1024


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Workspace:
    def __init__(self):
        pairs = load_json(DATA_PATH)
        model = load_json(MODEL_PATH) if MODEL_PATH.exists() else {}
        if model.get("version") != MODEL_VERSION:
            model = train(pairs)
            MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = MODEL_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
            temporary.replace(MODEL_PATH)
        self.classifier = Classifier(model)
        self.prices = PriceBook(load_json(ROOT / "coach" / "price_book.json"),
                                load_json(ROOT / "coach" / "checkout_prices.json"))
        self.sessions = {}
        self.audio_uploads = set()
        self.audio_upload_number = 0
        self.last_audio_started = 0
        self.audio_job = None
        self.lock = Lock()
        self.calls = {}
        self.catalog = []
        for pair in pairs:
            history = []
            for call in pair["calls"]:
                key = f"{pair['pair_id']}/{call['call_no']}"
                metadata = {
                    "mode": "replay", "call_type": call["call_type"], "call_no": call["call_no"],
                    "previous_calls_with_this_rep": len(history),
                    "previous_talk_seconds_with_this_rep": sum(item["talk_seconds"] for item in history),
                    "previous_call_type": history[-1]["call_type"] if history else None,
                }
                history.append(call)
                if call["lines"]:
                    self.calls[key] = (metadata, call["lines"])
                    self.catalog.append({
                        "id": key, "pair": pair["pair_id"], "call_no": call["call_no"],
                        "call_type": call["call_type"], "lines": len(call["lines"]),
                        "span": call["lines"][-1]["sec"], "talk_seconds": call["talk_seconds"],
                    })

    def create(self, request):
        mode = request.get("mode", "replay")
        if mode == "replay":
            metadata, lines = self.calls[request["call_id"]]
            metadata = dict(metadata)
        elif mode == "live":
            call_type = request.get("call_type", "rep_dialled")
            if call_type not in {"rep_dialled", "ai_handoff"}:
                raise ValueError("Choose a supported call type.")
            count = request.get("call_no", 1)
            prior_talk = request.get("previous_talk_seconds", 0)
            prior_type = request.get("previous_call_type")
            if type(count) is not int or not 1 <= count <= 100 or type(prior_talk) is not int or not 0 <= prior_talk <= 86400:
                raise ValueError("Provide valid previous call information.")
            if prior_type not in (None, "rep_dialled", "ai_handoff"):
                raise ValueError("Choose a supported previous call type.")
            metadata = {
                "mode": mode, "call_type": call_type, "call_no": count,
                "previous_calls_with_this_rep": count - 1,
                "previous_talk_seconds_with_this_rep": prior_talk, "previous_call_type": prior_type,
            }
            lines = None
        else:
            raise ValueError("Choose replay or live.")
        metadata.update({key: request.get(key) for key in ("own_offer", "competitor_offer")})
        with self.lock:
            if len(self.sessions) >= 32:
                oldest = min(self.sessions.values(), key=lambda session: session.updated)
                oldest.close()
                del self.sessions[oldest.id]
            session = Session(self.classifier, self.prices, metadata, lines)
            self.sessions[session.id] = session
        return {
            "id": session.id, "metadata": metadata,
            "next_sec": lines[0]["sec"] if lines else None,
            "total_lines": len(lines) if lines else None, "span": lines[-1]["sec"] if lines else None,
        }

    def save_label(self, payload):
        call_id, position, action = (payload.get(name) for name in ("call_id", "position", "action"))
        if not isinstance(call_id, str) or call_id not in self.calls:
            raise ValueError("Choose a saved call.")
        lines = self.calls[call_id][1]
        if (type(position) is not int or not 1 <= position <= len(lines) or action not in ACTIONS
                or lines[position - 1]["speaker"] not in {"rep", "customer"}):
            raise ValueError("Select an action on a customer or rep line.")
        pair, call_no = call_id.split("/")
        label = {"pair_id": pair, "call_no": int(call_no), "line_no": position, "action": action}
        with self.lock:
            LABEL_PATH.parent.mkdir(parents=True, exist_ok=True)
            rows = load_json(LABEL_PATH) if LABEL_PATH.exists() else []
            rows = [row for row in rows if (row["pair_id"], row["call_no"], row["line_no"])
                    != (pair, int(call_no), position)]
            rows.append(label)
            temporary = LABEL_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(LABEL_PATH)
        return label

    def replay_audio(self, session, source, size, filename, role_provider, port):
        deepgram_key = os.environ.get("DEEPGRAM_API_KEY", "")
        role_key = os.environ.get(f"{role_provider.upper()}_API_KEY", "")
        if not 1 <= size <= RECORDING_LIMIT:
            raise ValueError("Choose a recording smaller than 250 MB.")
        if not valid_deepgram_key(deepgram_key):
            raise ValueError("Set a valid DEEPGRAM_API_KEY in the project .env file, then restart the server.")
        if role_provider not in PROVIDERS:
            raise ValueError("Choose Gemini, Groq, or phrase-based role detection.")
        if role_provider != "rules" and not valid_role_key(role_key):
            raise ValueError(f"Set a valid {role_provider.upper()}_API_KEY in the project .env file, then restart the server.")
        with self.lock:
            if session.closed:
                raise ValueError("This session has ended. Open a new audio session to replay a recording.")
            if session.id in self.audio_uploads or (self.audio_job and self.audio_job[0] is session):
                raise ValueError("This session is already processing a recording.")
            self.audio_uploads.add(session.id)
            self.audio_upload_number += 1
            upload_number = self.audio_upload_number
        recording = None
        diagnostics = None
        try:
            suffix = Path(filename).suffix.lower()
            if suffix not in {".mp4", ".m4a", ".wav", ".mp3", ".flac", ".ogg", ".webm", ".aac", ".mpeg"}:
                suffix = ".audio"
            with tempfile.NamedTemporaryFile(prefix="audio-", suffix=suffix, dir=AUDIO_STATE, delete=False) as out:
                recording = Path(out.name)
                while size:
                    if session.closed:
                        raise ValueError("The audio session ended during the upload.")
                    chunk = source.read(min(size, 128 * 1024))
                    if not chunk:
                        raise ValueError("The recording upload was interrupted.")
                    out.write(chunk)
                    size -= len(chunk)
            command = [sys.executable, "-B", "-m", "coach.audio_bridge", "--session", session.id, "--url",
                       f"http://127.0.0.1:{port}", "--file", str(recording), "--role-provider", role_provider]
            environment = dict(os.environ)
            environment["PYTHONPATH"] = os.pathsep.join(
                item for item in (str(AUDIO_DEPS), environment.get("PYTHONPATH", "")) if item)
            environment["DEEPGRAM_API_KEY"] = deepgram_key
            environment.pop("GEMINI_API_KEY", None)
            environment.pop("GROQ_API_KEY", None)
            if role_provider == "gemini":
                environment["ROLE_API_KEY"] = role_key
            elif role_provider == "groq":
                environment["ROLE_API_KEY"] = role_key
            else:
                environment.pop("ROLE_API_KEY", None)
            diagnostics = tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace")
            with self.lock:
                if session.closed:
                    raise ValueError("The audio session ended during the upload.")
                if upload_number < self.last_audio_started:
                    session.close(reason="replaced")
                    raise ValueError("A newer recording started while this file was uploading.")
                if self.audio_job:
                    previous_session, previous_process = self.audio_job
                    previous_session.close(reason="replaced")
                    self.stop_audio_process(previous_process)
                    self.audio_job = None
                process = subprocess.Popen(command, cwd=ROOT, env=environment,
                                           stdout=subprocess.DEVNULL, stderr=diagnostics)
                job = (session, process)
                self.audio_job = job
                self.last_audio_started = upload_number
        except (OSError, ValueError):
            if diagnostics is not None:
                diagnostics.close()
            if recording:
                recording.unlink(missing_ok=True)
            raise
        finally:
            with self.lock:
                self.audio_uploads.discard(session.id)

        def finish():
            diagnostic = ""
            try:
                while process.poll() is None:
                    try:
                        process.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        if session.closed:
                            with self.lock:
                                if self.audio_job is job:
                                    self.stop_audio_process(process)
                diagnostics.seek(0)
                diagnostic = diagnostics.read(2048)
            finally:
                try:
                    diagnostics.close()
                    recording.unlink(missing_ok=True)
                finally:
                    with self.lock:
                        if self.audio_job is job:
                            self.audio_job = None
            if process.returncode and not session.closed:
                problem = AUDIO_ERRORS.get(process.returncode) or DEEPGRAM_ERRORS.get(process.returncode)
                if problem:
                    details = [line.removeprefix("Deepgram diagnostic: ").strip()
                               for line in diagnostic.splitlines()
                               if line.startswith("Deepgram diagnostic:")]
                    if details:
                        problem += f" Details: {details[-1]}"
                    session.audio_notice(problem, retry=True)
                else:
                    session.audio_notice("Audio replay stopped before it finished. Open a new audio session to try again.")
                    session.close()

        Thread(target=finish, daemon=True).start()

    @staticmethod
    def stop_audio_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        pass

    def local_request(self):
        port = self.server.server_port
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.response({"error": "Use the local workspace address."}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
            self.response({"error": "Cross-origin access is disabled."}, 403)
            return False
        return True

    def write_headers(self, content_type, length=None, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def response(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.write_headers("application/json", len(body), status)
        self.wfile.write(body)

    def get_session(self, token):
        with self.server.workspace.lock:
            return self.server.workspace.sessions[token]

    def do_GET(self):
        if not self.local_request():
            return
        url = urlsplit(self.path)
        path = url.path
        workspace = self.server.workspace
        if path in STATIC:
            filename, media_type = STATIC[path]
            body = (ROOT / "coach_web" / filename).read_bytes()
            self.write_headers(media_type, len(body))
            self.wfile.write(body)
        elif path == "/api/calls":
            self.response(workspace.catalog)
        elif path == "/api/report":
            self.response(workspace.classifier.report)
        elif path == "/api/prices":
            self.response(workspace.prices.listings())
        elif path.startswith("/api/sessions/") and path.endswith("/events"):
            try:
                session = self.get_session(path.split("/")[-2])
                cursor = int(self.headers.get("Last-Event-ID") or parse_qs(url.query).get("after", [0])[0])
            except (ValueError, KeyError):
                self.response({"error": "Session or event cursor not found."}, 404)
                return
            self.stream(session, cursor)
        else:
            self.response({"error": "Not found."}, 404)

    def stream(self, session, cursor):
        self.write_headers("text/event-stream")
        self.close_connection = True
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                events, closed = session.wait_after(cursor)
                for event in events:
                    cursor = event["sequence"]
                    message = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"id: {cursor}\ndata: {message}\n\n".encode("utf-8"))
                if not events:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                if closed:
                    break
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self):
        if not self.local_request():
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            url = urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "recording":
                session = self.get_session(parts[2])
                if session.metadata["mode"] != "live":
                    raise ValueError("Open an audio session before adding a recording.")
                filename = self.headers.get("X-Audio-Filename", "recording.mp4")
                role_provider = self.headers.get("X-Role-Provider", "gemini")
                self.server.workspace.replay_audio(session, self.rfile, size, filename,
                                                   role_provider, self.server.server_port)
                self.response({"status": "processing"}, 202)
                return
            if not 0 <= size <= 64_000:
                self.response({"error": "Request is too large."}, 413)
                self.close_connection = True
                return
            payload = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(payload, dict):
                raise ValueError("Use a JSON object.")
            if parts == ["api", "sessions"]:
                self.response(self.server.workspace.create(payload), 201)
                return
            if parts == ["api", "labels"]:
                self.response(self.server.workspace.save_label(payload), 201)
                return
            if len(parts) != 4 or parts[:2] != ["api", "sessions"]:
                raise KeyError
            session = self.get_session(parts[2])
            endpoint = parts[3]
            if endpoint == "next" and session.metadata["mode"] == "replay":
                started = payload.get("started")
                timing = {"started": started} if type(started) in {int, float} and math.isfinite(started) else None
                self.response(session.step(timing))
            elif endpoint == "seek" and session.metadata["mode"] == "replay":
                self.response(session.advance_to(payload.get("position")))
            elif endpoint == "turn" and session.metadata["mode"] == "live":
                self.response(session.receive(read_turn(payload)))
            elif endpoint == "discard" and session.metadata["mode"] == "live":
                turn_id = payload.get("id")
                if not isinstance(turn_id, str) or not 0 < len(turn_id) <= 100:
                    raise ValueError("Provide a valid turn ID.")
                self.response(session.discard(turn_id))
            elif endpoint == "rep-activity" and session.metadata["mode"] == "live":
                active, started = payload.get("active"), payload.get("started_ms")
                if (type(active) is not bool or
                        (active and (type(started) not in {int, float} or not math.isfinite(started) or started <= 0))):
                    raise ValueError("Provide the rep activity state and a capture timestamp when speech starts.")
                self.response(session.rep_activity(active, started))
            elif endpoint == "recording-status" and session.metadata["mode"] == "live":
                stage = payload.get("stage")
                if stage not in ("transcribing", "partial", "assigned", "unassigned"):
                    raise ValueError("Unknown recording stage.")
                self.response(session.recording_status(stage))
            elif endpoint == "end":
                self.response(session.close())
            else:
                raise KeyError
        except KeyError:
            self.response({"error": "Call, session, or operation not found."}, 404)
        except (ValueError, TypeError) as error:
            self.close_connection = True
            self.response({"error": str(error)}, 400)
        except OSError:
            self.close_connection = True
            self.response({"error": "The local audio process could not start."}, 500)


def read_turn(payload):
    speaker = payload.get("speaker")
    text = payload.get("text")
    offset = payload.get("sec")
    turn_id = payload.get("id")
    final = payload.get("final", True)
    if (not isinstance(speaker, str) or speaker not in SPEAKERS
            or not isinstance(text, str) or not text.strip() or len(text) > 5000
            or type(offset) not in {int, float} or not math.isfinite(offset) or not 0 <= offset <= 86400
            or not isinstance(turn_id, str) or not 0 < len(turn_id) <= 100 or type(final) is not bool):
        raise ValueError("Provide a speaker, a nonempty transcript, an ID and a valid offset.")
    result = {"id": turn_id, "speaker": speaker, "text": text.strip(), "sec": offset, "final": final}
    label = payload.get("speaker_label")
    if speaker == "unknown" and label in ("Speaker 1", "Speaker 2"):
        result["speaker_label"] = label
    end = payload.get("speech_end_ms")
    if type(end) in {int, float} and math.isfinite(end) and end > 0 and final:
        result["speech_end_ms"] = end
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.workspace = Workspace()
        print(f"Coaching workspace: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
