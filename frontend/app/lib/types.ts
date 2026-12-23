export type PermissionGrant = {
  module: string;
  action: string;
  scopes: string[];
};

export type UserProfile = {
  user_id: string;
  org_id: string;
  org_name?: string | null;
  department_id?: string | null;
  department_name?: string | null;
  team_id?: string | null;
  team_name?: string | null;
  manager_id?: string | null;
  manager_name?: string | null;
  name?: string | null;
  email?: string | null;
  employee_code?: string | null;
  employment_type?: string | null;
  role_title?: string | null;
  timezone: string;
  attendance_group_key?: string;
  start_date?: string | null;
  status?: string | null;
  preferences?: Record<string, any>;
  avatar_url?: string | null;
  auth_provider?: string | null;
  last_login_at?: string | null;
  has_password?: boolean;
  github_username?: string | null;
  github_avatar_url?: string | null;
  github_profile_url?: string | null;
  github_connected_at?: string | null;
  roles?: string[];
  role_keys?: string[];
  primary_role?: 'admin' | 'developer' | 'intern';
  dashboard_route?: string;
  onboarding_completed?: boolean;
  bio?: string | null;
  skills?: string[];
};

export type MeResponse = {
  user: UserProfile;
  permissions: PermissionGrant[];
};

export type LocalUserOption = {
  id: string;
  name: string;
  email: string;
  role_title: string | null;
  employment_type: string;
  avatar_url?: string | null;
  auth_provider?: string | null;
  roles: string[];
};

export type LastSessionHint = {
  name?: string | null;
  email?: string | null;
  avatar_url?: string | null;
  auth_provider?: string | null;
  github_username?: string | null;
  last_route?: string | null;
  primary_role?: string | null;
  dashboard_route?: string | null;
  updated_at?: string | null;
};

export type SessionInfo = {
  connected: boolean;
  auth_provider?: 'better-auth' | 'qevn' | null;
  local_dev_auth: boolean;
  google_oauth_enabled?: boolean;
  github_oauth_enabled?: boolean;
  resend_configured?: boolean;
  database_configured?: boolean;
  better_auth_secret_configured?: boolean;
  mail_provider?: string;
  smtp_configured?: boolean;
  last_session_hint?: LastSessionHint | null;
  local_users: LocalUserOption[];
  organizations?: Array<{ id: string; name: string }>;
};

export type NotificationItem = {
  id: string;
  event: string;
  payload: Record<string, any>;
  delivery_status: string;
  read_at: string | null;
  created_at: string;
};

export type TaskItem = {
  id: string;
  title: string;
  description: string;
  status: string;
  priority: string;
  category?: string | null;
  tags?: string[];
  primary_owner_id?: string | null;
  owner_name?: string | null;
  owner_employment_type?: string | null;
  owner_role_title?: string | null;
  created_by_name?: string | null;
  original_assignee_id?: string | null;
  original_assignee_name?: string | null;
  team_queue_id?: string | null;
  team_name?: string | null;
  due_at?: string | null;
  no_deadline_reason?: string | null;
  reviewer_id?: string | null;
  reviewer_name?: string | null;
  cycle_id?: string | null;
  cycle_name?: string | null;
  evidence_rule?: { required?: boolean };
  blocker_reason?: string | null;
  cancel_reason?: string | null;
  rating_required?: boolean;
  parent_task_id?: string | null;
  row_version: number;
  created_at: string;
  accepted_at?: string | null;
  overdue?: boolean;
  checklist_total?: number;
  checklist_met?: number;
  evidence_count?: number;
  subtask_count?: number;
};

export type AttendanceSegment = {
  id: string;
  kind: 'work' | 'break';
  break_type?: string | null;
  start_reason?: string | null;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
};

export type AttendanceToday = {
  workday: string;
  timezone: string;
  state: string;
  net_seconds: number;
  target_seconds: number;
  remaining_seconds: number;
  break_seconds: number;
  gap_seconds: number;
  overtime_seconds: number;
  adjustment_seconds: number;
  uncertain_seconds: number;
  flags: string[];
  target_met_at: string | null;
  current_segment_started_at: string | null;
  current_segment_kind: string | null;
  current_break_type: string | null;
  current_break_reason?: string | null;
  active_device_id: string | null;
  last_heartbeat_at: string | null;
  scheduled: boolean;
  day_kind: string | null;
  workday_window_start?: string | null;
  workday_window_end?: string | null;
  segments?: AttendanceSegment[];
  policy: {
    work_start_time?: string;
    work_end_time?: string;
    long_break_seconds?: number | null;
    group_key: string;
    auto_start: boolean;
    overtime_enabled: boolean;
    overnight_enabled: boolean;
    stale_after_seconds: number;
    break_types: string[];
  };
  server_time: string;
};

