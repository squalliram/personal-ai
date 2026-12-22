"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../command_centre/static/app.js"), "utf8");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
  }
  append(...children) { this.children.push(...children); }
  setAttribute(name, value) { this.attributes[name] = value; }
  get textContent() { return this.children.map((child) => child instanceof Element ? child.textContent : child).join(" "); }
  nodes(tag) {
    return [...(this.tag === tag ? [this] : []),
      ...this.children.flatMap((child) => child instanceof Element ? child.nodes(tag) : [])];
  }
}

async function section(id, payloads) {
  const context = vm.createContext({
    window: {}, Node: Element, document: { createElement: (tag) => new Element(tag), createTextNode: String },
    requests: [], payloads, view: new Element("main"),
  });
  const boot = 'document.addEventListener("DOMContentLoaded", boot);';
  assert.ok(script.includes(boot));
  vm.runInContext(script.replace(boot, `
    globalThis.views = VIEWS;
    load = async (path) => {
      requests.push(path);
      return payloads[path];
    };
  `), context);
  await context.views[id](context.view);
  for (const tag of ["form", "button", "input"]) assert.equal(context.view.nodes(tag).length, 0);
  return { view: context.view, requests: context.requests };
}

test("Family lists dated commitments and only outstanding checklist items from the read route", async () => {
  const { view, requests } = await section("family", {"api/v1/family": {
    state: "available",
    commitments: [
      {title: "Fixture sports <meetup>", category: "sport_club",
        starts_at: "2027-06-07T08:00:00Z", ends_at: "2027-06-07T09:00:00Z"},
      {title: "Fixture outing", category: "family_outing", starts_at: "2027-06-08", ends_at: "2027-06-09"},
    ],
    outstanding: [
      {title: "Pack fixture kit", event_title: "Fixture outing", deadline: "2027-06-07"},
      {title: "Pack fixture kit", event_title: "Fixture camping trip", deadline: "2027-06-07"},
    ],
  }});
  assert.deepEqual(requests, ["api/v1/family"]);
  assert.deepEqual(view.nodes("h2").map((node) => node.textContent), ["Upcoming commitments", "Outstanding checklist"]);
  assert.match(view.textContent, /Fixture sports <meetup>.*09:00.*10:00.*sport club/);
  assert.match(view.textContent, /Fixture outing.*8 Jun 2027 · All day/);
  assert.match(view.textContent, /Pack fixture kit.*Due 7 Jun 2027/);
  assert.equal(view.nodes("meetup").length, 0);
  assert.deepEqual(view.nodes("section")[1].nodes("li").map((node) => node.textContent), [
    "Pack fixture kit For Fixture outing Due 7 Jun 2027",
    "Pack fixture kit For Fixture camping trip Due 7 Jun 2027",
  ]);
});

test("Family distinguishes empty, missing, and unreadable records", async () => {
  const render = async (state) =>
    (await section("family", {"api/v1/family": {state, commitments: [], outstanding: []}})).view.textContent;
  assert.match(await render("available"), /No commitments.*No outstanding checklist items/);
  assert.match(await render("not_configured"), /No local family database/);
  assert.match(await render("unavailable"), /data is unavailable/);
});

