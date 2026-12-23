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
  get childNodes() { return this.children; }
  addEventListener(name, listener) { this[name] = listener; }
  focus() { this.focused = true; }
  scrollIntoView() { this.scrolled = true; }
  setAttribute(name, value) { this.attributes[name] = value; }
  querySelector(selector) {
    if (selector === ".career") return this.nodes("div").find((node) => node.className === "career");
    return selector === ".career[data-offline]"
      ? this.nodes("div").find((node) => node.className === "career" && "data-offline" in node.attributes) : undefined;
  }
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
  const timers = new Map();
  let nextTimer = 0, renderCount = 0, listener, received, posted;
  const expiryTimer = () => [...timers.values()].find(({ delay }) => delay === 30000);
  class TestChannel {
    addEventListener(_name, callback) { listener = callback; }
    postMessage(value) { posted = value; }
  }
  const role = { title: "Fixture role", employer: "Fixture employer", url: "https://jobs.example/role",
    fit_score: 0, role_type: "hybrid_se_fde", vacancy: "listing_live", compensation: { base: "100–120", currency: "GBP" } };
  const edition = { week: "2027-06-21", top_watch: { development: "Fixture shift", why: "Fixture evidence", action: "Fixture action" },
    snapshot: ["One", "Two", "Three"], opportunities: [role], market_signals: ["Fixture signal"],
    skills: [{ name: "Fixture skill", portfolio_task: "Write the fixture test" }] };
  const data = {
    session_id: "fixture-generation",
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
  const sharedStorage = new Map([["jarvis.career.generation:/", data.session_id]]);
  let storageBlocked = false;
  let writeBlocked = false;
  const nodes = new Map();
  const events = new EventTarget();
  const context = vm.createContext({ window: events, Node: Element, URL, data, Date: TestDate, BroadcastChannel: TestChannel,
    localStorage: {
      getItem: (key) => {
        if (storageBlocked) throw new Error("Storage blocked");
        return sharedStorage.get(key) ?? null;
      }, setItem: (key, value) => {
        if (writeBlocked) throw new Error("Storage writes blocked");
        sharedStorage.set(key, value);
      },
      removeItem: (key) => sharedStorage.delete(key),
    },
    AbortController,
    navigator: { serviceWorker: { register: async () => {} } },
    sessionStorage: {
      getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    location: { hash: "#career", pathname: "/", search: "" },
    history: { replaceState() {} },
    clearTimeout: (id) => timers.delete(id),
    setTimeout: (callback, delay) => { timers.set(++nextTimer, {callback, delay}); return nextTimer; },
    recordRender: () => { renderCount += 1; }, recordSignOut: (...args) => { received = args; },
    document: { createElement: (tag) => new Element(tag), createTextNode: String, querySelectorAll: () => [],
      createDocumentFragment: () => new Element("fragment"),
      getElementById: (id) => { if (!nodes.has(id)) nodes.set(id, new Element(id)); return nodes.get(id); } } });
  nodes.set("nav", { classList: { remove() {} } });
  nodes.set("view", Object.assign(new Element("main"), { querySelectorAll: () => [] }));
  vm.runInContext(script.replace('document.addEventListener("DOMContentLoaded", boot);', `
    session = { permission: "read", session_id: data.session_id };
    let fail = false;
    api = async () => fail === false ? {ok: true, data} : {status: fail === true ? 0 : fail};
    globalThis.renderCareer = async (offline) => {
      fail = offline;
      const view = document.createElement("main");
      await VIEWS.career(view);
      return view;
    };
    globalThis.clearOffline = clearCareerOffline;
    globalThis.rememberSession = () => rememberCareerSession(data.session_id);
    globalThis.delayRequest = () => {
      const previous = api;
      let finish;
      api = () => new Promise((resolve) => { finish = resolve; });
      return () => { api = previous; finish({ ok: true, data }); };
    };
    globalThis.restore = restoreSession;
    globalThis.startLogout = () => {
      let finish, finishVault, seal;
      const sealed = new Promise((resolve) => { seal = resolve; });
      const previous = api;
      api = () => new Promise((resolve) => { finish = resolve; });
      playVault = (_mode, pending) => pending.then((result) => new Promise((resolve) => {
        finishVault = () => resolve(result);
        seal();
      }));
      savePrefs = () => {};
      prefs = () => ({ vault: true, voiceGreeting: false });
      const pending = logout();
      return {
        respond: (result) => {
          api = previous;
          finish(result);
          return sealed;
        },
        finish: () => {
          finishVault();
          return pending;
        },
      };
    };
    globalThis.reloadOffline = async (status = true) => {
      session = null; careerOffline = null; fail = status;
      await restoreSession();
    };
    globalThis.restoreThroughLogin = async (status) => {
      const previous = showLogin;
      showLogin = originalLogin;
      try { await globalThis.reloadOffline(status); }
      finally { showLogin = previous; }
    };
    globalThis.resetReload = () => { careerReloadView = false; session = { permission: "read", session_id: data.session_id }; };
    globalThis.activateSkip = (event) => skipToContent(event);
    globalThis.enableEditing = () => { session.permission = "recommend"; };
    const originalRender = render;
    render = recordRender;
    globalThis.useSpaRender = () => {
      render = (...args) => (globalThis.spaRender = originalRender(...args));
      return render();
    };
    globalThis.stopSpaRender = () => { render = recordRender; };
    const originalLogin = showLogin;
    closeAssistant = () => {};
    refreshPasskeyOptions = () => {};
    showLogin = recordSignOut;
    globalThis.signOut = () => originalLogin("You have signed out.");
    globalThis.rejectRestoredSession = async () => {
      session = null; careerOffline = null;
      const previous = api;
      api = async () => ({ status: 401 });
      showLogin = originalLogin;
      await restoreSession();
      api = previous;
    };
    watchCareerSessionEnd();
    let pendingRender;
    globalThis.connectivity = (offline) => {
      fail = offline;
      render = () => { pendingRender = globalThis.renderCareer(fail); };
    };
    globalThis.readConnectivityView = () => {
      render = recordRender;
      return pendingRender;
    };
    watchCareerConnectivity();
  `), context);
  const online = await context.renderCareer(false);
  assert.match(online.textContent, /Fixture shift.*Suggested action:.*Fixture action/);
  assert.match(online.textContent, /Listing live—application unverified.*Hybrid SE\/FDE.*0\/100/);
  assert.match(online.textContent, /0\/100 · Estimated/);
  assert.match(online.textContent, /3–5 min read \(estimated\)/);
  assert.deepEqual(Object.keys(JSON.parse([...storage.values()][0])).sort(), ["briefings", "generation", "saved", "shelf", "until"]);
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
  assert.match((await context.renderCareer(503)).textContent, /Offline copy.*Fixture offline summary/);
  assert.equal(storage.size, 1);
  await context.reloadOffline(429);
  assert.match(nodes.get("view").textContent, /Offline copy.*Fixture offline summary/);
  assert.equal(storage.size, 1);
  await context.reloadOffline();
  assert.match(nodes.get("view").textContent, /Offline copy.*Fixture offline summary/);
  assert.equal(nodes.get("view").nodes("form").length, 0);
  let prevented = false;
  context.activateSkip({ preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(context.location.hash, "#career");
  assert.equal(nodes.get("main").focused, true);
  assert.equal(nodes.get("main").scrolled, true);
  assert.equal(received, undefined);
  assert.match(nodes.get("view").textContent, /Fixture offline summary/);
  context.location.hash = "#overview";
  await context.restoreThroughLogin(503);
  assert.equal(storage.size, 1);
  assert.equal(nodes.get("app-view").hidden, true);
  assert.doesNotMatch(nodes.get("view").textContent, /Fixture offline summary/);
  now += 30000;
  expiryTimer().callback();
  assert.equal(storage.size, 0);
  now -= 30000;
  context.resetReload();
  await context.renderCareer(false);
  context.location.hash = "#career";
  await context.reloadOffline();
  assert.match(nodes.get("view").textContent, /Fixture offline summary/);
  context.resetReload();
  context.clearOffline();
  assert.match((await context.renderCareer(true)).textContent, /Career records are unavailable/);

  context.enableEditing();
  const editable = await context.renderCareer(false);
  const payload = (view) => view.nodes("textarea").find((field) => field.attributes.name === "payload");
  payload(editable).value = "unsent fixture";
  payload(editable).input();
  context.connectivity(true);
  events.dispatchEvent(new Event("offline"));
  assert.equal(payload(await context.readConnectivityView()), undefined);
  context.connectivity(false);
  events.dispatchEvent(new Event("online"));
  assert.equal(payload(await context.readConnectivityView()).value, "unsent fixture");
  const expiring = await context.renderCareer(true);
  assert.equal(expiryTimer().delay, 30000);
  context.location.hash = "#main";
  nodes.get("view").append(...expiring.children);
  now += 30000;
  expiryTimer().callback();
  assert.equal(nodes.get("view").textContent, "");
  context.location.hash = "#career";
  assert.equal(renderCount, 1);
  assert.match((await context.renderCareer(true)).textContent, /Career records are unavailable/);
  now -= 30000;
  await context.renderCareer(false);
  await context.renderCareer(true);
  await context.useSpaRender();
  assert.match(nodes.get("view").textContent, /Offline copy.*Fixture offline summary/);
  now += 30000;
  expiryTimer().callback();
  await context.spaRender;
  assert.match(nodes.get("view").textContent, /Career records are unavailable/);
  assert.doesNotMatch(nodes.get("view").textContent, /Fixture offline summary/);
  assert.equal(context.location.hash, "#career");
  assert.equal(storage.size, 0);
  context.stopSpaRender();
  listener({ data: { ended: data.session_id } });
  assert.deepEqual(received, ["Your session has ended. Sign in again.", false]);

  now -= 30000;
  await context.renderCareer(false);
  const discarded = [...storage.entries()][0];
  const generationKey = [...sharedStorage.keys()][0];
  sharedStorage.set(generationKey, "successor-session");
  context.signOut();
  assert.equal(sharedStorage.get(generationKey), "successor-session");
  storage.set(...discarded);
  nodes.get("view").replaceChildren();
  await context.reloadOffline();
  assert.doesNotMatch(nodes.get("view").textContent, /Fixture offline summary/);
  received = undefined;
  context.resetReload();
  listener({ data: { ended: "older-session" } });
  assert.equal(received, undefined);

  sharedStorage.set(generationKey, data.session_id);
  await context.renderCareer(false);
  await context.renderCareer(true);
  context.location.hash = "#instagram";
  nodes.get("view").replaceChildren("Unsent upload fixture");
  now += 30000;
  expiryTimer().callback();
  assert.equal(nodes.get("view").textContent, "Unsent upload fixture");
  assert.equal(storage.size, 0);
  now -= 30000;
  storageBlocked = true;
  context.location.hash = "#career";
  await context.renderCareer(false);
  assert.match((await context.renderCareer(true)).textContent, /Fixture offline summary/);
  assert.equal(storage.size, 0);
  storageBlocked = false;
  sharedStorage.delete(generationKey);
  writeBlocked = true;
  context.rememberSession();
  await context.renderCareer(false);
  assert.match((await context.renderCareer(true)).textContent, /Fixture offline summary/);
  assert.equal(storage.size, 0);
  writeBlocked = false;

  sharedStorage.set(generationKey, data.session_id);
  context.rememberSession();
  const finishCareer = context.delayRequest();
  const pendingCareer = context.renderCareer(false);
  sharedStorage.delete(generationKey);
  finishCareer();
  assert.doesNotMatch((await pendingCareer).textContent, /Fixture shift/);

  sharedStorage.set(generationKey, data.session_id);
  const finishRestore = context.delayRequest();
  const pendingRestore = context.restore();
  sharedStorage.set(generationKey, "successor-session");
  finishRestore();
  await pendingRestore;
  assert.equal(sharedStorage.get(generationKey), "successor-session");
  sharedStorage.set(generationKey, data.session_id);
  await context.rejectRestoredSession();
  assert.equal(sharedStorage.has(generationKey), false);
  assert.equal(posted.ended, data.session_id);
  context.resetReload();
  sharedStorage.set(generationKey, data.session_id);
  context.rememberSession();
  context.enableEditing();
  const beforeLogout = await context.renderCareer(false);
  payload(beforeLogout).value = "draft before logout";
  payload(beforeLogout).input();
  assert.equal(storage.size, 1);
  nodes.get("view").replaceChildren(...beforeLogout.children);
  const lastPost = posted;
  const logout = context.startLogout();
  assert.equal(sharedStorage.get(generationKey), data.session_id);
  assert.equal(posted, lastPost);
  await logout.respond({ status: 0 });
  await logout.finish();
  assert.equal(sharedStorage.get(generationKey), data.session_id);
  assert.equal(posted, lastPost);
  assert.match((await context.renderCareer(true)).textContent, /Fixture offline summary/);
  assert.equal(payload(await context.renderCareer(false)).value, "draft before logout");
  const retry = context.startLogout();
  await retry.respond({ ok: true, status: 200, data: { authenticated: false, audit_recorded: false } });
  assert.equal(sharedStorage.has(generationKey), false);
  assert.equal(storage.size, 0);
  assert.notEqual(posted, lastPost);
  assert.equal(posted.ended, data.session_id);
  assert.equal(nodes.get("view").textContent, "");
  await retry.finish();
  assert.match(nodes.get("login-status").textContent, /signed out.*audit entry could not be recorded/);

  for (const offline of [false, true]) {
    context.resetReload();
    context.rememberSession();
    const live = await context.renderCareer(false);
    const visible = offline ? await context.renderCareer(true) : live;
    nodes.get("view").replaceChildren(...visible.children);
    assert.match(nodes.get("view").textContent, /Fixture shift/);
    if (offline) {
      sharedStorage.set(generationKey, "successor-session");
      events.dispatchEvent(new Event("pageshow"));
    } else {
      sharedStorage.delete(generationKey);
      events.dispatchEvent(Object.assign(new Event("storage"), { key: generationKey }));
    }
    assert.equal(nodes.get("view").textContent, "");
    assert.equal(storage.size, 0);
  }

  context.resetReload();
  context.rememberSession();
  storageBlocked = true;
  const finishPendingRead = context.delayRequest();
  const pendingRead = context.renderCareer(false);
  const blockedStorageLogout = context.startLogout();
  await blockedStorageLogout.respond({ ok: true, status: 200 });
  finishPendingRead();
  assert.doesNotMatch((await pendingRead).textContent, /Fixture shift/);
  assert.equal(storage.size, 0);
  await blockedStorageLogout.finish();
});

test("A late sign-in cannot replace the shared Career marker for a newer session", async () => {
  const storage = new Map([["jarvis.career.generation:/", "old"]]);
  const notice = new Element("p");
  const actions = [];
  const context = vm.createContext({
    window: {}, location: { pathname: "/" }, actions,
    localStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
    },
    document: { getElementById: () => notice },
  });
  vm.runInContext(script.replace('document.addEventListener("DOMContentLoaded", boot);', `
    stopListening = () => {};
    prefs = () => ({});
    showApp = (info) => {
      actions.push(info.session_id);
      rememberCareerSession(info.session_id);
    };
    globalThis.verifySignIn = (id) => {
      let respond;
      api = (path) => {
        actions.push(path);
        return new Promise((resolve) => { respond = resolve; });
      };
      const pending = granted({session_id: id});
      return async (current) => {
        respond({ok: true, data: {session_id: current}});
        await pending;
      };
    };
  `), context);
  const key = "jarvis.career.generation:/";
  const finishOld = context.verifySignIn("old");
  storage.set(key, "new");
  await finishOld("old");
  assert.equal(storage.get(key), "new");
  await context.verifySignIn("old")("new");
  assert.equal(storage.get(key), "new");
  assert.deepEqual(actions, ["api/v1/session", "api/v1/session"]);
  await context.verifySignIn("latest")("latest");
  assert.equal(storage.get(key), "latest");
  assert.equal(actions.at(-1), "latest");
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

async function section(id, payloads, {refresh = true, abortSignal = AbortSignal, timer = setTimeout, viaRender = false} = {}) {
  const view = new Element("main");
  const named = {"view": view, "view-title": new Element("h1"), "view-status": new Element("p"),
    nav: {classList: {remove() {}}}, "menu-toggle": new Element("button")};
  view.contains = (node) => view.nodes(node.tag).includes(node);
  view.querySelectorAll = () => [];
  const getElementById = (key) => named[key] || ["section", "div"]
    .flatMap((tag) => view.nodes(tag)).find((node) => node.attributes.id === key) || (viaRender ? null : {});
  const fragment = () => {
    const node = new Element("fragment");
    node.append = (...items) => node.children.push(...items.map((item) => item instanceof Element ? item : String(item)));
    return node;
  };
  const context = vm.createContext({
    window: {}, Node: Element, location: {hash: `#${id}`}, document: {
      createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag), createTextNode: String, querySelectorAll: () => [],
      createDocumentFragment: fragment, getElementById,
    },
    requests: [], payloads, view, URLSearchParams, AbortSignal: abortSignal, AbortController, setTimeout: timer, clearTimeout,
  });
  const boot = 'document.addEventListener("DOMContentLoaded", boot);';
  assert.ok(script.includes(boot));
  vm.runInContext(script.replace(boot, `
    globalThis.views = VIEWS;
    globalThis.renderView = render;
    load = async (path) => {
      requests.push(path);
      const data = await payloads[path];
      if (data?.status === 401) { session = null; return null; }
      return data;
    };
    session = { permission: "read", remembered: true };
    sessionsCard = passkeyCard = () => null;
    preferencesCard = () => document.createElement("div");
    api = async (path) => {
      requests.push(path);
      const data = await payloads[path];
      return {ok: Boolean(data) && !data.status, data, status: data?.status};
    };
    globalThis.refreshBackup = refreshBackupCard;
    fetchData = async (path) => {
      const data = await load(path);
      return {ok: Boolean(data), data};
    };
  `), context);
  if (viaRender) await context.renderView();
  else await context.views[id](context.view);
  if (id === "settings") await new Promise(setImmediate);
  const mountBackup = async () => {
    const panel = context.view.nodes("div").find((node) => node.attributes.id === "settings-backup");
    panel.isConnected = true;
    await context.refreshBackup(panel);
  };
  if (id === "settings" && refresh) await mountBackup();
  for (const tag of ["form", "input"]) assert.equal(context.view.nodes(tag).length, 0);
  if (!["inbox", "settings"].includes(id)) assert.equal(context.view.nodes("button").length, 0);
  return { view: context.view, requests: context.requests, mountBackup, context };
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

test("Finance distinguishes recorded mortgage terms from unranked estimates and deadlines", async () => {
  const quote = {id: 42, provider: "Fixture lender <Ltd>", quote_date: "2027-06-08", offer_valid_until: "2027-06-30",
    rate_percent: "0.00", structure: "repayment", payment_pence: 50000, fees_pence: 0, fees_treatment: "upfront"};
  const { view, requests } = await section("finance", {"api/v1/mortgage": {
    state: "available", as_of: "2027-06-09", horizon_months: 12,
    assumptions: ["All money is GBP in pence. Quotes are not ranked and their conditions and structures may differ.",
      "Fixture model assumption."],
    profiles: [{
      profile: {provider: "Fixture provider", product_type: "Fixture fixed", payment_pence: 70000},
      basis: {balance_pence: 6000000, balance_observed_on: "2027-04-01", balance_state: "stale",
        remaining_term_months: 120, estimated_ltv_percent: "50.00"},
      deadlines: [{kind: "product_expiry", due_on: "2027-06-14", state: "upcoming"}],
      quotes: [quote], comparisons: [{quote_id: quote.id, estimated_scheduled_payment_total_pence: 600000,
        estimated_end_balance_pence: null, comparison_flags: [], projection_limit: "unsupported_projection_terms"}],
    }],
  }});
  assert.deepEqual(requests, ["api/v1/mortgage"]);
  assert.match(view.textContent, /Mortgage Product Switch Readiness.*9 Jun 2027 · London date/);
  assert.match(view.textContent, /Recorded monthly payment \(measured\) £700\.00 Recorded balance \(measured\) £60,000\.00 Balance snapshot 1 Apr 2027 · Stale/);
  assert.match(view.textContent, /Measured figures reflect recorded mortgage and quote data/);
  assert.match(view.textContent, /Inferred remaining term 120 months/);
  assert.match(view.textContent, /Product expiry Due 14 Jun 2027 · upcoming/);
  assert.match(view.textContent, /Unranked estimates over 12 months.*Not a switching recommendation/);
  assert.match(view.textContent, /Fixture lender <Ltd>.*Quoted rate \(measured\) 0\.00% Monthly payment \(measured\) £500\.00 Fees \(measured\) £0\.00 · upfront/);
  assert.match(view.textContent, /Estimated scheduled payments £6,000.00 Estimated end balance Unavailable.*unsupported projection terms/);
  assert.match(view.textContent, /Fixture model assumption/);
  assert.match(view.textContent, /Amounts shown in GBP\. Quotes are not ranked and their conditions and structures may differ/);
  assert.doesNotMatch(view.textContent, /GBP in pence/);
});

test("Finance distinguishes missing configuration, empty records and load failure", async () => {
  const render = async (data) => (await section("finance", {"api/v1/mortgage": data})).view.textContent;
  assert.match(await render({state: "available", as_of: "2027-06-09", profiles: []}), /No mortgage profiles recorded/);
  assert.match(await render({state: "not_configured"}), /No local mortgage database/);
  assert.match(await render(null), /Mortgage readiness is unavailable/);
});

test("Settings renders independently of backup status and then shows the local manifest", async () => {
  let resolveBackup;
  const pendingBackup = new Promise((resolve) => { resolveBackup = resolve; });
  const { view, requests, mountBackup } = await section("settings", {"api/v1/backup-assurance": pendingBackup}, {refresh: false});
  const loading = mountBackup();
  assert.match(view.textContent, /Session.*Permission READ/);
  assert.match(view.textContent, /Loading local backup status.*Instagram controls/);
  resolveBackup({
    state: "published", backup_id: "20270609T080000.000000Z", location: "local-only", off_machine_verified: false,
    databases: ["data/command_centre.sqlite3"], missing_databases: ["data/instagram.sqlite3"], report_count: 2,
  });
  await loading;
  assert.ok(requests.includes("api/v1/backup-assurance"));
  const [sessionCard, backup, instagram] = view.nodes("section");
  assert.match(sessionCard.textContent, /Session.*Permission READ/);
  assert.match(instagram.textContent, /Instagram controls/);
  assert.match(backup.textContent, /Backup & Recovery Assurance.*Published after a local restore drill.*Current file integrity is not checked here/);
  assert.match(backup.textContent, /Latest snapshot \(London\).*9 Jun 2027.*09:00/);
  assert.match(backup.textContent, /Local-only · Off-machine recovery has not been verified/);
  assert.match(backup.textContent, /Managed deployments use the agent’s default destination/);
  assert.match(backup.textContent, /Measured report count in manifest 2.*Databases listed in the manifest data\/command_centre.sqlite3.*Databases missing from this backup data\/instagram.sqlite3/);
  for (const tag of ["form", "button", "input"]) assert.equal(backup.nodes(tag).length, 0);
});

test("Settings does not present manifest inventory when the backup is missing or unavailable", async () => {
  const backup = async (data) => (await section("settings", {"api/v1/backup-assurance": data})).view.nodes("section")[1].textContent;
  assert.match(await backup({state: "no-backup"}), /No published local backup found/);
  const unavailable = await backup(null);
  assert.match(unavailable, /Backup status is unavailable/);
  assert.match(unavailable, /This does not mean the backup failed.*Use Backup Assurance CLI status or verify/);
  assert.doesNotMatch(unavailable, /report count|Databases listed/);
});

test("Settings loads backup status without AbortSignal.timeout", async () => {
  const timers = [];
  const { view, requests } = await section("settings", {"api/v1/backup-assurance": {state: "no-backup"}}, {
    abortSignal: {},
    timer: (_, delay) => timers.push(delay),
  });
  assert.deepEqual(timers, [5000]);
  assert.ok(requests.includes("api/v1/backup-assurance"));
  assert.match(view.textContent, /No published local backup found/);
});

test("Settings does not start a backup request if a dependency ends the session", async () => {
  const { requests } = await section("settings", {"api/v1/automations": {status: 401}}, {refresh: false, viaRender: true});
  assert.ok(requests.includes("api/v1/automations"));
  assert.ok(!requests.includes("api/v1/backup-assurance"));
});

test("Overview prioritizes draft review without repeating it in Needs action; My Day shows only actions", async () => {
  const good = {severity: "action", source: "instagram", fact: "Review 2 Instagram drafts.", href: "#instagram"};
  const bad = {severity: "critical", fact: "Fixture refresh failed.", href: "#automations"};
  const data = {
    generated_at: "2027-06-07T08:00:00Z", status: {state: "fault"}, attention: [good, bad],
    instagram: {pending_drafts: 2}, energy: {fuels: {electricity: {week: {kwh: 24}}}},
  };
  const render = async (id, payload) => (await section(id, {"api/v1/overview": payload})).view;
  const overview = await render("overview", data);
  assert.match(overview.textContent, /Needs action.*Fixture refresh failed.*System health.*Instagram.*2 drafts to review.*Electricity 24.0 kWh/);
  assert.doesNotMatch(overview.textContent, /Review 2 Instagram drafts/);
  assert.ok(overview.nodes("a").some((a) => a.attributes.href === "#instagram/review" && /Review drafts/.test(a.textContent)));
  const today = await render("my-day", data);
  assert.match(today.textContent, /Review 2 Instagram drafts/);
  assert.doesNotMatch(today.textContent, /Fixture refresh|System health|Planned for Phase|Electricity/);
  const empty = {...data, attention: [], instagram: {pending_drafts: 0}, energy: {}};
  assert.match((await render("overview", empty)).textContent, /Nothing needs attention.*No drafts awaiting review.*No readings available/);
  const failed = {...empty, instagram: {pending_drafts: 0, status: "failed", summary: "The Instagram drafts database could not be read."}};
  const failedOverview = await render("overview", failed);
  assert.match(failedOverview.textContent, /The Instagram drafts database could not be read/);
  assert.doesNotMatch(failedOverview.textContent, /No drafts awaiting review/);
  assert.match((await render("my-day", empty)).textContent, /Nothing to act on today/);
  assert.match((await render("overview", null)).textContent, /overview could not be loaded/);
  assert.match((await render("my-day", null)).textContent, /actions could not be loaded/);
});

test("Overview distinguishes partial energy history from no readings", async () => {
  const overview = {
    generated_at: "2027-06-07T08:00:00Z",
    status: {state: "nominal"}, attention: [], instagram: {pending_drafts: 0},
    energy: {state: "available", fuels: {
      electricity: {state: "available", week: {kwh: null}, days: [{date: "2027-06-06", kwh: 3}]},
      gas: {state: "no_data"},
    }},
  };
  const render = async () => (await section("overview", {"api/v1/overview": overview})).view.textContent;
  const partial = await render();
  assert.match(partial, /Electricity: incomplete 7-day data/);
  assert.doesNotMatch(partial, /No readings available/);
  overview.energy.fuels.gas = {state: "available", week: {kwh: 0}};
  assert.match(await render(), /Electricity: incomplete 7-day data · Gas 0.0 kWh/);
  overview.energy.fuels = {electricity: {state: "no_data"}, gas: {state: "no_data"}};
  assert.match(await render(), /No readings available/);
  overview.energy = {state: "refresh_required"};
  assert.match(await render(), /Readings need a refresh/);
});

test("Inbox opens on non-success notifications and pages only successful runs in Archive", async () => {
  const entry = (outcome, title, link) => ({ outcome, title, link, created_at: "2027-06-07T08:00:00Z", source: "fixture" });
  const page = (number, pages, entries) => ({state: "available", archive_total: 26, page: number, pages, entries});
  const {view, requests} = await section("inbox", {
    "api/v1/notifications?page=1&per_page=25&inbox=attention": page(1, 1, [
      entry("failed", "Run failed", "https://example.com/job"), entry("info", "Review needed", "javascript:alert(1)"),
    ]),
    "api/v1/notifications?page=1&per_page=25&inbox=archive": page(1, 2, [entry("ok", "Newer successful run")]),
    "api/v1/notifications?page=2&per_page=25&inbox=archive": page(2, 2, [entry("ok", "Older successful run")]),
  });
  const [attention, archive] = view.nodes("button");
  assert.equal(attention.attributes["aria-pressed"], "true");
  assert.match(archive.textContent, /Archive \/ Done 26/);
  assert.match(view.textContent, /Run failed.*Review needed/);
  assert.ok(view.nodes("div").find((node) => node.attributes.id === "inbox-results").childNodes.every((node) => node instanceof Element));
  assert.deepEqual(view.nodes("a").map((a) => a.attributes.href), ["https://example.com/job"]);
  await archive.click();
  assert.equal(archive.attributes["aria-pressed"], "true");
  assert.match(view.textContent, /Newer successful run.*Page 1 of 2/);
  assert.doesNotMatch(view.textContent, /Run failed|Review needed/);
  await view.nodes("button").find((button) => button.textContent === "Next").click();
  assert.match(view.textContent, /Older successful run.*Page 2 of 2/);
  await attention.click();
  assert.match(view.textContent, /Run failed/);
  assert.deepEqual(requests.map((url) => url.split("?")[1]), [
    "page=1&per_page=25&inbox=attention", "page=1&per_page=25&inbox=archive",
    "page=2&per_page=25&inbox=archive", "page=1&per_page=25&inbox=attention",
  ]);
});

test("Inbox distinguishes empty tabs from unavailable notifications", async () => {
  const empty = {state: "not_configured", entries: [], archive_total: 0};
  const attention = "api/v1/notifications?page=1&per_page=25&inbox=attention";
  const archive = "api/v1/notifications?page=1&per_page=25&inbox=archive";
  const {view} = await section("inbox", {[attention]: empty, [archive]: empty});
  assert.match(view.textContent, /Archive \/ Done 0.*Nothing needs attention/);
  await view.nodes("button")[1].click();
  assert.match(view.textContent, /No successful runs archived yet/);
  const unavailable = await section("inbox", {[attention]: {state: "unavailable"}});
  assert.match(unavailable.view.textContent, /inbox could not be loaded/);
  const legacy = {state: "available", entries: [{outcome: "ok", title: "Unfiltered entry"}]};
  const oldServer = await section("inbox", {[attention]: legacy, [archive]: legacy});
  for (const tab of ["attention", "archive"]) {
    if (tab === "archive") await oldServer.view.nodes("button")[1].click();
    assert.match(oldServer.view.textContent, /Inbox views are not available on this server/);
    assert.doesNotMatch(oldServer.view.textContent, /undefined|Unfiltered entry/);
  }
});

test("Returning to an unchanged Inbox keeps the Archive tab usable", async () => {
  const {view, context} = await section("inbox", {
    "api/v1/notifications?page=1&per_page=25&inbox=attention": {state: "available", archive_total: 1, entries: []},
    "api/v1/notifications?page=1&per_page=25&inbox=archive": {state: "available", archive_total: 1, entries: [
      {outcome: "ok", title: "Completed run", created_at: "2027-06-07T08:00:00Z", source: "fixture"},
    ]},
    "api/v1/health": {state: "available", entries: []},
  }, {refresh: false, viaRender: true});
  context.location.hash = "#family";
  await context.renderView();
  context.location.hash = "#inbox";
  await context.renderView();
  await view.nodes("button")[1].click();
  assert.match(view.textContent, /Completed run/);
});

test("Settings Logs contains audit and consolidated automation history, not the Automations tab", async () => {
  const jobs = {automations: [
    {name: "Energy refresh", status: "failed", summary: "Check meter", trigger: "Cron",
      stop_control: {effective: false, script: "scripts/stop-energy.sh", note: "It does not remove or pause the cron entry."},
      local_cron: {state: "available", marked_entries: 1},
      execution_history: [{started_at: "2027-06-07T08:00:00Z", status: "failed", error_category: "fixture failure"}]},
    {name: "Daily briefing", status: "operational", summary: "Ready", trigger: "Manual",
      execution_history: [{started_at: "2027-06-07T09:00:00Z", error_count: 0}]},
    {name: "Instagram daily drafts", status: "degraded", summary: "Partial run", trigger: "Cron",
      execution_history: [{started_at: "2027-06-07T07:00:00Z", status: "partial", drafts: 1, error: "Render failed"}]},
  ]};
  const params = {"api/v1/automations": jobs, "api/v1/audit?page=1&per_page=25": {
    actions: [], entries: [{at: "2027-06-07T09:00:00Z", actor: "owner", action: "sign_in", outcome: "ok"}],
    page: 1, pages: 1, total: 1,
  }};
  const {view, requests} = await section("settings", params, {refresh: false});
  const logs = view.nodes("section").find((item) => item.attributes.id === "settings-logs");
  assert.match(logs.textContent, /Audit log.*sign_in.*Automation & cron history.*1 marked entry.*Daily briefing.*completed.*Energy refresh.*fixture failure/);
  assert.match(logs.textContent, /Instagram daily drafts.*partial.*1 draft · Render failed/);
  assert.ok(!requests.includes("api/v1/agents"));
  const automations = (await section("automations", params)).view;
  assert.match(automations.textContent, /Energy refresh.*Failed.*Check meter.*Daily briefing.*Operational/);
  assert.match(automations.textContent, /scripts\/stop-energy\.sh: It does not remove or pause the cron entry/);
  assert.ok(automations.nodes("a").some((a) => a.attributes.href === "#settings/logs"));
  assert.doesNotMatch(automations.textContent, /Execution history|fixture failure|Phase 5/);
  const empty = await section("settings", {"api/v1/automations": {automations: []}}, {refresh: false});
  assert.match(empty.view.textContent, /audit log could not be loaded.*No executions recorded/);
  const unavailable = await section("settings", {}, {refresh: false});
  assert.match(unavailable.view.textContent, /Execution history could not be loaded/);
  const unreadable = {id: "instagram-daily", name: "Instagram daily drafts", status: "failed",
    summary: "The Instagram drafts database could not be read.", execution_history: []};
  const missingSource = await section("settings", {"api/v1/automations": {automations: [unreadable]}}, {refresh: false});
  assert.match(missingSource.view.textContent, /Automation & cron history.*The Instagram drafts database could not be read/);
  assert.doesNotMatch(missingSource.view.textContent, /No executions recorded/);
  const briefing = {...unreadable, id: "daily-briefing", summary: "The briefing run history could not be read."};
  const missingBriefing = await section("settings", {"api/v1/automations": {automations: [briefing]}}, {refresh: false});
  assert.match(missingBriefing.view.textContent, /Automation & cron history.*The briefing run history could not be read/);
  const energy = {...jobs.automations[0], id: "energy-refresh", last_execution: {status_file: "invalid"}};
  const localOnly = await section("settings", {"api/v1/automations": {automations: [energy]}}, {refresh: false});
  assert.match(localOnly.view.textContent, /Local cron.*this host cannot verify production runs/);
});

test("Settings audit is visible while automation history is still loading", async () => {
  let resolveJobs;
  const jobs = new Promise((resolve) => { resolveJobs = resolve; });
  const {view} = await section("settings", {
    "api/v1/automations": jobs,
    "api/v1/audit?page=1&per_page=25": {actions: [], entries: [], page: 1, pages: 1, total: 0},
  }, {refresh: false});
  assert.match(view.textContent, /Audit log.*No audit entries.*Loading execution history/);
  resolveJobs({automations: []});
  await new Promise(setImmediate);
  assert.match(view.textContent, /Audit log.*No audit entries.*No executions recorded/);
});

test("Settings history renders before audit, and the mounted audit survives a skipped refresh", async () => {
  let resolveAudit;
  const audit = new Promise((resolve) => { resolveAudit = resolve; });
  const {view, context} = await section("settings", {
    "api/v1/automations": {automations: []},
    "api/v1/audit?page=1&per_page=25": audit,
  }, {refresh: false, viaRender: true});
  assert.match(view.textContent, /Loading audit log.*No executions recorded/);
  const logs = view.nodes("section").find((node) => node.attributes.id === "settings-logs");
  const auditPanel = logs.childNodes[1];
  auditPanel.isConnected = true;
  const focused = new Element("select");
  focused.matches = () => true;
  view.append(focused);
  context.document.activeElement = focused;
  await context.renderView({background: true});
  assert.equal(view.nodes("section").find((node) => node.attributes.id === "settings-logs"), logs);
  resolveAudit({actions: [], entries: [], page: 1, pages: 1, total: 0});
  await new Promise(setImmediate);
  assert.match(view.textContent, /Audit log.*No audit entries.*No executions recorded/);
});

test("The Settings Logs deep link puts logs before asynchronously loaded controls", async () => {
  const {view} = await section("settings/logs", {"api/v1/automations": {automations: []}}, {refresh: false, viaRender: true});
  assert.equal(view.childNodes[0].attributes.id, "settings-logs");
  assert.equal(view.childNodes[0].scrolled, true);
  assert.match(view.textContent, /Logs.*No executions recorded.*Session.*Instagram controls/);
  assert.doesNotMatch(view.textContent, /\bnull\b/);
});
