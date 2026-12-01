export type UpdateStatus =
  | "draft"
  | "pending_approval"
  | "approved"
  | "submitting"
  | "submitted"
  | "failed"
  | "needs_verification";

export type ExecutionStatus =
  | "running"
  | "success"
  | "failed"
  | "uncertain"
  | "manual_intervention_required"
  | "skipped";

export type ExecutionType = "login" | "inspect" | "fill" | "submit" | "run" | "scheduled" | "tracker_start" | "tracker_check" | "tracker_pause" | "tracker_resume";

export interface DailyUpdate {
  id: string;
  update_date: string;
  yesterday_work: string;
  today_plan: string;
  blockers: string;
  generated_content: string | null;
  final_content: string | null;
  form_values: Record<string, string>;
  status: UpdateStatus;
  approved_at: string | null;
  submitted_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Execution {
  id: string;
  daily_update_id: string | null;
  execution_type: ExecutionType;
  execution_status: ExecutionStatus;
  trigger: string;
  started_at: string;
  completed_at: string | null;
  error_message: string | null;
  screenshot_path: string | null;
  created_at: string;
  details: {
    steps?: { t: string; msg: string }[];
    screenshots?: string[];
    login_ok?: boolean;
    inspection?: Record<string, unknown>;
    verification?: Record<string, unknown>;
    filled_values?: Record<string, unknown>;
    request_preview?: Record<string, unknown>;
    [k: string]: unknown;
  };
  update_date?: string | null;
  update_summary?: string | null;
}

export interface JobStarted {
  execution_id: string;
  status: ExecutionStatus;
  message: string;
}

export interface AutomationStatus {
  busy: boolean;
  running_execution: Execution | null;
  shifttrack_configured: boolean;
  connection: "unknown" | "connected" | "auth_failed" | "manual_intervention_required";
  connection_checked_at: string | null;
  connection_message: string | null;
  session_stored: boolean;
  auto_submit_env: boolean;
  auto_submit_effective: boolean;
  mapping_verified: boolean;
  shifttrack_mode: "api" | "browser";
  api_verified: boolean;
  automation_enabled: boolean;
  workday_today: boolean;
  start_window: string;
  end_window: string;
  min_work_minutes: number; // required today: 8h with today's break taken, else the configured minimum
  base_min_work_minutes: number;
  break_enabled: boolean;
  break_window: string;
  break_minutes: number;
  timezone: string;
  tracker: Partial<TrackerState>;
  plan: Partial<TrackerPlan>;
  next_scheduled_run: string | null;
  scheduler_heartbeat: string | null;
  scheduler_alive: boolean;
}

export interface TrackerState {
  is_running: boolean;
  is_paused: boolean;
  status: string;
  started_at: string | null;
  first_start_at: string | null;
  tracked_minutes: number;
  billing_type: string | null;
  checked_at: string;
}

export interface TrackerPlan {
  date: string;
  start_at: string;
  end_at: string;
  start_status: string;
  end_status: string;
  end_attempts: number;
  break_at?: string | null;
  resume_at?: string | null;
  break_minutes?: number;
  break_status?: string; // off | pending | on_break | done | skipped | missed | failed | resume_failed
  notes: string[];
  start_execution_id?: string | null;
  end_execution_id?: string | null;
}

export interface AppSettings {
  account_id: string | null;
  account_label: string | null;
  multi_account: boolean; // API mode: several ShiftTrack accounts can be automated
  automation_enabled: boolean;
  tracker_start_window: string;
  tracker_end_window: string;
  tracker_min_work_minutes: number;
  tracker_break_enabled: boolean;
  tracker_break_window: string;
  tracker_break_minutes: number;
  tracker_work_days: number[];
  tracker_skip_dates: string[];
  fallback_update_text: string;
  update_pool: string[];
  ai_consent: boolean;
  field_mapping: Record<string, unknown>;
  field_mapping_verified: boolean;
  default_form_values: Record<string, string>;
  app_env: string;
  timezone: string;
  shifttrack_url: string;
  shifttrack_username_hint: string;
  shifttrack_configured: boolean;
  auto_submit_env: boolean;
  auto_submit_effective: boolean;
  ai_enabled_env: boolean;
  ai_provider: string;
  ai_model: string;
  shifttrack_mode: "api" | "browser";
  shifttrack_mode_env: "api" | "browser";
  api_verified: boolean;
  browser_headless: boolean;
  browser_timeout: number;
}

export interface GenerateResponse {
  content: string;
  method: string;
  warnings: string[];
  ai_used: boolean;
  update: DailyUpdate | null;
}

export interface ShiftTrackProject {
  id: string;
  name: string;
  can_billable: boolean; // Billable allowed; Non-Billable then needs a reason
  can_start_from_web: boolean;
}

export interface AccountProjects {
  synced_at: string | null;
  projects: ShiftTrackProject[];
  // project_id is null when the stored default isn't one of the synced projects
  default: { project_id: string | null; project: string; billing_type: string; non_billable_reason: string };
}

export interface ShiftTrackAccount {
  id: string;
  label: string;
  username_hint: string;
  is_active: boolean;
  is_default: boolean;
  automation_enabled: boolean;
  api_verified: boolean;
  busy: boolean;
  today: { date: string | null; start_at: string | null; end_at: string | null; start_status: string | null; end_status: string | null };
  projects: AccountProjects;
  created_at: string;
}