export type DashboardSummary = {
  role_purpose: string | null;
  role_name: string | null;
  weekly_attendance: {
    total_net_seconds: number;
    total_target_seconds: number;
    daily_target_seconds: number;
    days: Array<{
      day: string;
      label: string;
      net_seconds: number;
      break_seconds: number;
      target_seconds: number;
      scheduled: boolean;
      day_kind: string | null;
      target_met: boolean;
      is_today: boolean;
    }>;
    spark: number[];
  };
  task_delivery: {
    open_count: number;
    blocked_count: number;
    overdue_count: number;
    delivered_count: number;
    on_time_count: number;
    delivery_rate_pct: number | null;
    spark: number[];
  };
  cycle: {
    id: string;
    name: string;
    status: string;
    start_date: string;
    end_date: string;
    days_remaining: number;
    elapsed_pct: number;
    overall_score: number | null;
    completeness: number;
    attainment_spark: number[];
  } | null;
};

export type ReviewSummary = {
  tasks_pending: number;
  corrections_pending: number;
  actuals_pending: number;
  total: number;
};

export type ForecastStatus = 'on_track' | 'at_risk' | 'off_track' | 'not_enough_data';
export type ForecastConfidence = 'low' | 'medium' | 'high';
export type PhasingCurve = 'linear' | 'back_loaded' | 'front_loaded';

export type ForecastLinkedTask = {
  id: string;
  title: string;
  status: string;
  priority: string;
  due_at: string | null;
  is_overdue: boolean;
  due_soon: boolean;
};

export type KpiForecastDetail = {
  disclaimer: string;
  kpi_assignment_id: string;
  cycle_id: string;
  cycle_name?: string | null;
  cycle_status?: string | null;
  user_id: string;
  owner_name?: string | null;
  kpi_id: string;
  kpi_name: string;
  kra_id: string;
  kra_name: string;
  unit: string;
  direction: string;
  aggregation: string;
  target: number | null;
  phasing_curve: PhasingCurve;
  status: ForecastStatus;
  confidence: ForecastConfidence;
  is_closed_final?: boolean;
  actual_to_date: number | null;
  projected_actual: number | null;
  raw_projected_attainment: number | null;
  projected_attainment: number | null;
  gap_to_close: number | null;
  run_rate_per_day: number | null;
  elapsed_fraction: number;
  working_days_elapsed: number;
  working_days_total: number;
  working_days_remaining: number;
  computed_at: string | null;
  calc_version: string;
  explanation: {
    disclaimer?: string;
    formula?: string;
    note?: string;
    inputs?: Record<string, any>;
    working_days?: Record<string, number>;
    thresholds?: Record<string, number>;
  };
  linked_tasks: ForecastLinkedTask[];
};

export type HealthPersonRollup = {
  user_id: string;
  name: string;
  email: string | null;
  role_title: string | null;
  department_id: string | null;
  department_name: string | null;
  team_id: string | null;
  team_name: string | null;
  worst_status: ForecastStatus;
  lowest_projected_attainment: number | null;
  avg_projected_attainment: number | null;
  status_counts: Record<ForecastStatus | 'total', number>;
  kpis: KpiForecastDetail[];
};

export type HealthKraRollup = {
  kra_id: string;
  kra_name: string;
  worst_status: ForecastStatus;
  avg_projected_attainment: number | null;
  assignment_count: number;
  status_counts: Record<ForecastStatus | 'total', number>;
};

export type HealthReportResponse = {
  disclaimer: string;
  cycle: {
    id: string;
    name: string;
    status: string;
    start_date: string;
    end_date: string;
    green_threshold: number;
    amber_threshold: number;
    min_elapsed_fraction: number;
    min_data_points: number;
    stale_update_days: number;
    red_escalation_days: number;
  } | null;
  status_counts: Record<ForecastStatus | 'total', number>;
  persons: HealthPersonRollup[];
  kras: HealthKraRollup[];
  weakest_kpis: KpiForecastDetail[];
  pagination: { total: number; limit: number; offset: number };
};

