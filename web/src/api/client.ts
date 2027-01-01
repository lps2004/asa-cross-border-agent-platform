import type {
  AlertItem, AnalysisDetail, AnalysisReport, AnalysisTask, Collaboration, CompetitorDiffPayload, ErrorEnvelope, EvaluationDashboard,
  EvidenceData, ExecutionPreview, Identity, Observation, OperationsOverview, ProcurementOrderDetailResponse, ProcurementOverview,
  ProductSelectionPayload, ProposalData, QualityHealth,
  ReplenishmentPlan, RunEvent, WorkbenchApproval, WorkbenchReceipt, WorkbenchSnapshot, WorkbenchVerification,
} from "./types";

const STORAGE_KEY = "asa.workbench.identity";

// M18: JWT access token lives in memory only; refresh token stays in an HttpOnly cookie.
let accessToken: string | null = null;
let authMode: "dev" | "jwt" | null = null;
let refreshPromise: Promise<boolean> | null = null;

export function getAccessToken(): string | null {
  return accessToken;
}

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function getAuthMode(): "dev" | "jwt" | null {
  return authMode;
}

export interface PrincipalPayload {
  tenant_id: string;
  env_id: string;
  user_id: string;
  display_name: string;
  roles: string[];
  warehouse_id?: string | null;
}

export function identityFromPrincipal(principal: PrincipalPayload): Identity {
  return {
    tenant_id: principal.tenant_id,
    env_id: principal.env_id,
    user_id: principal.user_id,
    label: principal.display_name || principal.user_id,
    roles: principal.roles || [],
    warehouse_id: principal.warehouse_id || undefined,
  };
}

export const FIXTURE_IDENTITIES: Identity[] = [
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "U-2001", label: "操作员一（采购 · WH-US-01）", roles: ["BUYER"], warehouse_id: "WH-US-01" },
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "A-01", label: "审批人一（MANAGER）", roles: ["MANAGER"] },
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "U-1005", label: "执行员（EXECUTOR）", roles: ["EXECUTOR"] },
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "U-1001", label: "租户一管理员（ADMIN）", roles: ["ADMIN"] },
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "U-1003", label: "分析员（ANALYST）", roles: ["ANALYST"] },
  { tenant_id: "TNT-000001", env_id: "ENV-000001", user_id: "U-2002", label: "操作员二（客服）", roles: ["SUPPORT"] },
  { tenant_id: "TNT-000001", env_id: "ENV-000002", user_id: "U-2001", label: "操作员一（沙箱环境）", roles: ["BUYER"], warehouse_id: "WH-US-01" },
  { tenant_id: "TNT-000002", env_id: "ENV-000003", user_id: "U-3001", label: "租户二管理员（隔离验证）", roles: ["ADMIN"] },
];

export class ApiError extends Error {
  status: number;
  code: string;
  traceId?: string;
  constructor(status: number, code: string, message: string, traceId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.traceId = traceId;
  }
}

export function loadIdentity(): Identity | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Identity;
    if (!parsed.tenant_id || !parsed.env_id || !parsed.user_id) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function saveIdentity(identity: Identity): void {
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(identity));
}

export function clearIdentity(): void {
  sessionStorage.removeItem(STORAGE_KEY);
}

export function authHeaders(identity: Identity): Record<string, string> {
  if (accessToken) {
    return { Authorization: `Bearer ${accessToken}` };
  }
  return {
    "X-Tenant-Id": identity.tenant_id,
    "X-Environment-Id": identity.env_id,
    "X-User-Id": identity.user_id,
  };
}

export function identityScope(identity: Pick<Identity, "tenant_id" | "env_id" | "user_id">): string[] {
  return [identity.tenant_id, identity.env_id, identity.user_id];
}

function requireIdentity(): Identity {
  const identity = loadIdentity();
  if (!identity) throw new ApiError(401, "UNAUTHORIZED", "请先登录工作台");
  return identity;
}

function newIdempotencyKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `idem-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

/** Single-flight refresh: concurrent 401s share one /auth/refresh call. */
export async function refreshAccess(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;
  const attempt = (async () => {
    try {
      const response = await fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" });
      if (!response.ok) return false;
      const data = (await response.json()) as { access_token?: string; principal?: PrincipalPayload };
      if (!data.access_token || !data.principal) return false;
      accessToken = data.access_token;
      saveIdentity(identityFromPrincipal(data.principal));
      return true;
    } catch {
      return false;
    }
  })();
  refreshPromise = attempt;
  try {
    return await attempt;
  } finally {
    if (refreshPromise === attempt) refreshPromise = null;
  }
}

export async function getAuthConfig(): Promise<{ mode: "dev" | "jwt"; password_login: boolean }> {
  const response = await fetch("/api/v1/auth/config");
  if (!response.ok) throw new ApiError(response.status, `HTTP_${response.status}`, "无法读取认证配置");
  const data = (await response.json()) as { mode: "dev" | "jwt"; password_login?: boolean };
  authMode = data.mode;
  return { mode: data.mode, password_login: Boolean(data.password_login) };
}

export async function loginWithPassword(username: string, password: string, envId?: string): Promise<Identity> {
  const body: Record<string, string> = { username, password };
  if (envId && envId.trim()) body.env_id = envId.trim();
  const response = await fetch("/api/v1/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let env: ErrorEnvelope = { error_code: `HTTP_${response.status}`, message: response.statusText };
    try {
      const data = await response.json();
      env = {
        error_code: String(data.error_code ?? env.error_code),
        message: String(data.message ?? env.message),
        trace_id: data.trace_id ? String(data.trace_id) : undefined,
      };
    } catch {
      // keep fallback
    }
    throw new ApiError(response.status, env.error_code, env.message, env.trace_id);
  }
  const data = (await response.json()) as { access_token: string; principal: PrincipalPayload };
  accessToken = data.access_token;
  authMode = "jwt";
  const identity = identityFromPrincipal(data.principal);
  saveIdentity(identity);
  return identity;
}

export async function logoutSession(): Promise<void> {
  try {
    await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // logout is best-effort; local state is always cleared
  } finally {
    accessToken = null;
    clearIdentity();
  }
}

async function doFetch(path: string, init: RequestInit, headers: Record<string, string>): Promise<Response> {
  try {
    return await fetch(path, { ...init, headers });
  } catch (err) {
    throw new ApiError(0, "NETWORK_ERROR", `无法连接后端：${(err as Error).message}`);
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, identity?: Identity): Promise<T> {
  const who = identity ?? requireIdentity();
  const method = (init.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = { ...authHeaders(who), ...(init.headers as Record<string, string> | undefined) };
  if (init.body !== undefined && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && !path.startsWith("/api/v1/auth/") && !headers["Idempotency-Key"]) {
    headers["Idempotency-Key"] = newIdempotencyKey();
  }
  let response: Response = await doFetch(path, init, headers);
  if (response.status === 401 && !path.startsWith("/api/v1/auth/")) {
    const refreshed = await refreshAccess();
    if (refreshed) {
      const nextIdentity = loadIdentity() ?? who;
      const retryHeaders: Record<string, string> = {
        ...authHeaders(nextIdentity),
        ...(init.headers as Record<string, string> | undefined),
      };
      if (init.body !== undefined && !retryHeaders["Content-Type"]) retryHeaders["Content-Type"] = "application/json";
      if (headers["Idempotency-Key"]) retryHeaders["Idempotency-Key"] = headers["Idempotency-Key"];
      response = await doFetch(path, init, retryHeaders);
    }
  }
  if (!response.ok) {
    let env: ErrorEnvelope = { error_code: `HTTP_${response.status}`, message: response.statusText };
    try {
      const data = await response.json();
      if (data && typeof data === "object") {
        env = {
          error_code: String(data.error_code ?? env.error_code),
          message: String(data.message ?? env.message),
          trace_id: data.trace_id ? String(data.trace_id) : undefined,
        };
      }
    } catch {
      // keep status fallback
    }
    throw new ApiError(response.status, env.error_code, env.message, env.trace_id);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function checkReady(identity: Identity): Promise<{ status: string; checks?: Record<string, unknown>; model_mode?: string }> {
  const response = await fetch("/ready", { headers: authHeaders(identity) });
  if (!response.ok) throw new ApiError(response.status, "NOT_READY", `服务未就绪（${response.status}）`);
  return (await response.json()) as { status: string; checks?: Record<string, unknown>; model_mode?: string };
}

export const api = {
  overview: (limit = 50, offset = 0) => apiFetch<WorkbenchSnapshot>(`/api/v1/workbench/overview?limit=${limit}&offset=${offset}`),
  approvals: (scope: "mine" | "managed" | "executable" = "mine") =>
    apiFetch<{ items: WorkbenchApproval[]; count: number; total?: number; offset?: number; has_more?: boolean; scope?: string }>(`/api/v1/workbench/approvals?limit=200&scope=${scope}`),
  receipts: (scope: "mine" | "tenant" = "mine") =>
    apiFetch<{ items: WorkbenchReceipt[]; count: number; total?: number; offset?: number; has_more?: boolean; scope?: string }>(`/api/v1/workbench/receipts?limit=200&scope=${scope}`),
  verifications: (scope: "mine" | "tenant" = "mine") =>
    apiFetch<{ items: WorkbenchVerification[]; count: number; total?: number; offset?: number; has_more?: boolean; scope?: string }>(`/api/v1/workbench/verifications?limit=200&scope=${scope}`),
  reconcile: () => apiFetch<Record<string, unknown>>("/api/v1/workbench/reconcile"),

  analyses: (limit = 50) => apiFetch<{ items: AnalysisTask[]; count: number; total: number }>(`/api/v1/analyses?limit=${limit}`),
  submitAnalysis: (body: Record<string, unknown>) =>
    apiFetch<{ analysis_id: string; run_id: string; status: string }>("/api/v1/analyses", { method: "POST", body: JSON.stringify(body) }),
  analysis: (id: string) => apiFetch<AnalysisDetail>(`/api/v1/analyses/${encodeURIComponent(id)}`),
  report: (id: string) => apiFetch<AnalysisReport>(`/api/v1/analyses/${encodeURIComponent(id)}/report`),
  evidence: (id: string) => apiFetch<EvidenceData>(`/api/v1/analyses/${encodeURIComponent(id)}/evidence`),
  collaboration: (id: string) => apiFetch<Collaboration>(`/api/v1/analyses/${encodeURIComponent(id)}/collaboration`),

  alerts: (status?: string) => apiFetch<{ items: AlertItem[]; count: number }>(`/api/v1/alerts${status ? `?status=${status}` : ""}`),
  claimAlert: (id: string) => apiFetch<{ alert: AlertItem }>(`/api/v1/alerts/${encodeURIComponent(id)}/claim`, { method: "POST" }),
  closeAlert: (id: string) => apiFetch<{ alert: AlertItem }>(`/api/v1/alerts/${encodeURIComponent(id)}/close`, { method: "POST" }),
  proposal: (id: string, version?: number) =>
    apiFetch<ProposalData>(`/api/v1/proposals/${encodeURIComponent(id)}${version ? `?version=${version}` : ""}`),
  observations: () => apiFetch<{ items: Observation[]; count: number }>("/api/v1/observations"),

  decideGate: (gateId: string, body: { decision: "approve" | "reject"; consumer_generation: number; decision_json?: Record<string, unknown> | null }) =>
    apiFetch<Record<string, unknown>>(`/api/v1/gates/${encodeURIComponent(gateId)}/decision`, { method: "POST", body: JSON.stringify(body) }),
  applyChange: (changeId: string) =>
    apiFetch<Record<string, unknown>>(`/api/v1/changes/${encodeURIComponent(changeId)}/apply`, { method: "POST", body: "{}" }),
  pollReceipt: (changeId: string, allowResend = false) =>
    apiFetch<Record<string, unknown>>(`/api/v1/changes/${encodeURIComponent(changeId)}/poll-receipt?allow_resend=${allowResend}`, { method: "POST" }),
  verifyChange: (changeId: string) =>
    apiFetch<Record<string, unknown>>(`/api/v1/changes/${encodeURIComponent(changeId)}/verify`, { method: "POST" }),
  change: (changeId: string) => apiFetch<Record<string, unknown>>(`/api/v1/changes/${encodeURIComponent(changeId)}`),
  changePreview: (changeId: string) => apiFetch<ExecutionPreview>(`/api/v1/changes/${encodeURIComponent(changeId)}/preview`),

  quality: () => apiFetch<QualityHealth>("/api/v1/quality/health"),
  evaluations: () => apiFetch<EvaluationDashboard>("/api/v1/evaluations/dashboard"),
  procurementOverview: (warehouseId: string, asOf?: string) => {
    const params = new URLSearchParams({ warehouse_id: warehouseId });
    if (asOf) params.set("as_of", asOf);
    return apiFetch<ProcurementOverview>(`/api/v1/procurement/overview?${params.toString()}`);
  },
  procurementOrder: (poNo: string, warehouseId?: string, asOf?: string) => {
    const params = new URLSearchParams();
    if (warehouseId) params.set("warehouse_id", warehouseId);
    if (asOf) params.set("as_of", asOf);
    const query = params.toString();
    return apiFetch<ProcurementOrderDetailResponse>(
      `/api/v1/procurement/orders/${encodeURIComponent(poNo)}${query ? `?${query}` : ""}`,
    );
  },
  replenishmentPlan: (warehouseId: string, asOf?: string, compareChangeId?: string) => {
    const params = new URLSearchParams({ warehouse_id: warehouseId });
    if (asOf) params.set("as_of", asOf);
    if (compareChangeId) params.set("compare_change_id", compareChangeId);
    return apiFetch<ReplenishmentPlan>(`/api/v1/replenishment/plan?${params.toString()}`);
  },
  operationsOverview: (warehouseId: string, windowDays = 30) => {
    const params = new URLSearchParams({ warehouse_id: warehouseId, window_days: String(windowDays) });
    return apiFetch<OperationsOverview>(`/api/v1/operations/overview?${params.toString()}`);
  },
  selectionCandidates: (warehouseId: string, windowDays = 30) => {
    const params = new URLSearchParams({ warehouse_id: warehouseId, window_days: String(windowDays) });
    return apiFetch<ProductSelectionPayload>(`/api/v1/operations/selection?${params.toString()}`);
  },
  competitorDiff: (warehouseId: string, windowDays = 30) => {
    const params = new URLSearchParams({ warehouse_id: warehouseId, window_days: String(windowDays) });
    return apiFetch<CompetitorDiffPayload>(`/api/v1/operations/competitor-diff?${params.toString()}`);
  },
};

/** Backend DATETIME values are UTC without an explicit offset; parse them as UTC. */
export function parseBackendTime(value?: string | null): number | null {
  if (!value) return null;
  const raw = String(value).trim();
  if (!raw) return null;
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw);
  const normalized = raw.includes(" ") ? raw.replace(" ", "T") : raw;
  const ms = new Date(hasZone ? normalized : `${normalized}Z`).getTime();
  return Number.isNaN(ms) ? null : ms;
}

export function fmtTime(value?: string | null): string {
  if (!value) return "—";
  const ms = parseBackendTime(value);
  const date = new Date(ms ?? value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function fmtMoney(cents?: number | null): string {
  if (cents === null || cents === undefined) return "—";
  return `¥${(cents / 100).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function emptyDash(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

const ERROR_HINTS: Record<string, string> = {
  FORBIDDEN: "当前身份没有该操作权限，请确认是否需要切换角色（MANAGER 审批 / EXECUTOR 执行 / ADMIN 管理）",
  UNAUTHORIZED: "登录身份已失效，请重新选择开发身份登录",
  OBJECT_NOT_FOUND: "未找到对应对象，请检查编号是否正确或在当前数据范围内",
  NOT_FOUND: "未找到对应对象，请检查编号是否正确",
  INVALID_APPROVAL_SCOPE: "批准范围无效：请至少选择 1 个已入库 SKU，或选择批准全部",
  GATE_NOT_APPROVED: "该变更尚未获得批准，请先完成审批再执行",
  GATE_EXPIRED: "审批已过期，请刷新页面后重新发起审批",
  SELF_APPROVAL_FORBIDDEN: "不能审批自己发起的变更，请由另一位 MANAGER 审批",
  GENERATION_MISMATCH: "审批代际已变化，请刷新页面后重新审批",
  APPROVAL_APPLY_EXPIRED: "批准后的执行窗口已过期（默认 15 分钟），请重新发起审批",
  PLAN_EXPIRED: "补货需求已过期，请重新计算补货需求后再次提交审批",
  REPLAN_REQUIRED: "补货计划已变化，请重新计算补货需求后再审批/执行",
  CHANGE_NOT_APPLYABLE: "变更当前不可执行（可能已过期或已处理），请刷新后查看最新状态",
  APPROVAL_MISMATCH: "审批记录与当前变更不一致，请刷新后重试",
  WRITE_PAUSED: "停写开关已开启，暂时不能执行写操作，请联系管理员恢复",
  CONSUMER_FENCED: "执行代际已被更新，请刷新页面后重试",
  SNAPSHOT_CHANGED: "快照已变化，该变更不能按旧快照执行，请重新发起分析",
  IDEMPOTENCY_CONFLICT: "幂等记录冲突：同一变更不能重复写入，请到回执页查看结果",
  IDEMPOTENCY_IN_PROGRESS: "相同请求正在处理中，请稍候重试，避免重复提交",
  BUDGET_EXHAUSTED: "请求过于频繁或登录失败次数过多，请稍后再试",
  TOOL_TIMEOUT: "执行请求超时，结果可能为待确认；请先轮询回执，不要重复提交",
  TOOL_EXECUTION_FAILED: "执行服务暂时失败，请查看回执或稍后重试",
  CONNECTOR_UNAVAILABLE: "沙箱服务暂时不可用，请稍后重试或联系管理员",
  VERIFY_NOT_READY: "尚未生成可核对的回执，请先轮询回执",
  VERIFY_MISMATCH: "回读核对不一致，请展开核对详情并联系管理员排查",
  NETWORK_ERROR: "无法连接后端服务，请确认 Runtime 已启动后重试",
};

export function friendlyErrorCode(code?: string | null): string {
  if (!code) return "未知错误";
  return ERROR_HINTS[code] ?? code;
}

export function formatError(err: unknown): string {
  if (err instanceof ApiError) {
    const hint = ERROR_HINTS[err.code];
    const trace = err.traceId ? ` · trace ${err.traceId}` : "";
    return hint ? `${hint}（${err.code}${trace}）` : `${err.code}：${err.message}${trace}`;
  }
  return err instanceof Error ? err.message : String(err);
}

export interface SseFrame {
  id?: string;
  event?: string;
  data: string;
}

/** Fetch-based SSE reader because EventSource cannot send dev identity headers. */
export async function consumeSse(
  url: string,
  identity: Identity,
  options: { lastEventId?: number | null; signal: AbortSignal; onFrame: (frame: SseFrame) => void; onOpen?: () => void },
): Promise<void> {
  const buildHeaders = (who: Identity) => {
    const next: Record<string, string> = {
      ...authHeaders(who),
      Accept: "text/event-stream",
    };
    if (options.lastEventId !== undefined && options.lastEventId !== null) {
      next["Last-Event-ID"] = String(options.lastEventId);
    }
    return next;
  };
  let headers = buildHeaders(identity);
  let response = await fetch(url, { headers, signal: options.signal });
  if (response.status === 401) {
    const refreshed = await refreshAccess();
    if (refreshed) {
      headers = buildHeaders(loadIdentity() ?? identity);
      response = await fetch(url, { headers, signal: options.signal });
    }
  }
  if (!response.ok) {
    let message = response.statusText;
    let code = `HTTP_${response.status}`;
    try {
      const data = await response.json();
      message = data.message ?? message;
      code = data.error_code ?? code;
    } catch {
      // ignore body parse failure
    }
    throw new ApiError(response.status, code, message);
  }
  if (!response.body) throw new ApiError(0, "NO_BODY", "当前浏览器不支持流式响应");
  options.onOpen?.();
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  const flush = (block: string) => {
    let id: string | undefined;
    let event: string | undefined;
    const dataLines: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("id:")) id = line.slice(3).trim();
      else if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
    if (dataLines.length > 0) options.onFrame({ id, event, data: dataLines.join("\n") });
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx = buffer.indexOf("\n\n");
      while (idx >= 0) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        flush(block);
        idx = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) flush(buffer);
  } finally {
    reader.releaseLock();
  }
}

export function parseEventFrame(frame: SseFrame): RunEvent | null {
  try {
    const parsed = JSON.parse(frame.data) as Record<string, unknown>;
    const seq = Number(parsed.seq ?? 0);
    const eventId = parsed.id ?? frame.id;
    return {
      id: eventId !== undefined && eventId !== null ? Number(eventId) : undefined,
      seq,
      kind: String(parsed.kind ?? frame.event ?? "message"),
      at: parsed.at ? String(parsed.at) : null,
      payload: (parsed.payload && typeof parsed.payload === "object" ? parsed.payload : parsed) as Record<string, unknown>,
    };
  } catch {
    return null;
  }
}