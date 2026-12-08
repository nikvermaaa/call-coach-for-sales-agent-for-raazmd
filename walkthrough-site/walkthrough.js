"use strict";

const byId = (id) => document.getElementById(id);
const pageData = JSON.parse(byId("walkthrough-data").textContent);
const exhibit = byId("exhibit");
const steps = byId("steps");
const actor = byId("actor-image");
const artDirectory = new URL("./", actor.src);
const play = byId("play");
const groups = [...document.querySelectorAll("[data-group]")];
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const finePointer = matchMedia("(hover: hover) and (pointer: fine)");
const scene = exhibit.querySelector(".scene-field");
const chart = byId("status-chart");
const isDashboard = document.body.dataset.page === "dashboard";
const motionDuration = 2150;
const slideDuration = 4300;

const trends = {
  watch: [24,18,25,25,21,34,17,27,25,21,28,21],
  "quality-alert": [20,16,30,21,44,29,47,62,70,83,72,82],
  classify: [20,16,30,21,44,29,47,62,70,83,72,82],
  validate: [30,32,29,34,27,21,33,33,29,28,33,30],
  "slow-baseline": [39,32,35,39,42,39,44,42,47,43,46,45],
  "slow-alert": [41,43,39,50,57,61,70,65,78,91,85,92],
  "slow-trace": [41,43,39,50,57,61,70,65,78,91,85,92],
  "slow-close": [91,88,79,64,62,58,53,45,41,39,45,51],
};
const streamTrend = [34,59,35,77,54,94,60,48,82,43,72,53];
const alerts = new Set(["alert", "diagnose", "quality-alert", "classify", "slow-alert", "slow-trace"]);

let groupIndex = pageData.initialGroup;
let stepIndex = pageData.initialStep;
let playing = false;
let nextStepTimer;
let motionTimer;
let pointerFrame;

function animateScene() {
  window.clearTimeout(motionTimer);
  exhibit.classList.remove("is-moving");
  if (reduced.matches) return;
  void exhibit.offsetWidth;
  exhibit.classList.add("is-moving");
  motionTimer = window.setTimeout(() => exhibit.classList.remove("is-moving"), motionDuration);
}

function setPlayback(active, paused = false) {
  playing = active;
  window.clearTimeout(nextStepTimer);
  play.setAttribute("aria-label", active ? "Pause sequence" : "Play sequence");
  byId("play-symbol").textContent = active ? "Ⅱ" : "▶";
  if (paused && exhibit.classList.contains("is-moving")) {
    window.clearTimeout(motionTimer);
    exhibit.classList.remove("is-moving");
  }
}

function renderMonitoring(step) {
  [...chart.children].forEach((bar, index) => {
    const value = (trends[step.key] ?? streamTrend)[index];
    bar.style.setProperty("--value", `${value}%`);
  });
}

function render(rebuildSteps = false) {
  const group = pageData.groups[groupIndex];
  const step = group.steps[stepIndex];
  exhibit.dataset.kind = group.kind;
  exhibit.dataset.key = step.key;
  exhibit.toggleAttribute("data-alert", alerts.has(step.key));

  const nextArt = new URL(`${group.art}.webp`, artDirectory).href;
  if (actor.src !== nextArt) actor.src = nextArt;
  byId("paper-kicker").textContent = step.key === "train" ? "Labeled turn" : "Input";
  byId("payload").textContent = step.payload;
  byId("machine-text").textContent = step.machine;
  byId("outcome").textContent = step.outcome;
  byId("input-detail").textContent = step.specs[0];
  byId("process-detail").textContent = step.specs[1];
  byId("output-detail").textContent = step.specs[2];
  byId("process-label").textContent = step.key === "train" ? "Model" : "Process";

  const indexLabel = String(stepIndex + 1).padStart(2, "0");
  byId("counter").textContent = `${indexLabel} / ${String(group.steps.length).padStart(2, "0")}`;
  byId("detail-number").textContent = `STEP ${indexLabel}`;
  byId("detail-heading").textContent = step.heading;
  byId("detail-copy").textContent = step.detail;
  byId("detail-tech").textContent = step.tech;
  byId("detail-tech").hidden = !step.tech;

  if (rebuildSteps) {
    const buttons = group.steps.map((entry, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.step = String(index);
      button.textContent = entry.short;
      return button;
    });
    steps.replaceChildren(...buttons);
  }
  [...steps.children].forEach((button, index) => {
    if (index === stepIndex) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  groups.forEach((button, index) => button.setAttribute("aria-pressed", String(index === groupIndex)));
  if (isDashboard) renderMonitoring(step);
}

function selectStep(index) {
  stepIndex = index;
  render();
  animateScene();
}

function schedule() {
  const last = pageData.groups[groupIndex].steps.length - 1;
  if (stepIndex === last) {
    nextStepTimer = window.setTimeout(() => setPlayback(false), motionDuration);
    return;
  }
  nextStepTimer = window.setTimeout(() => {
    selectStep(stepIndex + 1);
    schedule();
  }, slideDuration);
}

play.addEventListener("click", () => {
  if (playing) {
    setPlayback(false, true);
    return;
  }
  setPlayback(true);
  if (stepIndex === pageData.groups[groupIndex].steps.length - 1) selectStep(0);
  else animateScene();
  schedule();
});

groups.forEach((button) => button.addEventListener("click", () => {
  const selected = Number(button.dataset.group);
  if (selected === groupIndex) return;
  setPlayback(false);
  groupIndex = selected;
  stepIndex = 0;
  render(true);
  animateScene();
}));

steps.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-step]");
  if (!button) return;
  setPlayback(false);
  selectStep(Number(button.dataset.step));
});

steps.addEventListener("keydown", (event) => {
  const button = event.target.closest("button[data-step]");
  if (!button) return;
  const index = Number(button.dataset.step);
  const last = steps.children.length - 1;
  const targets = {ArrowLeft: Math.max(0, index - 1), ArrowRight: Math.min(last, index + 1), Home: 0, End: last};
  if (!Object.hasOwn(targets, event.key)) return;
  event.preventDefault();
  setPlayback(false);
  selectStep(targets[event.key]);
  steps.children[targets[event.key]].focus();
});

function resetParallax() {
  cancelAnimationFrame(pointerFrame);
  scene.style.removeProperty("--parallax-x");
  scene.style.removeProperty("--parallax-y");
}

scene.addEventListener("pointermove", (event) => {
  if (reduced.matches || !finePointer.matches || event.pointerType === "touch") return;
  cancelAnimationFrame(pointerFrame);
  pointerFrame = requestAnimationFrame(() => {
    const rect = scene.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width - .5;
    const y = (event.clientY - rect.top) / rect.height - .5;
    scene.style.setProperty("--parallax-x", `${x * 11}px`);
    scene.style.setProperty("--parallax-y", `${y * 7}px`);
  });
});
scene.addEventListener("pointerleave", resetParallax);
reduced.addEventListener("change", () => {
  if (reduced.matches) resetParallax();
});

render();
if ("IntersectionObserver" in window && !reduced.matches) {
  const observer = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    observer.disconnect();
    animateScene();
  }, {threshold: .44});
  observer.observe(scene);
}
