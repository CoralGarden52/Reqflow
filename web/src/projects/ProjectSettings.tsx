import { useState, type FormEvent } from "react";
import { call, type ProjectDetail } from "./api";
import { jobTitleLabel, useProjectStrings } from "./i18n";
import { ProjectDeleteDialog } from "./ProjectDelete";
import { ProjectWorkspace } from "./ProjectWorkspace";

interface SettingsProps {
  project: ProjectDetail;
  mutate: (action: () => Promise<unknown>) => Promise<void>; busy: boolean;
  onRefresh: () => Promise<void>;
  onDeleted?: () => Promise<void>;
}

export function ProjectSettings({ project, mutate, busy, onRefresh, onDeleted }: SettingsProps) {
  const s = useProjectStrings();
  const manage = project.channel !== "archived" && ["owner", "manager"].includes(project.role);
  const feishu = project.channel === "feishu";
  const path = `/${project.project_id}`;
  const [deleting, setDeleting] = useState(false);
  function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fields = new FormData(form);
    void mutate(async () => {
      await call(`${path}/members`, "POST", {
        display_name: fields.get("display_name"), role: fields.get("role"),
        account_id: fields.get("account_id"), job_title: fields.get("job_title") || "",
      });
      form.reset();
    });
  }
  return <div className="project-settings">
    <ProjectWorkspace project={project} onRefresh={onRefresh} />
    <section className="project-card">
      <h3>{feishu ? s.projectSettings.feishuSession : s.projectSettings.reqflowGroup}</h3>
      {feishu && project.external_chat && <dl>
        <dt>{s.projectSettings.sourceApp}</dt><dd><code>{project.external_chat.tenant_key}</code></dd>
        <dt>{s.projectSettings.sourceFeishuGroup}</dt><dd><code>{project.external_chat.channel_id}</code></dd>
      </dl>}
    </section>
    <section className="project-card">
      <h3>{feishu ? s.projectSettings.participantsAndAccess : s.projectSettings.membersTitle}</h3>
      <div className="project-members">{project.members.filter(member => member.active !== 0).map(member => <div className="project-member" key={member.member_id}>
        <strong>{member.display_name}</strong>
        {member.job_title && <span className="project-badge">{jobTitleLabel(member.job_title, s.lang)}</span>}
        <span className="project-badge">{s.maps.roles[member.role] ?? member.role}</span>
        <span className="muted">{member.account_id ? s.projectSettings.accountPrefix(member.account_id) : s.projectSettings.feishuParticipant}</span>
        {manage && !feishu && <select aria-label={`${member.display_name} ${s.projectSettings.jobLabel}`} disabled={busy}
          value={member.job_title || ""} onChange={e => void mutate(() => call(`${path}/members/${member.member_id}`, "PATCH", { job_title: e.target.value }))}>
          <option value="">{s.projectSettings.jobUnsetOption}</option>
          {s.maps.jobPresets.map(role => <option key={role.value} value={role.value}>{s.projectSettings.jobTag(role.label)}</option>)}
          {member.job_title && !s.maps.jobPresets.some(role => role.value === member.job_title) && <option value={member.job_title}>{s.projectSettings.jobTag(member.job_title)}</option>}
        </select>}
        {feishu && <div className="project-ids">{project.identities.filter(i => i.member_id === member.member_id).map(i =>
          <code key={`${i.tenant_key}:${i.external_user_id}`}>{i.external_user_id}</code>)}</div>}
      </div>)}</div>
      {manage && <form className="project-form" onSubmit={add}>
        <h4>{feishu ? s.projectSettings.addAdminAccountTitle : s.projectSettings.addMemberTitle}</h4>
        <label>{s.projectSettings.memberNameLabel}<input name="display_name" aria-label={s.projectSettings.memberNameAria} required maxLength={120} placeholder={s.projectSettings.memberNamePlaceholder} /></label>
        <label>{s.projectSettings.roleLabel}<select name="role" aria-label={s.projectSettings.roleAria}>{!feishu && <option value="member">{s.maps.roles.member}</option>}
          <option value="manager">{s.maps.roles.manager}</option><option value="owner">{s.maps.roles.owner}</option></select></label>
        {!feishu && <label>{s.projectSettings.jobFieldLabel}<input name="job_title" aria-label={s.projectSettings.jobFieldAria} list="member-job-presets" maxLength={60} placeholder={s.projectSettings.jobFieldPlaceholder} />
          <datalist id="member-job-presets">{s.maps.jobPresets.map(role => <option key={role.value} value={role.value} label={role.label} />)}</datalist></label>}
        <label>{s.projectSettings.accountLabel}<input name="account_id" aria-label={s.projectSettings.accountAria} required placeholder={s.projectSettings.accountPlaceholder} /></label>
        <button className="btn" disabled={busy}>{feishu ? s.projectSettings.addAdminBtn : s.projectSettings.addMemberBtn}</button>
      </form>}
    </section>
    {!feishu && manage && onDeleted && <section className="project-card">
      <h3>{s.projectSettings.deleteGroupSectionTitle}</h3>
      <div className="project-actions">
        <button type="button" className="btn danger" disabled={busy} onClick={() => setDeleting(true)}>{s.projectSettings.deleteGroupBtn}</button>
      </div>
    </section>}
    {deleting && onDeleted && <ProjectDeleteDialog project={project} onClose={() => setDeleting(false)} onDeleted={async () => {
      setDeleting(false);
      await onDeleted();
    }} />}
  </div>;
}
