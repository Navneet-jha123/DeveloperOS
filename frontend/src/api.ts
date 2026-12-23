/**
 * Typed client for the Developer OS API.
 *
 * Everything the dashboard shows comes from these calls; there is no mock data.
 * The bearer token is kept in memory plus ``localStorage`` so a refresh does not
 * force a re-login on the laptop, and is never put in a URL.
 */

const TOKEN_KEY = "developer-os.token";
const BASE_KEY = "developer-os.baseUrl";

/** The backend runs on loopback by default; overridable for a paired device. */
export function getBaseUrl(): string {
  return localStorage.getItem(BASE_KEY) ?? "http://127.0.0.1:8000";
}

export function setBaseUrl(url: string): void {
  localStorage.setItem(BASE_KEY, url.replace(/\/+$/, ""));
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

type RequestOptions = {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  /** Skip the Authorization header (login and health only). */
  anonymous?: boolean;
};

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...options.headers,
  };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const token = getToken();
  if (token && !options.anonymous) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(`${getBaseUrl()}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch (cause) {
    throw new ApiError(
      0,
      "NETWORK_ERROR",
      "Cannot reach the backend. Is it running and are you on the same network?",
      cause,
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  const payload = text ? (JSON.parse(text) as unknown) : null;

  if (!response.ok) {
    const envelope = payload as { error?: { code?: string; message?: string; details?: unknown } };
    throw new ApiError(
      response.status,
      envelope?.error?.code ?? "UNKNOWN_ERROR",
      envelope?.error?.message ?? `Request failed with status ${response.status}`,
      envelope?.error?.details,
    );
  }

  return payload as T;
}

// ------------------------------------------------------------------- types

export type User = {
  id: string;
  username: string;
  display_name: string;
  role: string;
  last_login_at: string | null;
};

export type Me = {
  user: User;
  session_id: string;
  device_id: string | null;
  expires_at: string;
  is_device: boolean;
};

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };
export type SearchResult = { kind: "project" | "task" | "plan" | "memory" | "learning" | "execution" | "opportunity" | "document"; id: string; title: string; detail: string; updated_at: string };
export type OpenCodeAgent = { id: string; name: string; description: string; mode: "primary" | "all" };
export type AgentWorkflowAttempt = { ordinal: number; status: string; approval_id: string | null; execution_id: string | null; created_at: string; updated_at: string; execution_status: string | null; exit_reason: string | null; started_at: string | null; finished_at: string | null };
export type AgentWorkflowStep = { id: string; ordinal: number; title: string; prompt: string; agent: string; model_task_type: string | null; memory_ids: string[]; document_ids: string[]; auto_context: boolean; depends_on: number[]; status: string; attempt: number; approval_id: string | null; approval_status: string | null; execution_id: string | null; execution_status: string | null; opencode_session_id: string | null; attempts: AgentWorkflowAttempt[] };
export type AgentWorkflow = { id: string; project_id: string; title: string; workspace_path: string; status: string; session_id: string | null; created_by: string; created_at: string; updated_at: string; steps: AgentWorkflowStep[] };
export type Opportunity = { id: string; kind: string; title: string; organization: string; source_url: string; source_label: string; summary: string; deadline: string | null; eligibility: string; relevance_score: number; status: string; notes: string; project_id: string | null; preparation_plan_id: string | null; created_at: string; updated_at: string; reminder_id: string | null; reminder_due_at: string | null; reminder_status: "SCHEDULED" | "DELIVERED" | "CANCELLED" | null };
export type OpportunityDiscovery = { status: "AVAILABLE" | "STALE" | "UNAVAILABLE"; source: { id: string; name: string; api_url: string; documentation_url: string; attribution_required: boolean }; requested_at: string; attempted_at: string | null; checked_at: string | null; refreshed: boolean; items: { source_id: string; title: string; url: string; start_at: string | null; end_at: string | null; city: string | null; state: string | null; country: string | null; country_code: string | null; virtual: boolean | null; hybrid: boolean | null; apac: boolean | null; mlh_associated: boolean | null; application_deadline: null; eligibility: null; saved_opportunity_id: string | null }[]; limit: number; offset: number; total: number; truncated: boolean };
export type CreatorAccount = { id: string; platform: string; display_name: string; handle: string; profile_url: string; notes: string; created_at: string; updated_at: string };
export type CreatorContent = { id: string; account_id: string; account_name: string; platform: string; handle: string; profile_url: string; title: string; body: string; scheduled_at: string | null; scheduled_reminder_id: string | null; status: string; approval_id: string | null; approval_status: string | null; created_at: string; updated_at: string };
export type CreatorMetricSnapshot = { id: string; account_id: string; content_id: string | null; observed_at: string; followers: number | null; impressions: number | null; views: number | null; likes: number | null; comments: number | null; shares: number | null; clicks: number | null; notes: string; platform: string; account_name: string; handle: string; content_title: string | null; created_at: string };

export type Project = {
  id: string;
  key: string;
  name: string;
  description: string;
  status: string;
  created_at: string;
  updated_at: string;
};

export type ProjectPlan = { id: string; project_id: string; title: string; status: string; objective: string; evaluation: string; requirements: string[]; architecture: string; milestones: string[]; task_breakdown: { title: string; description?: string; priority?: string; dependencies?: number[] }[]; task_breakdown_locked: number; source_idea_id?: string | null; created_at: string; updated_at: string };
export type PlanProgress = {
  plan_id: string;
  phase: "NOT_STARTED" | "IN_PROGRESS" | "COMPLETED";
  handed_off: boolean;
  total: number;
  linked: number;
  completed: number;
  completion_percent: number;
  blocked: number;
  by_status: Record<string, number>;
  items: { ordinal: number; title: string; priority: string; status: string; task_id: string | null; updated_at: string | null; blocked: boolean; blocked_by: { ordinal: number; task_id: string | null; title: string | null; status: string }[] }[];
};
export type PlanRoadmap = {
  plan_id: string;
  project_id: string;
  generated_at: string;
  basis: "saved_task_dependencies";
  timeline_estimate: null;
  saved_milestones: string[];
  total: number;
  stage_count: number;
  stages: { stage: number; title: string; total: number; blocked: number; items: (PlanProgress["items"][number] & { stage: number })[] }[];
};
export type PlanRequirementQuestion = { id: string; label: string; prompt: string; required: boolean };
export type PlanRequirements = { plan_id: string; guide_version: number; questions: PlanRequirementQuestion[]; answers: Record<string, string>; answered_count: number; required_count: number; remaining_required: string[]; complete: boolean };
export type ProjectMemory = { id: string; project_id: string; kind: string; title: string; content: string; tags: string[]; source_uri: string | null; archived_at: string | null; created_at: string; updated_at: string };
export type ProjectMemoryRevision = { id: number; memory_id: string; project_id: string; revision: number; change_type: "BASELINE" | "CREATED" | "UPDATED" | "ARCHIVED"; kind: string; title: string; content: string; tags: string[]; source_uri: string | null; archived_at: string | null; actor: string; recorded_at: string };
export type ProjectMemoryExport = { format: "developer-os-project-memory"; version: 2; project: { id: string; key: string; name: string }; entries: (ProjectMemory & { created_by: string })[]; history: ProjectMemoryRevision[]; filename: string };
export type ProjectMemoryImportResult = { project_id: string; import_id: string; entry_count: number; history_count: number; id_map: Record<string, string>; already_imported: boolean };
export type IdeaStatus = "CAPTURED" | "REVIEWED" | "SELECTED" | "REJECTED" | "PROMOTED" | "ARCHIVED";
export type ProjectIdeaReview = { id: string; revision: number; idea_revision: number; problem_clarity: number; user_evidence: number; technical_feasibility: number; resource_fit: number; differentiation: number; rationale: string; reviewed_by: string; reviewed_at: string; score_percent: number; score_out_of_five: number; is_current: boolean };
export type ProjectIdea = { id: string; project_id: string | null; title: string; problem_statement: string; target_users: string; proposed_solution: string; evidence_notes: string; source_url: string | null; status: IdeaStatus; content_revision: number; decision_note: string; decided_by: string | null; decided_at: string | null; created_by: string; created_at: string; updated_at: string; latest_review: ProjectIdeaReview | null; review_history?: ProjectIdeaReview[] };
export type ProjectDocument = { id: string; relative_path: string; title: string; sha256: string; byte_count: number; modified_at: string | null; indexed_at: string };
export type ProjectDocumentSearchHit = { id: string; relative_path: string; title: string; sha256: string; indexed_at: string; snippet: string };
export type ProjectCodeFile = { id: string; relative_path: string; language: "python" | "javascript" | "typescript"; sha256: string; byte_count: number; modified_at: string | null; indexed_at: string; symbol_count: number };
export type ProjectCodeSymbol = { id: string; name: string; kind: "class" | "function" | "method" | "interface" | "type" | "enum" | "function_variable"; line: number; file_id: string; relative_path: string; language: ProjectCodeFile["language"]; indexed_at: string };
export type LearningSkill = { id: string; project_id: string | null; name: string; level: number; notes: string };
export type LearningResource = { id: string; title: string; provider: string; url: string; summary: string; topics: string[]; level: string; format: string; free_access: string; verified_free_on: string };
export type LearningResourceCatalog = { catalog_version: number; catalog_checked_on: string; query: string; skill: string; items: LearningResource[]; total: number; limit: number; offset: number };
export type LearningResourceRecommendation = LearningResource & { matched_skills: { id: string; name: string; level: number; latest_score: number | null }[]; matched_skill_count: number; priority_score: number };
export type LearningResourceRecommendations = { catalog_version: number; catalog_checked_on: string; personalized: boolean; basis: "saved_skill_names_levels_and_latest_assessment_scores"; project_id: string | null; items: LearningResourceRecommendation[]; total: number; limit: number; offset: number };
export type LearningSkillProgress = { skill_id: string; project_id: string | null; user_level: number; level_suggestion: { value: number | null; assessment_id: string | null; score: number | null; assessed_at: string | null; method: "latest_assessment_score_band_0_to_5" }; assessments: { total: number; with_completed_task_evidence: number }; reviews: { scheduled: number; completed: number; skipped: number; next_due_at: string | null } };
export type LearningPlanProgress = {
  plan_id: string;
  steps: { TODO: number; IN_PROGRESS: number; COMPLETED: number; SKIPPED: number; total: number; completion_percent: number };
  assessments: { total: number; with_completed_task_evidence: number; latest_score: number | null; latest_assessed_at: string | null };
  reviews: { SCHEDULED: number; COMPLETED: number; SKIPPED: number; next_due_at: string | null };
};
export type LearningExercise = { id: string; title: string; skill_tags: string[]; level: number; estimated_minutes: number; objective: string; instructions: string[]; acceptance_criteria: string[] };
export type LearningExerciseCatalog = { catalog_version: number; personalized: false; query: string; skill: string; level: number | null; items: LearningExercise[]; total: number; limit: number; offset: number };
export type LearningExerciseRecommendation = LearningExercise & { matched_skills: { id: string; name: string; level: number; latest_score: number | null }[]; matched_skill_count: number; priority_score: number };
export type LearningExerciseRecommendations = { catalog_version: number; personalized: boolean; basis: "saved_skill_names_levels_and_latest_assessment_scores"; project_id: string | null; items: LearningExerciseRecommendation[]; total: number; limit: number; offset: number };
export type LearningPlan = { id: string; project_id: string | null; skill_id: string | null; title: string; objective: string; status: string; target_date: string | null; progress?: LearningPlanProgress; steps?: { id: string; title: string; status: string; description: string; resource_url: string | null; due_at: string | null; task_id: string | null; exercise_id: string | null }[] };
export type LearningRevision = { id: string; skill_id: string; skill_name: string; plan_id: string | null; step_id: string | null; title: string; due_at: string; status: string; notes: string; completed_at: string | null; project_id: string | null; reminder_id: string | null; assessment_id?: string | null; review_quality?: number | null; interval_days?: number | null; ease_factor?: number | null; repetitions?: number | null };
export type LearningAssessment = { id: string; skill_id: string; skill_name: string; plan_id: string | null; task_id: string | null; task_title: string | null; score: number; summary: string; assessed_at: string; project_id: string | null; revision_id: string | null; review_due_at: string | null; review_status: string | null; is_latest: boolean };
export type LearningReviewSchedule = { revision: LearningRevision; review: { quality: number; repetitions: number; interval_days: number; ease_factor: number; next_due_at: string }; created: boolean };
export type Task = {
  id: string;
  project_id: string;
  module_key: string | null;
  title: string;
  description: string;
  status: string;
  priority: string;
  due_at: string | null;
  assigned_agent: string | null;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  result: Record<string, unknown>;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
  cancelled_at: string | null;
  allowed_transitions?: string[];
};

export type AgentStatus = {
  status: string;
  time: string;
  agent: {
    enabled: boolean;
    max_concurrency: number;
    running: number;
    accepting_work: boolean;
  };
  opencode: {
    available: boolean;
    version?: string;
    url?: string;
    reason?: string;
  };
  counts: Record<string, number>;
  schema_version: number;
};

export type Execution = {
  id: string;
  task_id: string;
  project_id: string;
  opencode_session_id: string | null;
  agent: string | null;
  model_task_type: string | null;
  model_id: string | null;
  model_provider: string | null;
  workspace_path: string;
  status: string;
  exit_reason: string | null;
  output_text: string;
  output_chars: number;
  changes_summary: unknown;
  created_at: string;
  dispatched_at: string | null;
  started_at: string | null;
  finished_at: string | null;
};

export type Approval = {
  id: string;
  operation: string | null;
  action: string;
  risk_level: string;
  status: string;
  parameters: Record<string, unknown>;
  fingerprint: string | null;
  reason: string;
  task_id: string | null;
  project_id: string | null;
  device_id: string | null;
  created_at: string;
  expires_at: string | null;
  decided_at: string | null;
  consumed_at: string | null;
  decision_note: string | null;
};

export type Device = {
  id: string;
  name: string;
  platform: string;
  token_preview: string;
  status: string;
  paired_at: string;
  last_seen_at: string | null;
  revoked_at: string | null;
};

export type Backup = {
  id: string;
  filename: string;
  target: string;
  status: string;
  bytes: number;
  sha256: string | null;
  schema_version: number | null;
  integrity_check: string | null;
  created_at: string;
  verified_at: string | null;
};

export type RecoveryDrillResult = {
  status: "PASS" | "REVIEW_REQUIRED" | "FAILED";
  created_at: string;
  backup: {
    id: string;
    status: string;
    bytes: number;
    integrity_check: string;
    restore_verified: boolean;
    verified_at: string | null;
  };
  checks: { id: string; status: "PASS" | "REVIEW_REQUIRED" | "FAILED"; detail: string }[];
  interrupted_operations: { tasks: number; executions: number; paused_workflows: number };
  live_database_replaced: false;
  next_action: string;
};

export type OpenCodeSession = {
  id: string;
  title: string;
  directory: string | null;
  agent: string | null;
  model_id: string | null;
  model_provider: string | null;
  outcome: string | null;
  created_at: number | null;
  updated_at: number | null;
  archived: boolean;
};
export type OpenCodePermissionRequest = {
  id: string;
  session_id: string;
  execution_id: string;
  task_id: string;
  project_id: string;
  action: string;
  resources: string[];
  message: string | null;
};
export type OpenCodePermissionDecision = "once" | "reject";
export type OpenCodeHistoryArchive = {
  session_id: string;
  title: string;
  message_count: number;
  payload_bytes: number;
  captured_at: string;
  complete: false;
  items: Record<string, unknown>[];
};
export type OpenCodeHistoryArchiveSummary = Omit<OpenCodeHistoryArchive, "complete" | "items">;
export type OpenCodeSessionUsage = {
  session_id: string;
  source: "OpenCode";
  available: boolean;
  reported_cost_usd: number | null;
  tokens: { input: number | null; output: number | null; reasoning: number | null; cache_read: number | null; cache_write: number | null };
};
export type OpenCodeUsageSnapshot = {
  session_id: string;
  model_provider: string | null;
  model_id: string | null;
  usage_available: boolean;
  observed_at: string;
  reported_cost_usd: number | null;
  tokens: OpenCodeSessionUsage["tokens"];
};
export type OpenCodeUsageTotals = {
  sessions: number;
  sessions_with_usage: number;
  sessions_with_cost: number;
  reported_cost_usd: number | null;
  sessions_with_tokens: number;
  tokens: OpenCodeSessionUsage["tokens"];
  last_synced_at: string | null;
};

export type QualityRun = { id: string; profile: string; status: string; command_label: string; exit_code: number | null; duration_ms: number; output_text: string; started_at: string; finished_at: string | null; actor: string; comparison: { change: "FIRST_RUN" | "REGRESSION" | "RECOVERED" | "CONTINUING_FAILURE" | "NO_CHANGE" | "STATUS_CHANGED"; previous_run_id: string | null; previous_status: string | null }; test_regression: { applicable: false } | { applicable: true; baseline_run_id: string | null; baseline_available: boolean; current_observed: boolean; current_failures: string[]; previous_failures: string[]; introduced: string[]; resolved: string[] }; diagnostics: { classification: string; summary: string; findings: string[]; next_step: string | null } };
export type QualityReport = { ready: boolean; basis: string; generated_at: string; checks: { profile: string; label: string; id: string | null; status: string; exit_code: number | null; duration_ms: number; started_at: string | null; finished_at: string | null }[] };
export type ReleaseRecord = { id: string; version: string; status: string; release_notes: string; build_target_id: string | null; build_target_name: string; artifact_bytes: number; sha256: string | null; rollback_to_id: string | null; rollback_note: string; artifact_available: boolean; started_at: string; finished_at: string | null; output_text?: string };
export type ReleaseBuildTarget = { id: string; name: string; workspace_path: string; build_system: "vite"; created_at: string; updated_at: string };
export type ReleaseRetentionCandidate = { id: string; version: string; artifact_bytes: number; started_at: string };
export type ReleaseRetentionPreview = { keep_last: number; candidate_count: number; candidate_bytes: number; skipped_unavailable_or_unsafe: number; has_more: boolean; preview_token: string; candidates: ReleaseRetentionCandidate[] };
export type QualityProfile = { id: string; label: string };
export type ModelInfo = { id: string; name: string; type: string; family: string | null; enabled: boolean; status: string; capabilities: { tools: boolean; input: string[]; output: string[] }; context_limit: number | null; output_limit: number | null; cost_usd_per_million: { input: number | null; output: number | null } };
export type ProviderInfo = { id: string; name: string; activation: string; connected: boolean; catalog_state: string; models: ModelInfo[] };
export type ModelCatalog = { providers: ProviderInfo[]; default: { providerID?: string; modelID?: string }; source: string; checked_at: string };
export type ModelTaskPolicy = { task_type: string; preferred_provider_id: string; preferred_model_id: string; fallback_provider_id: string | null; fallback_model_id: string | null; updated_at: string };
export type OpenCodeStatus = {
  available: boolean;
  version?: string;
  url?: string;
  pid?: number;
  hostname?: string;
  reason?: string;
};

export type HealthResponse = {
  status: string;
  app: string;
  version: string;
  environment: string;
};

export type ReadinessResponse = {
  status: string;
  database: {
    path: string;
    exists: boolean;
    schema_version: number;
    integrity: string;
  };
  version: string;
};
export type ResourceSnapshot = {
  platform: string;
  sampled_at: string;
  memory: { total_bytes: number | null; available_bytes: number | null; used_percent: number | null };
  storage: { total_bytes: number; used_bytes: number; free_bytes: number; used_percent: number | null; developer_os_bytes: number; database_bytes: number; database_wal_bytes: number; backup_bytes: number };
};
export type ResourceThresholdMetric = { threshold_percent: number; recovery_percent: number; breached: boolean; observed_percent: number | null; configured_at: string; last_transition_at: string | null };
export type ResourceThresholds = { metrics: { memory_used_percent: ResourceThresholdMetric | null; disk_used_percent: ResourceThresholdMetric | null }; configured_count: number; changed?: boolean };
export type ResourceThresholdTransition = { metric: "memory_used_percent" | "disk_used_percent"; state: "EXCEEDED" | "RECOVERED"; observed_percent: number; threshold_percent: number; recovery_percent: number };
export type ResourceSample = {
  id: number;
  sampled_at: string;
  memory_total_bytes: number | null;
  memory_available_bytes: number | null;
  memory_used_percent: number | null;
  disk_total_bytes: number;
  disk_used_bytes: number;
  disk_free_bytes: number;
  disk_used_percent: number | null;
  runtime_bytes: number;
  database_bytes: number;
  database_wal_bytes: number;
  backup_bytes: number;
};
export type ResourceSamplePage = { items: ResourceSample[]; limit: number; total_count: number; truncated: boolean };
export type SystemErrorKind = "task" | "execution" | "quality" | "release" | "agent_workflow_attempt";
export type SystemErrorItem = {
  id: string;
  kind: SystemErrorKind;
  status: string;
  occurred_at: string;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
};
export type SystemErrorPage = {
  items: SystemErrorItem[];
  limit: number;
  total_count: number;
  truncated: boolean;
  generated_at: string;
};
export type SystemErrorAcknowledgement = {
  source_kind: SystemErrorKind;
  source_id: string;
  failure_at: string;
  acknowledged_by: string;
  acknowledged_at: string;
  created: boolean;
};
export type AuditRecord = {
  id: number;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  outcome: string;
  source: string;
  created_at: string;
};
export type AuditPage = { items: AuditRecord[]; limit: number; offset: number; total_count: number; truncated: boolean };
export type DailyPriorityTask = {
  id: string;
  project_id: string;
  project_name: string | null;
  title: string;
  status: string;
  priority: string;
  assigned_agent: string | null;
  updated_at: string;
  due_at: string | null;
};
export type DailyPriorityDeadline = Omit<DailyPriorityTask, "due_at"> & {
  due_at: string;
  state: "OVERDUE" | "DUE_TODAY";
};
export type DailyPriorityReminder = {
  id: string;
  project_id: string | null;
  project_name: string | null;
  task_id: string | null;
  title: string;
  due_at: string;
  state: "OVERDUE" | "DUE_TODAY";
};
export type DailyPriorityCalendarEvent = {
  id: string;
  project_id: string | null;
  project_name: string | null;
  title: string;
  starts_at: string;
  ends_at: string;
  timezone_name: string;
  state: "UPCOMING" | "IN_PROGRESS" | "OVERDUE";
};
export type DailyPriorities = {
  local_date: string;
  timezone: string;
  generated_at: string;
  attention_tasks: DailyPriorityTask[];
  tasks_by_priority: DailyPriorityTask[];
  tasks_due: DailyPriorityDeadline[];
  reminders_due: DailyPriorityReminder[];
  calendar_events: DailyPriorityCalendarEvent[];
  counts: { attention_tasks: number; tasks_by_priority: number; tasks_due: number; reminders_due: number; calendar_events: number };
  truncated: { attention_tasks: boolean; tasks_by_priority: boolean; tasks_due: boolean; reminders_due: boolean; calendar_events: boolean };
};
export type CalendarEvent = { id: string; project_id: string | null; project_name: string | null; title: string; description: string; starts_at: string; ends_at: string; timezone_name: string; status: "SCHEDULED" | "COMPLETED" | "CANCELLED"; created_by: string; created_at: string; updated_at: string; completed_at: string | null; cancelled_at: string | null };

export type TaskEvent = {
  id: number;
  task_id: string;
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  actor: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
};

export type EventItem = {
  seq: number;
  channel: string;
  type: string;
  execution_id: string | null;
  task_id: string | null;
  payload: Record<string, unknown>;
  created_at?: string;
};

export type NotificationItem = {
  id: string;
  event_seq: number;
  category: "approval" | "execution" | "quality" | "release" | "reminder" | "task" | "system";
  tone: "info" | "ok" | "warn" | "danger";
  title: string;
  body: string;
  source_type: string;
  source_id: string | null;
  created_at: string;
  read_at: string | null;
  dismissed_at: string | null;
};
export type ReminderItem = {
  id: string;
  project_id: string | null;
  task_id: string | null;
  opportunity_id: string | null;
  created_by: string;
  title: string;
  body: string;
  due_at: string;
  status: "SCHEDULED" | "DELIVERED" | "CANCELLED";
  created_at: string;
  updated_at: string;
  delivered_at: string | null;
  cancelled_at: string | null;
  delivery_event_seq: number | null;
};
export type ReminderPage = { items: ReminderItem[]; total: number; limit: number; offset: number };
export type NotificationPage = {
  items: NotificationItem[];
  total: number;
  unread_count: number;
  limit: number;
  offset: number;
};

export type ApprovalRequired = {
  approval_id: string;
  fingerprint: string;
  risk: string;
  expires_at: string;
};

// ------------------------------------------------------------------ endpoints

export const api = {
  search: (query: string, limit = 8) =>
    request<{ query: string; items: SearchResult[] }>(`/api/v1/search?q=${encodeURIComponent(query)}&limit=${limit}`),
  // auth
  login: (username: string, password: string) =>
    request<{ token: string; expires_at: string; user: User }>("/api/v1/auth/login", {
      method: "POST",
      body: { username, password },
      anonymous: true,
    }),
  logout: () => request<void>("/api/v1/auth/logout", { method: "POST" }),
  me: () => request<Me>("/api/v1/auth/me"),

  // status
  agentHealth: () =>
    request<{ status: string; schema_version: number }>("/api/v1/agent/health", {
      anonymous: true,
    }),
  agentStatus: () => request<AgentStatus>("/api/v1/agent/status"),

  health: () => request<HealthResponse>("/api/v1/health", { anonymous: true }),
  readiness: () => request<ReadinessResponse>("/api/v1/health/ready"),
  resources: () => request<ResourceSnapshot>("/api/v1/system/resources"),
  resourceThresholds: () => request<ResourceThresholds>("/api/v1/system/resources/thresholds"),
  updateResourceThresholds: (body: Partial<{ memory_used_percent: number | null; disk_used_percent: number | null }>) => request<ResourceThresholds>("/api/v1/system/resources/thresholds", { method: "PATCH", body }),
  sampleResources: () => request<ResourceSnapshot & { id: number; alerts: ResourceThresholdTransition[] }>("/api/v1/system/resources/samples", { method: "POST" }),
  resourceSamples: (limit = 50) => request<ResourceSamplePage>(`/api/v1/system/resources/samples?limit=${encodeURIComponent(String(limit))}`),
  recoveryDrill: (confirm: string) =>
    request<RecoveryDrillResult>("/api/v1/system/recovery/drill", { method: "POST", body: { confirm } }),
  systemAudit: (limit = 50, offset = 0) => request<AuditPage>(`/api/v1/system/audit?limit=${encodeURIComponent(String(limit))}&offset=${encodeURIComponent(String(offset))}`),
  dailyPriorities: () => request<DailyPriorities>("/api/v1/system/priorities/today"),
  calendarEvents: (start: string, end: string, eventStatus?: CalendarEvent["status"]) => {
    const query = new URLSearchParams({ start, end });
    if (eventStatus) query.set("status", eventStatus);
    return request<{ items: CalendarEvent[]; total: number; limit: number; offset: number; range: { start: string; end: string } }>(`/api/v1/calendar/events?${query.toString()}`);
  },
  createCalendarEvent: (body: { title: string; description: string; starts_at: string; ends_at: string; timezone_name: string; project_id: string | null }) => request<CalendarEvent>("/api/v1/calendar/events", { method: "POST", body }),
  updateCalendarEvent: (id: string, body: Partial<{ title: string; description: string; starts_at: string; ends_at: string; timezone_name: string; project_id: string | null }>) => request<CalendarEvent>(`/api/v1/calendar/events/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  completeCalendarEvent: (id: string) => request<CalendarEvent>(`/api/v1/calendar/events/${encodeURIComponent(id)}/complete`, { method: "POST" }),
  cancelCalendarEvent: (id: string) => request<CalendarEvent>(`/api/v1/calendar/events/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  systemErrors: (unacknowledgedOnly = false, limit = 50) =>
    request<SystemErrorPage>(`/api/v1/system/errors?unacknowledged_only=${unacknowledgedOnly}&limit=${limit}`),
  acknowledgeSystemError: (kind: SystemErrorKind, id: string) =>
    request<SystemErrorAcknowledgement>(`/api/v1/system/errors/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/acknowledge`, { method: "POST" }),
  opencodeStatus: () => request<OpenCodeStatus>("/api/v1/opencode/status"),

  qualityProfiles: () => request<QualityProfile[]>("/api/v1/quality/profiles"),
  qualityRuns: () => request<{ items: QualityRun[]; total: number }>("/api/v1/quality/runs"),
  qualityReport: () => request<QualityReport>("/api/v1/quality/report"),
  releases: () => request<{ items: ReleaseRecord[]; total: number }>("/api/v1/releases"),
  release: (id: string) => request<ReleaseRecord>(`/api/v1/releases/${encodeURIComponent(id)}`),
  createRelease: (version?: string, releaseNotes = "", buildTargetId?: string) => request<ReleaseRecord>("/api/v1/releases", { method: "POST", body: { ...(version ? { version } : {}), ...(buildTargetId ? { build_target_id: buildTargetId } : {}), release_notes: releaseNotes } }),
  releaseBuildTargets: () => request<{ items: ReleaseBuildTarget[]; total: number }>("/api/v1/releases/targets"),
  createReleaseBuildTarget: (body: Pick<ReleaseBuildTarget, "name" | "workspace_path">) => request<ReleaseBuildTarget>("/api/v1/releases/targets", { method: "POST", body }),
  updateReleaseBuildTarget: (id: string, body: Pick<ReleaseBuildTarget, "name" | "workspace_path">) => request<ReleaseBuildTarget>(`/api/v1/releases/targets/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteReleaseBuildTarget: (id: string) => request<{ id: string; deleted: boolean }>(`/api/v1/releases/targets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  releaseRetention: () => request<ReleaseRetentionPreview>("/api/v1/releases/retention"),
  setReleaseRetention: (keepLast: number) => request<{ keep_last: number }>("/api/v1/releases/retention", { method: "PUT", body: { keep_last: keepLast } }),
  pruneReleaseArtifacts: (previewToken: string) => request<{ removed_count: number; removed_bytes: number; skipped_unavailable_or_unsafe: number; keep_last: number; has_more: boolean }>("/api/v1/releases/retention/prune", { method: "POST", body: { confirm: true, preview_token: previewToken } }),
  releaseArtifact: async (id: string) => {
    const token = getToken();
    const response = await fetch(`${getBaseUrl()}/api/v1/releases/${encodeURIComponent(id)}/artifact`, {
      headers: token ? { Authorization: `Bearer ${token}`, Accept: "application/zip" } : { Accept: "application/zip" },
    });
    if (!response.ok) {
      const text = await response.text();
      const payload = text ? JSON.parse(text) as { error?: { code?: string; message?: string } } : null;
      throw new ApiError(response.status, payload?.error?.code ?? "UNKNOWN_ERROR", payload?.error?.message ?? "Artifact download failed");
    }
    return response.blob();
  },
  opportunities: (status?: string) => request<{ items: Opportunity[]; total: number }>(`/api/v1/opportunities${status ? `?status=${encodeURIComponent(status)}` : ""}`),
  discoverOpportunities: (query?: string, limit = 50, offset = 0) => {
    const params = new URLSearchParams({ limit: String(limit) });
    params.set("offset", String(offset));
    if (query?.trim()) params.set("query", query.trim());
    return request<OpportunityDiscovery>(`/api/v1/opportunities/discover?${params}`);
  },
  createOpportunity: (body: { kind: string; title: string; organization: string; source_url: string; source_label: string; summary: string; deadline?: string | null; eligibility: string; relevance_score: number; notes: string }) => request<Opportunity>("/api/v1/opportunities", { method: "POST", body }),
  updateOpportunity: (id: string, body: Partial<Pick<Opportunity, "status" | "eligibility" | "relevance_score" | "notes" | "deadline" | "project_id" | "preparation_plan_id">>) => request<Opportunity>(`/api/v1/opportunities/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  creatorAccounts: () => request<CreatorAccount[]>("/api/v1/creator/accounts"),
  createCreatorAccount: (body: { platform: string; display_name: string; handle: string; profile_url: string; notes: string }) => request<CreatorAccount>("/api/v1/creator/accounts", { method: "POST", body }),
  creatorContent: () => request<{ items: CreatorContent[]; total: number }>("/api/v1/creator/content"),
  createCreatorContent: (body: { account_id: string; title: string; body: string; scheduled_at?: string | null }) => request<CreatorContent>("/api/v1/creator/content", { method: "POST", body }),
  creatorMetrics: (params: { account_id?: string; content_id?: string; limit?: number; offset?: number } = {}) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) if (value !== undefined) query.set(key, String(value));
    const search = query.toString();
    return request<{ items: CreatorMetricSnapshot[]; total: number; limit: number; offset: number; truncated: boolean }>(`/api/v1/creator/metrics${search ? `?${search}` : ""}`);
  },
  createCreatorMetric: (body: { account_id: string; content_id?: string | null; observed_at?: string; followers?: number | null; impressions?: number | null; views?: number | null; likes?: number | null; comments?: number | null; shares?: number | null; clicks?: number | null; notes?: string }) => request<CreatorMetricSnapshot>("/api/v1/creator/metrics", { method: "POST", body }),
  requestPublishApproval: (id: string) => request<{ content: CreatorContent; approval_id: string; external_publish_supported: false }>(`/api/v1/creator/content/${encodeURIComponent(id)}/request-publish-approval`, { method: "POST" }),
  qualityRun: (id: string) => request<QualityRun>(`/api/v1/quality/runs/${encodeURIComponent(id)}`),
  startQualityRun: (profile: string) => request<QualityRun>("/api/v1/quality/runs", { method: "POST", body: { profile } }),
  modelCatalog: () => request<ModelCatalog>("/api/v1/opencode/providers/models"),
  opencodePermissions: () => request<{ items: OpenCodePermissionRequest[]; total: number; source: "OpenCode"; checked_at: string }>("/api/v1/opencode/permissions"),
  replyOpenCodePermission: (requestId: string, decision: OpenCodePermissionDecision) =>
    request<{ request_id: string; execution_id: string; decision: OpenCodePermissionDecision; replied: boolean }>(
      `/api/v1/opencode/permissions/${encodeURIComponent(requestId)}/reply`,
      { method: "POST", body: { decision } },
    ),
  modelPolicies: () => request<{ items: ModelTaskPolicy[] }>("/api/v1/opencode/model-policies"),
  putModelPolicy: (taskType: string, body: Omit<ModelTaskPolicy, "task_type" | "updated_at">) =>
    request<ModelTaskPolicy>(`/api/v1/opencode/model-policies/${encodeURIComponent(taskType)}`, { method: "PUT", body }),
  deleteModelPolicy: (taskType: string) =>
    request<{ task_type: string; deleted: boolean }>(`/api/v1/opencode/model-policies/${encodeURIComponent(taskType)}`, { method: "DELETE" }),
  switchSessionModel: (sessionId: string, providerId: string, modelId: string) => request<{ session_id: string; provider_id: string; model_id: string; changed: boolean }>(`/api/v1/opencode/sessions/${encodeURIComponent(sessionId)}/model`, { method: "POST", body: { provider_id: providerId, model_id: modelId } }),
  renameOpenCodeSession: (sessionId: string, title: string) => request<OpenCodeSession & { changed: boolean }>(`/api/v1/opencode/sessions/${encodeURIComponent(sessionId)}`, { method: "PATCH", body: { title } }),
  setOpenCodeSessionArchived: (sessionId: string, archived: boolean) => request<{ session_id: string; archived: boolean; changed: boolean }>(`/api/v1/opencode/sessions/${encodeURIComponent(sessionId)}/archive`, { method: "PATCH", body: { archived } }),
  // projects and tasks
  projects: () => request<Page<Project>>("/api/v1/projects"),
  project: (id: string) => request<Project & { task_counts: Record<string, number>; open_task_count: number }>(`/api/v1/projects/${id}`),
  createProject: (name: string, description = "") =>
    request<Project>("/api/v1/projects", { method: "POST", body: { name, description } }),
  archiveProject: (id: string, force = false) =>
    request<Project>(`/api/v1/projects/${id}/archive?force=${force}`, { method: "POST" }),
  tasks: () => request<Page<Task>>("/api/v1/tasks"),
  createTask: (projectId: string, title: string, dueAt: string | null = null) =>
    request<Task>(`/api/v1/tasks?project_id=${encodeURIComponent(projectId)}`, {
      method: "POST",
      body: { title, due_at: dueAt },
    }),
  updateTask: (id: string, body: { due_at: string | null }) =>
    request<Task>(`/api/v1/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  transitionTask: (id: string, status: string, message = "") =>
    request<Task>(`/api/v1/tasks/${id}/transition`, {
      method: "POST",
      body: { status, message, actor: "user" },
    }),
  cancelTask: (id: string, reason = "") =>
    request<Task>(`/api/v1/tasks/${id}/cancel`, {
      method: "POST",
      body: { reason, actor: "user" },
    }),
  taskEvents: (id: string) => request<TaskEvent[]>(`/api/v1/tasks/${id}/events`),

  // planning, project memory and learning
  ideas: (projectId?: string, status?: IdeaStatus, limit = 50, offset = 0) => {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (projectId) query.set("project_id", projectId);
    if (status) query.set("status", status);
    return request<{ items: ProjectIdea[]; total: number; limit: number; offset: number }>(`/api/v1/ideas?${query.toString()}`);
  },
  idea: (id: string) => request<ProjectIdea & { review_history: ProjectIdeaReview[] }>(`/api/v1/ideas/${encodeURIComponent(id)}`),
  createIdea: (body: { title: string; problem_statement: string; target_users?: string; proposed_solution?: string; evidence_notes?: string; source_url?: string | null; project_id?: string | null }) => request<ProjectIdea>("/api/v1/ideas", { method: "POST", body }),
  updateIdea: (id: string, body: Partial<Pick<ProjectIdea, "title" | "problem_statement" | "target_users" | "proposed_solution" | "evidence_notes" | "source_url" | "project_id">>) => request<ProjectIdea>(`/api/v1/ideas/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  reviewIdea: (id: string, body: Pick<ProjectIdeaReview, "problem_clarity" | "user_evidence" | "technical_feasibility" | "resource_fit" | "differentiation" | "rationale">) => request<ProjectIdea & { review_history: ProjectIdeaReview[] }>(`/api/v1/ideas/${encodeURIComponent(id)}/reviews`, { method: "POST", body }),
  decideIdea: (id: string, status: Extract<IdeaStatus, "SELECTED" | "REJECTED" | "ARCHIVED">, note = "") => request<ProjectIdea>(`/api/v1/ideas/${encodeURIComponent(id)}/decision`, { method: "POST", body: { status, note } }),
  promoteIdea: (id: string, body: { project_id: string; title?: string; objective?: string; requirements?: string[]; architecture?: string; milestones?: string[] }) => request<{ idea: ProjectIdea; plan_id: string; created: boolean }>(`/api/v1/ideas/${encodeURIComponent(id)}/promote`, { method: "POST", body }),
  plans: (projectId: string) => request<ProjectPlan[]>(`/api/v1/projects/${encodeURIComponent(projectId)}/plans`),
  createPlan: (projectId: string, body: { title: string; objective: string; tasks: { title: string; description?: string; priority: string; dependencies: number[] }[] }) => request<ProjectPlan>(`/api/v1/projects/${encodeURIComponent(projectId)}/plans`, { method: "POST", body }),
  handoffPlan: (id: string) => request<{ plan_id: string; tasks: { id: string; title: string; status: string; priority?: string; depends_on_plan_steps?: number[] }[] }>(`/api/v1/plans/${encodeURIComponent(id)}/handoff`, { method: "POST" }),
  planProgress: (id: string) => request<PlanProgress>(`/api/v1/plans/${encodeURIComponent(id)}/progress`),
  planRoadmap: (id: string) => request<PlanRoadmap>(`/api/v1/plans/${encodeURIComponent(id)}/roadmap`),
  planRequirements: (id: string) => request<PlanRequirements>(`/api/v1/plans/${encodeURIComponent(id)}/requirements`),
  savePlanRequirements: (id: string, answers: Record<string, string>) => request<PlanRequirements & { changed: boolean }>(`/api/v1/plans/${encodeURIComponent(id)}/requirements`, { method: "PUT", body: { answers } }),
  projectMemory: (projectId: string, q = "") => request<ProjectMemory[]>(`/api/v1/projects/${encodeURIComponent(projectId)}/memory${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  exportProjectMemory: (projectId: string) => request<ProjectMemoryExport>(`/api/v1/projects/${encodeURIComponent(projectId)}/memory/export`),
  importProjectMemory: (projectId: string, body: ProjectMemoryExport) => request<ProjectMemoryImportResult>(`/api/v1/projects/${encodeURIComponent(projectId)}/memory/import`, { method: "POST", body }),
  memoryHistory: (id: string, limit = 50, offset = 0) => request<{ items: ProjectMemoryRevision[]; total: number; limit: number; offset: number }>(`/api/v1/memory/${encodeURIComponent(id)}/history?limit=${limit}&offset=${offset}`),
  createMemory: (projectId: string, body: { kind: string; title: string; content: string; tags: string[]; source_uri?: string | null }) => request<ProjectMemory>(`/api/v1/projects/${encodeURIComponent(projectId)}/memory`, { method: "POST", body }),
  updateMemory: (id: string, body: { kind: string; title: string; content: string; tags: string[]; source_uri?: string | null }) => request<ProjectMemory>(`/api/v1/memory/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  archiveMemory: (id: string) => request<ProjectMemory>(`/api/v1/memory/${encodeURIComponent(id)}/archive`, { method: "POST" }),
  indexProjectDocuments: (projectId: string, workspacePath: string) => request<{ project_id: string; indexed_count: number; unchanged_count: number; skipped_count: number; truncated: boolean }>(`/api/v1/projects/${encodeURIComponent(projectId)}/documents/index`, { method: "POST", body: { workspace_path: workspacePath } }),
  projectDocuments: (projectId: string, limit = 50, offset = 0) => request<{ items: ProjectDocument[]; total: number; limit: number; offset: number }>(`/api/v1/projects/${encodeURIComponent(projectId)}/documents?limit=${limit}&offset=${offset}`),
  searchProjectDocuments: (projectId: string, query: string, limit = 20) => request<{ project_id: string; query: string; items: ProjectDocumentSearchHit[]; count: number }>(`/api/v1/projects/${encodeURIComponent(projectId)}/documents/search?query=${encodeURIComponent(query)}&limit=${limit}`),
  projectDocument: (projectId: string, documentId: string) => request<ProjectDocument & { content: string }>(`/api/v1/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}`),
  indexProjectCode: (projectId: string, workspacePath: string) => request<{ project_id: string; indexed_count: number; unchanged_count: number; symbol_count: number; skipped_count: number; truncated: boolean }>(`/api/v1/projects/${encodeURIComponent(projectId)}/code-index/index`, { method: "POST", body: { workspace_path: workspacePath } }),
  projectCodeFiles: (projectId: string, limit = 50, offset = 0) => request<{ project_id: string; items: ProjectCodeFile[]; total: number; limit: number; offset: number }>(`/api/v1/projects/${encodeURIComponent(projectId)}/code-index?limit=${limit}&offset=${offset}`),
  searchProjectCode: (projectId: string, query: string, limit = 20) => request<{ project_id: string; query: string; items: ProjectCodeSymbol[]; count: number }>(`/api/v1/projects/${encodeURIComponent(projectId)}/code-index/search?query=${encodeURIComponent(query)}&limit=${limit}`),
  projectCodeFile: (projectId: string, fileId: string) => request<Omit<ProjectCodeFile, "symbol_count"> & { is_current: boolean; symbols: Omit<ProjectCodeSymbol, "file_id" | "relative_path" | "language" | "indexed_at">[] }>(`/api/v1/projects/${encodeURIComponent(projectId)}/code-index/${encodeURIComponent(fileId)}`),
  skills: (projectId?: string) => request<LearningSkill[]>(`/api/v1/learning/skills${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  learningResources: (query?: string, skill?: string, limit = 25, offset = 0) => request<LearningResourceCatalog>(`/api/v1/learning/resources?limit=${limit}&offset=${offset}${query ? `&query=${encodeURIComponent(query)}` : ""}${skill ? `&skill=${encodeURIComponent(skill)}` : ""}`),
  recommendedLearningResources: (projectId?: string, limit = 25, offset = 0) => request<LearningResourceRecommendations>(`/api/v1/learning/resources/recommended?limit=${limit}&offset=${offset}${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ""}`),
  learningExercises: (query?: string, skill?: string, level?: number, limit = 25, offset = 0) => request<LearningExerciseCatalog>(`/api/v1/learning/exercises?limit=${limit}&offset=${offset}${query ? `&query=${encodeURIComponent(query)}` : ""}${skill ? `&skill=${encodeURIComponent(skill)}` : ""}${level !== undefined ? `&level=${level}` : ""}`),
  recommendedLearningExercises: (projectId?: string, limit = 25, offset = 0) => request<LearningExerciseRecommendations>(`/api/v1/learning/exercises/recommended?limit=${limit}&offset=${offset}${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ""}`),
  addLearningExerciseToPlan: (planId: string, exerciseId: string) => request<{ step: LearningPlan["steps"] extends (infer T)[] | undefined ? T : never; exercise: LearningExercise; created: boolean }>(`/api/v1/learning/plans/${encodeURIComponent(planId)}/exercises/${encodeURIComponent(exerciseId)}`, { method: "POST" }),
  learningSkillProgress: (id: string) => request<LearningSkillProgress>(`/api/v1/learning/skills/${encodeURIComponent(id)}/progress`),
  createSkill: (body: { name: string; project_id?: string | null; level: number; notes: string }) => request<LearningSkill>("/api/v1/learning/skills", { method: "POST", body }),
  learningPlan: (id: string) => request<LearningPlan>(`/api/v1/learning/plans/${encodeURIComponent(id)}`),
  learningPlanProgress: (id: string) => request<LearningPlanProgress>(`/api/v1/learning/plans/${encodeURIComponent(id)}/progress`),
  learningPlans: (projectId?: string) => request<LearningPlan[]>(`/api/v1/learning/plans${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  createLearningPlan: (body: { title: string; objective: string; project_id?: string | null; skill_id?: string | null }) => request<LearningPlan>("/api/v1/learning/plans", { method: "POST", body }),
  addLearningStep: (id: string, title: string, extra: { description?: string; resource_url?: string; due_at?: string } = {}) => request<{ id: string; title: string; status: string }>(`/api/v1/learning/plans/${encodeURIComponent(id)}/steps`, { method: "POST", body: { title, ...extra } }),
  updateLearningStep: (id: string, status: string) => request<{ id: string; title: string; status: string }>(`/api/v1/learning/steps/${encodeURIComponent(id)}`, { method: "PATCH", body: { status } }),
  createTaskFromLearningStep: (id: string) => request<{ task: Task; created: boolean }>(`/api/v1/learning/steps/${encodeURIComponent(id)}/task`, { method: "POST" }),
  learningRevisions: (projectId?: string) => request<LearningRevision[]>(`/api/v1/learning/revisions${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  createLearningRevision: (body: { skill_id: string; plan_id?: string; step_id?: string; title: string; due_at: string; notes?: string }) => request<LearningRevision>("/api/v1/learning/revisions", { method: "POST", body }),
  updateLearningRevision: (id: string, status: "COMPLETED" | "SKIPPED") => request<LearningRevision>(`/api/v1/learning/revisions/${encodeURIComponent(id)}`, { method: "PATCH", body: { status } }),
  learningAssessments: (projectId?: string) => request<LearningAssessment[]>(`/api/v1/learning/assessments${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  createLearningAssessment: (body: { skill_id: string; plan_id?: string; task_id?: string; score: number; summary: string }) => request<LearningAssessment>("/api/v1/learning/assessments", { method: "POST", body }),
  scheduleLearningReview: (assessmentId: string) => request<LearningReviewSchedule>(`/api/v1/learning/assessments/${encodeURIComponent(assessmentId)}/schedule-review`, { method: "POST" }),
  // opencode
  opencodeSessions: (limit = 20, archived?: boolean) =>
    request<{ items: OpenCodeSession[]; total: number }>(
      `/api/v1/opencode/sessions?limit=${limit}${archived === undefined ? "" : `&archived=${archived}`}`,
    ),
  opencodeSessionUsage: (id: string) =>
    request<OpenCodeSessionUsage>(`/api/v1/opencode/sessions/${encodeURIComponent(id)}/usage`),
  opencodeUsage: (limit = 50, offset = 0) =>
    request<{ items: OpenCodeUsageSnapshot[]; limit: number; offset: number; total_count: number; truncated: boolean; totals: OpenCodeUsageTotals }>(
      `/api/v1/opencode/usage?limit=${limit}&offset=${offset}`,
    ),
  syncOpenCodeUsage: (limit = 50) =>
    request<{ synced_sessions: number; sessions_with_usage: number; observed_at: string; totals: OpenCodeUsageTotals }>(
      `/api/v1/opencode/usage/sync?limit=${limit}`,
      { method: "POST" },
    ),
  captureOpenCodeHistory: (sessionId: string) => request<OpenCodeHistoryArchive>(
    `/api/v1/opencode/sessions/${encodeURIComponent(sessionId)}/history-archive`, { method: "POST" },
  ),
  opencodeHistoryArchives: (limit = 50, offset = 0) => request<{ items: OpenCodeHistoryArchiveSummary[]; total: number }>(
    `/api/v1/opencode/history-archives?limit=${limit}&offset=${offset}`,
  ),
  opencodeHistoryArchive: (sessionId: string) => request<OpenCodeHistoryArchive>(
    `/api/v1/opencode/history-archives/${encodeURIComponent(sessionId)}`,
  ),
  deleteOpenCodeHistoryArchive: (sessionId: string) => request<{ session_id: string; deleted: boolean }>(
    `/api/v1/opencode/history-archives/${encodeURIComponent(sessionId)}`, { method: "DELETE" },
  ),
  opencodeAgents: (workspacePath?: string) =>
    request<{ items: OpenCodeAgent[]; source: string; checked_at: string }>(
      `/api/v1/opencode/agents${workspacePath ? `?workspace_path=${encodeURIComponent(workspacePath)}` : ""}`,
    ),
  agentWorkflows: () => request<{ items: AgentWorkflow[]; total: number; limit: number; offset: number }>("/api/v1/agent/workflows"),
  createAgentWorkflow: (body: { project_id: string; workspace_path: string; title: string; steps: { title: string; prompt: string; agent: string; model_task_type?: string | null; memory_ids?: string[]; document_ids?: string[]; auto_context?: boolean; depends_on: number[] }[] }) => request<AgentWorkflow>("/api/v1/agent/workflows", { method: "POST", body }),
  agentWorkflow: (id: string) => request<AgentWorkflow>(`/api/v1/agent/workflows/${encodeURIComponent(id)}`),
  dispatchAgentWorkflow: (id: string, approvalId?: string) => request<AgentWorkflow>(`/api/v1/agent/workflows/${encodeURIComponent(id)}/dispatch`, { method: "POST", body: approvalId ? { approval_id: approvalId } : {} }),
  retryAgentWorkflow: (id: string) => request<AgentWorkflow>(`/api/v1/agent/workflows/${encodeURIComponent(id)}/retry`, { method: "POST" }),

  // executions
  executions: () => request<Page<Execution>>("/api/v1/executions"),
  syncExecution: (id: string) => request<Execution>(`/api/v1/executions/${encodeURIComponent(id)}/sync`, { method: "POST" }),
  execution: (id: string) => request<Execution>(`/api/v1/executions/${id}`),
  cancelExecution: (id: string) =>
    request<Execution>(`/api/v1/executions/${id}/cancel`, { method: "POST" }),
  executionEvents: (id: string) =>
    request<{ items: EventItem[] }>(`/api/v1/executions/${id}/events`),
  submitExecution: (
    body: {
      project_id: string;
      workspace_path: string;
      prompt: string;
      session_id?: string;
      agent?: string;
      memory_ids?: string[];
      document_ids?: string[];
      auto_context?: boolean;
      model_task_type?: string;
      title?: string;
      approval_id?: string;
    },
    idempotencyKey: string,
  ) =>
    request<Execution>("/api/v1/executions", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idempotencyKey },
    }),

  // approvals
  approvals: (status?: string) =>
    request<Page<Approval>>(`/api/v1/approvals${status ? `?status=${status}` : ""}`),
  approve: (id: string, note = "") =>
    request<Approval>(`/api/v1/approvals/${id}/approve`, { method: "POST", body: { note } }),
  reject: (id: string, note = "") =>
    request<Approval>(`/api/v1/approvals/${id}/reject`, { method: "POST", body: { note } }),
  cancelApproval: (id: string, note = "") =>
    request<Approval>(`/api/v1/approvals/${id}/cancel`, { method: "POST", body: { note } }),

  // devices
  devices: () => request<Device[]>("/api/v1/devices"),
  pairingCode: () =>
    request<{ code: string; expires_at: string; instructions: string }>(
      "/api/v1/pairing/code",
      { method: "POST" },
    ),
  revokeDevice: (id: string) =>
    request<Device>(`/api/v1/devices/${id}`, { method: "DELETE" }),

  // events
  events: (since = 0) =>
    request<{ items: EventItem[]; latest_seq: number; count: number }>(
      `/api/v1/events?since=${since}`,
    ),

  // persistent notification inbox
  notifications: (unreadOnly = false, limit = 50, offset = 0) =>
    request<NotificationPage>(`/api/v1/notifications?unread_only=${unreadOnly}&limit=${limit}&offset=${offset}`),
  readNotification: (id: string) =>
    request<NotificationItem>(`/api/v1/notifications/${encodeURIComponent(id)}/read`, { method: "POST" }),
  dismissNotification: (id: string) =>
    request<NotificationItem>(`/api/v1/notifications/${encodeURIComponent(id)}/dismiss`, { method: "POST" }),
  readAllNotifications: () =>
    request<{ updated_count: number }>("/api/v1/notifications/read-all", { method: "POST" }),

  // durable one-shot reminders
  reminders: (status?: ReminderItem["status"], limit = 50, offset = 0) =>
    request<ReminderPage>(`/api/v1/reminders?${status ? `status=${encodeURIComponent(status)}&` : ""}limit=${limit}&offset=${offset}`),
  createReminder: (body: { title: string; body?: string; due_at: string; project_id?: string | null; task_id?: string | null; opportunity_id?: string | null }) =>
    request<ReminderItem>("/api/v1/reminders", { method: "POST", body }),
  cancelReminder: (id: string) =>
    request<ReminderItem>(`/api/v1/reminders/${encodeURIComponent(id)}/cancel`, { method: "POST" }),

  // backups
  backups: () => request<{ items: Backup[]; total: number }>("/api/v1/backups"),
  createBackup: (reason = "manual") =>
    request<Backup>("/api/v1/backups", { method: "POST", body: { reason } }),
  verifyBackup: (id: string) =>
    request<{ id: string; verified: boolean; integrity_check: string; hash_match: boolean }>(
      `/api/v1/backups/${id}/verify`,
      { method: "POST" },
    ),
  restoreBackup: (id: string) =>
    request<{ restored: boolean; safety_copy: string; restart_required: boolean }>(
      `/api/v1/backups/${id}/restore`,
      { method: "POST", body: { confirm: "RESTORE" } },
    ),
};

/**
 * Open a live event stream.
 *
 * The token travels as a query parameter because a browser cannot set headers on
 * a WebSocket handshake. On close the caller is expected to reconnect with the
 * last seen ``since``, which is what makes a dropped link survivable.
 */
export function openEventStream(
  since: number,
  handlers: {
    onEvent: (event: EventItem) => void;
    onReady?: (latestSeq: number) => void;
    onError?: () => void;
  },
): WebSocket {
  const token = getToken() ?? "";
  const httpBase = getBaseUrl();
  const wsBase = httpBase.replace(/^http/, "ws");
  const socket = new WebSocket(
    `${wsBase}/api/v1/ws/events?token=${encodeURIComponent(token)}&since=${since}`,
  );

  socket.onmessage = (message) => {
    const data = JSON.parse(message.data as string) as EventItem & {
      type: string;
      latest_seq?: number;
    };
    if (data.type === "stream.ready") {
      handlers.onReady?.(data.latest_seq ?? since);
      return;
    }
    if (data.type === "ping") {
      return;
    }
    handlers.onEvent(data);
  };
  socket.onerror = () => handlers.onError?.();
  return socket;
}
