# Raaz MD Call Coach

A local workspace for training, evaluating, and replaying a real-time sales coaching model. The core workspace runs with Python 3.10+ and a browser (Python 3.14 is used when running the bundled compiled audio bridge dependencies). API transcription needs network access, a Deepgram key, and a Gemini or Groq key for text-based role detection.

## Thought Process and Design Approach

The project starts from a practical observation: some sales calls ended in a purchase while others did not, and a coaching suggestion is only useful if it reaches the representative before they reply and stays grounded in verified offer data.

1. **Start from call outcomes, not guesswork:** We compared historical calls with and without a purchase around key moments—pricing questions, affordability concerns, callback requests, doctor requests, and general hesitation—to see what representatives actually said next and how customers responded.
2. **Separate intent, blocker, and pricing:** Rather than letting a generative language model write freeform coaching lines (which risks hallucinated prices and high latency), we split the decision into:
   - A fast, local **action model** that predicts *what kind of move* fits the moment.
   - A rule-based **blocker layer** that tracks *why* the customer is still hesitating and what the rep already addressed.
   - A grounded **playbook and price book** that supplies verified figures and English wording, explicitly flagging unverified screenshot figures as examples to confirm at checkout.
3. **Deliver in time or stay quiet:** The live path streams partial transcripts, uses fast local rules for speaker roles whenever clear, scores in memory with confidence thresholds, holds cues while the rep is speaking, and suppresses identical repeats for 12 seconds.
4. **Human-in-the-loop iteration:** Reviewers can replay saved calls, inspect quiet turns where no cue fired, label specific turns in `.coach/labels.json`, and retrain the model locally.

## How We Are Working

The repository is organized into four connected parts:

- **Coaching engine (`coach/`):** Local HTTP + Server-Sent Events (SSE) server, Python audio bridge, Deepgram Nova-3 WebSocket client, role resolver, action classifier, blocker rules, playbook, and price book.
- **Coaching workspace UI (`coach_web/`):** Browser interface for replaying saved calls, streaming audio recordings, viewing live cues, and labeling turns for retraining.
- **Interactive walkthrough (`walkthrough-site/`):** Standalone static site documenting the Brainstorm, Sales Rep & Company Review workflows, System Architecture, and Internal Ops Dashboard.
- **Dataset & snapshot tools (`rep_customer_calls.json`, `rep_customer_calls.csv`, `prepare_coaching_rows.py`):** Redacted historical call records and snapshot generation for analysis and labeling.

## Model Strategy and Current State

- **Action Classifier (`coach/model.py`, `coach/train.py`):** A multinomial logistic regression model trained over 32 passes on labeled customer turns to score 11 response actions. It uses words, word pairs, character fragments, Roman Hindi transliteration, call timing, and prior call history. Evaluation keeps each customer in a single split (held-out customers) so metrics reflect generalization to unseen callers. During live scoring, the top action must reach `0.48` and lead the runner-up by at least `0.10`.
- **Blocker Diagnosis (`coach/blockers.py`):** Currently a transparent, rule-based layer rather than a second trained model. It identifies unresolved concerns—such as affordability, unclear price breakdown, plan fit, payment timing, or value—and checks recent rep turns so repeated objections receive a fresh follow-up.
- **Speech & Role Detection (`coach/deepgram_transcription.py`, `coach/role_resolver.py`):** Deepgram Nova-3 handles multilingual English/Hindi streaming transcription and speaker diarization. Local opener and dialogue rules map speaker IDs to `rep` or `customer` first; when ambiguous, Gemini or Groq can be selected as a text-only role resolver.

## Start locally

```sh
python -m coach.server
```

