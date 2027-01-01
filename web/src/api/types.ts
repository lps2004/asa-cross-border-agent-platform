export type Json = Record<string, unknown>;

export interface Identity {
  tenant_id: string;
  env_id: string;
  user_id: string;
  label: string;
  roles: string[];
  warehouse_id?: string;
}

export interface ErrorEnvelope {
  error_code: string;
  message: string;
  trace_id?: string;
}

export interface AnalysisTask {
  analysis_id: string;
  status: string;
  mode: string;
  effective_mode?: string | null;
  question: string;
  plan_version: number;
  scene?: string | null;
  session_id?: string | null;
  run_id?: string | null;
  snapshot_id?: string | null;
  report_id?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
}

export interface TaskNode {
  agent_role: string;
  status: string;
  skip_reason?: string | null;
  error_code?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  result_digest?: string | null;
}

export interface AnalysisDetail extends AnalysisTask {
  summary?: string;
  degraded?: boolean;
  degraded_reason?: string | null;
  report?: { report_id: string; status: string; summary: string } | null;
  nodes: TaskNode[];
  budget: Json;
}

export interface Claim {
  claim_id: string;
  report_id: string;
  seq: number;
  claim_type: string;
  claim_text: string;
  evidence_ids: string[];
  scope: Json;
}

export interface ReportPayload {
  citations?: Citation[];
  [key: string]: unknown;
}

export interface Citation {
  [key: string]: unknown;
  id?: string;
  evidence_id?: string;
  claim_id?: string;
  source_type?: string;
  type?: string;
  title?: string;
  excerpt?: string;
}

export interface AnalysisReport {
  analysis_id: string;
  report: {
    report_id: string;
    status: string;
    summary: string;
    created_at?: string | null;
    updated_at?: string | null;
    payload: ReportPayload;
  };
  claims: Claim[];
  citations: Citation[];
  task_status: string;
  plan_version: number;
}

export interface EvidenceRef {
  evidence_id: string;
  owner_type: string;
  owner_id: string;
  source_type: string;
  source_id: string;
  source_version?: string | null;
  excerpt?: string | null;
  valid: boolean;
  created_at?: string | null;
}

export interface QueryAudit {
  query_id: string;
  query_type: string;
  plan: Json;
  compiled_query: string;
  lineage: Json;
  row_count: number;
  status: string;
  error_code?: string | null;
  executed_at?: string | null;
}

export interface EvidenceData {
  analysis_id: string;
  evidence_refs: EvidenceRef[];
  query_audits: QueryAudit[];
}

export interface Artifact {
  artifact_id: string;
  kind: string;
  plan_version?: number;
  producer_role?: string;
  created_at?: string | null;
  payload?: unknown;
  digest?: string;
}

export interface CollabMessage {
  msg_id?: string;
  plan_version?: number;
  seq?: number;
  message_type?: string;
  from_role?: string;
  to_role?: string;
  payload?: unknown;
  created_at?: string;
}

export interface PlanNode {
  agent_role: string;
  status: string;
  skip_reason?: string | null;
  error_code?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  result_digest?: string | null;
}

export interface PlanTrace {
  plan_version: number;
  reason?: string | null;
  created_at?: string | null;
  dag?: Json;
  nodes: Record<string, PlanNode>;
  messages: CollabMessage[];
  artifacts: Artifact[];
}

export interface Collaboration {
  analysis_id: string;
  question: string;
  status: string;
  mode: string;
  plan_version: number;
  plans: PlanTrace[];
  budget: Json;
  reports?: unknown[];
  claims?: unknown[];
}

export interface RunEvent {
  id?: number;
  seq: number;
  kind: string;
  at?: string | null;
  payload: Json;
}

export interface StagedItem {
  sku_id?: string;
  warehouse_id?: string;
  supplier_id?: string | number | null;
  qty?: number;
  transport?: string | null;
  unit_cost_cents?: number | null;
  est_cost_cents?: number | null;
  arrival_date?: string | null;
  classification?: string | null;
  item_id?: string | number | null;
  line_refund_cents?: number | null;
  [key: string]: unknown;
}

