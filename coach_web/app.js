"use strict";

const element = id => document.getElementById(id);
const names = {rep: "Rep", customer: "Customer", ai: "AI assistant", doctor: "Doctor", unknown: "Speaker"};
const types = {rep_dialled: "Rep dialed", ai_handoff: "AI handoff"};
const views = {
  replay: ["Call replay", "Replay how a call unfolded and see what the rep would be prompted to say."],
  live: ["Audio input", "Transcribe a recorded call with Nova-3, identify its speakers, and replay coaching cues."],
  model: ["Model & data", "See the difference between the model’s response action and the customer’s underlying concern."],
  prices: ["Price book", "Review the offer data the coach can use during a comparison."],
};
const buttons = [...document.querySelectorAll("[data-view]")];
let view = "replay";
let calls = [];
let selected = "P0059/1";
let offerIds = {own_offer: null, competitor_offer: null};
let session = null;
let events = null;
let generation = 0;
let playing = false;
let pending = false;
let timer;
let nextSecond = null;
let currentSecond = 0;
let baseClock;
let baseOffset;
let aiLines = 0;
let log = [];
let shown = null;
let labelPosition = null;
const transcriptNodes = new Map();

function node(tag, className, content) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (content !== undefined) item.textContent = content;
  return item;
}

async function api(path, payload, method = "POST") {
  const response = await fetch(path, payload === undefined ? {} : {
    method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The local workspace could not complete that action.");
  return data;
}

function on(id, event, handler) {
  element(id).addEventListener(event, async value => {
    element("error").hidden = true;
    try {
      await handler(value);
    } catch (error) {
      element("error").textContent = error.message;
      element("error").hidden = false;
    }
  });
}

function stamp(seconds) {
  const value = Math.max(0, Math.floor(seconds));
  return [Math.floor(value / 60), value % 60].map(part => String(part).padStart(2, "0")).join(":");
}

function milliseconds(value) {
  return value == null ? "—" : `${Math.max(0, Math.round(value)).toLocaleString()} ms`;
}

function emptyTranscript() {
  const message = view === "live" ? "Connect the local audio bridge to begin." : "Play the selected call to reveal each turn in order.";
  const block = node("div", "empty");
  block.append(node("span", "empty-icon", "≋"), node("h3", "", "Ready when you are"), node("p", "", message));
  element("transcript").replaceChildren(block);
  transcriptNodes.clear();
}

function suggestionKey(card) {
  return card ? card.revision ?? `${card.trigger}:${card.action}` : null;
}

function displayCard(card) {
  const body = element("coach-body");
  const key = suggestionKey(card);
  if (shown === key && (card || body.querySelector(".coach-empty"))) return false;
  shown = key;
  const block = node("div", card ? "suggestion" : "empty coach-empty");
  if (card) {
    const wording = node("blockquote", "", card.wording);
    wording.lang = "en";
    block.append(node("h3", "", card.title), wording);
    if (card.sources.length) block.append(node("small", "", card.sources.join(" · ")));
  } else {
    block.append(node("span", "empty-icon", "✧"), node("h3", "", "No suggestion right now"),
      node("p", "", "A card appears when the rep has a useful next step."));
  }
  body.replaceChildren(block);
  element("coach-status").textContent = card ? "Suggestion ready" : "Listening";
  return true;
}

function renderLine(line) {
  let entry = transcriptNodes.get(line.id);
  if (!entry) {
    if (!transcriptNodes.size) element("transcript").replaceChildren();
    entry = {root: node("div"), stamp: node("span", "stamp"), person: node("span", "line-person"), text: node("p", "line-copy")};
    const message = node("div");
    message.append(entry.person, entry.text);
    entry.root.append(entry.stamp, message);
    transcriptNodes.set(line.id, entry);
    element("transcript").append(entry.root);
  }
  entry.root.className = `transcript-line speaker-${line.speaker}${line.final ? "" : " partial"}`;
  entry.stamp.textContent = stamp(line.sec);
  entry.person.textContent = (line.speaker_label || names[line.speaker]) + (line.final ? "" : " · transcribing");
  entry.text.textContent = line.display_text ?? line.text;
  element("transcript").scrollTop = element("transcript").scrollHeight;
}

function resetWorkspace() {
  emptyTranscript();
  displayCard(null);
  aiLines = 0;
  log = [];
  element("activity").replaceChildren(node("li", "muted", "Suggestions will appear here as the session runs."));
  element("download").disabled = true;
  element("coach-status").textContent = "Listening";
  element("screen-ms").textContent = "—";
  element("decision-ms").textContent = "—";
  element("fact-ai").textContent = "0";
  element("fact-type").textContent = "—";
  element("fact-prior").textContent = "—";
  element("elapsed").textContent = "00:00";
  element("progress-text").textContent = "Ready";
  element("progress-bar").style.width = "0%";
  document.querySelector(".progress-track").setAttribute("aria-valuenow", "0");
  element("connector").hidden = true;
  element("audio-notice").textContent = "";
  element("speaker-status").hidden = true;
  delete element("speaker-status").dataset.stage;
  element("audio-file").value = "";
  element("send-audio").disabled = false;
  labelPosition = null;
  element("label-notice").textContent = "Pause on a customer or rep line to label it.";
}

function updateControls() {
  const ready = session && !session.ended && view === "replay" && nextSecond !== null;
  element("play").disabled = !ready || pending;
  element("next").disabled = !ready || playing || pending;
  element("play").textContent = playing ? "Ⅱ  Pause" : "▶  Play";
  element("reset").disabled = pending;
  element("end-live").disabled = !session || session.ended || view !== "live";
  element("start-live").disabled = Boolean(session && !session.ended && view === "live");
  element("save-label").disabled = !labelPosition || playing || pending || view !== "replay";
}

function updateReplayProgress(event) {
  if (session.metadata.mode !== "replay") return;
  const completeness = 100 * event.position / session.total_lines;
  element("progress-bar").style.width = `${completeness}%`;
  document.querySelector(".progress-track").setAttribute("aria-valuenow", completeness.toFixed(1));
  element("progress-text").textContent = `${event.position} / ${session.total_lines} turns`;
  const offset = stamp(currentSecond);
  element("elapsed").textContent = `${offset} / ${stamp(session.span)}`;
}

function recordCard(card, event, expectedSession) {
  const preparedReplay = element("speaker-status").dataset.stage === "prepared";
  const record = {turn: card.trigger, offset_sec: event.line.sec, action: card.action,
    decision_ms: event.decision_ms, screen_ms: null, audio_to_screen_ms: null,
    speech_end_ms: event.line.speech_end_ms ?? null, shown_at_ms: null,
    before_next_rep_turn_in_replay: null, before_next_rep_speech: null,
    timing_mode: preparedReplay ? "prepared_audio_replay" : event.replay_timing ? "paced" : session.metadata.mode};
  const starts = event.replay_timing?.started;
  const priorCount = log.length;
  log.push(record);
  if (!priorCount) element("activity").replaceChildren();
  const box = node("li");
  const latency = node("span", "muted", "—");
  box.append(node("span", "", `${stamp(event.line.sec)} · ${card.title}`), latency);
  element("activity").prepend(box);
  element("download").disabled = false;
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (session?.id !== expectedSession || shown !== suggestionKey(card)) return;
    record.shown_at_ms = Date.now();
    record.audio_to_screen_ms = event.line.speech_end_ms ? Math.max(0, Date.now() - event.line.speech_end_ms) : null;
    record.screen_ms = starts === undefined ? null : Math.round((performance.now() - starts) * 100) / 100;
    const visible = record.audio_to_screen_ms ?? record.screen_ms;
    element("screen-ms").textContent = milliseconds(visible);
    if (visible != null) latency.textContent = milliseconds(visible);
  }));
}

