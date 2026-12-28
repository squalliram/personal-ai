"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../command_centre/static/app.js"), "utf8");
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.events = {}; }
  append(...children) {
    this.children.push(...children);
    for (const node of children) if (node instanceof Element) node.parent = this;
  }
  prepend(node) { this.children.unshift(node); node.parent = this; }
  remove() { if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1); }
  replaceWith(node) { this.parent.children.splice(this.parent.children.indexOf(this), 1, node); node.parent = this.parent; }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  addEventListener(event, listener) { this.events[event] = listener; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  get hidden() { return "hidden" in this.attributes; }
  set hidden(value) {
    if (value) this.setAttribute("hidden", "");
    else this.removeAttribute("hidden");
  }
  reset() { this.didReset = true; }
  get value() { return this.selected ?? this.children[0]?.attributes?.value ?? ""; }
  set value(value) { this.selected = value; }
  get textContent() { return this.children.map((c) => c instanceof Element ? c.textContent : c).join(" "); }
  set textContent(value) { this.replaceChildren(value); }
  get all() { return [this, ...this.children.flatMap((node) => node instanceof Element ? node.all : [])]; }
  querySelectorAll(selector) {
    assert.equal(selector, "form input, form select, form textarea, form button");
    return this.all.filter((node) => ["input", "select", "textarea", "button"].includes(node.tag)
      && node.parent?.tag !== undefined && node.hasFormAncestor());
  }
  hasFormAncestor() { return this.parent?.tag === "form" || this.parent?.hasFormAncestor(); }
  button(label) { return this.all.find((node) => node.tag === "button" && node.textContent === label); }
}

const item = {
  id: "a".repeat(32), status: "draft", photos: 2, revision: 2, note: "Check label", vision: "suggested", listed: [],
  draft: { title: "Coat", category: "Clothes", brand: "", size: "M", colour: "Blue", condition: "Good",
    flaws: "Scuff", listing_price: "20.00", minimum_price: "10.00" },
};
const listed = { ...item, status: "listed", listed: ["vinted", "facebook"],
  packs: { vinted: "Coat\nPrice: £20.00", facebook: "Coat\nPrice: £20.00\nCollection only." } };

function setup(result, permission = "recommend", { createImageBitmap, canvas } = {}) {
  const calls = [], copies = [], loginMessages = [];
  const context = vm.createContext({
    Node: Element, FormData, Blob, createImageBitmap, window: {},
    navigator: { clipboard: { writeText: async (text) => copies.push(text) } },
    document: { createElement: (tag) => (tag === "canvas" ? canvas : new Element(tag)), createTextNode: String,
      createElementNS: (_ns, tag) => new Element(tag) },
    permission, recordLogin: (message) => loginMessages.push(message),
    fetch: async (url, options) => {
      calls.push([url, options]);
      const response = typeof result === "function" ? await result(url, options) : result;
      return { status: response.status || 200, ok: !response.status, json: async () => response.data };
    },
  });
  vm.runInContext(script.replace('document.addEventListener("DOMContentLoaded", boot);',
    `session = { permission }; csrf = "fixture"; globalThis.draw = VIEWS.declutter;
    showLogin = (message) => { session = null; recordLogin(message); };
    globalThis.newSignIn = () => { signInCount += 1; session = { permission }; };`), context);
  const view = new Element("main");
  return { view, draw: () => context.draw(view), newSignIn: context.newSignIn, calls, copies, loginMessages };
}

test("Declutter shows distinct empty, unavailable and read-only views", async () => {
  const empty = setup({ data: { items: [] } });
  await empty.draw();
  assert.match(empty.view.textContent, /No resale items yet/);
  assert.equal(empty.view.all.find((node) => node.attributes.name === "main").attributes.accept, "image/*");
  const failed = setup({ status: 503, data: { error: "declutter_unavailable" } });
  await failed.draw();
  assert.match(failed.view.textContent, /Declutter unavailable/);
  const read = setup({ data: { items: [item] } }, "read");
  await read.draw();
  assert.match(read.view.textContent, /Verify every detail/);
  assert.equal(read.view.button("Create draft"), undefined);
  assert.equal(read.view.button("Approve saved draft"), undefined);
  assert.ok(read.view.all.find((node) => node.attributes.name === "title").readOnly);
});

test("Declutter toggles original photos and gates the copy pack on approval", async () => {
  const page = setup((url) => ({ data: url.endsWith("/approve") ? { item: { ...listed, status: "approved", listed: [] } }
    : { items: [item] } }));
  await page.draw();
  const main = page.view.all.find((node) => node.tag === "img");
  page.view.button("View raw original").events.click();
  assert.match(main.src, /n=0&variant=raw$/);
  assert.equal(page.view.button("Copy Vinted pack"), undefined);
  const approval = page.view.button("Approve saved draft");
  const title = page.view.all.find((node) => node.attributes.name === "title");
  const draft = title.parent.parent;
  title.value = "Changed";
  draft.events.input();
  assert.ok(approval.disabled);
  title.value = item.draft.title;
  draft.events.input();
  assert.equal(approval.disabled, false);
  await approval.events.click();
  assert.deepEqual(JSON.parse(page.calls[1][1].body), { id: item.id, revision: 2 });
  assert.equal(page.calls[1][1].headers["X-CSRF-Token"], "fixture");
  await page.view.button("Copy Facebook Marketplace pack").events.click();
  assert.deepEqual(page.copies, [listed.packs.facebook]);
  assert.match(page.view.textContent, /Copied/);
});