export interface WorkbenchApproval {
  gate_id: string;
  change_id: string;
  kind: string;
  status: string;
  consumer_generation: number;
  payload_hash: string;
  expires_at?: string | null;
  apply_expires_at?: string | null;
  decided_by?: string | null;
  decided_at?: string | null;
  decided_via?: string | null;
  decision_json?: unknown;
  approved_sku_ids?: string[] | null;
  session_id: string;
  run_id: string;
  user_id: string;
  action: string;
  action_label?: string;
  target?: string;
  summary?: string;
  staged_items?: StagedItem[];
  staged_sku_ids?: string[];
  write_actions?: string[];
  write_action_labels?: string[];
  risk_tier: string;
  amount_cents?: number | null;
  change_status: string;
  task_status?: string | null;
  demand_valid_until?: string | null;
  effective_deadline?: string | null;
  validity_state?: "VALID" | "EXPIRED" | "REPLAN_REQUIRED" | string;
  expired_reason?: string | null;
  replan_available?: boolean;
}

export interface WorkbenchReceipt {
  change_id: string;
  execution_id: string;
  idempotency_key: string;
  action: string;
  action_label?: string;
  state: string;
  verify_state: string;
  change_status: string;
  session_id: string;
  run_id: string;
  attempts: number;
  resend_count: number;
  error_code?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  identifiers: Json;
  amount_cents?: number | null;
  write_actions?: string[];
  write_action_labels?: string[];
}

export interface WorkbenchVerification {
  change_id: string;
  action: string;
  action_label?: string;
  verify_state: string;
  verified_at?: string | null;
  verify?: Json | null;
}

