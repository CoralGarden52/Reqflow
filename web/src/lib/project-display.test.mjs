import test from "node:test";
import assert from "node:assert/strict";
import { projectText } from "./project-display.mjs";

const message = "msg_aaead124814545beb0b45a06608bd877";
const wiki = "wiki:wiki_5ba631380919411eae2ad36c54f1ccbc:3";
const proposal = "cs_dc41ba961f6c430dae1dc89231d7c448";

test("historical replies show business points without evidence or proposal metadata", () => {
  const raw = `ReqFlow 讨论整理\n\n需要补充实现证据。\n\n• [dependency/create] 缺少仓库和演示环境\n来源：${message}, ${wiki}\n• [task/create] 提供代码仓库\n来源：${message}\n提案：${proposal}`;
  assert.equal(projectText(raw), "ReqFlow 讨论整理\n\n需要补充实现证据。\n\n• 依赖： 缺少仓库和演示环境\n• 任务： 提供代码仓库");
  assert.ok(raw.includes(message));
});

test("inline citations, truncated references and bare object numbers stay hidden", () => {
  assert.equal(projectText(`已确定登录范围（${message}，Owner，seq 1）。\n\n\`requirement_d581f7ff25be4602b6469996ef85bc76\`\n**来源：** msg_27d56045ce…`), "已确定登录范围。");
  assert.equal(projectText(`下一步补齐演示（${wiki}）。`), "下一步补齐演示。");
});

test("historical approval and rejection notices keep the result without their proposal ID", () => {
  for (const decision of ["批准，正式状态已更新", "驳回，正式状态未改变"]) {
    const raw = `ReqFlow 提案 cs_45839635d59049ef9d49a1e5cefb9e30 已由 default ${decision}。`;
    const expected = `ReqFlow 提案已由 default ${decision}。`;
    assert.equal(projectText(raw), expected);
    assert.equal(projectText(expected), expected);
  }
});

test("storage fields in markdown metadata are removed without removing the next point", () => {
  assert.equal(projectText(`已整理。\n- **source_refs**: [${message}]\n**change_set_id**：${proposal}\n\n- 等待确认负责人。`), "已整理。\n\n- 等待确认负责人。");
});

test("updates and deletions remain distinguishable in plain Chinese", () => {
  assert.equal(projectText("• [requirement/update] 补充登录验收条件\n• [risk/delete] 已解除的阻塞"), "• 更新需求： 补充登录验收条件\n• 删除风险： 已解除的阻塞");
});

test("business text, code, file names and numbered acceptance criteria remain intact", () => {
  const text = "## 验收条件\n\n1. 登录失败 5 次后锁定 30 分钟。\n2. 检查 `src/login.py`，使用 OAuth 2.0。\n\n```python\nuser_id = account.id\n```";
  assert.equal(projectText(text), text);
  assert.equal(projectText(""), "");
  assert.equal(projectText(projectText(`已整理。\n来源：${message}`)), "已整理。");
});
