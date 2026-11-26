import type {
  AppSettings,
  AutomationStatus,
  DailyUpdate,
  Execution,
  GenerateResponse,
  JobStarted,
} from "@/types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function detailToMessage(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail.map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d))).join("; ");
  return "Request failed";
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      // CSRF guard: the backend rejects cookie-authenticated writes without this header.
      "X-Requested-With": "XMLHttpRequest",
      ...(init.headers || {}),
    },
    cache: "no-store",
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    window.location.href = "/login";
  }
  if (!res.ok) {
    let message = res.statusText;
    try {
      message = detailToMessage((await res.json()).detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  // auth
  login: (username: string, password: string) =>
    request<{ id: string; username: string }>("/auth/login", { method: "POST", body: json({ username, password }) }),
  logout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  me: () => request<{ id: string; username: string }>("/auth/me"),
  changePassword: (current_password: string, new_password: string) =>
    request("/auth/change-password", { method: "POST", body: json({ current_password, new_password }) }),

  // updates
  listUpdates: (params = "") => request<{ items: DailyUpdate[]; total: number }>(`/updates${params}`),
  todayUpdate: () => request<DailyUpdate | null>("/updates/today"),
  getUpdate: (id: string) => request<DailyUpdate>(`/updates/${id}`),
  createUpdate: (body: Partial<DailyUpdate> & { generate?: boolean }) =>
    request<DailyUpdate>("/updates", { method: "POST", body: json(body) }),
  saveUpdate: (id: string, body: Partial<DailyUpdate>) =>
    request<DailyUpdate>(`/updates/${id}`, { method: "PUT", body: json(body) }),
  deleteUpdate: (id: string) => request<void>(`/updates/${id}`, { method: "DELETE" }),
  generate: (body: { yesterday_work: string; today_plan: string; blockers: string; update_id?: string }) =>
    request<GenerateResponse>("/updates/generate", { method: "POST", body: json(body) }),
  randomUpdate: (update_date: string) => request<DailyUpdate>("/updates/random", { method: "POST", body: json({ update_date }) }),
  approve: (id: string) => request<DailyUpdate>(`/updates/${id}/approve`, { method: "POST" }),
  revokeApproval: (id: string) => request<DailyUpdate>(`/updates/${id}/revoke-approval`, { method: "POST" }),

  // automation
  automationStatus: () => request<AutomationStatus>("/automation/status"),
  testLogin: () => request<JobStarted>("/automation/login", { method: "POST" }),
  inspectForm: () => request<JobStarted>("/automation/inspect-form", { method: "POST" }),
  fill: (update_id: string) => request<JobStarted>("/automation/fill", { method: "POST", body: json({ update_id }) }),
  submit: (update_id: string) => request<JobStarted>(`/automation/submit/${update_id}`, { method: "POST" }),
  verify: (update_id: string, submitted: boolean, note?: string) =>
    request<DailyUpdate>(`/automation/verify/${update_id}`, { method: "POST", body: json({ submitted, note }) }),
  trackerCheck: () => request<JobStarted>("/automation/tracker/check", { method: "POST" }),
  trackerStart: () => request<JobStarted>("/automation/tracker/start", { method: "POST" }),
  skipToday: (skip: boolean) => request<{ date: string; skipped: boolean }>("/automation/tracker/skip-today", { method: "POST", body: json({ skip }) }),
  runPipeline: () => request<JobStarted>("/automation/run", { method: "POST" }),
  clearSession: () => request("/automation/clear-session", { method: "POST" }),

  // history
  history: (params = "") => request<{ items: Execution[]; total: number }>(`/history${params}`),
  execution: (id: string) => request<Execution>(`/history/${id}`),
  screenshotUrl: (executionId: string, name?: string) =>
    `${API_URL}/history/${executionId}/screenshot${name ? `?name=${encodeURIComponent(name)}` : ""}`,

  // settings
  settings: () => request<AppSettings>("/settings"),
  saveSettings: (body: Record<string, unknown>) => request<AppSettings>("/settings", { method: "PUT", body: json(body) }),
};