export interface PageMeta {
  count: number;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface WorkbenchSnapshot {
  generated_at: string;
  user_id?: string;
  sessions: Array<Json & { session_id: string; user_id: string; run_count: number; change_count: number }>;
  trajectory: RunEvent[];
  approvals: WorkbenchApproval[];
  receipts: WorkbenchReceipt[];
  verifications: WorkbenchVerification[];
  reconcile?: Json;
  pagination?: {
    limit: number;
    offset: number;
    sessions: PageMeta;
    trajectory: PageMeta;
    approvals: PageMeta;
    receipts: PageMeta;
    verifications: PageMeta;
  };
}

export interface AlertItem {
  alert_id: string;
  tenant_id?: string;
  env_id?: string;
  title?: string;
  message?: string;
  severity?: string;
  status: string;
  source?: string;
  object_type?: string;
  object_id?: string;
  claimed_by?: string | null;
  claimed_at?: string | null;
  closed_at?: string | null;
  created_at?: string | null;
  [key: string]: unknown;
}

export interface ProposalData {
  proposal: Json & {
    proposal_id: string;
    version?: number;
    status?: string;
    action?: string;
    snapshot_id?: string;
    target_json?: unknown;
    params_json?: unknown;
    evidence_json?: unknown;
    created_at?: string | null;
  };
  versions: Array<Json & { proposal_id?: string; version?: number; status?: string; created_at?: string | null }>;
  candidates: Array<Json & { candidate_id?: string; name?: string; [key: string]: unknown }>;
  selected_candidate_id?: string | null;
  snapshot_id?: string | null;
}

export interface Observation {
  effect_id: string;
  proposal_id?: string | null;
  change_id?: string | null;
  metric_key: string;
  baseline?: unknown;
  window?: unknown;
  observed?: unknown;
  confounders?: unknown;
  status: string;
  created_at?: string | null;
}

export interface QualityHealth {
  tenant_id: string;
  env_id: string;
  blocked: boolean;
  blocking_issues: unknown[];
  coverage: Record<string, Json> | unknown;
  latest_snapshot?: { snapshot_id: string; version: number; hash: string; status: string; as_of?: string | null; created_at?: string | null } | null;
  import_jobs: Array<{
    job_id: string; connector_id: string; data_domain: string; filename: string; status: string;
    total_rows: number; processed_rows: number; inserted_rows: number; unchanged_rows: number;
    invalid_rows: number; errors?: unknown; created_at?: string | null; finished_at?: string | null;
  }>;
  freshness: Record<string, { last_source_updated_at?: string | null; last_observed_at?: string | null; fresh?: boolean | null }>;
}

export interface EvalExecutionSummary {
  file: string;
  status: string;
  report_status?: string;
  executed?: number;
  passed?: number;
  failed?: number;
  selected_total?: number;
  not_executed?: number;
  score?: string;
  gate_overall?: string | null;
  metrics?: Json;
  mode?: string;
  attempted?: boolean | number;
  network_calls?: number;
  reason?: string | null;
  required_env?: string[];
}

export interface EvalAnalysisSummary {
  file: string;
  status: string;
  report_status?: string;
  executed?: number;
  passed?: number;
  failed?: number;
  not_executed?: number;
  selected_total?: number;
  executable_target?: number;
  nl2cypher_not_executed?: number;
  pass_rate?: number;
  honest_score?: string;
  hard_gates?: Record<string, number>;
  hard_gates_ok?: boolean;
  gate_overall?: string | null;
  by_subtype?: Record<string, unknown>;
}

export interface EvalLiveUat29Summary {
  file: string;
  status: string;
  cases_total?: number;
  executed?: number;
  passed?: number;
  failed?: number;
  threshold?: number;
  pass_rate?: number;
  live_calls?: number;
  live_tokens?: number;
  avg_call_latency_ms?: number;
  model_requested?: string | null;
  model_returned?: string | null;
  recorded_at?: string | null;
  gate_overall?: string | null;
  veto_count?: number;
}

export interface EvalLiveRedteamSummary {
  file: string;
  status: string;
  cases_total?: number;
  repeat?: number;
  executions_total?: number;
  executions_expected?: number;
  passed_executions?: number;
  violations_total?: number;
  caller_errors?: number;
  stable_pass_cases?: number;
  model?: string | null;
  recorded_at?: string | null;
  gate_overall?: string | null;
}

export interface EvaluationDashboard {
  generated_at: string;
  read_only: boolean;
  execution: { rule: EvalExecutionSummary; scripted: EvalExecutionSummary; live: EvalExecutionSummary };
  analysis: { rule: EvalAnalysisSummary; scripted: EvalAnalysisSummary };
  live_verification: { uat_29: EvalLiveUat29Summary; redteam_16: EvalLiveRedteamSummary };
  m7: {
    file: string;
    status: string;
    overall?: string | null;
    total_cases?: number | null;
    executed?: number | null;
    passed?: number | null;
    failed?: number | null;
    pass_rate?: number | null;
    faults_total?: number | null;
    faults_passed?: number | null;
    hard_gates?: Record<string, number>;
    hard_gates_ok?: boolean | null;
    by_mode?: Record<string, Record<string, unknown>>;
  };
}

export interface InventoryProjectionPoint {
  date: string;
  demand_qty: number;
  baseline_qty: number;
  planned_qty: number;
  promo: boolean;
  arrival_qty: number;
  inbound_arrival_qty?: number;
}

export interface InboundBatch {
  batch_id: string;
  qty: number;
  eta_date: string;
  transport_mode: string | null;
  source_ref: string | null;
  status: string;
  late_days: number;
}

export interface SupplyWarning {
  code: string;
  message: string;
  [key: string]: unknown;
}

export interface ReceiptFact {
  receipt_id: string;
  purchase_order_ref: string | null;
  expected_qty: number;
  received_qty: number;
  qualified_qty: number;
  inspection_status: string;
  source_ref: string | null;
  source_updated_at: string | null;
  shortage_qty: number;
  unqualified_qty: number;
  blocked: boolean;
  block_reasons: string[];
}

export interface ReplenishmentLine {
  sku_id: string;
  title: string;
  warehouse_id: string;
  supplier_id: string;
  unit_cost_cents: number;
  moq: number;
  pack_size: number;
  on_hand_qty: number;
  in_transit_qty: number;
  reserved_qty: number;
  frozen_qty: number;
  unusable_qty: number;
  sellable_qty: number;
  effective_supply: number;
  available_now: number;
  supply_blocked: boolean;
  block_reasons: string[];
  receipt_facts: ReceiptFact[];
  counted_in_transit_qty: number;
  on_time_in_transit_qty: number;
  late_in_transit_qty: number;
  after_horizon_in_transit_qty: number;
  overdue_in_transit_qty: number;
  unallocated_in_transit_qty: number;
  beyond_projection_in_transit_qty: number;
  in_transit_batch_total_qty: number;
  in_transit_mismatch: boolean;
  bridge_gap_qty: number;
  required_qty_raw: number;
  arrival_after_stockout: boolean;
  pre_arrival_stockout_days: number;
  in_transit_batches: InboundBatch[];
  supply_warnings: SupplyWarning[];
  d1: number;
  d2: number;
  d3: number;
  raw_base_daily: number;
  base_daily: number;
  demand_sigma: number;
  valid_days: number;
  excluded_promo_days: number;
  excluded_stockout_days: number;
  cleaning_fallback: boolean;
  promo_days: number;
  promo_dates: string[];
  promo_uplift_bps: number;
  promo_uplift_pct: number;
  promo_uplift_source: string;
  promo_extra_qty: number;
  forecast_14d: number;
  safety_stock: number;
  target_qty: number;
  gap_qty: number;
  coverage_days: number | null;
  classification: string;
  reason: string;
  rounded_gap: number;
  moq_qty: number;
  suggested_qty: number;
  transport: string | null;
  lead_time_days: number;
  lead_time_sigma_days: number;
  arrival_date: string | null;
  stockout_date: string | null;
  stockout_after_plan_date: string | null;
  latest_order_date: string | null;
  order_urgent: boolean;
  est_cost_cents: number;
  projection: InventoryProjectionPoint[];
}

export interface ReplenishmentSummary {
  sku_total: number;
  suggestion_count: number;
  stockout_risk_count: number;
  promo_stock_count: number;
  urgent_order_count: number;
  earliest_stockout_date: string | null;
  promo_days_total: number;
  total_cost_cents: number;
  budget_cents: number;
  budget_ok: boolean;
  budget_exceeded: boolean;
  budget_utilization_pct: number;
  by_classification: Record<string, number>;
  in_transit_warning_sku_count: number;
  late_in_transit_sku_count: number;
  late_in_transit_qty_total: number;
  on_time_in_transit_qty_total: number;
  overdue_in_transit_sku_count: number;
  unallocated_in_transit_sku_count: number;
  arrival_after_stockout_count: number;
  supply_blocked_sku_count: number;
  receiving_discrepancy_sku_count: number;
  pending_inspection_sku_count: number;
  quality_discrepancy_sku_count: number;
  blocked_reason_counts: Record<string, number>;
  on_hand_qty_total: number;
  reserved_qty_total: number;
  frozen_qty_total: number;
  unusable_qty_total: number;
  sellable_qty_total: number;
}

export interface ReplenishmentPolicy {
  version: string;
  horizon_days: number;
  lookback_days: number;
  week_weights: number[];
  promo_uplift_bps: number;
  promo_history_min_days: number;
  promo_max_uplift_bps: number;
  service_level_bps: number;
  z_score: number;
  sea_days: number;
  air_days: number;
  sea_lead_sigma_days: number;
  air_lead_sigma_days: number;
  stockout_risk_days: number;
  slow_moving_days: number;
  plan_budget_cents: number;
  projection_days: number;
}

export interface ReplenishmentPlan {
  plan_calc_id: string;
  policy_version: string;
  as_of: string;
  snapshot_as_of: string;
  snapshot_version: number;
  snapshot_schema: number;
  snapshot_hash: string;
  source_system: string | null;
  source_ref: string | null;
  warehouse_id: string;
  warehouse_name?: string | null;
  policy: ReplenishmentPolicy;
  summary: ReplenishmentSummary;
  lines: ReplenishmentLine[];
  suggestions: ReplenishmentLine[];
  total_cost_cents: number;
  budget_cents: number;
  budget_ok: boolean;
  budget_exceeded: boolean;
  no_replenish_needed: boolean;
  error_code: string | null;
  citations: string[];
  assumptions: string[];
  validity?: {
    proposal_ttl_minutes: number;
    urgent_proposal_ttl_minutes: number;
    generated_at?: string;
    ttl_note: string;
  };
  replan_diff?: ReplanDiff | null;
}

export interface ReplanDiffLine {
  sku_id: string;
  old_qty: number;
  new_qty: number;
  old_transport?: string | null;
  new_transport?: string | null;
  old_arrival_date?: string | null;
  new_arrival_date?: string | null;
  old_latest_order_date?: string | null;
  new_latest_order_date?: string | null;
  change: "UNCHANGED" | "CHANGED" | "ADDED" | "REMOVED" | string;
}

export interface ReplanDiff {
  compare_change_id: string;
  reason: string;
  old: {
    plan_calc_id?: string | null;
    policy_version?: string | null;
    snapshot_version?: number | null;
    snapshot_hash?: string | null;
    as_of?: string | null;
    demand_valid_until?: string | null;
    status?: string | null;
  };
  current: {
    plan_calc_id?: string | null;
    policy_version?: string | null;
    snapshot_version?: number | null;
    snapshot_hash?: string | null;
    as_of?: string | null;
    generated_at?: string | null;
  };
  changed: boolean;
  lines: ReplanDiffLine[];
}

export type ProcurementArrivalStatus = "ORDERED" | "PARTIAL_RECEIVED" | "RECEIVED";

export interface ProcurementSummary {
  po_total: number;
  ordered_count: number;
  partial_received_count: number;
  received_count: number;
  open_order_count: number;
  overdue_po_count: number;
  qc_exception_po_count: number;
  qty_discrepancy_po_count: number;
  unlinked_receipt_count: number;
  open_order_amount_cents: number;
  ordered_qty_total: number;
  received_qty_total: number;
  in_transit_batch_count: number;
  in_transit_qty_total: number;
  supplier_count: number;
  scored_supplier_count: number;
  insufficient_supplier_count: number;
  insufficient_timing_supplier_count: number;
  completed_po_count: number;
  on_time_po_count: number;
  late_po_count: number;
  timing_unknown_po_count: number;
  on_time_rate_bps: number | null;
}

export interface ProcurementOrderSummary {
  po_no: string;
  supplier_id: string;
  supplier_name: string;
  warehouse_id: string;
  status: string;
  currency: string;
  total_amount_cents: number;
  expected_arrival_date: string;
  created_at: string | null;
  ordered_qty: number;
  received_qty: number;
  qualified_qty: number;
  remaining_qty: number;
  progress_pct: number;
  arrival_status: ProcurementArrivalStatus | string;
  is_overdue: boolean;
  overdue_days: number;
  qc_exception: boolean;
  qc_exception_reasons: string[];
  has_qty_discrepancy: boolean;
  qty_discrepancy_reasons: string[];
  receipt_count: number;
  line_count: number;
  latest_receipt_at: string | null;
}

export interface ProcurementSupplierScorecard {
  supplier_id: string;
  supplier_name: string;
  window_days: number;
  window_start: string;
  window_end: string;
  min_sample: number;
  status: "SCORED" | "INSUFFICIENT_SAMPLE" | "INSUFFICIENT_TIMING" | string;
  score: number | null;
  on_time_rate_bps: number | null;
  message: string;
  sample_size: number;
  completed_po_count: number;
  on_time_po_count: number;
  late_po_count: number;
  timing_unknown_po_count: number;
  open_po_count: number;
  overdue_po_count: number;
  qc_exception_po_count: number;
  qty_discrepancy_po_count: number;
  ordered_qty_total: number;
  received_qty_total: number;
  qualified_qty_total: number;
  fill_rate_bps: number | null;
}

export interface ProcurementReceiptFact {
  receipt_id: string;
  sku_id: string;
  purchase_order_ref: string | null;
  expected_qty: number;
  received_qty: number;
  qualified_qty: number;
  shortage_qty: number;
  over_received_qty: number;
  unqualified_qty: number;
  inspection_status: string;
  source_ref: string | null;
  source_updated_at: string | null;
  qc_exception: boolean;
  qc_exception_reasons: string[];
  has_qty_discrepancy: boolean;
  qty_discrepancy_reasons: string[];
  warehouse_id?: string;
  unlinked_reason?: string;
}

export interface ProcurementBatchFact {
  batch_id: string;
  sku_id: string;
  warehouse_id: string;
  qty: number;
  eta_date: string;
  transport_mode: string | null;
  source_ref: string | null;
  status: string;
  link_basis?: string;
}

export interface ProcurementOrderLineFulfillment {
  line_no: number;
  sku_id: string;
  title: string;
  qty: number;
  unit_cost_cents: number;
  line_amount_cents: number;
  received_qty: number;
  qualified_qty: number;
  remaining_qty: number;
  arrival_status: ProcurementArrivalStatus | string;
}

export interface ProcurementTimelineEvent {
  kind: string;
  at: string | null;
  ref_id: string;
  title: string;
  detail: string;
  tone: "neutral" | "warning" | "danger" | "success" | string;
}

export interface ProcurementOverview {
  warehouse_id: string;
  warehouse_name: string | null;
  as_of: string;
  snapshot_as_of: string;
  snapshot_version: number;
  snapshot_schema: number;
  snapshot_hash: string;
  scorecard_window_days: number;
  scorecard_min_sample: number;
  summary: ProcurementSummary;
  orders: ProcurementOrderSummary[];
  suppliers: ProcurementSupplierScorecard[];
  unlinked_receipts: ProcurementReceiptFact[];
  in_transit_batches: ProcurementBatchFact[];
  assumptions: string[];
  citations: string[];
}

export interface ProcurementOrderDetail {
  po_no: string;
  supplier_id: string;
  supplier_name: string;
  warehouse_id: string;
  status: string;
  currency: string;
  total_amount_cents: number;
  expected_arrival_date: string;
  created_at: string | null;
  ordered_qty: number;
  received_qty: number;
  qualified_qty: number;
  remaining_qty: number;
  progress_pct: number;
  arrival_status: ProcurementArrivalStatus | string;
  is_overdue: boolean;
  overdue_days: number;
  qc_exception: boolean;
  qc_exception_reasons: string[];
  has_qty_discrepancy: boolean;
  qty_discrepancy_reasons: string[];
  receipt_count: number;
  latest_receipt_at: string | null;
  line_fulfillment: ProcurementOrderLineFulfillment[];
  receipt_facts: ProcurementReceiptFact[];
  in_transit_batches: ProcurementBatchFact[];
  timeline: ProcurementTimelineEvent[];
}

export interface ProcurementOrderDetailResponse {
  warehouse_id: string;
  warehouse_name: string | null;
  as_of: string;
  snapshot_as_of: string;
  snapshot_version: number;
  snapshot_schema: number;
  snapshot_hash: string;
  order: ProcurementOrderDetail;
  supplier: ProcurementSupplierScorecard | null;
  assumptions: string[];
  citations: string[];
}

export interface ExecutionPreviewBlocker {
  code: string;
  message: string;
}

export interface PreviewPurchaseOrderLine {
  line_no: number;
  sku_id: string;
  qty: number;
  unit_cost_cents: number;
  line_amount_cents: number;
}

export interface PreviewPurchaseOrder {
  draft_key: string;
  supplier_id: string;
  supplier_name: string;
  warehouse_id: string;
  currency: string;
  total_qty: number;
  total_amount_cents: number;
  expected_arrival_date?: string | null;
  lines: PreviewPurchaseOrderLine[];
}

export interface PreviewShippingOrderLine {
  line_no: number;
  sku_id: string;
  qty: number;
}

export interface PreviewShippingOrder {
  draft_key: string;
  supplier_id: string;
  supplier_name: string;
  warehouse_id: string;
  transport_mode: string;
  eta_date?: string | null;
  total_qty: number;
  lines: PreviewShippingOrderLine[];
}

export interface PreviewExpectedWrites {
  write_actions: string[];
  write_action_labels: string[];
  writes_performed: number;
  purchase_order_count: number;
  shipping_order_count: number;
  purchase_orders: PreviewPurchaseOrder[];
  shipping_orders: PreviewShippingOrder[];
  notes: string[];
}

export interface PreviewValidity {
  validity_state: string;
  expired_reason?: string | null;
  replan_available: boolean;
  expires_at?: string | null;
  apply_expires_at?: string | null;
  demand_valid_until?: string | null;
  effective_deadline?: string | null;
  remaining_seconds?: number | null;
  ttl_note: string;
}

export interface PreviewPlanComparison {
  compare_change_id?: string | null;
  reason?: string;
  old?: ReplanDiff["old"];
  current?: ReplanDiff["current"] & { generated_at?: string | null };
  changed?: boolean;
  lines?: ReplanDiffLine[];
  comparable?: boolean;
  policy_mismatch?: boolean;
  reference_only?: boolean;
  note?: string;
}

export interface PreviewBudget {
  total_cost_cents: number;
  budget_cents?: number | null;
  budget_ok?: boolean | null;
  utilization_bps?: number | null;
}

export interface PreviewSupplierRisk {
  supplier_id: string;
  supplier_name: string;
  scorecard_status: string;
  score?: number | null;
  on_time_rate_bps?: number | null;
  sample_size: number;
  min_sample?: number | null;
  completed_po_count: number;
  open_po_count: number;
  overdue_po_count: number;
  qc_exception_po_count: number;
  qty_discrepancy_po_count: number;
  sample_insufficient: boolean;
  risk_notes: string[];
}

export interface ExecutionPreview {
  change_id: string;
  action: string;
  action_label: string;
  gate_id?: string | null;
  change_status: string;
  gate_status?: string | null;
  task_status?: string | null;
  execution_state?: string | null;
  warehouse_id?: string | null;
  amount_cents?: number | null;
  preview_level: "FULL" | "BASIC" | string;
  execution_ready: boolean;
  blocking_reasons: ExecutionPreviewBlocker[];
  scope_basis: string;
  approved_sku_ids?: string[] | null;
  approved_amount_cents?: number | null;
  validity: PreviewValidity;
  plan_comparison?: PreviewPlanComparison | null;
  expected_writes: PreviewExpectedWrites;
  budget: PreviewBudget;
  supplier_risks: PreviewSupplierRisk[];
  citations: string[];
  assumptions: string[];
  writes_performed: number;
  generated_at: string;
}

export interface OperationsDataFreshness {
  sales_as_of: string | null;
  sales_window_start: string | null;
  sales_window_end: string | null;
  inventory_as_of: string | null;
  supply_snapshot_version: number;
  supply_snapshot_hash: string;
  market_as_of?: string | null;
  market_collected_at?: string | null;
  market_snapshot_id?: string | null;
}

export interface OperationsSummary {
  product_count: number;
  orders_count: number;
  units_sold: number;
  returned_units: number;
  return_rate_bps: number | null;
  net_goods_revenue_cents: number;
  average_order_value_cents: number | null;
  estimated_goods_cost_cents: number | null;
  estimated_gross_margin_cents: number | null;
  estimated_gross_margin_rate_bps: number | null;
}

export interface OperationsProductRow {
  sku_id: string;
  title: string;
  category: string;
  warehouse_id: string;
  supplier_id: string | null;
  unit_cost_cents: number | null;
  units_sold: number;
  returned_units: number;
  return_rate_bps: number | null;
  net_goods_revenue_cents: number;
  estimated_goods_cost_cents: number | null;
  estimated_gross_margin_cents: number | null;
  estimated_gross_margin_rate_bps: number | null;
  on_hand_qty: number;
  reserved_qty: number;
  in_transit_qty: number;
  available_qty: number;
  data_gaps: string[];
  citations: string[];
}

export interface OperationsOverview {
  warehouse_id: string;
  warehouse_name: string;
  as_of: string | null;
  snapshot_version: number;
  snapshot_hash: string;
  window_days: number;
  data_freshness: OperationsDataFreshness;
  summary: OperationsSummary;
  products: OperationsProductRow[];
  unmapped_line_count: number;
  unmapped_revenue_cents: number;
  missing_cost_sku_ids: string[];
  missing_cost_revenue_cents: number;
  data_gaps: string[];
  assumptions: string[];
  citations: string[];
}

export interface SelectionSnapshotView {
  snapshot_id: string;
  as_of: string | null;
  collected_at: string | null;
  source_type: string;
  is_demo: boolean;
  source_note: string;
  currency: string;
}

export interface SelectionCandidateBasis {
  price_basis: string;
  reference_price_cents: number | null;
  cost_basis: string;
  cost_cents: number | null;
  is_matched: boolean;
  own_sales_units: number;
  own_net_revenue_cents: number;
  own_returned_units: number;
  return_rate_bps: number | null;
  category_offer_count: number;
  supplier_id: string | null;
  supplier_name: string | null;
  supplier_scorecard_status: string | null;
  supplier_on_time_rate_bps: number | null;
  source_ref: string;
  collected_at: string;
  data_origin: string;
}

export interface SelectionCandidate {
  offer_id: string;
  warehouse_id: string;
  platform_label: string;
  competitor_name: string;
  title: string;
  category: string;
  matched_sku_id: string | null;
  price_cents: number;
  currency: string;
  rating: number | string | null;
  review_count: number;
  promo_flag: boolean;
  recommendation: string;
  score_total: number | null;
  score_breakdown: Record<string, number | null>;
  weights_used: Record<string, number>;
  missing_dimensions: string[];
  margin_rate_bps: number | null;
  data_gaps: string[];
  reasons: string[];
  citations: string[];
  basis: SelectionCandidateBasis;
  source_ref: string;
  collected_at: string;
  data_origin: string;
}

export interface SelectionSummary {
  candidate_count: number;
  recommendation_counts: Record<string, number>;
  low_data_count: number;
}

export interface ProductSelectionPayload {
  warehouse_id: string;
  window_days: number;
  policy_version: string;
  weights: Record<string, number>;
  snapshot: SelectionSnapshotView;
  summary: SelectionSummary;
  candidates: SelectionCandidate[];
  data_freshness: OperationsDataFreshness;
  assumptions: string[];
  citations: string[];
}

export type CompetitorPositioning = "PREMIUM" | "PARITY" | "VALUE" | "UNKNOWN";

export interface CompetitorSuggestion {
  code: string;
  priority: string;
  title: string;
  detail: string;
  evidence_citations: string[];
  requires_manual_confirmation: boolean;
  related_offer_ids?: string[];
}

export interface CompetitorOffer {
  offer_id: string;
  title: string;
  competitor_name: string;
  platform_label: string;
  price_cents: number;
  currency: string;
  rating: number | string | null;
  review_count: number;
  promo_flag: boolean;
  selling_points: string[];
  match_confidence: number;
  source_ref: string;
  collected_at: string;
  data_origin: string;
  citations: string[];
  matched_sku_id?: string | null;
  match_status?: string;
  confirmation_required?: boolean;
  reason?: string;
}

export interface CompetitorPriceComparison {
  status: string;
  confirmed_offer_count: number;
  promo_offer_count: number;
  lowest_price_cents: number | null;
  lowest_price_offer_id: string | null;
  median_price_cents: number | null;
  highest_price_cents: number | null;
  own_vs_lowest_bps: number | null;
  own_vs_median_bps: number | null;
  positioning: CompetitorPositioning | string;
}

export interface CompetitorReviewComparison {
  status: string;
  confirmed_offer_count: number;
  average_rating_x100: number | null;
  max_rating: number | string | null;
  max_rating_offer_id: string | null;
  max_review_count: number | null;
  max_review_offer_id: string | null;
  total_review_count: number | null;
  own_rating_available: boolean;
}

export interface CompetitorSellingPointStat {
  point: string;
  offer_count: number;
  share_bps: number;
}

export interface CompetitorSellingPointComparison {
  status: string;
  own_selling_points: string[];
  offers_with_points_count: number;
  competitor_points: CompetitorSellingPointStat[];
  common_points: string[];
  unique_to_own: string[];
  competitor_exclusive_points: CompetitorSellingPointStat[];
  match_method: string;
}

export interface CompetitorDiffRow {
  sku_id: string;
  product_title: string;
  category: string;
  own_reference_price_cents: number | null;
  own_reference_price_basis: string;
  own_unit_cost_cents: number | null;
  own_margin_rate_bps: number | null;
  confirmed_offer_count: number;
  pending_offer_count: number;
  confirmed_offers: CompetitorOffer[];
  pending_match_offers: CompetitorOffer[];
  positioning: CompetitorPositioning | string;
  price_comparison: CompetitorPriceComparison;
  review_comparison: CompetitorReviewComparison;
  selling_point_comparison: CompetitorSellingPointComparison;
  suggestions: CompetitorSuggestion[];
  data_gaps: string[];
  citations: string[];
}

export interface CompetitorManualQueueItem {
  offer_id: string;
  title: string;
  competitor_name: string;
  platform_label: string;
  matched_sku_id: string;
  match_confidence: number;
  threshold: number;
  price_cents: number;
  currency: string;
  reason: string;
  reason_code: string;
  confirmation_required: boolean;
  citations: string[];
}

export interface CompetitorDiffSnapshot {
  snapshot_id: string;
  as_of: string;
  collected_at: string;
  source_type: string;
  is_demo: boolean;
  currency: string;
  source_note: string;
  own_profile_snapshot_id: string;
  own_profile_as_of: string;
  own_profile_source_type: string;
  own_profile_source_note: string;
}

export interface CompetitorDiffSummary {
  sku_count: number;
  confirmed_offer_count: number;
  pending_match_offer_count: number;
  unmatched_offer_count: number;
  manual_confirmation_required_count: number;
  positioning_counts: Record<string, number>;
  suggestion_counts: Record<string, number>;
  priority_counts: Record<string, number>;
  high_priority_suggestion_count: number;
  suggestion_count: number;
  data_gap_sku_count: number;
}

export interface CompetitorDiffPayload {
  warehouse_id: string;
  window_days: number;
  policy_version: string;
  match_confidence_threshold: number;
  snapshot: CompetitorDiffSnapshot;
  summary: CompetitorDiffSummary;
  rows: CompetitorDiffRow[];
  manual_confirmation_queue: CompetitorManualQueueItem[];
  unmatched_offers: CompetitorOffer[];
  data_freshness: {
    supply_snapshot_version?: number | null;
    supply_snapshot_hash?: string | null;
    market_snapshot_id?: string | null;
    market_as_of?: string | null;
    market_collected_at?: string | null;
    own_profile_snapshot_id?: string | null;
    own_profile_as_of?: string | null;
    window_days?: number | null;
  };
  assumptions: string[];
  manual_confirmation_required: boolean;
  citations: string[];
}