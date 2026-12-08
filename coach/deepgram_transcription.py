"""Deepgram Nova-3 streaming transcription configuration."""

from dataclasses import dataclass
import re
from urllib.parse import urlencode

API_ERRORS = {
    41: "Deepgram rejected the API key. Check the key and account access.",
    42: "Deepgram reported a quota or rate limit. Check the account limits and try again.",
    43: "Deepgram could not transcribe this recording. Check the connection and try again.",
    44: "Deepgram returned no usable speaker-labeled transcript. Try a clearer recording with both voices audible.",
}


class DeepgramError(ValueError):
    def __init__(self, code):
        super().__init__(API_ERRORS[code])
        self.code = code


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    speaker: int | None
    text: str


def valid_api_key(key):
    return isinstance(key, str) and re.fullmatch(r"[!-~]{1,512}", key) is not None


def streaming_url():
    query = urlencode([
        ("model", "nova-3"), ("language", "multi"), ("language_hint", "en"),
        ("language_hint", "hi"), ("diarize_model", "latest"), ("smart_format", "true"),
        ("punctuate", "true"), ("interim_results", "true"), ("endpointing", "300"),
        ("utterance_end_ms", "1000"), ("encoding", "linear16"), ("sample_rate", "16000"),
        ("keyterm", "Raaz MD"),
    ])
    return "wss://api.deepgram.com/v1/listen?" + query
