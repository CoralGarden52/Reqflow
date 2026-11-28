import { type FormEvent } from "react";
import { call, roles, type ProjectDetail } from "./api";
import { ProjectWorkspace } from "./ProjectWorkspace";

interface SettingsProps {
  project: ProjectDetail;
  mutate: (action: () => Promise<unknown>) => Promise<void>; busy: boolean;
  onRefresh: () => Promise<void>;
}

export function ProjectSettings({ project, mutate, busy, onRefresh }: SettingsProps) {
  const manage = project.channel !== "archived" && ["owner", "manager"].includes(project.role);
  const feishu = project.channel === "feishu";
  const path = `/${project.project_id}`;
  function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fields = new FormData(form);
    void mutate(async () => {
      await call(`${path}/members`, "POST", {
        display_name: fields.get("display_name"), role: fields.get("role"), account_id: fields.get("account_id"),
      });
      form.reset();
    });
  }
  return <div className="project-settings">
    <ProjectWorkspace project={project} onRefresh={onRefresh} />
    <section className="project-card">
      <h3>{feishu ? "飞书独立会话" : "ReqFlow 站内群"}</h3>
      <p className="muted">{feishu
        ? "此会话由飞书群消息自动建立。成员在飞书发言、点名整理，回复仍发送到原飞书群。这里用于查看该渠道的来源、提案和审批。"
        : "邀请已注册的 ReqFlow 用户在本群讨论，点名 ReqFlow 发起整理，提案审批后生效。"}</p>
      <p className="project-hint">两个渠道各自保存讨论、分析记忆、提案与正式状态，彼此独立。</p>
      {feishu && project.external_chat && <dl>
        <dt>来源应用</dt><dd><code>{project.external_chat.tenant_key}</code></dd>
        <dt>来源飞书群</dt><dd><code>{project.external_chat.channel_id}</code></dd>
      </dl>}
    </section>
    <section className="project-card">
      <h3>{feishu ? "飞书参与者与管理权限" : "项目成员"}</h3>
      <p className="muted">{feishu
        ? "群内发言者按飞书身份自动登记。Web 管理账户只负责此飞书会话的查看与审批；添加管理账户不会加入或关联任何站内群。"
        : "站内成员使用 ReqFlow 登录账户，在群聊的「邀请成员」中即可添加。"}</p>
      <div className="project-members">{project.members.filter(member => member.active !== 0).map(member => <div className="project-member" key={member.member_id}>
        <strong>{member.display_name}</strong><span className="project-badge">{roles[member.role]}</span>
        <span className="muted">{member.account_id ? `账户：${member.account_id}` : "飞书参与者"}</span>
        {feishu && <div className="project-ids">{project.identities.filter(i => i.member_id === member.member_id).map(i =>
          <code key={`${i.tenant_key}:${i.external_user_id}`}>{i.external_user_id}</code>)}</div>}
      </div>)}</div>
      {manage && <form className="project-form" onSubmit={add}>
        <h4>{feishu ? "添加会话管理账户" : "添加成员"}</h4>
        <label>成员名称<input name="display_name" aria-label="成员名称" required maxLength={120} placeholder="如：测试负责人" /></label>
        <label>角色<select name="role" aria-label="成员角色">{!feishu && <option value="member">成员</option>}
          <option value="manager">管理员</option><option value="owner">负责人</option></select></label>
        <label>ReqFlow 账户<input name="account_id" aria-label="ReqFlow 账户" required placeholder="已创建的登录账户 ID" /></label>
        <button className="btn" disabled={busy}>{feishu ? "添加管理账户" : "添加项目成员"}</button>
      </form>}
    </section>
  </div>;
}
