// Client for the FastAPI server in api.py.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000').replace(
  /\/$/,
  '',
);

export type RunState = 'queued' | 'running' | 'done' | 'failed';

export interface Summary {
  pages_crawled: number;
  pages_with_accepted_tests: number;
  tests_generated: number;
  accepted: number;
  rejected: number;
  compile_pass: number;
  compile_fail: number;
  accepted_files_compile: 'pass' | 'fail' | 'skipped';
}

export interface RunStatus {
  run_id: string;
  url: string;
  state: RunState;
  stage: string | null;
  started_at: string;
  finished_at: string | null;
  error: string | null;
  summary: Partial<Summary>;
  timings: Record<string, number> | null;
}

export interface TestRow {
  id: string;
  page: string;
  title: string;
  source: 'rules' | 'llm';
  verdict: 'accept' | 'reject';
  reasons: string[];
  checks: Record<string, string>;
}

export interface RunReport {
  run_id: string;
  start_url: string;
  summary: Summary;
  tests: TestRow[];
  files: string[];
  output_dir: string;
  model: { name: string; base_url: string | null } | null;
  crawl: { skipped: { url: string; reason: string }[] };
}

export interface StartRequest {
  url: string;
  max_pages?: number;
  max_depth?: number;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    throw new Error(detail || `Request failed with ${response.status}`);
  }
  return body as T;
}

export function startRun(body: StartRequest) {
  return request<{ run_id: string }>('/crawl', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export function getStatus(runId: string) {
  return request<RunStatus>(`/status/${runId}`);
}

export function getResults(runId: string) {
  return request<RunReport>(`/results/${runId}`);
}
