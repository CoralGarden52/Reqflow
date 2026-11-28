import assert from "node:assert/strict";
import test from "node:test";
import { remarkProjectWiki } from "./project-wiki.mjs";

test("Wiki links resolve current project topics and retain missing references as text", () => {
  const tree = { type: "root", children: [{ type: "paragraph", children: [{ type: "text", value: "查看 [[scope]] 与 [[scope|范围说明]]，[[foreign]] 暂无页面。" }] }] };
  remarkProjectWiki([{ topic_key: "scope", title: "项目范围" }])()(tree);
  const nodes = tree.children[0].children;
  assert.deepEqual(nodes.filter(n => n.type === "link").map(n => [n.url, n.children[0].value]), [
    ["#wiki/scope", "项目范围"], ["#wiki/scope", "范围说明"],
  ]);
  assert.equal(nodes.at(-1).value, "，[[foreign]] 暂无页面。");
});

test("Wiki links leave code and existing links intact", () => {
  const nodes = [{ type: "code", value: "[[scope]]" }, { type: "inlineCode", value: "[[scope]]" },
    { type: "link", url: "https://example.com", children: [{ type: "text", value: "[[scope]]" }] }];
  const tree = { type: "root", children: structuredClone(nodes) };
  remarkProjectWiki([{ topic_key: "scope", title: "范围" }])()(tree);
  assert.deepEqual(tree.children, nodes);
});
