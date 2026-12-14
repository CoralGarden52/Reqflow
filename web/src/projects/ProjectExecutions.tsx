import { ProjectMarkdown } from "./ProjectMarkdown";
import { projectText } from "../lib/project-display.mjs";
import { toolCopy } from "../lib/tool-copy";
import { type ProjectExecution } from "./api";
import { formatProjectTime, useProjectStrings } from "./i18n";

interface ExecutionsProps { executions: ProjectExecution[] }

export function ProjectExecutions({ executions }: ExecutionsProps) {
  const s = useProjectStrings();
  return <div className="project-executions">
    {!executions.length && <div className="project-empty">{s.executions.empty}</div>}
    {executions.map(execution => <article className="project-card" key={execution.execution_id}>
      <header><span className={`project-badge status-${execution.status}`}>{s.executions.states[execution.status] ?? execution.status}</span><time>{formatProjectTime(execution.created_at, s.lang)}</time></header>
      <p className="project-message-text">{execution.request}</p><p className="workspace-path">{execution.workspace_path}</p>
      {execution.result && <ProjectMarkdown text={execution.result} />}
      {execution.error && <p className={execution.status === "awaiting_repair" ? undefined : "project-error"}
        role={execution.status === "awaiting_repair" ? "status" : "alert"}>{projectText(execution.error)}</p>}
      {!!execution.tools.length && <details><summary>{s.executions.toolsLogPrefix(execution.tools.length)}</summary>
        <ol className="execution-tools">{execution.tools.map((tool, index) => <li key={index}>
          <strong>{tool.tool_name ? toolCopy({ name: tool.tool_name, description: "" }, s.lang).name : s.executions.subagentBadge}</strong>
          <span>{tool.type === "tool.started" ? s.executions.startedPrefix.trim() : tool.type === "tool.completed" ? tool.ok ? s.executions.completedPrefix.trim() : s.executions.failedPrefix.trim() : s.executions.runningLabel}</span>
          {tool.preview && <code>{tool.preview}</code>}{tool.error && <p className="project-error">{tool.error}</p>}
        </li>)}</ol>
      </details>}
    </article>)}
  </div>;
}
