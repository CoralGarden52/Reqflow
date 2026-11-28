import { test } from "node:test";
import assert from "node:assert/strict";
import { subscribeProjectUpdates } from "./project-sync.mjs";

function harness(supported = true) {
  let now = 0, sequence = 0;
  const timers = new Map(), sources = [], statuses = [];
  const doc = new EventTarget(); doc.hidden = false;
  const win = new EventTarget();
  class Source extends EventTarget {
    constructor(url) { super(); this.url = url; sources.push(this); }
    close() { this.closed = true; }
    emit(type) { this.dispatchEvent(new Event(type)); }
  }
  const environment = { document: doc, window: win, EventSource: supported ? Source : undefined,
    setTimeout(fn, delay) { timers.set(++sequence, { fn, due: now + delay }); return sequence; },
    clearTimeout(id) { timers.delete(id); },
  };
  let updates = 0;
  const stop = subscribeProjectUpdates("/api/projects/project/events/stream", () => updates++, value => statuses.push(value), environment);
  function advance(ms) {
    const target = now + ms;
    for (;;) {
      const next = [...timers].filter(([, timer]) => timer.due <= target).sort((a, b) => a[1].due - b[1].due)[0];
      if (!next) break;
      const [id, timer] = next; timers.delete(id); now = timer.due; timer.fn();
    }
    now = target;
  }
  return { sources, statuses, doc, win, stop, advance, get updates() { return updates; } };
}

test("live events coalesce into a refresh without reloading the page", () => {
  const h = harness(), source = h.sources[0];
  source.onopen();
  source.emit("project.updated"); source.emit("project.updated");
  h.advance(30);
  assert.deepEqual(h.statuses, ["live"]);
  assert.equal(h.updates, 1);
  h.stop();
});

test("connection failures expose polling fallback and reconnect; cleanup stops retries", () => {
  const h = harness(), first = h.sources[0];
  first.onerror();
  assert.equal(first.closed, true);
  assert.equal(h.statuses.at(-1), "polling");
  h.advance(1000);
  assert.equal(h.sources.length, 2);
  h.sources[1].onopen();
  assert.equal(h.statuses.at(-1), "live");
  h.stop(); h.advance(60000);
  assert.equal(h.sources.length, 2);
  assert.equal(h.sources[1].closed, true);
});

test("returning to the window and recovering network immediately refresh missed updates", () => {
  const h = harness(); h.sources[0].onopen();
  h.doc.hidden = true; h.sources[0].emit("project.updated"); h.advance(30);
  assert.equal(h.updates, 0);
  h.doc.hidden = false; h.doc.dispatchEvent(new Event("visibilitychange")); h.advance(30);
  assert.equal(h.updates, 1);
  h.win.dispatchEvent(new Event("focus")); h.advance(30);
  assert.equal(h.updates, 2);
  h.sources[0].onerror();
  h.win.dispatchEvent(new Event("online")); h.advance(30);
  assert.equal(h.sources.length, 2);
  assert.equal(h.updates, 3);
  h.stop(); h.win.dispatchEvent(new Event("focus")); h.advance(60000);
  assert.equal(h.updates, 3);
});

test("membership revocation refreshes permissions, and clients without SSE keep polling", () => {
  const h = harness(); h.sources[0].onopen();
  h.sources[0].emit("access_revoked"); h.advance(30);
  assert.equal(h.updates, 1);
  assert.equal(h.statuses.at(-1), "polling"); h.stop();
  const fallback = harness(false);
  assert.deepEqual(fallback.statuses, ["polling"]);
  fallback.win.dispatchEvent(new Event("focus")); fallback.advance(30);
  assert.equal(fallback.updates, 1); fallback.stop();
});

test("browser offline closes the live connection immediately and online reconnects", () => {
  const h = harness(); h.sources[0].onopen();
  h.win.dispatchEvent(new Event("offline"));
  assert.equal(h.sources[0].closed, true);
  assert.equal(h.statuses.at(-1), "polling");
  h.win.dispatchEvent(new Event("online"));
  assert.equal(h.sources.length, 2);
  h.sources[1].onopen();
  assert.equal(h.statuses.at(-1), "live"); h.stop();
});
