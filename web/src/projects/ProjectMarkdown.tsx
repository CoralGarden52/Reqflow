import { ChatMarkdown } from "../components/ChatMarkdown";
import { projectText } from "../lib/project-display.mjs";

export function ProjectMarkdown({ text }: { text: string }) {
  return <ChatMarkdown text={projectText(text)} />;
}
