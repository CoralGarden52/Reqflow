# ReqFlow · R&D Requirements and Project Collaboration Assistant

English | [简体中文](README.md)

ReqFlow helps development teams turn group discussions, project documents, and code context into actionable requirements, dependencies, risks, and tasks. Human approval determines what becomes official project state.

Teams can work in ReqFlow group chats or Feishu. Agents summarize discussions, track project context, and maintain reusable knowledge. Each project conversation has its own context and Wiki so later work can build on established facts.

## Typical Workflow

1. **Create a collaboration space**: Create a ReqFlow group, join by group number, or invite members by username. You can also use the bot in a Feishu group.
2. **Provide project context**: Upload documents and optionally bind a local project directory so agents can inspect existing documentation and code.
3. **Request a summary**: After members discuss their needs, send `@ReqFlow` with a request or use `/reqflow` to start project analysis.
4. **Generate proposed changes**: Analyze requirements, run dependency and risk analysis in parallel, and combine the results into necessary proposals.
5. **Review and follow up**: Members leave comments; an Owner or Manager approves or rejects individual items. Approved changes enter official project state.
6. **Build project memory**: Preserve useful facts as Wiki notes and recall them in later questions and analysis.

## Core Capabilities

### Group Chat and Feishu

- ReqFlow group chats use signed-in identities. Each group has its own group number that registered users can use to join.
- Search by a complete username or user ID to invite a member, without browsing the entire user directory.
- Chat messages update in real time. Requests appear immediately with an analysis status indicator.
- The Feishu bot receives messages and analysis requests and sends results back to the corresponding Feishu conversation.

**Feishu groups and ReqFlow groups are independent channels. They do not mirror messages or automatically share chat context.** Both reuse the project analysis and governance engine while keeping their conversations and directory bindings separate.

### Requirements and Item-Level Approval

Native agents and subagents follow a server-controlled workflow:

```text
Discussion and project materials
              ↓
     Requirements analysis
              ↓
Dependency analysis ∥ Risk analysis
              ↓
      Combined proposal
              ↓
Human approval → Official project state
```

Each role returns isolated results for the coordinating agent to merge. Proposals focus on important changes, combine overlapping items, and limit the review workload.

Each pending item supports comments and an individual approval decision, allowing partial approval. Requirements, decisions, tasks, dependencies, and risks retain versions and change history. Sources and internal identifiers remain available in backend records while collaboration pages present readable content.

### Project Views

ReqFlow group workspaces include board, table, timeline, and calendar views, dashboards and member activity, documents, notes, and project templates. Teams can review progress and organize work alongside their discussions.

### Documents and LLM Wiki

Upload TXT, Markdown, CSV, and JSON files, or install the optional Docling dependencies to parse PDF, Word, Excel, and PowerPoint documents. The first PDF conversion may download layout and OCR models.

The Wiki incrementally organizes concrete facts from source materials and project memory. It updates existing notes first and creates new pages only when useful. Its purpose is to preserve knowledge, rather than perform approval reviews or turn missing information into abstract reports.

```text
Project Wiki/
├── purpose.md           # Knowledge goals and scope
├── schema.md            # Note organization rules
├── raw/                 # Original materials and assets
├── wiki/
│   ├── index.md         # Knowledge index
│   ├── overview.md      # Project knowledge overview
│   ├── log.md           # Update log
│   ├── entities/        # People, organizations, and products
│   ├── concepts/        # Concepts and technologies
│   ├── sources/         # Source summaries
│   └── synthesis/       # Useful cross-source notes
└── .llm-wiki/           # Knowledge maintenance metadata
```

Markdown notes, metadata, and `[[wikilink]]` connections form a knowledge graph. Ingest, Query, and Lint handle updates, retrieval, and link checks. Sources and revision history support internal traceability.

### Native Context, Memory, and Code Tools

- Native memory extraction, context compression, and context-window continuation preserve useful context and recall relevant project memory in later sessions.
- Agents use tools such as Glob, Grep, and Read to inspect project materials and source code.
- Owners and Managers can bind local directories to ReqFlow or Feishu conversations. Feishu supports directory binding and read-only code analysis; ReqFlow group chats also provide an explicit project-editing mode for code changes.
- Execution uses platform-specific sandbox mechanisms: Windows ACLs and restricted tokens, Linux namespaces and seccomp, and macOS Seatbelt. See the [sandbox design](docs/SANDBOX_DESIGN.zh-CN.md) for scope and details.