function eventReceived(event, id) {
  if (session?.id !== id) return;
  if (event.kind === "ended") {
    session.ended = true;
    play(false);
    displayCard(event.card);
    element("coach-status").textContent = "Session ended";
    element("audio-notice").textContent = "";
    if (event.reason === "replaced") {
      element("speaker-status").textContent = "This replay stopped when another recording started.";
      element("speaker-status").hidden = false;
    } else if (element("speaker-status").dataset.stage === "assigned") {
      element("speaker-status").textContent = "Rep and client identified. Call replay complete.";
    }
    element("connector").hidden = true;
    events?.close();
    updateControls();
    return;
  }
  if (event.kind === "discarded") {
    transcriptNodes.get(event.id)?.root.remove();
    transcriptNodes.delete(event.id);
    if (!transcriptNodes.size) emptyTranscript();
    return;
  }
  if (event.kind === "rep_activity") {
    if (event.active) {
      for (const record of log) {
        if (record.before_next_rep_speech === null && record.speech_end_ms && event.started_ms >= record.speech_end_ms) {
          record.before_next_rep_speech = record.shown_at_ms !== null && record.shown_at_ms < event.started_ms;
        }
      }
    }
    displayCard(event.card);
    return;
  }
  if (event.kind === "audio_notice") {
    element("error").textContent = event.message;
    element("error").hidden = false;
    element("audio-notice").textContent = "";
    element("speaker-status").hidden = true;
    if (event.retry) element("send-audio").disabled = false;
    return;
  }
  if (event.kind === "recording_status") {
    const status = element("speaker-status");
    status.dataset.stage = event.stage;
    status.textContent = {
      transcribing: "Transcribing with Deepgram Nova-3 and identifying the speaker roles…",
      partial: "An opening phrase identifies one role. Waiting for the second voice…",
      assigned: "Rep and client identified. Streaming the labeled transcript and coaching cues.",
      unassigned: "The rep and client roles are unclear. The transcript continues with speaker numbers.",
    }[event.stage];
    status.hidden = false;
    element("audio-notice").textContent = "";
    element("screen-metric").textContent = "Audio to card";
    return;
  }
  const line = event.line;
  if (line.speaker === "ai" && line.final) {
    aiLines++;
    element("fact-ai").textContent = aiLines;
  }
  currentSecond = Math.max(currentSecond, line.sec);
  if (line.speaker === "rep" && line.final && event.replay_timing) {
    for (const record of log) {
      if (record.before_next_rep_turn_in_replay === null && record.timing_mode === "paced") {
        record.before_next_rep_turn_in_replay = record.screen_ms !== null;
      }
    }
  }
  renderLine(line);
  updateReplayProgress(event);
  if (session.metadata.mode === "replay") {
    labelPosition = ["customer", "rep"].includes(line.speaker) ? event.position : null;
    element("label-notice").textContent = labelPosition ? `Line ${labelPosition} at ${stamp(line.sec)}` : "Choose a customer or rep line.";
    updateControls();
  }
  if (displayCard(event.card) && event.card) {
    element("decision-ms").textContent = milliseconds(event.decision_ms);
    element("screen-ms").textContent = "—";
    recordCard(event.card, event, id);
  }
}

