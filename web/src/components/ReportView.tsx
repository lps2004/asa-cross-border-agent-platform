import { Alert, Card, Empty, Space, Tag, Typography } from "antd";
import type { AnalysisReport, Claim } from "../api/types";
import { emptyDash } from "../api/client";

const CLAIM_META: Record<string, { label: string; color: string; cls: string }> = {
  FACT: { label: "事实 FACT", color: "blue", cls: "fact" },
  HYPOTHESIS: { label: "假设 HYPOTHESIS", color: "gold", cls: "hypothesis" },
  LIMITATION: { label: "限制 LIMITATION", color: "default", cls: "limitation" },
};

interface Props {
  report: AnalysisReport;
  selectedClaimId?: string | null;
  onSelectClaim: (claim: Claim) => void;
}

function citationLabel(item: unknown): { type: string; text: string } {
  if (typeof item === "string") {
    const [head] = item.split(":");
    const type = head === "snapshot" ? "快照" : head === "sql" ? "SQL" : head === "metric" ? "指标" : head === "graph" ? "图谱" : head === "kb" || head === "knowledge" ? "知识" : head || "引用";
    return { type, text: item };
  }
  if (item && typeof item === "object") {
    const obj = item as Record<string, unknown>;
    const type = String(obj.source_type ?? obj.type ?? obj.source ?? "引用");
    const text = String(obj.excerpt ?? obj.title ?? obj.source_id ?? obj.evidence_id ?? JSON.stringify(obj));
    return { type, text };
  }
  return { type: "引用", text: emptyDash(item) };
}

export default function ReportView({ report, selectedClaimId, onSelectClaim }: Props) {
  const { report: header, claims, citations, task_status } = report;
  const payload = header.payload || {};
  const isDegraded = task_status === "DEGRADED";
  const isBlocked = task_status === "BLOCKED" || task_status === "FAILED";
  const groups = ["FACT", "HYPOTHESIS", "LIMITATION"].map((type) => ({
    type,
    items: claims.filter((c) => c.claim_type === type),
  }));
  const fallback = {
    FACT: Array.isArray(payload.facts) ? (payload.facts as unknown[]) : [],
    HYPOTHESIS: Array.isArray(payload.hypotheses) ? (payload.hypotheses as unknown[]) : [],
    LIMITATION: Array.isArray(payload.limitations) ? (payload.limitations as unknown[]) : [],
  } as Record<string, unknown[]>;
  const totalClaims = claims.length;
  const citationTypes = Array.from(new Set(citations.map((c) => citationLabel(c).type)));

  return (
    <div className="stack">
      {isDegraded && (
        <Alert
          type="warning"
          showIcon
          message="分析已降级（DEGRADED）"
          description={`降级原因码：${String((payload as Record<string, unknown>).degraded_reason ?? "见运行详情 / 协作轨迹")}。降级结果不等同于成功，仅保留已可核验的事实。`}
        />
      )}
      {isBlocked && (
        <Alert
          type="error"
          showIcon
          message="分析被阻塞或失败（BLOCKED / FAILED）"
          description="当前没有可交付的成功结论；请查看协作轨迹中的错误码与证据缺口。"
        />
      )}

      <Card size="small">
        <div className="section-label">报告摘要 · {header.report_id}</div>
        <Typography.Paragraph style={{ marginBottom: 8 }}>
          {header.summary || (typeof payload.summary === "string" ? payload.summary : "") || "（无摘要）"}
        </Typography.Paragraph>
        <Space size={8} wrap>
          <Tag color={isDegraded ? "orange" : isBlocked ? "red" : "green"}>{task_status}</Tag>
          <Tag>计划版本 v{report.plan_version}</Tag>
          <Tag>报告状态 {emptyDash(header.status)}</Tag>
          {typeof payload.title === "string" && <Typography.Text type="secondary">{payload.title}</Typography.Text>}
        </Space>
      </Card>

      <Card
        size="small"
        title="引用与来源"
        extra={<Typography.Text type="secondary">共 {citations.length} 条引用 / {citationTypes.length} 种来源</Typography.Text>}
      >
        {citations.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本报告没有登记可核验引用（CITATION_MISSING 风险）" />
        ) : (
          <Space direction="vertical" size={6} className="full-width">
            <Space size={6} wrap>
              {citationTypes.map((t) => <Tag key={t} color="geekblue">{t}</Tag>)}
            </Space>
            {citations.map((c, idx) => {
              const label = citationLabel(c);
              return (
                <div key={idx} className="gap-8">
                  <Tag color="geekblue">{label.type}</Tag>
                  <Typography.Text className="mono break">{label.text}</Typography.Text>
                </div>
              );
            })}
          </Space>
        )}
      </Card>

      {totalClaims === 0 ? (
        <Card size="small" title="结论声明">
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未写入分类型 claim 记录">
            {Object.entries(fallback).map(([type, items]) => items.length > 0 && (
              <div key={type} className="mt-8" style={{ textAlign: "left" }}>
                <Tag color={CLAIM_META[type]?.color}>{CLAIM_META[type]?.label ?? type}</Tag>
                <ul>
                  {items.map((text, i) => <li key={i}>{emptyDash(text)}</li>)}
                </ul>
              </div>
            ))}
          </Empty>
          {Object.values(fallback).every((items) => items.length === 0) && (
            <Typography.Paragraph type="secondary" className="mt-8">
              没有 FACT / HYPOTHESIS / LIMITATION 记录；请不要把空结果当作「已验证」。
            </Typography.Paragraph>
          )}
        </Card>
      ) : (
        groups.map(({ type, items }) => {
          const meta = CLAIM_META[type] ?? { label: type, color: "default", cls: "" };
          return (
            <Card key={type} size="small" title={`${meta.label}（${items.length}）`}>
              {items.length === 0 ? (
                <Typography.Text type="secondary">无 {type} 声明</Typography.Text>
              ) : (
                <Space direction="vertical" size={8} className="full-width">
                  {items.map((claim) => (
                    <div
                      key={claim.claim_id}
                      className={`claim-card ${meta.cls} ${selectedClaimId === claim.claim_id ? "selected" : ""}`}
                      style={{ padding: "10px 12px", background: "var(--bg)", cursor: "pointer", borderRadius: "var(--radius-sm)" }}
                      onClick={() => onSelectClaim(claim)}
                    >
                      <Space size={6} wrap style={{ marginBottom: 4 }}>
                        <Tag color={meta.color}>{claim.claim_type}</Tag>
                        <Typography.Text type="secondary" className="mono">#{claim.seq} · {claim.claim_id}</Typography.Text>
                        <Tag>{claim.evidence_ids.length} 条证据</Tag>
                      </Space>
                      <div>{claim.claim_text}</div>
                      <div className="gap-8 mt-8">
                        {claim.evidence_ids.length === 0 ? (
                          <Tag color="red">无证据引用</Tag>
                        ) : claim.evidence_ids.map((eid) => (
                          <Tag key={eid} color="blue" className="mono">{eid}</Tag>
                        ))}
                        {Object.keys(claim.scope ?? {}).length > 0 && (
                          <Typography.Text type="secondary" className="mono">
                            scope {JSON.stringify(claim.scope).slice(0, 120)}
                          </Typography.Text>
                        )}
                      </div>
                    </div>
                  ))}
                </Space>
              )}
            </Card>
          );
        })
      )}
    </div>
  );
}