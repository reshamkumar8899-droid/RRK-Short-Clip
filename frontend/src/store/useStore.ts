import { create } from "zustand";
import * as api from "../api/client";

interface AppState {
  token: string | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

export const useStore = create<AppState>((set) => ({
  token: localStorage.getItem("token"),

  login: async (username, password) => {
    const { access_token } = await api.login(username, password);
    localStorage.setItem("token", access_token);
    set({ token: access_token });
  },

  logout: () => {
    localStorage.removeItem("token");
    set({ token: null });
  },
}));
