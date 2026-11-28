import test from "node:test";
import assert from "node:assert/strict";
import { mergeGroupMessages, mentionsReqflow } from "./project-chat.mjs";

test("group polling and history paging merge without duplicates or reordering", () => {
  assert.deepEqual(mergeGroupMessages([{ message_id: "b", seq: 2 }], [
    { message_id: "a", seq: 1 }, { message_id: "b", seq: 2, content: "updated" }, { message_id: "c", seq: 3 },
  ]).map(m => [m.message_id, m.content]), [["a", undefined], ["b", "updated"], ["c", undefined]]);
});
test("only explicit native group mentions and commands announce governance", () => {
  for (const text of ["@ReqFlow 整理", "请 @reqflow 分析", "/reqflow 整理"]) assert.ok(mentionsReqflow(text));
  for (const text of ["普通讨论", "test@reqflow.com", "@reqflow_other hello"]) assert.equal(mentionsReqflow(text), false);
});

test("a server event and POST acknowledgement replace the pending message once", () => {
  const pending = { message_id: "pending:request", project_id: "project", client_key: "owner:request", seq: Number.MAX_SAFE_INTEGER, pending: true };
  const confirmed = { message_id: "server-message", project_id: "project", client_key: "owner:request", seq: 4 };
  const pushed = mergeGroupMessages([pending], [confirmed]);
  assert.deepEqual(pushed, [confirmed]);
  assert.deepEqual(mergeGroupMessages(pushed, [confirmed]), [confirmed]);
  assert.deepEqual(mergeGroupMessages(pushed, [pending]), [confirmed]);
});

test("identical messages with different send keys or projects remain separate", () => {
  const first = { message_id: "first", project_id: "a", client_key: "owner:first", seq: 1, content: "same" };
  const second = { ...first, message_id: "second", client_key: "owner:second", seq: 2 };
  const otherProject = { ...first, message_id: "other", project_id: "b", seq: 3 };
  assert.deepEqual(mergeGroupMessages([first], [second, otherProject]), [first, second, otherProject]);
});
