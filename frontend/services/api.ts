import type {
  AppSettings,
  AutomationStatus,
  DailyUpdate,
  Execution,
  GenerateResponse,
  JobStarted,
  ShiftTrackAccount,
} from "@/types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "/api/v1").replace(/\/$/, "");

// The ShiftTrack account the dashboard is looking at (API mode). Kept per browser; when unset or
// unknown the backend uses the default account.
const ACCOUNT_KEY = "st_account";

export function selectedAccount(): string | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage.getItem(ACCOUNT_KEY);
  } catch {
    return null;
  }
}

export function selectAccount(id: string | null) {
  try {
    if (id) window.localStorage.setItem(ACCOUNT_KEY, id);
    else window.localStorage.removeItem(ACCOUNT_KEY);
  } catch {
    /* storage unavailable: the default account is used */
  }
}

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
  const account = selectedAccount();
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      // CSRF guard: the backend rejects cookie-authenticated writes without this header.
      "X-Requested-With": "XMLHttpRequest",
      ...(account ? { "X-Account-Id": account } : {}),
      ...(init.headers || {}),
    },
    cache: "no-store",
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    window.location.href = "/login";
  }
  if (res.status === 404 && account && typeof window !== "undefined") {
    // The selected account was deleted: fall back to the default account.
    try {
      if ((await res.clone().json()).detail === "ShiftTrack account not found") {
        selectAccount(null);
        window.location.reload();
      }
    } catch {
      /* not JSON */
    }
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
  trackerPause: () => request<JobStarted>("/automation/tracker/pause", { method: "POST" }),
  trackerResume: () => request<JobStarted>("/automation/tracker/resume", { method: "POST" }),
  skipToday: (skip: boolean) => request<{ date: string; skipped: boolean }>("/automation/tracker/skip-today", { method: "POST", body: json({ skip }) }),
  runPipeline: () => request<JobStarted>("/automation/run", { method: "POST" }),
  clearSession: () => request("/automation/clear-session", { method: "POST" }),

  // history
  history: (params = "") => request<{ items: Execution[]; total: number }>(`/history${params}`),
  execution: (id: string, account?: string) =>
    request<Execution>(`/history/${id}`, account ? { headers: { "X-Account-Id": account } } : {}),
  screenshotUrl: (executionId: string, name?: string) =>
    `${API_URL}/history/${executionId}/screenshot${name ? `?name=${encodeURIComponent(name)}` : ""}`,

  // ShiftTrack accounts
  accounts: () => request<ShiftTrackAccount[]>("/accounts"),
  createAccount: (body: { label: string; username: string; password: string; is_active?: boolean }) =>
    request<ShiftTrackAccount>("/accounts", { method: "POST", body: json(body) }),
  updateAccount: (id: string, body: { label?: string; username?: string; password?: string; is_active?: boolean }) =>
    request<ShiftTrackAccount>(`/accounts/${id}`, { method: "PUT", body: json(body) }),
  makeDefaultAccount: (id: string) => request<ShiftTrackAccount>(`/accounts/${id}/default`, { method: "POST" }),
  deleteAccount: (id: string) => request<void>(`/accounts/${id}`, { method: "DELETE" }),
  // Fetch the account's projects (billable / non-billable) and live tracker from ShiftTrack
  syncAccount: (id: string) => request<ShiftTrackAccount>(`/accounts/${id}/sync`, { method: "POST" }),
  setDefaultProject: (id: string, body: { project_id: string; billing_type: "Billable" | "Non-Billable"; non_billable_reason?: string }) =>
    request<ShiftTrackAccount>(`/accounts/${id}/default-project`, { method: "PUT", body: json(body) }),
  // Test the login of a specific account (not necessarily the selected one)
  testAccount: (id: string) => request<JobStarted>("/automation/login", { method: "POST", headers: { "X-Account-Id": id } }),

  // settings
  settings: () => request<AppSettings>("/settings"),
  saveSettings: (body: Record<string, unknown>) => request<AppSettings>("/settings", { method: "PUT", body: json(body) }),
};
