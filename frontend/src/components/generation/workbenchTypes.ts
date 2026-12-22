export type RunWorkbenchTab =
  | "overview"
  | "titles"
  | "editor"
  | "quality"
  | "trace"
  | "materials";

export interface WorkbenchEditOperation {
  id: string;
  time: string;
  kind: "body" | "title" | "version" | "revision" | string;
  summary: string;
  before?: string;
  after?: string;
  candidateId?: string;
  range?: string;
  reason?: string;
}

export interface EditorIssueFocus {
  nonce: number;
  issue: {
    issue_id?: string;
    category?: string;
    code?: string;
    message?: string;
    severity?: string;
    location?: string;
    excerpt?: string;
    fix_suggestion?: string;
  };
}
