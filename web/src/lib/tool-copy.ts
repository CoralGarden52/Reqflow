interface ToolCopy { name: string; description: string; tool_group?: string }

const TOOLS: Record<string, [string, string]> = {
  analyze_image: ["分析图片", "查看图片并回答相关问题。"],
  apply_patch: ["应用补丁", "使用补丁修改一个或多个文本文件。"],
  execute: ["执行命令", "运行终端命令，返回标准输出和错误信息。"],
  fetch_url: ["读取网页", "读取网页内容并转换为文本。"],
  glob: ["查找文件", "按文件名或路径模式查找文件。"],
  grep: ["搜索文件内容", "使用正则表达式搜索项目文件。"],
  read_file: ["读取文件", "读取文件内容。"],
  write_file: ["写入文件", "创建文件或更新文件内容。"],
  task: ["派发子任务", "将独立任务交给子代理处理。"],
  web_search: ["搜索网络", "检索网络信息并返回搜索结果。"],
  write_todos: ["更新任务清单", "维护当前工作的待办事项及进度。"],
  read_skill: ["读取技能", "加载技能说明以执行相关任务。"],
};

const GROUPS: Record<string, string> = {
  builtin_vision_tool: "图片工具", builtin_file_tool: "文件工具",
  builtin_execute_tool: "终端工具", builtin_fetch_url_tool: "网页工具",
  builtin_task_tool: "子代理工具", builtin_web_search_tool: "网络搜索",
  builtin_todo_tool: "任务清单", builtin_skill_tool: "技能工具",
};

export function toolCopy(tool: ToolCopy, lang: "en" | "zh"): ToolCopy {
  const copy = lang === "zh" ? TOOLS[tool.name] : undefined;
  return {
    name: copy ? copy[0] : tool.name,
    description: copy ? copy[1] : tool.description,
    tool_group: lang === "zh" && tool.tool_group ? GROUPS[tool.tool_group] || tool.tool_group : tool.tool_group,
  };
}
