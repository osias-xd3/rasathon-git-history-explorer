export type IngestionStage =
  | "validating"
  | "cloning"
  | "extracting_git_history"
  | "mapping_dependencies"
  | "computing_insights"
  | "indexing_search"
  | "ready"
  | "error";

export interface IngestionProgressEvent {
  repo_id: string;
  stage: IngestionStage;
  percent: number;
  detail: string;
  error_code: string | null;
}

export interface BranchInfo {
  name: string;
  head_sha: string;
  is_default: boolean;
}

export interface RepoSummary {
  id: string;
  url: string;
  owner: string;
  name: string;
  default_branch: string;
  requested_branch: string | null;
  bare_size_bytes: number;
  status: string;
  limits_applied: string[];
  created_at: string;
  stage: IngestionStage;
  percent: number;
  detail: string;
  error_code: string | null;
  updated_at: string;
  commit_count: number;
  branch_count: number;
  branches: BranchInfo[];
}

export interface AuthorFacet {
  author_name: string;
  author_email: string;
  commit_count: number;
}

export interface CommitSummary {
  sha: string;
  parents: string[];
  author_name: string;
  author_email: string;
  author_date: string;
  committer_date: string;
  subject: string;
  body?: string;
  merged_branch_hint: string | null;
  row_index: number | null;
  lane_index: number | null;
  color_index: number | null;
  file_count: number;
  branches: string[];
}