**Approving a proposal updates official project state. Code changes require a separate project execution flow.** Project memory does not replace human approval.

### Durability and Cross-Project Collaboration

The Inbox records analysis requests, approval events, and subtask results before processing. The persistent Outbox stores replies and reminders before delivery and retries, reducing lost work and notifications after interruptions.

Cross-project communication reuses native session messaging to exchange progress within mutually authorized scopes and surface dependencies or blockers. It does not automatically share complete group conversations.

## Install from Source and Start

Python 3.10+ is required. Building the web interface also requires Node.js and npm. Run these commands from the repository root.

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gateway,documents]"
cd web
npm ci
npm run build
cd ..
.\.venv\Scripts\python.exe -m reqflow.gateway.main --host 127.0.0.1 --port 8881
```

### macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[gateway,documents]"
cd web
npm ci
npm run build
cd ..
.venv/bin/python -m reqflow.gateway.main --host 127.0.0.1 --port 8881
```

Open `http://127.0.0.1:8881/projects`. On first startup, the service creates the `default` account and prints a randomly generated initial password to the terminal. Sign in to configure a model and your collaboration projects.

### Model Configuration

Set your model provider's API key in the repository-root `.env` file, for example `DEEPSEEK_API_KEY`, and select the matching provider and model in web settings. Model connections can also be configured through `REQFLOW_MODEL_PROVIDER`, `REQFLOW_MODEL_NAME`, `REQFLOW_BASE_URL`, and `REQFLOW_API_KEY`.

Model API keys authenticate requests to the model service. Feishu App ID and App Secret authenticate the messaging channel and are configured separately. Keep real credentials out of version control.

## Connect Feishu

1. Create an enterprise custom app in the Feishu developer console and enable its bot capability.
2. Set `FEISHU_APP_ID` and `FEISHU_APP_SECRET` in `.env`.
3. Select the long-connection event delivery mode and subscribe to `im.message.receive_v1` under Events and Callbacks.
4. Configure message permissions for the intended direct-message, group, or group-mention scenarios. Publish the app version and add the bot to the target group.
5. Start the Gateway with the Feishu channel enabled, send messages in the group, and mention `@ReqFlow` to request analysis.

Windows example:

```powershell
.\.venv\Scripts\python.exe -m reqflow.gateway.main --host 127.0.0.1 --port 8881 --channels feishu
```

On macOS / Linux, use `.venv/bin/python` with the same module and arguments. Long-connection mode does not require a public webhook URL. See the [Feishu setup guide](docs/FEISHU_END_TO_END.zh-CN.md) for permissions and troubleshooting.

## Data and Deployment

The Gateway runs on your machine. Its default data directory is `~/.reqflow`; the actual location follows your runtime configuration. Include project state, approval records, conversation memory, and documents in deployment backups.

Model requests go to the configured model service, and Feishu messages use the Feishu channel. Confirm the permitted scope for project files before binding a local directory.

## Documentation

The following detailed guides are currently in Chinese:

- [Native group chat](docs/NATIVE_GROUP_CHAT.zh-CN.md)
- [Feishu setup and troubleshooting](docs/FEISHU_END_TO_END.zh-CN.md)
- [LLM Wiki](docs/PROJECT_LLM_WIKI.zh-CN.md)
- [Project directories and Wiki](docs/PROJECT_WORKSPACE_AND_WIKI.zh-CN.md)
- [Native context and project memory](docs/PROJECT_NATIVE_CONTEXT.zh-CN.md)
- [Cross-project communication and durability](docs/PROJECT_COMMUNICATION_AND_DURABILITY.zh-CN.md)
- [Single-host workers and performance measurements](docs/SINGLE_HOST_WORKERS_PERFORMANCE.zh-CN.md)
- [Sandbox design](docs/SANDBOX_DESIGN.zh-CN.md)
- [Product and technical design](docs/REQFLOW_PRD_AND_TECHNICAL_DESIGN.zh-CN.md)

## Contributing and License

Contributions to requirements analysis, project collaboration, channel integrations, and knowledge management are welcome. See the [contribution guide](CONTRIBUTING.md) for development guidance.

Licensed under the [Apache License 2.0](LICENSE). Citation metadata is available in [CITATION.cff](CITATION.cff). Thanks to open-source projects including [phidata](https://github.com/phidatahq/phidata) and the [OpenAI Agents SDK](https://github.com/openai/openai-agents-python) for their reference implementations.
