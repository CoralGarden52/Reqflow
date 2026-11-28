/** SSE invalidations keep the durable, cursor-based HTTP APIs authoritative. */
export function subscribeProjectUpdates(url, onUpdate, onStatus, environment = globalThis) {
  const { EventSource: Source, document: doc, window: win } = environment;
  let source = null;
  let stopped = false;
  let retryTimer;
  let updateTimer;
  let delay = 1000;
  let mode = "connecting";
  function status(value) { mode = value; onStatus(value); }
  function invalidate() {
    if (stopped || doc?.hidden || updateTimer !== undefined) return;
    updateTimer = environment.setTimeout(() => {
      updateTimer = undefined;
      if (!stopped && !doc?.hidden) onUpdate();
    }, 30);
  }
  function connect() {
    retryTimer = undefined;
    if (stopped || source) return;
    if (typeof Source !== "function") { status("polling"); return; }
    const stream = new Source(url);
    source = stream;
    function lost() {
      if (source !== stream || stopped) return;
      stream.close(); source = null; status("polling");
      retryTimer = environment.setTimeout(connect, delay);
      delay = Math.min(delay * 2, 30000);
    }
    stream.onopen = () => {
      if (source !== stream || stopped) return;
      delay = 1000; status("live");
    };
    stream.addEventListener("project.updated", invalidate);
    stream.addEventListener("access_revoked", () => { invalidate(); lost(); });
    stream.onerror = lost;
  }
  function resume() {
    if (doc?.hidden || stopped) return;
    invalidate();
    if (mode !== "live") {
      environment.clearTimeout(retryTimer);
      connect();
    }
  }
  function offline() {
    if (stopped) return;
    environment.clearTimeout(retryTimer);
    source?.close(); source = null; status("polling");
  }
  doc?.addEventListener("visibilitychange", resume);
  win?.addEventListener("focus", resume);
  win?.addEventListener("online", resume);
  win?.addEventListener("offline", offline);
  connect();
  return () => {
    stopped = true;
    source?.close();
    environment.clearTimeout(retryTimer);
    environment.clearTimeout(updateTimer);
    doc?.removeEventListener("visibilitychange", resume);
    win?.removeEventListener("focus", resume);
    win?.removeEventListener("online", resume);
    win?.removeEventListener("offline", offline);
  };
}
