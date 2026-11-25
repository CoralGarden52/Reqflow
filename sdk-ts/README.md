# @reqflow-ai/sdk

TypeScript HTTP client for a running [`reqflow-gateway`](https://github.com/shibing624/reqflow). It is **not** a port of the Python `Agent` runtime: chat, tools and memory stay in that process. This package sends the same REST/SSE calls the Web UI uses.

Starting the Web UI is unchanged: `uv tool install "reqflow[gateway]"` then `reqflow-gateway`. You only need this package if you are writing a Node/TypeScript program that talks to that gateway.

## Install

```bash
npm install @reqflow-ai/sdk
```

Always the scoped name **`@reqflow-ai/sdk`**. The CLI talks to `https://registry.npmjs.org/` (not `www.npmjs.com`). Requires Node 18+ (native `fetch`).

## Usage

```ts
import { ReqFlow } from "@reqflow-ai/sdk";

const reqflow = new ReqFlow({
  baseURL: "http://127.0.0.1:8881",
  // Machine token from ~/.reqflow/cache/gateway/runtime.json
  // Omit when GATEWAY_AUTH=false.
  apiKey: process.env.REQFLOW_GATEWAY_TOKEN,
});

await reqflow.health();

const sessions = await reqflow.sessions.list();

for await (const event of reqflow.chat.stream({
  session_id: "demo",
  message: "What files are in this repo?",
})) {
  if (event.event === "content") process.stdout.write(String(event.data));
}
```

`baseURL` falls back to `REQFLOW_URL` then `http://127.0.0.1:8881`. `apiKey` falls back to `REQFLOW_GATEWAY_TOKEN`.

Background runs (refresh-safe, same as the Web UI):

```ts
const run = await reqflow.chat.createRun({ session_id: "demo", message: "…" });
for await (const event of reqflow.chat.events(run.run_id, run.seq)) {
  // reconnect with the last seq after a drop
}
await reqflow.chat.approve("demo", toolCallId, "allow");
```

## Auth

Scripts present the **machine token** (`Authorization: Bearer`), not the browser session cookie. Read it from the running gateway's `runtime.json`, or pin it with `REQFLOW_GATEWAY_TOKEN` on both the gateway and the client.

## Develop

```bash
cd sdk-ts
npm install
npm test
```

## Publish

Manual, same as the PyPI wheel. One package: `@reqflow-ai/sdk` (org `reqflow-ai`). Bump `version` in `package.json` first; do not republish an existing version.

```bash
cd sdk-ts
npm ci
npm test
npm publish --access public --registry https://registry.npmjs.org/
```