test("Health separates measured training and comparable drills from the suggestion", async () => {
  const week = {start: "2027-06-07", through: "2027-06-09", session_count: 1, training_minutes: 60, training_load: 300};
  const drill = {drill: "Fixture serve drill", metric: "serve_accuracy", unit: "percent", direction: "improved",
    first: {date: "2027-06-04", mean_value: 60}, latest: {date: "2027-06-08", mean_value: 75}};
  const { view, requests } = await section("health", {"api/v1/badminton": {
    health: {status: "operational"},
    measured_facts: {current_week: week, previous_week: {...week, training_load: 0}, drill_trends: [drill]},
    recommendation: {suggestion: "Repeat the fixture serve drill.", reason: "Compare like for like.", evidence: drill},
  }});
  assert.deepEqual(requests, ["api/v1/badminton"]);
  const [training, trends, suggestion] = view.nodes("section");
  assert.match(training.textContent, /Training minutes 60 Training load.*300.*Previous week/);
  assert.match(trends.textContent, /serve accuracy · improved.*60 percent.*→ 75 percent/);
  assert.match(trends.textContent, /Measured daily averages: 60 percent \(4 Jun 2027\) → 75 percent \(8 Jun 2027\)/);
  assert.doesNotMatch(trends.textContent, /Repeat/);
  assert.match(suggestion.textContent, /Repeat the fixture serve drill.*Compare like for like.*75 percent/);
  assert.match(suggestion.textContent, /Measured daily averages: 60 percent/);
});

test("Health preserves small measured differences when the short format rounds them together", async () => {
  const week = {start: "2027-06-07", through: "2027-06-09", session_count: 1, training_minutes: 60, training_load: 300};
  const fast = {date: "2027-06-04", mean_value: 1234.0001};
  const slow = {date: "2027-06-08", mean_value: 1234.0002};
  const trend = {drill: "fixture-footwork-drill", metric: "footwork_drill_time", unit: "seconds"};
  const declined = {...trend, first: fast, latest: slow, direction: "declined"};
  const improved = {...trend, first: {...slow, date: fast.date}, latest: {...fast, date: slow.date}, direction: "improved"};
  const { view } = await section("health", {"api/v1/badminton": {
    health: {status: "operational"},
    measured_facts: {current_week: week, previous_week: week, drill_trends: [declined, improved]},
    recommendation: {suggestion: "Repeat the fixture drill.", reason: "Compare the times.", evidence: declined},
  }});
  const [, trends, suggestion] = view.nodes("section");
  assert.match(trends.textContent, /declined.*1,234\.0001 seconds.*→ 1,234\.0002 seconds/);
  assert.match(trends.textContent, /improved.*1,234\.0002 seconds.*→ 1,234\.0001 seconds/);
  assert.match(suggestion.textContent, /1,234\.0001 seconds.*→ 1,234\.0002 seconds/);
});

test("Health does not present missing records as measured zeroes or recommendations", async () => {
  for (const status of ["not_configured", "degraded"]) {
    const { view } = await section("health", {"api/v1/badminton": {health: {status, summary: "Fixture source unavailable"}}});
    assert.match(view.textContent, /Fixture source unavailable/);
    assert.doesNotMatch(view.textContent, /Training load|suggestion/);
  }
  const week = {start: "2027-06-07", through: "2027-06-09", session_count: 0, training_minutes: 0, training_load: 0};
  const { view } = await section("health", {"api/v1/badminton": {
    health: {status: "operational"},
    measured_facts: {current_week: week, previous_week: week, drill_trends: []},
    recommendation: {suggestion: null, reason: "No repeated drills.", evidence: null},
  }});
  assert.match(view.textContent, /No comparable drills recorded.*Not enough evidence/);
});

test("AI Agents keeps the registry and links offline evaluation reports without claiming a live result", async () => {
  const { view, requests } = await section("agents", {
    "api/v1/modules": {modules: [{id: "agents", state: "partial", phase: 5, summary: "Fixture summary", sources: []}]},
    "api/v1/agents": {agents: [{name: "Fixture Agent", status: "available", commands: []}]},
  });
  assert.deepEqual(requests, ["api/v1/modules", "api/v1/agents"]);
  assert.deepEqual(view.nodes("h2").map((node) => node.textContent), ["Status", "Agent Quality Gate", "Fixture Agent"]);
  assert.match(view.textContent, /synthetic scenarios.*not live model answers/);
  assert.equal(view.nodes("a")[0].attributes.href,
    "https://github.com/squalliram/personal-ai/actions/workflows/agent-evals.yml");
});
