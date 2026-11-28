import { lazy, Suspense } from "react";
import type { ProjectDetail } from "./api";
import { ProjectNotes, ProjectTemplates } from "./ProjectNotes";

const WorkViews = lazy(() => import("./ProjectWorkViews"));
const Dashboard = lazy(() => import("./ProjectDashboard"));
const Documents = lazy(() => import("./ProjectDocuments"));
const Wiki = lazy(() => import("./ProjectWiki"));

export default function ProjectSuite({ project, tab, revision }: { project: ProjectDetail; tab: string; revision: number }) {
  const id = project.project_id;
  return <Suspense fallback={null}>
    {tab === "work" && <WorkViews project={project} revision={revision} />}
    {tab === "dashboard" && <Dashboard id={id} revision={revision} />}
    {tab === "documents" && <Documents id={id} revision={revision} />}
    {tab === "wiki" && <Wiki id={id} revision={revision} />}
    {tab === "notes" && <ProjectNotes id={id} revision={revision} />}
    {tab === "templates" && <ProjectTemplates id={id} revision={revision} manage={["owner", "manager"].includes(project.role)} />}
  </Suspense>;
}
