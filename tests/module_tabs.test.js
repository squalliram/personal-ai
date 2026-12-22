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
  replaceChildren(...children) { this.children = children; }
  addEventListener(name, listener) { this[name] = listener; }
  setAttribute(name, value) { this.attributes[name] = value; }
  get textContent() { return this.children.map((child) => child instanceof Element ? child.textContent : child).join(" "); }
  set textContent(value) { this.replaceChildren(value); }
  nodes(tag) {
    return [...(this.tag === tag ? [this] : []),
      ...this.children.flatMap((child) => child instanceof Element ? child.nodes(tag) : [])];
  }
}

test("Career renders editorial editions, unknowns, and a read-only offline snapshot", async () => {
  let now = Date.parse("2027-06-21T12:00:00Z");
  class TestDate extends Date {
    constructor(value = now) { super(value); }
    static now() { return now; }
  }
  let timer, renderCount = 0, listener, received;
  class TestChannel {
    addEventListener(_name, callback) { listener = callback; }
  }
  const role = { title: "Fixture role", employer: "Fixture employer", url: "https://jobs.example/role",
    fit_score: 0, role_type: "hybrid_se_fde", vacancy: "listing_live", compensation: { base: "100–120", currency: "GBP" } };
  const edition = { week: "2027-06-21", top_watch: { development: "Fixture shift", why: "Fixture evidence", action: "Fixture action" },
    snapshot: ["One", "Two", "Three"], opportunities: [role], market_signals: ["Fixture signal"],
    skills: [{ name: "Fixture skill", portfolio_task: "Write the fixture test" }] };
  const data = {
    expires_at: new Date(now + 30000).toISOString(),
    briefings: [edition, { ...edition, week: "2027-06-14" }, { ...edition, week: "2027-06-07" }],
    shelf: [
      { title: "<fixture article>", url: "https://reading.example/article", relevance: "Fixture relevance",
        related: "Fixture skill", summary: "Fixture offline summary", status: "to_read" },
      { title: "Completed fixture", url: "javascript:alert(1)", relevance: "Fixture guide", related: "Fixture project", status: "done" },
    ],
    opportunities: [], proposals: [], portfolio: [],
  };
  const storage = new Map();
  const nodes = new Map();
  const context = vm.createContext({ window: {}, Node: Element, URL, data, Date: TestDate, BroadcastChannel: TestChannel,
    navigator: { serviceWorker: { register: async () => {} } },
    sessionStorage: {
      getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    location: { hash: "#career", pathname: "/" },
    clearTimeout: () => { timer = null; }, setTimeout: (callback, delay) => { timer = {callback, delay}; return 1; },
    recordRender: () => { renderCount += 1; }, recordSignOut: (...args) => { received = args; },
    document: { createElement: (tag) => new Element(tag), createTextNode: String,
      getElementById: (id) => { if (!nodes.has(id)) nodes.set(id, new Element(id)); return nodes.get(id); } } });
  vm.runInContext(script.replace('document.addEventListener("DOMContentLoaded", boot);', `
    session = { permission: "read" };
    let fail = false;
    api = async () => fail ? {status: 0} : {ok: true, data};
    globalThis.renderCareer = async (offline) => {
      fail = offline;
      const view = document.createElement("main");
      await VIEWS.career(view);
      return view;
    };
    globalThis.clearOffline = clearCareerOffline;
    globalThis.reloadOffline = async () => {
      session = null; careerOffline = null; fail = true;
      await restoreSession();
    };
    globalThis.resetReload = () => { careerReloadView = false; session = { permission: "read" }; };
    globalThis.enableEditing = () => { session.permission = "recommend"; };
    render = recordRender;
    showLogin = recordSignOut;
    watchCareerSessionEnd();
  `), context);
  const online = await context.renderCareer(false);
  assert.match(online.textContent, /Fixture shift.*Suggested action:.*Fixture action/);
  assert.match(online.textContent, /Listing live—application unverified.*Hybrid SE\/FDE.*0\/100/);
  assert.match(online.textContent, /0\/100 · Estimated/);
  assert.match(online.textContent, /3–5 min read \(estimated\)/);
  assert.deepEqual(Object.keys(JSON.parse([...storage.values()][0])).sort(), ["briefings", "saved", "shelf", "until"]);
  assert.match(online.textContent, /Base 100–120 · Measured as listed OTE Unknown Variable Unknown Equity Unknown Currency GBP Basis Unknown/);
  assert.match(online.textContent, /Weekly archive Week of 14 Jun 2027.*Week of 7 Jun 2027/);
  assert.equal(online.nodes("a").find((a) => a.textContent === "Fixture role").attributes.href, "https://jobs.example/role");
  assert.equal(online.nodes("a").some((a) => a.textContent === "Completed fixture"), false);
  assert.equal(online.nodes("form").length, 0);

  const offline = await context.renderCareer(true);
  assert.match(offline.textContent, /Offline copy.*Changes are unavailable/);
  assert.match(offline.textContent, /<fixture article>.*Fixture offline summary.*To read/);
  assert.doesNotMatch(offline.textContent, /Devin roadmap|Opportunity pipeline/);
  const filter = offline.nodes("select").find((node) => node.attributes["aria-label"] === "Filter reading shelf");
  filter.value = "done";
  filter.change();
  assert.match(offline.textContent, /Completed fixture/);
  assert.doesNotMatch(offline.textContent, /Fixture offline summary/);
  await context.reloadOffline();
  assert.match(nodes.get("view").textContent, /Offline copy.*Fixture offline summary/);
  assert.equal(nodes.get("view").nodes("form").length, 0);
  context.resetReload();
  context.clearOffline();
  assert.match((await context.renderCareer(true)).textContent, /Career records are unavailable/);

  context.enableEditing();
  const editable = await context.renderCareer(false);
  const payload = (view) => view.nodes("textarea").find((field) => field.attributes.name === "payload");
  payload(editable).value = "unsent fixture";
  payload(editable).input();
  assert.equal(payload(await context.renderCareer(true)), undefined);
  assert.equal(payload(await context.renderCareer(false)).value, "unsent fixture");
  await context.renderCareer(true);
  assert.equal(timer.delay, 30000);
  now += 30000;
  timer.callback();
  assert.equal(renderCount, 1);
  assert.match((await context.renderCareer(true)).textContent, /Career records are unavailable/);
  listener({ data: "session-ended" });
  assert.deepEqual(received, ["Your session has ended. Sign in again.", false]);
});

test("Career worker serves only the public shell when offline", async () => {
  const worker = fs.readFileSync(path.join(__dirname, "../command_centre/static/career-offline.js"), "utf8");
  const scope = "https://example.test/command-centre/";
  const entries = new Map();
  const handlers = {};
  let offline = false;
  const context = vm.createContext({ URL, Request, Response,
    self: { registration: { scope }, addEventListener: (type, handler) => { handlers[type] = handler; } },
    caches: { open: async () => ({
      put: async (request, response) => entries.set(request.url, response), match: async (url) => entries.get(url),
    }) },
    fetch: async (request) => {
      if (offline) throw new Error("offline");
      assert.equal(request.credentials, "omit");
      const type = request.url.endsWith(".js") ? "text/javascript" : request.url.endsWith(".css") ? "text/css" : "text/html";
      return new Response(request.url, { headers: { "Content-Type": type } });
    } });
  vm.runInContext(worker, context);
  let pending;
  handlers.install({ waitUntil: (promise) => { pending = promise; } });
  await pending;
  offline = true;
  assert.equal(entries.size, 4);
  handlers.fetch({ request: { url: scope + "?fixture", method: "GET", mode: "navigate" },
    respondWith: (promise) => { pending = promise; } });
  assert.equal(await (await pending).text(), scope);
  for (const [url, method] of [["api/v1/career", "GET"], ["api/v1/session", "GET"], ["", "POST"]]) {
    handlers.fetch({ request: { url: scope + url, method }, respondWith: () => assert.fail("intercepted non-shell request") });
  }
});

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
