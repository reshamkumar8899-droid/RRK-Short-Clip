import type {
  Clip,
  Dataset,
  ExportedModel,
  Model,
  StudioClip,
  StudioJob,
  StudioJobRequest,
  StudioOverview,
  TrainingConfig,
  TrainingJob,
} from "../types";

const BASE = import.meta.env.VITE_API_URL || "";

function authHeaders(): HeadersInit {
  const token = localStorage.getItem("token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function request<T>(
  path: string,
  opts: RequestInit = {}
): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...opts,
    headers: {
      "Content-Type": "application/json",
      "X-Studio-Client": "desktop",
      ...authHeaders(),
      ...(opts.headers || {}),
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export async function login(
  username: string,
  password: string
): Promise<{ access_token: string }> {
  const form = new URLSearchParams({ username, password });
  const res = await fetch(`${BASE}/api/auth/login`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: "Login failed" }));
    throw new Error(body.detail || "Login failed");
  }
  return res.json();
}

export function fetchModels(): Promise<Model[]> {
  return request("/api/models");
}

export function listClips(): Promise<Clip[]> {
  return request("/api/clips");
}

/* ---------------------------------------------------------------- clip studio */

export function studioOverview(): Promise<StudioOverview> {
  return request("/api/studio/overview");
}

export function studioClips(): Promise<StudioClip[]> {
  return request("/api/studio/clips");
}

export function studioTrim(
  filename: string,
  start: number,
  end: number | null
): Promise<StudioClip> {
  return request(`/api/studio/clips/${encodeURIComponent(filename)}/trim`, {
    method: "POST",
    body: JSON.stringify({ start, end }),
  });
}

export interface SourceFrameInfo {
  frame_url: string;
  frame_width: number;
  frame_height: number;
  source_width: number;
  source_height: number;
  file: string;
}

export function studioSourceFrame(filename: string): Promise<SourceFrameInfo> {
  return request(`/api/studio/clips/${encodeURIComponent(filename)}/source-frame`);
}

export interface FacecamCandidate {
  corner: string;
  score: number;
  peak: number;
  box: string;
}

export interface FacecamGuess {
  source: string;
  width: number;
  height: number;
  box: string;
  candidate: string;
  accepted: boolean;
  score: number;
  peak: number;
  corner: string;
  candidates: FacecamCandidate[];
}

export function studioDetectFacecam(filename: string): Promise<FacecamGuess> {
  return request(
    `/api/studio/clips/${encodeURIComponent(filename)}/detect-facecam`,
    { method: "POST" }
  );
}

export function studioSetHook(
  filename: string,
  hook: string
): Promise<StudioClip> {
  return request(`/api/studio/clips/${encodeURIComponent(filename)}/hook`, {
    method: "POST",
    body: JSON.stringify({ hook }),
  });
}

export function studioRerender(
  filename: string,
  body: {
    style?: "card" | "reel" | "plain";
    split_ratio?: number;
    facecam?: string;
    lut?: string;
    no_hook?: boolean;
    captions?: boolean;
    template?: string;
  }
): Promise<StudioJob> {
  return request(`/api/studio/clips/${encodeURIComponent(filename)}/rerender`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function studioUpload(
  filename: string,
  body: { template?: string; privacy?: "public" | "unlisted" | "private"; dry_run?: boolean }
): Promise<Record<string, unknown>> {
  return request(`/api/studio/clips/${encodeURIComponent(filename)}/upload`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function startStudioJob(body: StudioJobRequest): Promise<StudioJob> {
  return request("/api/studio/jobs", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function listStudioJobs(): Promise<StudioJob[]> {
  return request("/api/studio/jobs");
}

export function getStudioJob(id: string): Promise<StudioJob> {
  return request(`/api/studio/jobs/${id}`);
}

export function listDatasets(): Promise<Dataset[]> {
  return request("/api/datasets");
}

export async function uploadDataset(file: File): Promise<Dataset> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${BASE}/api/datasets/upload`, {
    method: "POST",
    headers: authHeaders(),
    body: form,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(body.detail || "Upload failed");
  }
  return res.json();
}

export function startTraining(config: TrainingConfig): Promise<TrainingJob> {
  return request("/api/training/start", {
    method: "POST",
    body: JSON.stringify(config),
  });
}

export function getTrainingStatus(jobId: number): Promise<TrainingJob> {
  return request(`/api/training/status/${jobId}`);
}

export function listJobs(): Promise<TrainingJob[]> {
  return request("/api/training/jobs");
}

export function stopTraining(jobId: number): Promise<TrainingJob> {
  return request(`/api/training/stop/${jobId}`, { method: "POST" });
}

export function listExports(): Promise<ExportedModel[]> {
  return request("/api/exports");
}

export function deleteDataset(id: number): Promise<void> {
  return request(`/api/datasets/${id}`, { method: "DELETE" });
}

export function createExport(body: {
  training_job_id: number;
  name: string;
  format: string;
}): Promise<ExportedModel> {
  return request("/api/exports/create", {
    method: "POST",
    body: JSON.stringify(body),
  });
}
