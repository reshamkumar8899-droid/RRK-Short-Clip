import { create } from "zustand";
import type { Dataset, ExportedModel, Model, TrainingJob } from "../types";
import * as api from "../api/client";

interface AppState {
  token: string | null;
  models: Model[];
  datasets: Dataset[];
  jobs: TrainingJob[];
  exports: ExportedModel[];
  activeJobId: number | null;

  login: (username: string, password: string) => Promise<void>;
  logout: () => void;

  loadModels: () => Promise<void>;
  loadDatasets: () => Promise<void>;
  loadJobs: () => Promise<void>;
  loadExports: () => Promise<void>;

  removeDataset: (id: number) => void;
  setActiveJob: (id: number | null) => void;
  updateJob: (job: TrainingJob) => void;
}

export const useStore = create<AppState>((set, get) => ({
  token: localStorage.getItem("token"),
  models: [],
  datasets: [],
  jobs: [],
  exports: [],
  activeJobId: null,

  login: async (username, password) => {
    const { access_token } = await api.login(username, password);
    localStorage.setItem("token", access_token);
    set({ token: access_token });
  },

  logout: () => {
    localStorage.removeItem("token");
    set({ token: null });
  },

  loadModels: async () => {
    const models = await api.fetchModels();
    set({ models });
  },

  loadDatasets: async () => {
    const datasets = await api.listDatasets();
    set({ datasets });
  },

  loadJobs: async () => {
    const jobs = await api.listJobs();
    set({ jobs });
  },

  loadExports: async () => {
    const exports = await api.listExports();
    set({ exports });
  },

  removeDataset: (id) => set({ datasets: get().datasets.filter((d) => d.id !== id) }),

  setActiveJob: (id) => set({ activeJobId: id }),

  updateJob: (job) => {
    const jobs = get().jobs.map((j) => (j.id === job.id ? job : j));
    if (!jobs.find((j) => j.id === job.id)) jobs.push(job);
    set({ jobs });
  },
}));
