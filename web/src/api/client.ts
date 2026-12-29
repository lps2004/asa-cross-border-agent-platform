import type {
  AlertItem, AnalysisDetail, AnalysisReport, AnalysisTask, Collaboration, ErrorEnvelope, EvaluationDashboard,
  EvidenceData, Identity, Observation, ProposalData, QualityHealth, RunEvent, WorkbenchApproval, WorkbenchReceipt,
  WorkbenchSnapshot, WorkbenchVerification,
} from "./types";

const STORAGE_KEY = "asa.workbench.identity";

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
  return {
    "X-Tenant-Id": identity.tenant_id,
    "X-Environment-Id": identity.env_id,
    "X-User-Id": identity.user_id,
  };
}

function requireIdentity(): Identity {
  const identity = loadIdentity();
  if (!identity) throw new ApiError(401, "UNAUTHORIZED", "请先选择开发身份登录");
  return identity;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, identity?: Identity): Promise<T> {
  const who = identity ?? requireIdentity();
  const headers: Record<string, string> = { ...authHeaders(who), ...(init.headers as Record<string, string> | undefined) };
  if (init.body !== undefined && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers });
  } catch (err) {
    throw new ApiError(0, "NETWORK_ERROR", `无法连接后端：${(err as Error).message}`);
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
  overview: (limit = 50) => apiFetch<WorkbenchSnapshot>(`/api/v1/workbench/overview?limit=${limit}`),
  approvals: (scope: "mine" | "managed" = "mine") =>
    apiFetch<{ items: WorkbenchApproval[]; count: number; scope?: string }>(`/api/v1/workbench/approvals?limit=200&scope=${scope}`),
  receipts: () => apiFetch<{ items: WorkbenchReceipt[]; count: number }>("/api/v1/workbench/receipts?limit=200"),
  verifications: () => apiFetch<{ items: WorkbenchVerification[]; count: number }>("/api/v1/workbench/verifications?limit=200"),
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

  quality: () => apiFetch<QualityHealth>("/api/v1/quality/health"),
  evaluations: () => apiFetch<EvaluationDashboard>("/api/v1/evaluations/dashboard"),
};

export function fmtTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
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

export function formatError(err: unknown): string {
  if (err instanceof ApiError) {
    const trace = err.traceId ? ` · trace ${err.traceId}` : "";
    return `${err.code}：${err.message}${trace}`;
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
  const headers: Record<string, string> = {
    ...authHeaders(identity),
    Accept: "text/event-stream",
  };
  if (options.lastEventId !== undefined && options.lastEventId !== null) {
    headers["Last-Event-ID"] = String(options.lastEventId);
  }
  const response = await fetch(url, { headers, signal: options.signal });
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