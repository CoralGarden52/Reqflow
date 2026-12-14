import StarterKit from "@tiptap/starter-kit";
import { Node } from "@tiptap/core";
import { Markdown } from "@tiptap/markdown";
import Placeholder from "@tiptap/extension-placeholder";
import { Image } from "@tiptap/extension-image";
import { UniqueID } from "@tiptap/extension-unique-id";
import { TableKit } from "@tiptap/extension-table";
import TaskList from "@tiptap/extension-task-list";
import TaskItem from "@tiptap/extension-task-item";
import { getProjectStrings } from "./i18n";

export const DocumentAttachment = Node.create({
  name: "documentAttachment",
  group: "block",
  atom: true,
  addAttributes() {
    return { href: { default: null }, name: { default: getProjectStrings().documentEditor.attachmentLabel }, size: { default: 0 } };
  },
  parseHTML() { return [{ tag: "div[data-document-attachment]" }]; },
  renderHTML({ node }) {
    return ["div", { "data-document-attachment": "" }, ["a", { href: node.attrs.href, download: node.attrs.name }, getProjectStrings().documentEditor.attachmentTitle(String(node.attrs.name ?? ""))]];
  },
  renderMarkdown(node) {
    const attrs = node.attrs ?? {};
    const s = getProjectStrings().documentEditor;
    return `[${s.attachmentTitle(String(attrs.name ?? s.attachmentLabel)).replace(/[\[\]]/g, "")}](${attrs.href ?? ""})`;
  },
});

export function documentExtensions(updateDocument = true) {
  const s = getProjectStrings().documentEditor;
  return [
    StarterKit.configure({ undoRedo: false, heading: { levels: [1, 2, 3] }, link: { openOnClick: false } }),
    Markdown,
    Placeholder.configure({ placeholder: s.placeholder }),
    TableKit,
    TaskList,
    TaskItem.configure({ nested: true, a11y: { checkboxLabel: node => s.taskItemAria(node.textContent) } }),
    Image.configure({ allowBase64: false }),
    UniqueID.configure({ types: ["paragraph", "heading", "listItem", "taskItem"], updateDocument }),
    DocumentAttachment,
  ];
}

