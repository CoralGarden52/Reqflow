# 三平台命令沙箱

实现日期：2026-11-25。Windows 使用 **ACL + 受限 Token**，没有使用 AppContainer。设计参考本地 `D:\github\codex` 的平台边界，在 Reqflow 的现有执行工具中接线。

## 模式与配置

沙箱模式和工具审批是两个独立设置：`permission_mode` 决定是否询问用户，`sandbox` 决定执行时的 OS 边界。`allow-all` 不会关闭明确启用的 OS 沙箱。

| sandbox | 文件写入策略 |
| --- | --- |
| `read-only` | 项目只读，只给每次运行的私有 scratch 写权限 |
| `workspace-write` | 会话工作目录、明确配置的写根和私有 scratch 可写；Git 元数据只读 |
| `danger-full-access` | 关闭 OS 沙箱，工具审批仍按其自身模式处理 |
| `off` | 保留旧配置兼容，是目前默认值，等同关闭 OS 沙箱 |

CLI：

```sh
reqflow --sandbox workspace-write
reqflow --sandbox read-only
```

CLI 和 Gateway 共用 `config.yaml` 的设置；修改后在新建 Agent 时生效，正在进行的会话不会中途重建系统上下文。

```yaml
settings:
  sandbox: workspace-write
  sandbox_network_access: false
```

SDK：

```python
from reqflow.agent.deep import DeepAgent

agent = DeepAgent(
    work_dir="/absolute/path/to/project",
    sandbox="workspace-write",
    sandbox_network_access=False,
    permission_mode="auto",
)
```

Windows 的 `work_dir` 使用本机绝对路径，例如 `D:/github/Reqflow`。普通 Windows 用户可能没有 WFP 过滤权限：此时默认禁网的命令会在执行前被拒绝。若业务明确允许联网，可将 `sandbox_network_access` 配置为 `true`；这保留文件沙箱并允许网络。需要禁网时应由具备 WFP 权限的部署进程提供该能力，不能静默降级。

高级 SDK 可传 `SandboxConfig(os_sandbox=True, filesystem_mode="read-only")`；不与非 `off` 的 `sandbox` 简写同时使用。`enabled` 控制旧的应用层命令检查，与 `os_sandbox` 分开。

## 共同执行链路

1. `DeepAgent` 将模式传给内置文件工具与执行工具。
2. `resolve_policy_paths` 解析真实路径，只授权明确的写根，不隐式授权其他 Git worktree、全局包缓存或整个临时目录。
3. 前台与后台命令都通过独立可信 helper；执行环境只保留运行必需变量，不继承飞书 Secret、模型 Key 和任意自定义凭据。
4. 每次运行分配私有 scratch，并将 `TEMP` / `TMP` / `TMPDIR` 指向它。
5. 后端初始化失败时返回错误（helper 为 125），不会重试为宿主上的普通命令。

文件工具也校验真实路径和路径组件，避免同名前缀兄弟目录绕过；每次调用的 `work_dir` 不能扩大已授权根。只读模式拒绝写工具。Git 元数据与沙箱运行时代码受保护。

`execute(escalate=True)` 是明确请求离开沙箱。审批模式 `ask` / `auto` 下必须经过用户审批；`allow-all` 表示调用方已自行选择无限制审批策略。不能将允许升级等同于强制隔离。

## Windows：ACL 与受限 Token

实现文件：`reqflow/tools/sandbox_windows.py`、`sandbox_windows_network.py`。使用 Python 标准库 `ctypes` 调用原生 API，不安装额外 Windows Python 扩展。

- 可信外层 helper 持有 kill-on-close 的 Job Object。
- `CreateProcessWithLogonW(LOGON_NETCREDENTIALS_ONLY)` 创建可信 broker 与独立 logon SID，不创建本地账户、不使用用户真实网络密码。
- broker 从自己的 primary token 调用 `CreateRestrictedToken`，使用 `DISABLE_MAX_PRIVILEGE | LUA_TOKEN | WRITE_RESTRICTED`。
- 每次随机 capability SID；只对写根和私有 scratch 增加必要 ACL。项目只读时只添加读取/执行权限。
- 对已有敏感路径使用独立 logon SID 的拒绝 ACL，并保护其父目录的删除/重命名，避免只给 restricting SID 加 deny-read 而实际读取仍获准。
- 命令运行在私有 desktop；仅继承标准流句柄；进程在暂停状态进入 Job 后才恢复运行，子进程继承限制。
- 外层按运行日志撤销本次 SID 的 ACE，不覆盖其他并发运行的权限。日志记录 PID 和进程创建时间，下次启动恢复异常退出遗留的 ACL。
- 禁网使用 WFP 动态 session，按该运行的 logon/capability SID 匹配 IPv4/IPv6 出站和入站。结束时先杀进程树，再释放过滤器；权限不足时拒绝执行。

### Windows 的实际边界

这是参考 Codex legacy restricted-token 后端的实现。为支持 CRT 和设备初始化，restricting SID 中包含 Everyone；**宿主上本来就授予 Everyone 写权限的共享目录仍可能可写**。可通过 `SandboxPolicy.read_only_paths` 显式加入已知共享目录的拒写 ACL；面向不可信代码部署时还应使用专用用户/受控主机或虚拟机隔离。不能将此模式描述为绝对的全盘写入白名单或多租户隔离。

