"use client";

import { isAxiosError } from "axios";
import { create } from "zustand";
import {
  ACCESS_TOKEN_KEY,
  REFRESH_TOKEN_KEY,
  api,
  onSessionChange,
  readSessionValue,
  refreshAccessToken,
  setAccessToken,
  writeSessionValue,
  type User,
} from "@/lib/api";

type AuthState = {
  user: User | null;
  accessToken: string | null;
  isLoading: boolean;
  isInitialized: boolean;
  initialize: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  completeOAuth: (code: string) => Promise<void>;
  register: (fullName: string, email: string, password: string, inviteToken?: string) => Promise<void>;
  logout: () => Promise<void>;
  loadUser: () => Promise<void>;
};

function storeTokens(access: string | null, refresh: string | null) {
  setAccessToken(access);
  writeSessionValue(ACCESS_TOKEN_KEY, access);
  writeSessionValue(REFRESH_TOKEN_KEY, refresh);
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  accessToken: null,
  isLoading: false,
  isInitialized: false,
  initialize: async () => {
    if (get().isInitialized || get().isLoading) return;
    set({ isLoading: true });
    try {
      const token = readSessionValue(ACCESS_TOKEN_KEY);
      if (token) {
        setAccessToken(token);
        set({ accessToken: token });
      }
      await get().loadUser();
    } finally {
      set({ isInitialized: true, isLoading: false });
    }
  },
  login: async (email, password) => {
    set({ isLoading: true });
    try {
      const response = await api.post("/auth/login", { email, password });
      storeTokens(response.data.access_token, response.data.refresh_token);
      set({ accessToken: response.data.access_token, isInitialized: true });
      await get().loadUser();
    } finally {
      set({ isLoading: false });
    }
  },
  completeOAuth: async (code) => {
    set({ isLoading: true });
    try {
      const response = await api.post<{
        access_token: string;
        refresh_token: string;
      }>("/auth/oauth/exchange", { code });
      storeTokens(response.data.access_token, response.data.refresh_token);
      set({ accessToken: response.data.access_token, isInitialized: true });
      await get().loadUser();
      if (!get().user) {
        throw new Error("Unable to load your account after signing in.");
      }
    } catch (error) {
      storeTokens(null, null);
      set({ accessToken: null, user: null });
      throw error;
    } finally {
      set({ isLoading: false });
    }
  },
  register: async (fullName, email, password, inviteToken) => {
    set({ isLoading: true });
    try {
      await api.post("/auth/register", {
        full_name: fullName,
        email,
        password,
        ...(inviteToken ? { invite_token: inviteToken } : {}),
      });
    } finally {
      set({ isLoading: false });
    }
  },
  logout: async () => {
    const refreshToken = readSessionValue(REFRESH_TOKEN_KEY);
    if (refreshToken) {
      try {
        await api.post("/auth/logout", { refresh_token: refreshToken });
      } catch {
        // Local logout must still succeed if the backend session is unavailable.
      }
    }
    storeTokens(null, null);
    set({ accessToken: null, user: null, isInitialized: true });
  },
  loadUser: async () => {
    if (!get().accessToken) {
      // No access token in this tab yet: try the refresh token (shared,
      // single-flight with the API interceptor).
      if (!(await refreshAccessToken())) return;
    }
    try {
      // An expired access token is refreshed transparently by the interceptor.
      const response = await api.get<User>("/auth/me");
      set({ user: response.data });
    } catch (error) {
      // Only a rejected session signs the user out; a network blip or a
      // restarting backend must not throw away still-valid tokens.
      if (isAxiosError(error) && error.response?.status === 401) {
        storeTokens(null, null);
        set({ accessToken: null, user: null });
      }
    }
  },
}));

// Keep the store in sync when the interceptor refreshes or drops the session,
// so the app shell can redirect to /login once the session is truly gone.
onSessionChange((token) => {
  useAuthStore.setState(token ? { accessToken: token } : { accessToken: null, user: null });
});
