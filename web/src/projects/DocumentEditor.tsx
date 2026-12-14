import { forwardRef, useCallback, useImperativeHandle, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { Editor as TiptapEditor } from "@tiptap/core";
import { EditorContent, useEditor, useEditorState } from "@tiptap/react";
import Collaboration from "@tiptap/extension-collaboration";
import CollaborationCaret from "@tiptap/extension-collaboration-caret";
import { absolutePositionToRelativePosition, relativePositionToAbsolutePosition, ySyncPluginKey } from "@tiptap/y-tiptap";
import { WebsocketProvider } from "y-websocket";
import * as Y from "yjs";
import { uploadDocumentAttachment } from "./document-api";
import { documentExtensions } from "./document-extensions";
import { useProjectStrings } from "./i18n";

export interface RelativeAnchor { anchor_from: string; anchor_to: string }
export interface DocumentEditorHandle {
  hasAnchor: (anchor: RelativeAnchor, quote?: string) => boolean;
  locateAnchor: (anchor: RelativeAnchor, quote?: string) => boolean;
  applySuggestion: (anchor: RelativeAnchor, quote: string, replacement: string) => boolean;
  replaceDocument: (markdown: string) => void;
  getMarkdown: () => string;
}

type SlashCommandId = "heading1" | "heading2" | "bulletList" | "taskList" | "blockquote" | "codeBlock" | "table" | "image" | "attachment";
interface SlashOption { id: SlashCommandId; label: string }
interface SlashMenu { from: number; to: number; query: string }
interface Props {
  id: string; pageId: string; ydoc: Y.Doc; provider: WebsocketProvider; user: { name: string; color: string };
  editable: boolean; canComment: boolean; canSuggest: boolean;
  onChange: (content: string) => void;
  onQuote: (quote: string, anchor: RelativeAnchor) => void;
  onSuggest: (quote: string, anchor: RelativeAnchor) => void;
}

export default forwardRef<DocumentEditorHandle, Props>(function DocumentEditor({
  id, pageId, ydoc, provider, user, editable, canComment, canSuggest, onChange, onQuote, onSuggest,
}, ref) {
  const s = useProjectStrings();
  const de = s.documentEditor;
  const slashOptions: SlashOption[] = [
    { id: "heading1", label: de.slashLabels.heading1 },
    { id: "heading2", label: de.slashLabels.heading2 },
    { id: "bulletList", label: de.slashLabels.bulletList },
    { id: "taskList", label: de.slashLabels.taskList },
    { id: "blockquote", label: de.slashLabels.blockquote },
    { id: "codeBlock", label: de.slashLabels.codeBlock },
    { id: "table", label: de.slashLabels.table },
    { id: "image", label: de.slashLabels.image },
    { id: "attachment", label: de.slashLabels.attachment },
  ];
  const slashOptionsRef = useRef(slashOptions);
  slashOptionsRef.current = slashOptions;
  const [linking, setLinking] = useState(false);
  const [link, setLink] = useState("");
  const [slash, setSlash] = useState<SlashMenu | null>(null);
  const [slashIndex, setSlashIndex] = useState(0);
  const [uploadError, setUploadError] = useState("");
  const imageInput = useRef<HTMLInputElement>(null);
  const attachmentInput = useRef<HTMLInputElement>(null);
  const slashRef = useRef<SlashMenu | null>(null);
  const slashIndexRef = useRef(0);
  const editorRef = useRef<TiptapEditor | null>(null);
  slashRef.current = slash;
  slashIndexRef.current = slashIndex;

  const resolveAnchor = useCallback((anchor: RelativeAnchor, quote?: string) => {
    const current = editorRef.current;
    if (!current) return null;
    const sync = ySyncPluginKey.getState(current.state);
    if (!sync) return null;
    let from: number | null;
    let to: number | null;
    try {
      const fragment = ydoc.getXmlFragment("default");
      from = relativePositionToAbsolutePosition(ydoc, fragment, Y.decodeRelativePosition(decode(anchor.anchor_from)), sync.binding.mapping);
      to = relativePositionToAbsolutePosition(ydoc, fragment, Y.decodeRelativePosition(decode(anchor.anchor_to)), sync.binding.mapping);
    } catch { return null; }
    if (from === null || to === null || from >= to || to > current.state.doc.content.size) return null;
    if (quote && quote.length !== 500 && quote.length !== 2000 && current.state.doc.textBetween(from, to, " ").trim() !== quote.trim()) return null;
    return { from, to };
  }, [ydoc]);
  const locate = useCallback((anchor: RelativeAnchor, quote?: string) => {
    const current = editorRef.current;
    const range = resolveAnchor(anchor, quote);
    if (!current || !range) return false;
    const { from, to } = range;
    current.chain().focus().setTextSelection({ from, to }).scrollIntoView().run();
    return true;
  }, [resolveAnchor]);

  const editor = useEditor({
    extensions: [
      ...documentExtensions(editable),
      Collaboration.configure({ document: ydoc, field: "default" }),
      CollaborationCaret.configure({ provider, user }),
    ],
    editable,
    immediatelyRender: false,
    editorProps: {
      attributes: { class: "document-prose", role: "textbox", "aria-label": de.bodyAria, "aria-multiline": "true", spellcheck: "false" },
      handleKeyDown: (_view, event) => {
        const current = slashRef.current;
        if (!current) return false;
        const choices = slashChoices(slashOptionsRef.current, current.query);
        if (event.key === "ArrowDown") { setSlashIndex(value => (value + 1) % Math.max(choices.length, 1)); return true; }
        if (event.key === "ArrowUp") { setSlashIndex(value => (value + choices.length - 1) % Math.max(choices.length, 1)); return true; }
        if (event.key === "Escape") { setSlash(null); return true; }
        if (event.key === "Enter" && choices.length) { chooseSlash(choices[slashIndexRef.current].id); return true; }
        return false;
      },
    },
    onUpdate: ({ editor: current }) => {
      onChange(current.getMarkdown());
      const before = current.state.selection.$from.parent.textBetween(0, current.state.selection.$from.parentOffset);
      const match = before.match(/(?:^|\s)\/([^\s/]*)$/u);
      if (match) {
        const query = match[1];
        setSlash({ from: current.state.selection.from - query.length - 1, to: current.state.selection.from, query });
      } else setSlash(null);
    },
  });
  editorRef.current = editor;

  useImperativeHandle(ref, () => ({
    hasAnchor: (anchor, quote) => resolveAnchor(anchor, quote) !== null,
    locateAnchor: locate,
    getMarkdown: () => editor?.getMarkdown() ?? "",
    applySuggestion: (anchor, quote, replacement) => {
      if (!locate(anchor, quote) || !editor) return false;
      return editor.chain().focus().insertContent(replacement).run();
    },
    replaceDocument: markdown => { editor?.commands.setContent(markdown, { contentType: "markdown" }); },
  }), [editor, locate, resolveAnchor]);

  const state = useEditorState({ editor, selector: ({ editor: current }) => selectEditorState(current) });

  const currentEditor = editor as TiptapEditor;
  if (!editor || !state) return <div className="document-editor-loading" role="status">{de.loadingBody}</div>;
  const choices = slash ? slashChoices(slashOptions, slash.query) : [];
  const commands = [
    { label: de.bold, active: state.bold, run: () => currentEditor.chain().focus().toggleBold().run() },
    { label: de.italic, active: state.italic, run: () => currentEditor.chain().focus().toggleItalic().run() },
    { label: de.strike, active: state.strike, run: () => currentEditor.chain().focus().toggleStrike().run() },
    { label: de.slashLabels.bulletList, active: state.bulletList, run: () => currentEditor.chain().focus().toggleBulletList().run() },
    { label: de.orderedList, active: state.orderedList, run: () => currentEditor.chain().focus().toggleOrderedList().run() },
    { label: de.todo, active: state.taskList, run: () => currentEditor.chain().focus().toggleTaskList().run() },
    { label: de.slashLabels.blockquote, active: state.blockquote, run: () => currentEditor.chain().focus().toggleBlockquote().run() },
    { label: de.slashLabels.codeBlock, active: state.codeBlock, run: () => currentEditor.chain().focus().toggleCodeBlock().run() },
  ];

  function chooseSlash(choice: SlashCommandId) {
    const current = slashRef.current;
    if (!current) return;
    currentEditor.chain().focus().deleteRange({ from: current.from, to: current.to }).run();
    if (choice === "heading1") currentEditor.chain().focus().toggleHeading({ level: 1 }).run();
    else if (choice === "heading2") currentEditor.chain().focus().toggleHeading({ level: 2 }).run();
    else if (choice === "bulletList") currentEditor.chain().focus().toggleBulletList().run();
    else if (choice === "taskList") currentEditor.chain().focus().toggleTaskList().run();
    else if (choice === "blockquote") currentEditor.chain().focus().toggleBlockquote().run();
    else if (choice === "codeBlock") currentEditor.chain().focus().toggleCodeBlock().run();
    else if (choice === "table") currentEditor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run();
    else if (choice === "image") imageInput.current?.click();
    else if (choice === "attachment") attachmentInput.current?.click();
    setSlash(null);
  }

  function relativeAnchor() {
    const sync = ySyncPluginKey.getState(currentEditor.state);
    if (!sync || currentEditor.state.selection.empty) return null;
    const { from, to } = currentEditor.state.selection;
    const fragment = ydoc.getXmlFragment("default");
    const anchorFrom = absolutePositionToRelativePosition(from, fragment, sync.binding.mapping);
    const anchorTo = absolutePositionToRelativePosition(to, fragment, sync.binding.mapping);
    return { anchor_from: encode(Y.encodeRelativePosition(anchorFrom)), anchor_to: encode(Y.encodeRelativePosition(anchorTo)) };
  }

  async function insertFile(file: File) {
    try {
      setUploadError("");
      const attachment = await uploadDocumentAttachment(id, pageId, file);
      const base = `/api/projects/${encodeURIComponent(id)}/document-pages/${encodeURIComponent(pageId)}/attachments/${encodeURIComponent(attachment.attachment_id)}`;
      if (file.type.startsWith("image/")) currentEditor.chain().focus().setImage({ src: `${base}/preview`, alt: file.name }).run();
      else currentEditor.chain().focus().insertContent({ type: "documentAttachment", attrs: { href: base, name: file.name, size: file.size } }).run();
    } catch (reason) {
      setUploadError(reason instanceof Error ? reason.message : de.uploadAttachmentFailed);
    } finally {
      if (imageInput.current) imageInput.current.value = "";
      if (attachmentInput.current) attachmentInput.current.value = "";
    }
  }

  return <div className="document-editor">
    {(editable || canComment || canSuggest) && <div className="document-formatbar" role="toolbar" aria-label={de.toolbarAria}>
      {editable && <>
      <select aria-label={de.headingAria} value={state.heading} onChange={event => {
        const level = Number(event.target.value);
        if (!level) currentEditor.chain().focus().setParagraph().run();
        else currentEditor.chain().focus().toggleHeading({ level: level as 1 | 2 | 3 }).run();
      }}><option value="0">{de.paragraph}</option><option value="1">{de.heading1}</option><option value="2">{de.heading2}</option><option value="3">{de.heading3}</option></select>
      {commands.map(command => <button type="button" key={command.label} aria-label={command.label} aria-pressed={command.active} onClick={command.run}>{command.label}</button>)}
      <button type="button" aria-pressed={linking} onClick={() => { setLinking(!linking); setLink(currentEditor.getAttributes("link").href ?? ""); }}>{de.linkBtn}</button>
      <button type="button" onClick={() => currentEditor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}>{de.tableBtn}</button>
      <button type="button" onClick={() => imageInput.current?.click()}>{de.imageBtn}</button>
      <button type="button" onClick={() => attachmentInput.current?.click()}>{de.attachmentBtn}</button>
      </>}
      {canComment && <button type="button" disabled={!state.selected} onClick={() => {
        const anchor = relativeAnchor();
        if (anchor) onQuote(currentEditor.state.doc.textBetween(currentEditor.state.selection.from, currentEditor.state.selection.to, " ").slice(0, 500), anchor);
      }}>{de.commentSelectionBtn}</button>}
      {canSuggest && <button type="button" disabled={!state.selected} onClick={() => {
        const anchor = relativeAnchor();
        if (anchor) onSuggest(currentEditor.state.doc.textBetween(currentEditor.state.selection.from, currentEditor.state.selection.to, " ").slice(0, 2000), anchor);
      }}>{de.suggestReplaceBtn}</button>}
      {editable && <>
      <button type="button" disabled={!state.canUndo} onClick={() => currentEditor.chain().focus().undo().run()}>{de.undo}</button>
      <button type="button" disabled={!state.canRedo} onClick={() => currentEditor.chain().focus().redo().run()}>{de.redo}</button>
      {state.table && <><button type="button" onClick={() => currentEditor.chain().focus().addRowAfter().run()}>{de.addRow}</button>
        <button type="button" onClick={() => currentEditor.chain().focus().addColumnAfter().run()}>{de.addCol}</button>
        <button type="button" onClick={() => currentEditor.chain().focus().deleteTable().run()}>{de.deleteTable}</button></>}
      </>}
    </div>}
    {linking && <form className="document-link-form" onSubmit={event => { event.preventDefault();
      if (link.trim()) currentEditor.chain().focus().extendMarkRange("link").setLink({ href: link.trim() }).run();
      else currentEditor.chain().focus().extendMarkRange("link").unsetLink().run();
      setLinking(false);
    }}><label>{de.linkUrlLabel}<input type="text" aria-label={de.linkUrlPlaceholder} placeholder="https://example.com" pattern="(https?://|mailto:).+" value={link} onChange={event => setLink(event.target.value)} autoFocus /></label><button className="btn" type="submit">{s.common.apply}</button><button className="btn" type="button" onClick={() => setLinking(false)}>{s.common.cancel}</button></form>}
    {slash && <div className="document-slash-menu" role="listbox" aria-label={de.slashMenuAria}>{choices.map((choice, index) => <button type="button" role="option" aria-selected={index === slashIndex} key={choice.id} onMouseDown={event => event.preventDefault()} onClick={() => chooseSlash(choice.id)}>{choice.label}</button>)}</div>}
    <input ref={imageInput} type="file" accept="image/jpeg,image/png,image/gif,image/webp" aria-label={de.selectImageAria} hidden onChange={event => { const file = event.target.files?.[0]; if (file) void insertFile(file); }} />
    <input ref={attachmentInput} type="file" aria-label={de.selectAttachmentAria} hidden onChange={event => { const file = event.target.files?.[0]; if (file) void insertFile(file); }} />
    {uploadError && <p className="project-error" role="alert">{uploadError}</p>}
    <div className="document-writing-area"><EditorContent editor={currentEditor} />
      {state.headings.length > 0 && <nav className="document-outline" aria-label={de.outlineAria}><h3>{de.outlineTitle}</h3>{state.headings.map(heading => <button type="button" key={heading.pos} data-level={heading.level}
        onClick={() => { currentEditor.chain().setTextSelection(heading.pos + 1).scrollIntoView().run(); }}>{heading.title || de.untitledHeading}</button>)}</nav>}
    </div>
    <footer className="document-editor-footer"><span>{de.wordCount(state.words)}</span><span>{de.slashHint}</span><span className="document-presence">{Array.from(provider.awareness.getStates().values()).map((state, index) => {
      const member = state.user as { name?: string; color?: string } | undefined;
      return member?.name ? <span key={index} style={{ "--presence-color": member.color } as CSSProperties} title={member.name}>{member.name.slice(0, 1)}</span> : null;
    })}</span>
      <button type="button" className="document-text-button" disabled={!state.selected || !canComment} onMouseDown={event => event.preventDefault()} onClick={() => {
        const anchor = relativeAnchor();
        if (anchor) onQuote(currentEditor.state.doc.textBetween(currentEditor.state.selection.from, currentEditor.state.selection.to, " ").slice(0, 500), anchor);
      }}>{de.commentSelectionQuoteBtn}</button></footer>
  </div>;
});

function slashChoices(options: SlashOption[], query: string) {
  return options.filter(option => option.label.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
}

function encode(value: Uint8Array) {
  let binary = "";
  for (let offset = 0; offset < value.length; offset += 0x8000) binary += String.fromCharCode(...value.subarray(offset, offset + 0x8000));
  return btoa(binary);
}

function decode(value: string) { return Uint8Array.from(atob(value), char => char.charCodeAt(0)); }

function selectEditorState(current: TiptapEditor | null) {
  if (!current) return null;
  const headings: { title: string; pos: number; level: number }[] = [];
  current.state.doc.descendants((node, pos) => {
    if (node.type.name === "heading") headings.push({ title: node.textContent, pos, level: node.attrs.level });
  });
  return {
    bold: current.isActive("bold"), italic: current.isActive("italic"), strike: current.isActive("strike"),
    bulletList: current.isActive("bulletList"), orderedList: current.isActive("orderedList"), taskList: current.isActive("taskList"),
    blockquote: current.isActive("blockquote"), codeBlock: current.isActive("codeBlock"), table: current.isActive("table"),
    heading: current.isActive("heading") ? String(current.getAttributes("heading").level) : "0",
    canUndo: current.can().undo(), canRedo: current.can().redo(), selected: !current.state.selection.empty,
    words: current.state.doc.textContent.length, headings,
  };
}
