export function mergeGroupMessages<T extends { message_id: string; seq: number; project_id?: string; client_key?: string | null; pending?: boolean }>(current: T[], incoming: T[]): T[];
export function mentionsReqflow(text: string): boolean;