function closeSession() {
  generation++;
  play(false);
  events?.close();
  events = null;
  const current = session;
  session = null;
  if (current && !current.ended) void api(`/api/sessions/${current.id}/end`, {}).catch(() => {});
}

async function openSession(payload) {
  closeSession();
  const version = generation;
  pending = true;
  updateControls();
  try {
    resetWorkspace();
    const created = await api("/api/sessions", {...payload, ...offerIds});
    if (version !== generation) {
      void api(`/api/sessions/${created.id}/end`, {}).catch(() => {});
      return;
    }
    session = created;
    currentSecond = 0;
    nextSecond = created.next_sec;
    element("fact-type").textContent = types[created.metadata.call_type];
    element("screen-metric").textContent = view === "live" ? "Speech to card" : "Text to card";
    element("fact-prior").textContent = created.metadata.previous_calls_with_this_rep;
    events = new EventSource(`/api/sessions/${created.id}/events`);
    events.onmessage = message => eventReceived(JSON.parse(message.data), created.id);
    if (view === "live") {
      element("connector").hidden = false;
      element("connector-id").value = created.id;
    }
  } finally {
    if (version === generation) {
      pending = false;
      updateControls();
    }
  }
}

function play(enabled) {
  playing = enabled;
  clearTimeout(timer);
  if (playing) {
    baseClock = performance.now();
    baseOffset = currentSecond;
    schedule();
  }
  updateControls();
}

function schedule() {
  const speed = Number(element("speed").value);
  if (!playing || nextSecond === null) return;
  const deadline = baseClock + (nextSecond - baseOffset) * 1000 / speed;
  timer = setTimeout(() => advance("paced").catch(error => {
    play(false);
    element("error").textContent = error.message;
    element("error").hidden = false;
  }), Math.max(0, deadline - performance.now()));
}

async function advance(mode) {
  if (!session || nextSecond === null || pending) return;
  const id = session.id;
  pending = true;
  updateControls();
  try {
    const request = mode === "paced" ? {started: performance.now()} : {};
    const result = await api(`/api/sessions/${id}/next`, request);
    if (session?.id !== id) return;
    nextSecond = result.next_sec ?? null;
    if (nextSecond === null) {
      play(false);
      element("progress-text").textContent = "Replay complete";
    } else if (playing) {
      schedule();
    }
  } finally {
    if (session?.id === id) {
      pending = false;
      updateControls();
    }
  }
}

function populateCalls() {
  const filter = element("call-filter").value.toLowerCase().trim();
  let matches = calls.filter(call => `${call.id} ${types[call.call_type]}`.toLowerCase().includes(filter));
  const selectedCall = calls.find(call => call.id === selected);
  if (selectedCall && !matches.includes(selectedCall)) matches = [selectedCall, ...matches];
  element("call-select").replaceChildren(...matches.map(call => {
    const item = node("option", "", `${call.pair} · Call ${call.call_no} · ${types[call.call_type]}`);
    item.value = call.id;
    item.selected = call.id === selected;
    return item;
  }));
}

