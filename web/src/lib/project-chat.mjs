export function mergeGroupMessages(current, incoming) {
  const byId = new Map();
  for (const message of [...current, ...incoming]) {
    const key = message.client_key ? `client:${message.project_id}:${message.client_key}` : `message:${message.message_id}`;
    if (message.pending && byId.has(key) && !byId.get(key).pending) continue;
    byId.set(key, message);
  }
  return [...byId.values()].sort((a, b) => a.seq - b.seq);
}

export function mentionsReqflow(text) {
  return /(?:^|\s)@reqflow(?:\s|$)/i.test(text) || /^\/reqflow(?:\s|$)/i.test(text.trim());
}