export type LivePulsePresence = {
  user_id: string;
  name: string;
  email: string;
  employment_type: string;
  role_title: string | null;
  team_name: string | null;
  avatar_url: string | null;
  is_admin: boolean;
  status: string;
  break_type: string | null;
  break_reason: string | null;
  open_started_at: string | null;
  net_seconds: number;
  target_seconds: number;
};

export type LivePulseResponse = {
  server_time: string;
  counts: {
    working: number;
    on_break: number;
    target_met: number;
    total_active: number;
  };
  presence: LivePulsePresence[];
  projects: Array<{
    id: string;
    name: string;
    status: string;
    progress_pct: number;
    updated_at: string;
    github_repo_url?: string | null;
    github_owner?: string | null;
    github_repo?: string | null;
    process_status?: 'working' | 'paused' | 'stopped';
    last_synced_at?: string | null;
    message_count: number;
    milestone_total: number;
    milestone_done: number;
    idea_count: number;
    commit_count?: number;
    push_count?: number;
    pr_count?: number;
  }>;
  task_breakdown?: {
    assigned: number;
    in_progress: number;
    blocked: number;
    in_review: number;
    completed: number;
    overdue: number;
  };
  recent_events: Array<{
    id: number;
    action: string;
    actor_name: string;
    actor_employment_type: string | null;
    reason: string | null;
    after: Record<string, any> | null;
    occurred_at: string | null;
  }>;
};

export type CollabProject = {
  id: string;
  name: string;
  description: string | null;
  status: string;
  progress_pct: number;
  lead_id: string | null;
  lead_name: string | null;
  team_id: string | null;
  team_name: string | null;
  cycle_id: string | null;
  cycle_name: string | null;
  due_date: string | null;
  milestone_total: number;
  milestone_done: number;
  message_count: number;
  file_count: number;
  idea_count: number;
  task_total: number;
  task_done: number;
  github_repo_url?: string | null;
  github_owner?: string | null;
  github_repo?: string | null;
  process_status?: 'working' | 'paused' | 'stopped';
  last_synced_at?: string | null;
  github_meta?: Record<string, any>;
  commit_count?: number;
  push_count?: number;
  pr_count?: number;
  updated_at: string;
};

export type TeamTrackerMember = {
  user_id: string;
  name: string;
  email: string;
  employment_type: string;
  role_title: string | null;
  department_name: string | null;
  team_name: string | null;
  avatar_url: string | null;
  github_username: string | null;
  is_admin: boolean;
  attendance: {
    status: string;
    net_seconds: number;
    break_seconds: number;
    target_seconds: number;
    break_type: string | null;
    break_reason: string | null;
    open_started_at: string | null;
    week_net_seconds: number;
    week_days_worked: number;
  };
  task_counts: {
    total: number;
    active: number;
    in_progress: number;
    in_review: number;
    blocked: number;
    completed: number;
    overdue: number;
  };
  tasks: Array<{
    id: string;
    title: string;
    status: string;
    priority: string;
    category: string | null;
    due_at: string | null;
    no_deadline_reason: string | null;
    overdue: boolean;
    checklist_total: number;
    checklist_met: number;
  }>;
  git_events_count: number;
};

export type AssigneeOption = {
  id: string;
  name: string;
  email: string;
  employment_type: string;
  role_title: string | null;
  team_id: string | null;
  team_name: string | null;
  department_name: string | null;
  avatar_url: string | null;
  roles: string[];
  assignable?: boolean;
};

export type GitDayPoint = {
  day: string;
  label: string;
  commits: number;
  pushes: number;
  pulls: number;
  intern_events: number;
  additions: number;
  deletions: number;
  total: number;
};

export type GitChangeRecord = {
  id: string;
  event_type: 'commit' | 'push' | 'pull_request';
  sha: string | null;
  title: string;
  branch: string | null;
  repo?: string;
  project_name?: string;
  additions: number;
  deletions: number;
  files_changed: number;
  changed_files?: string[];
  html_url: string | null;
  state?: string | null;
  occurred_at: string | null;
};

