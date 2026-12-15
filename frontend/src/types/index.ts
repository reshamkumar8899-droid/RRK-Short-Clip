export interface StudioClip {
  filename: string;
  url: string;
  thumb: string;
  tags: string[];
  download: string;
  size: number;
  modified: number;
  title: string;
  hook: string;
  description: string;
  credit: string;
  source: string;
  source_url: string;
  channel: string;
  facecam: string;
  duration: number | null;
  start: number | null;
  layout: string | null;
  style: string | null;
  split_ratio: number | null;
  score: number | null;
  reason: string | null;
  captions: boolean | null;
  lut: string | null;
  version: number;
  rerendered_from: string | null;
  uploaded_at: string | null;
  video_id: string | null;
  url_youtube: string | null;
}

export interface StudioTool {
  id: number;
  slug: string;
  name: string;
  repo: string;
  repo_label: string;
  category: string;
  what: string;
  state: "ready" | "missing" | "external";
  installed: boolean;
  kind: string;
}

export interface StudioSettings {
  style: string;
  split_ratio: number;
  clips_per_video: number;
  captions: boolean;
  niche: string;
  voice: string;
  llm_model: string;
}

export interface StudioOverview {
  clips: StudioClip[];
  count: number;
  channels: string[];
  out_dir: string;
  tools: StudioTool[];
  templates: string[];
  tools_ready: number;
  tools_external: number;
  settings: StudioSettings;
}

export interface StudioJob {
  id: string;
  kind: string;
  label: string;
  status: "queued" | "running" | "done" | "failed";
  created: number;
  started: number | null;
  finished: number | null;
  returncode: number | null;
  files?: string[];
  log: string[];
}

export interface StudioJobRequest {
  source: "url" | "file";
  url?: string;
  file?: string;
  style?: "card" | "reel" | "plain";
  template?: string;
  count?: number;
  gameplay?: boolean;
  channel?: string;
  facecam?: string;
}

export interface Clip {
  filename: string;
  url: string;
  size: number;
  modified: number;
  title: string;
  duration: number | null;
  layout: string | null;
  style: string | null;
  source: string | null;
}

export interface Model {
  id: string;
  name: string;
  family: string;
  parameters: string;
  description: string;
  vram_estimate: string;
}

export interface Dataset {
  id: number;
  name: string;
  filename: string;
  file_path: string;
  row_count: number;
  created_at: string;
}

export interface HyperParams {
  learning_rate: number;
  epochs: number;
  batch_size: number;
  max_seq_length: number;
  lora_rank: number;
  lora_alpha: number;
}

export interface TrainingConfig {
  base_model: string;
  method: "sft" | "lora" | "qlora" | "dpo" | "grpo";
  dataset_id: number;
  hyperparameters: HyperParams;
}

export interface TrainingJob {
  id: number;
  status: "pending" | "running" | "completed" | "failed" | "stopped";
  base_model: string;
  method: string;
  hyperparameters: HyperParams;
  dataset_id: number;
  metrics: Record<string, number> | null;
  loss_history: { step: number; loss: number }[];
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
  progress: number;
  current_epoch: number;
  total_epochs: number;
  logs: string[];
}

export interface ExportedModel {
  id: number;
  training_job_id: number;
  name: string;
  format: "gguf" | "ollama" | "vllm" | "huggingface";
  file_path: string;
  created_at: string;
}