Open [the local workspace](http://127.0.0.1:8765). Select a call and press **Play**
to follow its timestamps, or use **Next turn** to review manually. **Jump to
budget concern** takes you to a real affordability example. The right panel
shows the exact draft line a rep could say. A suggestion stays visible until a
new suggestion replaces it. The server binds only to the local machine.

**Model & data** shows the call inventory, historical journey comparisons,
and action evaluation. **Price book** shows the local offer references.
During unaccelerated or accelerated playback, the displayed timing measures
the text request through the next visible browser frame. Timing excludes
audio recognition in replay. Manual advance and jump leave that reading empty.
You can export the session's prompt decisions and measured times as JSON.
The log does not include the text of the call.

## Label and retrain

1. Play or step to a customer or rep line in a saved call. Pause and open
   **Label this turn**. Pick the next action and save it.
2. The workspace saves one label per selected line in `.coach/labels.json`.
   After reviewing examples, run `python -m coach.train` and restart the server
   to use the new model.

The local multinomial logistic regression predicts one of 11 response actions
from word, character, Roman Hindi, call timing, and prior call context. Those
actions describe the kind of help a rep might give; they do not explain what is
still bothering the customer. A separate, phrase-based blocker layer labels
concerns such as affordability, unclear price breakdown, plan fit, or value
questions. It also checks recent rep turns so a repeated concern can get a new
response instead of the same generic line. The blocker labels are rules, not a
second trained model. The report compares concern phrases, the rep's next move,
and the customer's following response across purchase and no-purchase groups.
These are weak transcript labels and observed associations, not proof that a
particular response caused a purchase. Add reviewed labels before treating rare
concerns or reply patterns as reliable.

## Offers and comparisons

The [price book](coach/price_book.json) holds the care package figures. The
[checkout references](coach/checkout_prices.json) hold the public starting
price and the screenshot examples for lab tests and payment fees. The coach
labels screenshot figures as examples and asks the rep to confirm the actual
checkout. To enable exact quotes, add an approved total, fee coverage, source,
duration, comparison scope, ISO date in `verified_on`, and English inclusions.
Add competing offers with `is_own: false` and select the verified offers under
**Offer comparison**. Comparisons require current totals for the same duration
and scope. The coach does not say Raaz is cheaper without a matching, current,
verified comparison. The prototype considers verification current for 30 days.

## Audio transcription and speaker roles

Put your keys in the root `.env` file (`DEEPGRAM_API_KEY`, `GROQ_API_KEY`, and/or
`GEMINI_API_KEY`) and restart the server. Choose Gemini or Groq for role
detection in **Audio input**, then select a call recording and press
**Transcribe and replay**. Choose **Phrase rules only** to use local opener and
dialogue cues without Gemini/Groq. The webpage contains no API-key fields. The
bridge extracts the audio track locally and streams it at its original pace to Deepgram Nova-3.
Nova-3 sends partial/final text and speaker IDs back while the recording plays.

Nova-3 diarization separates voices. A clear introduction (for example, “Hey,
good morning, I'm from Raaz MD”) lets a fast local rule label the rep as soon
as that phrase is transcribed; the next distinct voice is the client. When the
wording is ambiguous, Gemini or Groq receives the transcript plus speaker IDs
and maps them to roles. Once roles are known, the coach analyzes customer turns
with the existing local coaching classifier and price book. Gemini/Groq does
not write the coaching line.

The audio goes to Deepgram. The selected role detector receives transcript text
and speaker IDs, never the recording. The `.env` file is ignored by Git and
read when the server starts. The recording is temporarily kept under `.coach/`
and removed when processing ends. Provider quotas or billing may apply.
Supported file formats include MP4, M4A, WAV, MP3, FLAC, OGG, WebM, AAC, and
MPEG. The prototype accepts files up to 250 MB.

The file path streams a recording at call pace, so it can show transcript and
coach timing as the conversation unfolds. It does not connect to a phone call
by itself. A phone adapter can feed mono 16 kHz signed 16-bit PCM into the
bridge using the copied session ID. Put `DEEPGRAM_API_KEY` and the selected
provider's key in `.env`, then run:

```sh
PYTHONPATH=.coach/audio-deps python -m coach.audio_bridge --session SESSION_ID \
  --pcm --role-provider gemini
```

Use `--role-provider groq` for Groq or `--role-provider rules` to skip the
external text model. Install the optional bridge dependencies with:

```sh
python -m pip install --target .coach/audio-deps av websockets
```

Deepgram documents Nova-3 multilingual support for Hindi and English with
language switching. Test Hinglish phrasing, names, and role labels on calls
similar to the intended use before relying on the suggestions.

## Sales call dataset

One row (JSON) per rep x customer pair. A pair can have several calls, in order.

## Pair fields
- pair_id: unique id of the rep x customer pair
- rep: sales rep name
- customer_id: anonymous customer id (same customer keeps the same id across reps)
- customer_bought: true if the customer placed a paid order (or a non-cancelled order) after this rep's first call
- days_from_first_call_to_order: whole days from this rep's first call to the order (null if no order)
- calls_before_order: how many of this rep's calls happened before the order (null if no order)
- other_reps_also_called: true if another rep also talked to this customer in the same period

Labels: customer_bought is the target. days_from_first_call_to_order and calls_before_order describe the outcome, so do not use them as inputs.
Only calls made before the order are included.

## Call fields
- call_no: 1 = first call, 2 = second call, ...
- call_type: rep_dialled (rep called directly) or ai_handoff (AI called first, then passed to the rep)
- talk_seconds: talk time
- has_transcript: false if no transcript was saved for this call
- lines: transcript lines with speaker (rep, customer, ai, doctor), sec (seconds from call start), text

## Redactions
Names, phone numbers, long numbers, addresses, emails, order ids, months and years are replaced with tags
such as [CUSTOMER_NAME], [NUMBER], [ADDRESS_REDACTED], [MONTH], [YEAR].

The CSV has the same data with one row per call and the transcript as plain text.

## Coaching snapshots

Run `python prepare_coaching_rows.py --pair P0339` to inspect one pair locally.
Omit `--pair` to emit snapshots for the full dataset. The script streams JSONL
to standard output. The snapshots contain conversation text from the export.

- `source` identifies the customer and the one-based line in the original call.
  Use the customer ID to keep all of a customer's rows together when splitting the data.
- `inputs` contains the current call type and number, completed call history for
  this rep and customer, and transcript context through the current line. The
  default context window contains six lines, including the current line.
- `action` starts empty for review. [Draft action examples](coaching_label_examples.json)
  point to specific source lines to discuss before labeling more examples.

The purchase outcome, eventual call count, and final duration of the current
call are available for historical analysis. A snapshot uses the current line's
offset from call start and the observed AI line count. Line offsets alone do not
give the dial time, ring duration, end of speech, or exact AI speaking duration.