export type InternGitSummary = {
  user_id: string;
  name: string;
  email: string;
  employment_type: string;
  role_title: string | null;
  avatar_url: string | null;
  github_username: string | null;
  commits: number;
  pushes: number;
  pulls: number;
  total_events: number;
  additions: number;
  deletions: number;
  files_changed: number;
  last_activity_at: string | null;
  repos: string[];
  recent_changes: GitChangeRecord[];
};

export type GithubAnalyticsResponse = {
  is_admin: boolean;
  days: number;
  connected_user: {
    user_id: string;
    name: string;
    employment_type: string;
    role_title: string | null;
    github_username: string | null;
    github_avatar_url: string | null;
    github_profile_url: string | null;
    github_connected_at: string | null;
  };
  repos: Array<{
    id: string;
    name: string;
    github_repo_url: string | null;
    github_owner: string | null;
    github_repo: string | null;
    process_status: 'working' | 'paused' | 'stopped';
    last_synced_at: string | null;
    github_meta?: Record<string, any>;
    has_webhook_secret?: boolean;
    webhook_path: string;
    commit_count: number;
    push_count: number;
    pr_count: number;
    additions: number;
    deletions: number;
    intern_commit_count: number;
  }>;
  personal_work: {
    counts: {
      commits: number;
      pushes: number;
      pulls: number;
      additions: number;
      deletions: number;
      files_changed: number;
      total_events: number;
    };
    series: GitDayPoint[];
    by_repo: Array<{ repo: string; project_name: string | null; commits: number; pushes: number; pulls: number; additions: number; deletions: number }>;
    recent_changes: GitChangeRecord[];
  };
  admin_analytics: null | {
    totals: {
      commits: number;
      pushes: number;
      pulls: number;
      additions: number;
      deletions: number;
      files_changed: number;
      intern_commits: number;
      intern_pushes: number;
      intern_pulls: number;
      active_interns: number;
      active_repos: number;
    };
    pr_states?: { open: number; merged: number; closed: number };
    series: GitDayPoint[];
    intern_records: InternGitSummary[];
    by_repo: Array<{
      project_id: string;
      project_name: string | null;
      repo: string;
      commits: number;
      pushes: number;
      pulls: number;
      intern_commits: number;
      intern_pushes: number;
      intern_pulls: number;
      additions: number;
      deletions: number;
    }>;
  };
};

export type AssistantCardStat = {
  label: string;
  value: string | number;
  tone?: 'ok' | 'warn' | 'bad' | 'neutral';
};

export type AssistantCardRow = {
  title: string;
  subtitle?: string;
  href?: string;
};

export type AssistantCard = {
  type: 'stats' | 'list' | string;
  title?: string;
  href?: string;
  stats?: AssistantCardStat[];
  rows?: AssistantCardRow[];
};

export type AssistantMessage = {
  id: string;
  role: 'user' | 'assistant';
  body: string;
  intent?: string | null;
  cards?: AssistantCard[];
  suggestions?: string[];
  created_at: string;
};

export type AssistantCommand = {
  command: string;
  hint: string;
};

export type OrgInviteItem = {
  id: string;
  email: string;
  employment_type: 'employee' | 'intern' | string;
  role_title: string | null;
  status: 'pending' | 'accepted' | 'revoked' | 'expired' | string;
  expires_at: string;
  created_at: string;
  accepted_at?: string | null;
  role_name?: string | null;
  department_name?: string | null;
  team_name?: string | null;
  invited_by_name?: string | null;
};

export type GithubRepoPreviewCommit = {
  sha: string;
  message: string;
  author: string;
  date: string;
};

export type GithubRepoPreviewPR = {
  number: number;
  title: string;
  state: 'open' | 'merged' | 'closed';
  merged_at?: string | null;
  html_url?: string;
};

export type GithubRepoPreviewContributor = {
  login: string;
  contributions: number;
  avatar_url?: string;
};

export type GithubRepoPreviewResponse = {
  full_name: string;
  description: string | null;
  default_branch: string;
  visibility: 'public' | 'private';
  stars: number;
  forks: number;
  open_issues: number;
  languages: Record<string, number>;
  recent_commits: GithubRepoPreviewCommit[];
  recent_prs: GithubRepoPreviewPR[];
  contributors: GithubRepoPreviewContributor[];
  rate_limit_remaining: number | null;
  already_linked: boolean;
  canonical_url: string;
};
