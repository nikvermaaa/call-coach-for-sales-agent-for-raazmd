"""Map diarized transcript speaker IDs to sales rep and customer roles."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .speaker_replay import identify_roles

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-20b"
PROVIDERS = {"gemini", "groq", "rules"}


class ResolverError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def valid_api_key(key):
    return isinstance(key, str) and re.fullmatch(r"[!-~]{1,512}", key) is not None


def request_json(url, payload, headers):
    request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            return json.loads(response.read(256 * 1024))
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError):
        raise ResolverError("The role detection API did not return a usable result. Check its key and try again.") from None


def provider_result(provider, key, transcript):
    prompt = (
        "Map diarized speaker IDs in this sales call transcript to rep and customer roles. "
        "The sales representative introduces themself, typically by saying they are calling or speaking "
        "from Raaz MD (the audio may transcribe it as Large MD). The other speaker is the customer. "
        "Use the utterance context and wording, not assumptions about voice pitch, gender, or accent. "
        "There may be only one speaker so far. If that speaker clearly introduces themself as the sales rep, "
        "return that ID as rep_speaker and null as customer_speaker. Otherwise return only a role that is "
        "supported by the words. Return JSON only: {\"rep_speaker\": integer|null, "
        "\"customer_speaker\": integer|null, \"confidence\": number}. "
        "If no role is supported, return null for both IDs and confidence 0."
    )
    content = json.dumps([{"speaker": turn.segment.speaker, "text": turn.text} for turn in transcript],
                         ensure_ascii=False)
    if provider == "gemini":
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt + "\nTranscript: " + content}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 120,
                                 "responseMimeType": "application/json"},
        }
        result = request_json(GEMINI_URL, payload, {"x-goog-api-key": key})
        try:
            raw = result["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            raise ResolverError("Gemini did not return a speaker-role result.") from None
    elif provider == "groq":
        payload = {
            "model": GROQ_MODEL, "temperature": 0, "max_tokens": 120,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": prompt},
                         {"role": "user", "content": "Transcript: " + content}],
        }
        result = request_json(GROQ_URL, payload, {"Authorization": f"Bearer {key}"})
        try:
            raw = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ResolverError("Groq did not return a speaker-role result.") from None
    else:
        raise ResolverError("Choose Gemini, Groq, or phrase-based role detection.")
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        raise ResolverError("The role detection model returned invalid JSON.") from None


def resolve_roles(transcript, provider="rules", key=""):
    """Prefer the selected text model; validate its mapping against actual IDs."""
    speakers = list(dict.fromkeys(turn.segment.speaker for turn in transcript
                                  if turn.segment.speaker is not None))
    if len(speakers) not in {1, 2}:
        return {}
    if provider == "rules":
        return identify_roles(transcript, "auto")
    if provider not in PROVIDERS or not valid_api_key(key):
        raise ResolverError("Enter a valid key for the selected role-detection provider.")
    try:
        result = provider_result(provider, key, transcript)
        rep, customer = result.get("rep_speaker"), result.get("customer_speaker")
        confidence = result.get("confidence")
        if type(confidence) not in {int, float} or not 0.65 <= confidence <= 1.0:
            return identify_roles(transcript, "auto")
        if len(speakers) == 1:
            if rep in speakers and customer is None:
                return {rep: "rep"}
            if customer in speakers and rep is None:
                return {customer: "customer"}
            return identify_roles(transcript, "auto")
        if (type(rep) is not int or type(customer) is not int or rep == customer
                or rep not in speakers or customer not in speakers):
            return identify_roles(transcript, "auto")
        return {rep: "rep", customer: "customer"}
    except ResolverError:
        fallback = identify_roles(transcript, "auto")
        if fallback:
            return fallback
        raise