async function changeView(next) {
  if (view === next) return;
  const leavingStudio = view === "replay" || view === "live";
  const returning = next === "replay" || next === "live";
  if (leavingStudio && returning) closeSession();
  if (view === "replay") play(false);
  view = next;
  buttons.forEach(button => {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const [title, description] = views[view];
  element("page-title").textContent = title;
  element("section-label").textContent = `WORKSPACE / ${title.toUpperCase()}`;
  element("page-description").textContent = description;
  element("studio").hidden = !returning;
  element("model-page").hidden = view !== "model";
  element("prices-page").hidden = view !== "prices";
  element("replay-setup").hidden = view !== "replay";
  element("transport").hidden = view !== "replay";
  element("label-section").hidden = view !== "replay";
  element("live-setup").hidden = view !== "live";
  if (returning && session?.metadata.mode !== next) {
    if (next === "replay") await openSession({mode: "replay", call_id: selected});
    else {
      closeSession();
      pending = false;
      resetWorkspace();
    }
  }
  updateControls();
}

function renderModel(report) {
  const counts = [["Saved calls", report.inventory.calls], ["Transcribed calls", report.inventory.transcribed_calls],
    ["Training rows", report.training_rows], ["Evaluation rows", report.evaluation_rows]];
  const stats = counts.map(([name, amount]) => {
    const tile = node("div", "panel stat");
    tile.append(node("span", "", name), node("strong", "", amount.toLocaleString()));
    return tile;
  });
  element("model-stats").replaceChildren(...stats);
  element("journey-table").replaceChildren(...(report.journeys || []).map(item => {
    const row = node("tr");
    const duration = value => value == null ? "—" : `${value} s`;
    row.append(...[types[item.first_call_type], item.bought ? "Purchase recorded" : "No purchase recorded",
      item.pairs, item.followed_up, duration(item.median_first_talk), duration(item.median_first_rep_offset)]
      .map(value => node("td", "", value)));
    return row;
  }));
  element("model-note").textContent = report.label_basis + " Held-out agreement is dominated by stay_quiet and has not been checked against independent human reviewers. The 11 actions describe the kind of response; they do not say what is still troubling the customer.";
  const blockerNames = {
    price_comparison: "Comparing another offer", payment_timing: "When or how to pay",
    price_breakdown: "Unclear total or extra charges", affordability: "Price feels unaffordable",
    value_unclear: "Not seeing the plan’s value", plan_fit: "Looking for a different plan",
    clinical_question: "Medical question", decision_time: "Needs time to decide",
    decline: "Declining or asking to stop", unclear: "Unclear from the words",
  };
  element("blocker-note").textContent = report.blocker_basis || "These are phrase-based estimates, separate from the model's action labels. They show how often a concern appeared in each outcome group; they do not prove that it caused the purchase decision.";
  element("blocker-table").replaceChildren(...Object.entries(report.blocker_coverage || {}).map(([name, counts]) => {
    const row = node("tr");
    row.append(...[blockerNames[name] || name, counts.purchase_pairs, counts.no_purchase_pairs,
      counts.purchase_calls, counts.no_purchase_calls].map(value => node("td", "", value)));
    return row;
  }));
  const moveNames = {
    asked_budget: "Asked about budget", quoted_price: "Gave a price", explained_payment: "Explained payment",
    explained_inclusions: "Explained what is included", offered_option: "Offered another option",
    asked_scope: "Asked what the other offer covers", generic_reassurance: "Gave reassurance",
    no_clear_answer: "No clear next move in transcript",
  };
  const reactionNames = {
    no_next_customer_turn: "No next customer turn", declined: "Declined", same_concern_repeated: "Repeated concern",
    agreed_or_took_next_step: "Agreed or took a next step", asked_a_follow_up: "Asked a follow-up question",
    other_response: "Other response",
  };
  element("blocker-reply-table").replaceChildren(...(report.blocker_reply_patterns || []).filter(item => item.distinct_pairs >= 2).map(item => {
    const row = node("tr");
    row.append(...[blockerNames[item.blocker] || item.blocker,
      item.outcome === "purchase" ? "Purchase recorded" : "No purchase recorded",
      moveNames[item.rep_move] || item.rep_move, reactionNames[item.next_customer_response] || item.next_customer_response,
      item.distinct_pairs].map(value => node("td", "", value)));
    return row;
  }));
  element("label-action").replaceChildren(...report.actions.map(action => {
    const option = node("option", "", action.action.replaceAll("_", " "));
    option.value = action.action;
    return option;
  }));
  element("model-table").replaceChildren(...report.actions.map(action => {
    const row = node("tr");
    const label = action.action.replaceAll("_", " ");
    row.append(...[label[0].toUpperCase() + label.slice(1), action.train, action.evaluated,
      action.evaluated ? action.correct : "—"].map(value => node("td", "", value)));
    return row;
  }));
}

function renderPrices(prices) {
  element("prices-table").replaceChildren(...prices.map(price => {
    const row = node("tr");
    const status = node("td");
    status.append(node("span", price.current ? "quiet-chip" : "offer-draft", price.current ? "Verified" : "Draft"));
    row.append(node("td", "", `${price.provider} · ${price.plan}`),
      node("td", "", `₹${price.total_inr.toLocaleString("en-IN")}`), node("td", "", price.source), status);
    return row;
  }));
  for (const own of [true, false]) {
    const target = element(own ? "own-offer" : "other-offer");
    const blank = node("option", "", "Choose an offer");
    blank.value = "";
    const choices = prices.filter(price => price.is_own === own && price.current).map(price => {
      const option = node("option", "", `${price.provider} · ${price.plan}`);
      option.value = price.id;
      return option;
    });
    if (!choices.length) blank.textContent = "No verified offers available";
    target.replaceChildren(blank, ...choices);
  }
}

buttons.forEach(button => {
  button.addEventListener("click", () => changeView(button.dataset.view).catch(error => {
    element("error").textContent = error.message;
    element("error").hidden = false;
  }));
});

on("call-filter", "input", populateCalls);
on("call-select", "change", async event => {
  selected = event.target.value;
  await openSession({mode: "replay", call_id: selected});
});
on("play", "click", () => play(!playing));
on("next", "click", () => advance("manual"));
on("reset", "click", () => openSession({mode: "replay", call_id: selected}));
on("speed", "change", () => { if (playing) play(true); });
on("start-live", "click", () => openSession({
  mode: "live", call_type: element("live-type").value, call_no: Number(element("live-number").value),
}));
on("end-live", "click", () => api(`/api/sessions/${session.id}/end`, {}));
on("send-audio", "click", async () => {
  const file = element("audio-file").files[0];
  if (!file) throw new Error("Choose an audio recording first.");
  const provider = element("role-provider").value;
  const id = session.id;
  element("send-audio").disabled = true;
  element("audio-notice").textContent = "Sending the recording to Deepgram Nova-3…";
  const suffix = file.name.toLowerCase().match(/\.(mp4|m4a|wav|mp3|flac|ogg|webm|aac|mpeg)$/)?.[0] || ".mp4";
  try {
    const response = await fetch(`/api/sessions/${id}/recording`, {
      method: "POST", body: file, headers: {"Content-Type": "application/octet-stream",
        "X-Audio-Filename": `recording${suffix}`, "X-Role-Provider": provider},
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    if (session?.id === id && !session.ended && element("audio-notice").textContent) {
      element("audio-notice").textContent = "Nova-3 is transcribing the recording and identifying speakers…";
    }
  } catch (error) {
    if (session?.id === id) {
      element("send-audio").disabled = false;
      element("audio-notice").textContent = "";
    }
    if (session?.id === id && !session.ended) throw error;
  }
});
on("copy", "click", async () => {
  await navigator.clipboard.writeText(element("connector-id").value);
  element("copy").textContent = "Copied";
  setTimeout(() => { element("copy").textContent = "Copy ID"; }, 1200);
});
on("apply-offers", "click", () => {
  offerIds = {own_offer: element("own-offer").value || null, competitor_offer: element("other-offer").value || null};
  element("offer-notice").textContent = "Offer selection saved for the next session.";
});
on("save-label", "click", async () => {
  const position = labelPosition;
  await api("/api/labels", {call_id: selected, position, action: element("label-action").value});
  if (position === labelPosition) element("label-notice").textContent = `Label saved for line ${position}.`;
});
on("download", "click", () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(log, null, 2)], {type: "application/json"}));
  const link = node("a");
  link.href = url;
  link.download = "coach-session-log.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

async function main() {
  const [catalog, report, prices] = await Promise.all([api("/api/calls"), api("/api/report"), api("/api/prices")]);
  calls = catalog;
  if (!calls.some(call => call.id === selected)) selected = calls[0]?.id;
  renderModel(report);
  renderPrices(prices);
  populateCalls();
  if (selected) await openSession({mode: "replay", call_id: selected});
}

main().catch(error => {
  element("error").textContent = error.message;
  element("error").hidden = false;
});