Windows 需要本地 ACL 文件系统和可用的 Secondary Logon 服务，当前实现拒绝 UNC 路径。工作区内已有 ACL 若不允许宿主更改，将导致初始化失败。恢复日志位于系统临时目录的 `reqflow-sandbox-state`；不要手工删除仍在运行的日志，否则会丢失异常恢复依据。

## Linux：namespaces + seccomp

需要 `bubblewrap`（`bwrap`）、`libseccomp` 和允许创建 user namespace 的内核/宿主策略。

- 文件系统 `/` 只读绑定，仅明确写根和 scratch 重新绑定可写。
- 独立 user / pid / ipc / uts namespace，丢弃 capabilities，启用 `no_new_privs`，使用 new-session 与 die-with-parent。
- 禁网时增加 network namespace，包含 loopback。
- 通过 libseccomp 生成 BPF，拒绝 mount、namespace 切换、ptrace、跨进程内存访问、内核模块、BPF、io_uring 等调用；阻止带 namespace 标志的 clone，clone3 返回 ENOSYS 以允许运行库回退。
- 对已有敏感目录做临时空挂载，对敏感文件绑定 `/dev/null`。只暴露遮蔽后的视图，不修改宿主文件。

不自动修改生产主机的 AppArmor / userns / seccomp 配置。内核或容器限制导致 bwrap 失败时直接报错。

## macOS：Seatbelt

通过系统 `sandbox-exec` 加载 deny-default 的 Seatbelt profile，仅允许必要读取、进程、sysctl 和运行库 IPC；只对写根和 scratch 放行写入。后置规则拒绝敏感路径内容读取与 Git 元数据写入。禁网时不放行 network 操作，包含 loopback。

当前 Windows 主机无法原生执行 macOS 测试；已提供 macOS CI 作业，需以实际 runner 结果为准。

## 覆盖范围与限制

- OS 沙箱约束 `BuiltinExecuteTool` 及其后台子进程；不是整个 Gateway 或第三方 Python 插件的容器。自定义工具、MCP、通用网页工具、内存存储等需要各自的策略。
- `network_access=False` 约束沙箱命令，不等于禁止 Gateway 的模型 API 或飞书连接。
- Linux / Windows 的敏感路径遮蔽为启动快照，不监控宿主运行期间新建的敏感文件；也不是任意文件系统别名的完整机密隔离方案。
- 共享用户身份的同机恶意进程、宿主管理员以及可修改可信 helper 的主体不在此执行边界内。生产安装目录应由宿主管理。
- 飞书治理 Agent 当前无工具权限。项目文件补丁的展示、审批和执行链仍是独立待实现能力，不能因沙箱已存在就视为已交付。

## 验证

```sh
python -m pytest tests/tools/test_os_sandbox.py tests/tools/test_native_sandbox.py tests/cli/test_cli_sandbox_flag.py -q
```

原生行为测试覆盖工作区写入、工作区外拒写、只读、敏感文件、多级敏感目录、子进程、环境净化、Git 元数据、后台执行、网络拒绝或初始化安全失败、Windows 并发 ACL 恢复/崩溃恢复及超时清理。测试使用临时目录和独立 `REQFLOW_HOME`，不依赖真实飞书或模型凭据。

三平台工作流见 `.github/workflows/sandbox.yml`。2026-11-25 验证记录：

| 环境 | 结果 |
| --- | --- |
| Windows 当前主机 | 沙箱策略、原生 ACL/Token、CLI/SDK/Gateway 接线与飞书治理合计 **75 passed / 7 skipped**；跳过为其他平台专用测试。其中飞书治理单独 **21 passed** |
| Linux Docker 临时测试容器 | 最新沙箱策略、原生 namespace/seccomp 与 CLI/SDK 测试 **49 passed / 9 skipped**；另跑既有执行/文件/权限回归 **263 passed** |
| macOS | 已提供实现和 CI 作业；本机未原生验收，不能视为 runner 已通过 |
| WFP | 已验证权限不足时不执行命令；具备过滤权限时的真实网络阻断仍需对应环境验收 |

Windows 另跑的既有执行/文件/权限测试中，有 **40 项失败在沙箱修改前的代码上同样出现**，主要涉及 POSIX shell 命令、Windows 路径与符号链接权限；未将其计为本次专项通过。一项 glob 超时测试在并行负载下出现过计时波动，单独复跑通过。静态检查对新增沙箱模块和专项测试运行 Ruff，通过；变更的 Python 模块通过编译检查。

Linux 本地验证使用不含宿主凭据的专用源码快照，仅给该临时容器添加 `SYS_ADMIN`、`seccomp=unconfined` 和 `apparmor=unconfined`，让内层 bwrap 能创建 namespace。沙箱内核测试仍确认命令的 `NoNewPrivs=1`、`Seccomp=2`、`CapEff=0`。未更改生产主机策略或其他容器；验证结束后移除该测试容器。
