"use strict";

const scope = self.registration.scope;
const shellCache = `career-offline-shell-v1:${scope}`;
const shell = new Map([
  ["", "text/html"],
  ["static/app.css", "text/css"],
  ["static/energy-core.js", "javascript"],
  ["static/app.js", "javascript"],
].map(([path, mime]) => [new URL(path, scope).href, mime]));

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const entries = await Promise.all([...shell].map(async ([url, mime]) => {
      const request = new Request(url, { credentials: "omit", redirect: "error", cache: "no-store" });
      const response = await fetch(request);
      if (!response.ok || !response.headers.get("Content-Type")?.includes(mime)) throw new Error("Offline shell unavailable");
      return [request, response];
    }));
    const cache = await caches.open(shellCache);
    await Promise.all(entries.map(([request, response]) => cache.put(request, response)));
  })());
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  const key = event.request.mode === "navigate" && new URL(url.pathname, url.origin).href === scope ? scope : url.href;
  if (shell.has(key)) {
    event.respondWith(fetch(event.request).catch(async () => (await (await caches.open(shellCache)).match(key)) || Response.error()));
  }
});