export interface CommitListFilters {
  branch?: string;
  author_email?: string;
  date_from?: string;
  date_to?: string;
  file_path?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface CommitListResponse {
  total: number;
  limit: number;
  offset: number;
  items: CommitSummary[];
  branches: BranchInfo[];
  authors: AuthorFacet[];
}

export interface ChangedFile {
  path: string;
  old_path: string | null;
  status: string;
  additions: number;
  deletions: number;
}

export interface CommitDetail extends CommitSummary {
  changed_files: ChangedFile[];
}

export interface ResolvedCommitRange {
  mode: "linear" | "divergent";
  start_sha: string;
  end_sha: string;
  merge_base: string | null;
  ancestor: string | null;
  descendant: string | null;
  commits: CommitSummary[];
  left_commits: CommitSummary[];
  right_commits: CommitSummary[];
  combined_files: ChangedFile[];
}

export type DependencyGranularity = "submodule" | "top_level";

export interface ModuleInfo {
  id: string;
  granularity: DependencyGranularity;
  name: string;
  parsing_mode: string;
  parser_engine: string;
  file_count: number;
}

export interface ModuleFileInfo {
  module_id: string;
  granularity: DependencyGranularity;
  path: string;
  language: string;
  parser_engine: string;
  symbols: string[];
}

export interface ModuleImportEvidence {
  source_file: string;
  target_file: string;
  line: number;
  specifier?: string;
  statement: string;
}

export interface ModuleDependencyEdge {
  source_module: string;
  target_module: string;
  weight: number;
  evidence: ModuleImportEvidence[];
}

export interface DependencyGraphResponse {
  repo_id: string;
  granularity: DependencyGranularity;
  modules: ModuleInfo[];
  module_files: ModuleFileInfo[];
  dependencies: ModuleDependencyEdge[];
}

export type LLMProvider = "ollama" | "openai_compatible";

export interface ProviderProfile {
  name: string;
  max_diff_chars: number;
  num_ctx: number;
  max_evidence: number;
  max_concurrent: number;
}

export interface LLMSettingsResponse {
  llm_provider: LLMProvider;
  ollama_base_url: string;
  llm_base_url: string | null;
  llm_model: string;
  has_api_key: boolean;
  allow_oversized_repos: boolean;
  max_repo_size_mb: number;
  hard_max_repo_size_mb: number;
  active_profile: ProviderProfile;
  ollama_reachable: boolean;
  models: string[];
}

export interface UpdateLLMSettingsRequest {
  llm_provider?: LLMProvider;
  ollama_base_url?: string;
  llm_base_url?: string | null;
  llm_model?: string;
  llm_api_key?: string | null;
  clear_api_key?: boolean;
  allow_oversized_repos?: boolean;
}

export interface StatedWhyItem {
  sha?: string;
  quote: string;
}

export interface UnanalyzedPart {
  path: string;
  reason: string;
}

export interface ExplanationResult {
  mode: "llm" | "template_fallback";
  what_changed: string;
  stated_why: string | null;
  stated_why_items: StatedWhyItem[];
  unanalyzed_parts: UnanalyzedPart[];
  cited_files: string[];
  cited_commits: string[];
  cached: boolean;
}

export type WorkspaceTab =
  | "graph"
  | "dependencies"
  | "health"
  | "evolution"
  | "learning";

export type ExplorerScope =
  | { type: "repo" }
  | { type: "commit"; sha: string; label?: string }
  | { type: "range"; start: string; end: string; label?: string }
  | { type: "file"; path: string; label?: string }
  | {
      type: "module";
      moduleId: string;
      granularity?: DependencyGranularity;
      label?: string;
    };

export interface ChatCitation {
  type: "commit" | "file" | string;
  ref: string;
  label?: string;
}

export interface ChatHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatResponse {
  mode: "fast_path" | "llm" | "retrieval_only";
  answer: string;
  citations: ChatCitation[];
  evidence: Array<Record<string, unknown>>;
  stripped_unverified: string[];
}

export interface ChatMessage {
  id?: string;
  role: "user" | "assistant";
  content?: string;
  answer?: string;
  mode?: "fast_path" | "llm" | "retrieval_only";
  citations?: ChatCitation[];
  evidence?: Array<Record<string, unknown>>;
  stripped_unverified?: string[];
  streaming?: boolean;
  cancelled?: boolean;
  error?: string;
}

export interface ChatStreamMetaEvent {
  type: "meta";
  mode: "fast_path" | "llm" | "retrieval_only";
  evidence: Array<Record<string, unknown>>;
}

export interface ChatStreamTokenEvent {
  type: "token";
  delta: string;
}

export interface ChatStreamDoneEvent extends ChatResponse {
  type: "done";
}

export type ChatStreamEvent =
  | ChatStreamMetaEvent
  | ChatStreamTokenEvent
  | ChatStreamDoneEvent;

export interface FileHotspot {
  path: string;
  module_id: string;
  commit_count: number;
  additions: number;
  deletions: number;
  total_churn: number;
  recent_30d_commits: number;
  recent_90d_commits: number;
  last_commit_at: string;
  on_default_branch: boolean;
}

export interface ModuleHotspot {
  module_id: string;
  module_name: string;
  commit_count: number;
  file_count: number;
  additions: number;
  deletions: number;
  total_churn: number;
  recent_30d_commits: number;
  recent_90d_commits: number;
  last_commit_at: string;
}

export interface CoChangePair {
  file_a: string;
  file_b: string;
  module_a: string;
  module_b: string;
  support: number;
  confidence: number;
  jaccard: number;
  commits_a: number;
  commits_b: number;
}

export interface AuthorOwnershipShare {
  author_email: string;
  author_name: string;
  commits: number;
  commit_share: number;
  lines_touched: number;
  last_commit_at: string;
}

export interface ModuleOwnershipSummary {
  module_id: string;
  module_name: string;
  total_commits: number;
  total_lines_touched: number;
  top_author_name: string;
  top_author_email: string;
  top_author_commits: number;
  top_author_share: number;
  is_single_owner: boolean;
  label: string | null;
  last_commit_at: string;
  authors: AuthorOwnershipShare[];
}

export interface CodeHealthMetadata {
  bulk_commit_file_limit: number;
  excluded_bulk_commits: number;
  min_co_change_support: number;
  min_owner_commits: number;
  single_owner_threshold: number;
  head_commit_date: string | null;
  total_commits_analyzed: number;
}

export interface CodeHealthResponse {
  repo_id: string;
  file_hotspots: FileHotspot[];
  module_hotspots: ModuleHotspot[];
  co_changes: CoChangePair[];
  module_ownership: ModuleOwnershipSummary[];
  single_owner_areas: ModuleOwnershipSummary[];
  metadata: CodeHealthMetadata;
}

export interface BranchDiffFile extends ChangedFile {
  module_id: string;
}

export interface BranchTouchedModule {
  module_id: string;
  module_name: string;
  file_count: number;
  additions: number;
  deletions: number;
}

export interface BranchComparisonResponse {
  repo_id: string;
  base_branch: string;
  target_branch: string;
  base_sha: string;
  target_sha: string;
  merge_base: string | null;
  ahead_count: number;
  behind_count: number;
  ahead_commits: CommitSummary[];
  behind_commits: CommitSummary[];
  diff_files: BranchDiffFile[];
  diff_stats: {
    files_changed: number;
    additions: number;
    deletions: number;
  };
  touched_modules: BranchTouchedModule[];
}

export interface ModuleEvolutionCommitFile {
  path: string;
  old_path: string | null;
  status: string;
  additions: number;
  deletions: number;
}

export interface ModuleEvolutionCommit {
  sha: string;
  subject: string;
  author_name: string;
  author_email: string;
  author_date: string;
  committer_date: string;
  branches: string[];
  additions: number;
  deletions: number;
  total_churn: number;
  files: ModuleEvolutionCommitFile[];
}

export interface ModuleEvolutionContributor {
  author_name: string;
  author_email: string;
  commits: number;
  lines_touched: number;
}

export interface ModuleEvolutionResponse {
  repo_id: string;
  module_id: string;
  module_name: string;
  granularity: DependencyGranularity;
  file_count: number;
  current_files: string[];
  summary: {
    total_commits: number;
    total_additions: number;
    total_deletions: number;
    total_churn: number;
    first_commit_at: string | null;
    last_commit_at: string | null;
  };
  contributors: ModuleEvolutionContributor[];
  timeline: ModuleEvolutionCommit[];
}

export interface FileFirstIntroduced {
  sha: string;
  subject: string;
  author_name: string;
  author_email: string;
  author_date: string;
  path: string;
  old_path: string | null;
  current_path: string;
}

export interface FileRenameEvent {
  sha: string;
  author_date: string;
  subject: string;
  old_path: string;
  new_path: string;
}

export interface FileTimelineEntry {
  sha: string;
  parents: string[];
  author_name: string;
  author_email: string;
  author_date: string;
  committer_date: string;
  subject: string;
  path: string;
  old_path: string | null;
  status: string;
  additions: number;
  deletions: number;
  total_churn: number;
}

export interface FileTimelineContributor {
  author_name: string;
  author_email: string;
  commits: number;
  additions: number;
  deletions: number;
  lines_touched: number;
}

export interface FileTimelineResponse {
  repo_id: string;
  file_path: string;
  module_id: string;
  first_introduced: FileFirstIntroduced;
  rename_history: FileRenameEvent[];
  contributors: FileTimelineContributor[];
  summary: {
    total_commits: number;
    total_additions: number;
    total_deletions: number;
    total_churn: number;
    rename_count: number;
  };
  timeline: FileTimelineEntry[];
}

export type LearningPathOrder = "entrypoint_first" | "bottom_up";

export interface LearningPathOwner {
  author_name: string;
  author_email: string;
  commits: number;
  commit_share: number;
}

export interface LearningPathMilestoneCommit {
  sha: string;
  subject: string;
  author_name: string;
  author_date: string;
}

export interface LearningPathStep {
  step_index: number;
  module_id: string;
  module_name: string;
  granularity: DependencyGranularity;
  order_mode: LearningPathOrder;
  rationale: string;
  is_entrypoint: boolean;
  entrypoint_files: string[];
  file_count: number;
  primary_owner: LearningPathOwner | null;
  milestone_commits: LearningPathMilestoneCommit[];
  depends_on: string[];
  depended_by: string[];
}

export interface LearningPathResponse {
  repo_id: string;
  granularity: DependencyGranularity;
  order: LearningPathOrder;
  steps: LearningPathStep[];
}
