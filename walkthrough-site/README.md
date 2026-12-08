# Raaz MD Call Coach Walkthrough

An interactive static walkthrough documenting the design, workflows, system architecture, and operational monitoring of the Raaz MD Call Coach.

## Walkthrough Process

The walkthrough is organized as a four-part progression that follows how the system was conceived, used, built, and maintained:

1. **Problem Framing and Approach (`index.html`)** — Starts from the difference in historical call outcomes to identify what helps a sales representative respond effectively during a live call.
2. **User and Review Workflows (`user-flow/index.html`)** — Demonstrates how the tool fits into a representative's live or practice call and how the internal team audits and improves suggestions.
3. **System Architecture (`architecture/index.html`)** — Breaks down both the real-time audio-to-cue pipeline and the offline training, blocker-rule, and price-verification layers.
4. **Operational Monitoring (`dashboard/index.html`)** — Shows how the team detects, diagnoses, and verifies fixes for transcript stalls, cue quality issues, and latency regressions.

## Contents

### 1. Brainstorm (`index.html`)
- **Define the problem:** Compares calls that ended with and without a purchase to frame what guidance helps a representative while a conversation is still in progress.
- **Compare past calls:** Examines customer concerns (pricing questions, affordability concerns, callback requests, doctor requests, and hesitation) alongside the replies that followed.
- **Train the model:** Explains how historical turns are labeled with next actions and used to train a model on recent conversation context.
- **Deliver it live:** Outlines streaming transcription, speaker identification, and timely cue delivery before the representative begins replying.

### 2. User Flow (`user-flow/index.html`)
- **Sales rep workflow:**
  - Open a session using a saved call, an audio recording, or a live phone adapter.
  - Follow the speaker-separated transcript as customer speech arrives.
  - Read the coach's suggested cue and choose whether to use, adapt, or ignore it.
  - End the session to review or export prompt activity and timing logs.
- **Company review workflow:**
  - Sample saved calls across common concerns, AI handoffs, and quiet turns.
  - Audit what the representative saw against speaker role, intent, verified offer data, and reply timing.
  - Record reviewer feedback to guide future training.
  - Route recurring issues to audio review, model or playbook review, or offer verification.

### 3. System Architecture (`architecture/index.html`)
- **Live processing:** Covers audio capture (16 kHz mono PCM via PyAV and the Python audio bridge), streaming transcription and diarization (Deepgram Nova-3 over WebSocket), speaker role resolution (local rules with optional Gemini or Groq fallback), intent classification (phrase rules and multinomial logistic regression across 11 actions), timing and offer checks (playbook wording and verified price book), and browser delivery via Server-Sent Events (SSE).
- **Training and blocker rules:** Details reading redacted historical calls, labeling customer turns, training the intent model, comparing historical rep replies, applying rule-based customer-blocker checks, evaluating on held-out customers, and combining action, blocker, and pricing layers.
- **Data and performance:** Summarizes what stays local (redacted JSON/CSV, `.coach/labels.json`, `.coach/model.json`, price-book data, and in-memory session state) and how latency is measured.
- **Tech stack and glossary:** Defines the audio, transcription, modeling, server, and configuration components used by the coach.

### 4. Internal Dashboard (`dashboard/index.html`)
- **Transcript stops updating:** Traces normal activity, 20-second speech stall alerts, end-to-end session ID diagnostics (audio, provider, server, browser), and recovery via replay.
- **Wrong or missing suggestions:** Reviews sampled calls and exported prompt logs against human audits to measure false or missed cues.
- **Suggestions arrive late:** Tracks speech-end-to-card and p95 latency to identify and resolve bottlenecks.