test("Declutter sale shows only allowed methods and renders fulfilment", async () => {
  const page = setup((url) => ({ data: url.endsWith("/sold") ? {
    item: { ...listed, status: "sold", fulfilment: { status: "open", method: "Collection",
      platform: "facebook", sold_price: "18.00", due_date: "" } }, reminder_stored: true,
  } : { items: [listed] } }));
  await page.draw();
  const [platform, method] = page.view.all.filter((node) => node.tag === "select");
  assert.deepEqual(method.children.map((node) => node.attributes.value), ["", "Evri", "InPost", "Royal Mail"]);
  platform.value = "facebook";
  platform.events.change();
  assert.deepEqual(method.children.map((node) => node.attributes.value), ["Collection"]);
  page.view.all.find((node) => node.attributes.name === "sold_price").value = "18";
  await platform.parent.parent.events.submit({ preventDefault() {} });
  assert.deepEqual(JSON.parse(page.calls[1][1].body),
    { id: item.id, platform: "facebook", method: "Collection", sold_price: "18", due_date: "" });
  assert.match(page.view.textContent, /Fulfilment task.*Arrange collection/);
  assert.match(page.view.textContent, /Also listed on Vinted\. Remove that listing manually/);
  assert.equal(page.view.all.find((node) => node.attributes.role === "status"
    && node.textContent.includes("Reminder")).textContent,
  "Sold. Fulfilment task created. Reminder added to Inbox.");
});

test("Declutter shows no removal prompt when the item was listed on only one marketplace", async () => {
  const page = setup({ data: { items: [{ ...listed, status: "sold", listed: ["vinted"],
    fulfilment: { status: "complete", method: "Evri", platform: "vinted", sold_price: "18.00", due_date: "" },
  }] } });
  await page.draw();
  assert.match(page.view.textContent, /Fulfilled.*Dispatch with Evri/);
  assert.doesNotMatch(page.view.textContent, /Also listed on/);
});

test("Declutter protects draft and intake inputs while requests are pending and unlocks on failure", async () => {
  let finish;
  const page = setup((_url, options) => options.method === "GET" ? { data: { items: [item] } }
    : new Promise((resolve) => { finish = resolve; }));
  await page.draw();
  const field = (name) => page.view.all.find((node) => node.attributes.name === name);
  const title = field("title");
  title.value = "Submitted";
  const form = title.parent.parent;
  form.events.input();
  const saving = form.events.submit({ preventDefault() {} });
  assert.ok(title.disabled);
  assert.ok(page.view.button("Save draft").disabled);
  finish({ status: 400, data: { error: "invalid_draft" } });
  await saving;
  assert.equal(title.value, "Submitted");
  assert.equal(title.disabled, false);
  assert.equal(page.view.button("Save draft").disabled, false);
  assert.equal(page.view.button("Approve saved draft").disabled, true);

  const main = field("main"), flaws = field("flaws"), note = field("note");
  main.files = [new Blob(["fixture"])];
  flaws.files = [];
  note.value = "Keep this note";
  const intake = main.parent.parent;
  const progress = intake.all.find((node) => node.attributes.role === "progressbar");
  assert.ok(progress.hidden);
  const uploading = intake.events.submit({ preventDefault() {} });
  assert.ok(main.disabled && flaws.disabled && note.disabled);
  const submit = page.view.button("Creating draft…");
  assert.ok(submit.disabled);
  assert.equal(submit.attributes["aria-busy"], "true");
  assert.equal(progress.hidden, false);
  assert.equal(progress.parent.attributes["data-state"], "loading");
  assert.match(intake.textContent, /Uploading your photo and preparing a draft/);
  finish({ status: 400, data: { error: "unsupported_photo" } });
  await uploading;
  assert.equal(note.value, "Keep this note");
  assert.equal(main.files.length, 1);
  assert.equal(main.disabled, false);
  assert.equal(note.disabled, false);
  assert.equal(page.view.button("Create draft").disabled, false);
  assert.equal(submit.attributes["aria-busy"], undefined);
  assert.ok(progress.hidden);
  assert.equal(progress.parent.attributes["data-state"], "error");
  assert.match(intake.textContent, /Choose a still photo in JPEG, PNG, or WebP format/);
});

