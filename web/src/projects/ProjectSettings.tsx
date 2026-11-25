import { useState, type FormEvent } from "react";
import { call, type FeishuStatus, type InboxMessage, type ProjectDetail } from "./api";

interface SettingsProps {
  project: ProjectDetail; feishu: FeishuStatus | null;
  mutate: (action: () => Promise<unknown>) => Promise<void>; busy: boolean;
}

export function ProjectSettings({ project, feishu, mutate, busy }: SettingsProps) {
  const manage = project.role === "owner" || project.role === "manager";
  const [tenant, setTenant] = useState(project.binding?.tenant_key || feishu?.tenant_key || "");
  const [chat, setChat] = useState(project.binding?.channel_id || "");
  const path = `/${project.project_id}`;
  function bind(e: FormEvent) {
    e.preventDefault();
    void mutate(() => call(`${path}/channel-binding`, "PUT", { tenant_key: tenant, channel_id: chat }));
  }
  function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fields = new FormData(form);
    void mutate(async () => {
      await call(`${path}/members`, "POST", {
        display_name: fields.get("display_name"), role: fields.get("role"), account_id: fields.get("account_id") || null,
      });
      form.reset();
    });
  }
  return <div className="project-settings">
    <section className="project-card">
      <h3>飞书群绑定</h3>
      <p className="muted">一个项目关联一个飞书群。群内讨论先保存，成员真实 @机器人或输入 /reqflow 后开始整理。</p>
      <form onSubmit={bind} className="project-form">
        <label>飞书 App ID<input aria-label="飞书 App ID" value={tenant} onChange={e => setTenant(e.target.value)}
          placeholder="cli_…（当前飞书应用）" required disabled={!manage} /></label>
        <label>群 Chat ID<input aria-label="群 Chat ID" value={chat} onChange={e => setChat(e.target.value)}
          placeholder="oc_…" required disabled={!manage} /></label>
        {manage && <button className="btn primary" disabled={busy}>保存群绑定</button>}
      </form>
      <p className="project-hint">把机器人加入目标群后，先 @机器人 发送一条消息，即可收到当前群 Chat ID 和 App ID；也可在飞书开放平台 API 调试台查询。完整步骤见 docs/FEISHU_END_TO_END.zh-CN.md。</p>
      {project.binding && <p className="project-badge good">已绑定 {project.binding.channel_id}</p>}
    </section>
    <section className="project-card">
      <h3>项目成员与飞书身份</h3>
      <p className="muted">先让成员在绑定群中发一条消息，再在 Inbox 中将其 open_id 关联到这里的成员。显示名不用于鉴权。</p>
      <div className="project-members">{project.members.map(member => <div className="project-member" key={member.member_id}>
        <strong>{member.display_name}</strong><span className="project-badge">{member.role}</span>
        <span className="muted">{member.account_id ? `Web: ${member.account_id}` : "仅 IM 成员"}</span>
        <div className="project-ids">{project.identities.filter(i => i.member_id === member.member_id).map(i =>
          <code key={`${i.tenant_key}:${i.external_user_id}`}>{i.external_user_id} · {i.tenant_key}</code>)}</div>
      </div>)}</div>
      {manage && <form className="project-form" onSubmit={add}>
        <h4>添加成员</h4>
        <label>成员名称<input name="display_name" aria-label="成员名称" required maxLength={120} placeholder="如：测试负责人" /></label>
        <label>角色<select name="role" aria-label="成员角色"><option value="member">Member · 发起整理</option>
          <option value="manager">Manager · 管理与审批</option><option value="owner">Owner · 管理与审批</option></select></label>
        <label>Web 账户（选填）<input name="account_id" aria-label="Web 账户" placeholder="已创建的登录账户 ID；留空仅使用飞书" /></label>
        <button className="btn" disabled={busy}>添加项目成员</button>
      </form>}
    </section>
  </div>;
}

export function IdentityLink({ message, project, mutate, busy }: {
  message: InboxMessage; project: ProjectDetail; busy: boolean; mutate: SettingsProps["mutate"];
}) {
  const [member, setMember] = useState("");
  if (message.member_id || !["owner", "manager"].includes(project.role)) return null;
  return <form className="identity-link" onSubmit={e => {
    e.preventDefault();
    void mutate(() => call(`/${project.project_id}/members/${member}/identities`, "PUT", {
      tenant_key: message.tenant_key, external_user_id: message.sender_id,
    }));
  }}>
    <select aria-label={`关联 ${message.sender_id} 到项目成员`} required value={member} onChange={e => setMember(e.target.value)}>
      <option value="">选择项目成员…</option>{project.members.map(m => <option key={m.member_id} value={m.member_id}>{m.display_name} ({m.role})</option>)}
    </select><button className="btn" disabled={!member || busy}>关联身份</button>
  </form>;
}
