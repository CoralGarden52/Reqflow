import { ProjectMarkdown } from "./ProjectMarkdown";
import { projectText } from "../lib/project-display.mjs";
import { toolCopy } from "../lib/tool-copy";
import { type ProjectExecution } from "./api";

interface ExecutionsProps { executions: ProjectExecution[] }
const states: Record<string, string> = { queued: "等待执行", running: "正在修改", succeeded: "已完成", failed: "执行失败" };

export function ProjectExecutions({ executions }: ExecutionsProps) {
  return <div className="project-executions">
    {!executions.length && <div className="project-empty">绑定项目目录后，在群聊选择「修改项目」发起执行。</div>}
    {executions.map(execution => <article className="project-card" key={execution.execution_id}>
      <header><span className={`project-badge status-${execution.status}`}>{states[execution.status]}</span><time>{new Date(execution.created_at * 1000).toLocaleString("zh-CN")}</time></header>
      <p className="project-message-text">{execution.request}</p><p className="workspace-path">{execution.workspace_path}</p>
      {execution.result && <ProjectMarkdown text={execution.result} />}
      {execution.error && <p className="project-error" role="alert">{projectText(execution.error)}</p>}
      {!!execution.tools.length && <details><summary>工具执行记录 · {execution.tools.length}</summary>
        <ol className="execution-tools">{execution.tools.map((tool, index) => <li key={index}>
          <strong>{tool.tool_name ? toolCopy({ name: tool.tool_name, description: "" }, "zh").name : "子代理"}</strong>
          <span>{tool.type === "tool.started" ? "开始" : tool.type === "tool.completed" ? tool.ok ? "完成" : "失败" : "运行中"}</span>
          {tool.preview && <code>{tool.preview}</code>}{tool.error && <p className="project-error">{tool.error}</p>}
        </li>)}</ol>
      </details>}
    </article>)}
  </div>;
}