test("Declutter converts a HEIC main photo when supported without converting flaw photos", async () => {
  const original = new Blob(["1234ftypheic-fixture"], { type: "image/heic" });
  const converted = new Blob(["jpeg-fixture"], { type: "image/jpeg" });
  let closed = false;
  const canvas = {
    getContext: () => ({ fillRect() {}, drawImage() {} }),
    toBlob(done, type, quality) {
      assert.equal(type, "image/jpeg");
      assert.equal(quality, 0.92);
      done(converted);
    },
  };
  const page = setup((_url, options) => options.method === "GET" ? { data: { items: [] } }
    : { data: { item } }, "recommend", {
    createImageBitmap: async (file) => {
      assert.equal(file, original);
      return { width: 48, height: 42, close: () => { closed = true; } };
    },
    canvas,
  });
  await page.draw();
  const main = page.view.all.find((node) => node.attributes.name === "main");
  const flaw = new Blob(["RIFF1234WEBP-flaw"], { type: "image/webp" });
  main.files = [original];
  page.view.all.find((node) => node.attributes.name === "flaws").files = [flaw];
  await main.parent.parent.events.submit({ preventDefault() {} });
  const body = page.calls[1][1].body;
  assert.equal(body.get("main").type, "image/jpeg");
  assert.equal(await body.get("main").text(), await converted.text());
  assert.equal(await body.get("flaws").text(), await flaw.text());
  assert.ok(closed);
});

test("Declutter sends the original if HEIC cannot be decoded or the photo is already WebP or JPEG", async () => {
  let decodes = 0;
  const page = setup((_url, options) => options.method === "GET" ? { data: { items: [] } }
    : { status: 400, data: { error: "heic_unsupported" } }, "recommend", {
    createImageBitmap: async () => { decodes++; throw new Error("unsupported codec"); },
  });
  await page.draw();
  const main = page.view.all.find((node) => node.attributes.name === "main");
  page.view.all.find((node) => node.attributes.name === "flaws").files = [];
  for (const original of [new Blob(["1234ftypheic-fixture"], { type: "image/jpeg" }),
    new Blob(["RIFF1234WEBP-fixture"]), new Blob([Uint8Array.of(255, 216, 255, 224)])]) {
    main.files = [original];
    await main.parent.parent.events.submit({ preventDefault() {} });
    const uploaded = page.calls.at(-1)[1].body.get("main");
    assert.deepEqual(await uploaded.arrayBuffer(), await original.arrayBuffer());
  }
  assert.equal(decodes, 1);
});

test("Declutter explains missing photos and recovers from a lost intake connection", async () => {
  let disconnect;
  const page = setup((_url, options) => options.method === "GET" ? { data: { items: [] } }
    : new Promise((_resolve, reject) => { disconnect = reject; }));
  await page.draw();
  const main = page.view.all.find((node) => node.attributes.name === "main");
  const flaws = page.view.all.find((node) => node.attributes.name === "flaws");
  main.files = [];
  flaws.files = [];
  const form = main.parent.parent;
  assert.equal(form.noValidate, true);
  const submit = () => form.events.submit({ preventDefault() {} });
  await submit();
  assert.equal(page.calls.length, 1);
  assert.match(form.textContent, /Choose a main photo before creating a draft/);
  const progress = form.all.find((node) => node.attributes.role === "progressbar");
  assert.ok(progress.hidden);
  assert.equal(progress.parent.attributes["data-state"], "error");

  main.files = [new Blob(["fixture"])];
  const uploading = submit();
  disconnect(new Error("offline"));
  await uploading;
  assert.ok(progress.hidden);
  assert.equal(progress.parent.attributes["data-state"], "error");
  const button = page.view.button("Create draft");
  assert.equal(button.disabled, false);
  assert.equal(button.attributes["aria-busy"], undefined);
  assert.match(form.textContent, /Connection lost/);
});

test("Declutter clears intake progress and shows a new draft on success", async () => {
  let finish;
  const page = setup((_url, options) => options.method === "GET" ? { data: { items: [] } }
    : new Promise((resolve) => { finish = resolve; }));
  await page.draw();
  const main = page.view.all.find((node) => node.attributes.name === "main");
  main.files = [new Blob(["fixture"])];
  page.view.all.find((node) => node.attributes.name === "flaws").files = [];
  const form = main.parent.parent;
  const submitting = form.events.submit({ preventDefault() {} });
  assert.ok(page.view.button("Creating draft…").disabled);
  finish({ data: { item } });
  await submitting;
  const button = page.view.button("Create draft");
  assert.equal(button.attributes["aria-busy"], undefined);
  assert.equal(button.disabled, false);
  assert.ok(form.didReset);
  const progress = form.all.find((node) => node.attributes.role === "progressbar");
  assert.ok(progress.hidden);
  assert.equal(progress.parent.attributes["data-state"], "success");
  assert.match(form.textContent, /Draft ready to review below/);
  assert.ok(page.view.button("Save draft"));
});

test("Declutter signs in again after a current 401 but ignores a 401 from an older session", async () => {
  const expired = { status: 401, data: { error: "authentication_required" } };
  const current = setup(expired);
  await current.draw();
  assert.deepEqual(current.loginMessages, ["Your session has ended. Sign in again."]);
  assert.equal(current.view.textContent, "");

  let finish;
  const stale = setup(() => new Promise((resolve) => { finish = resolve; }));
  const loading = stale.draw();
  stale.newSignIn();
  finish(expired);
  await loading;
  assert.deepEqual(stale.loginMessages, []);
});
