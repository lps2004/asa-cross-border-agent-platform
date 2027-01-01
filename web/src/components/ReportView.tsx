import { Alert, Card, Collapse, Empty, Space, Tag, Typography } from "antd";
import type { AnalysisReport, Claim } from "../api/types";
import { emptyDash } from "../api/client";
import { analysisStatusDisplay, citationSourceTypeLabel, reportBusinessText } from "../presentation";

interface ClaimMeta {
  label: string;
  color: string;
  cls: string;
}

const CLAIM_META: Record<string, ClaimMeta> = {
  FACT: { label: "事实", color: "blue", cls: "fact" },
  HYPOTHESIS: { label: "待验证假设", color: "gold", cls: "hypothesis" },
  LIMITATION: { label: "限制说明", color: "default", cls: "limitation" },
};

interface Props {
  report: AnalysisReport;
  selectedClaimId?: string | null;
  onSelectClaim: (claim: Claim) => void;
}

function citationLabel(item: unknown): { type: string; label: string; text: string } {
  if (typeof item === "string") {
    const [head] = item.split(":");
    const type = head || "引用";
    return { type, label: citationSourceTypeLabel(type), text: item };
  }
  if (item && typeof item === "object") {
    const obj = item as Record<string, unknown>;
    const type = String(obj.source_type ?? obj.type ?? obj.source ?? "引用");
    const text = String(obj.excerpt ?? obj.title ?? obj.source_id ?? obj.evidence_id ?? JSON.stringify(obj));
    return { type, label: citationSourceTypeLabel(type), text };
  }
  return { type: "引用", label: "其他来源", text: emptyDash(item) };
}

function claimScopeSummary(scope?: unknown): string | null {
  if (!scope || typeof scope !== "object" || Array.isArray(scope)) return null;
  const warehouseId = (scope as Record<string, unknown>).warehouse_id;
  return typeof warehouseId === "string" && warehouseId.trim() ? `范围 ${warehouseId}` : null;
}

export default function ReportView({ report, selectedClaimId, onSelectClaim }: Props) {
  const { report: header, claims, citations, task_status } = report;
  const payload = header.payload || {};
  const content = payload as Record<string, unknown>;
  const statusMeta = analysisStatusDisplay(task_status);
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
  const citationGroups = citations.reduce<Array<{ label: string; items: Array<{ idx: number; text: string }> }>>((acc, item, idx) => {
    const labeled = citationLabel(item);
    let group = acc.find((entry) => entry.label === labeled.label);
    if (!group) {
      group = { label: labeled.label, items: [] };
      acc.push(group);
    }
    group.items.push({ idx, text: labeled.text });
    return acc;
  }, []);
  const degradedReason = content.degraded_reason;

  const claimsSection = totalClaims === 0 ? (
    <Card size="small" title="结论声明">
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本次报告未写入分类型结论">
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
          本次报告没有事实、待验证假设或限制说明记录；请不要把空结果当作「已验证」。
        </Typography.Paragraph>
      )}
    </Card>
  ) : (
    groups.map(({ type, items }) => {
      const meta = CLAIM_META[type] ?? { label: type, color: "default", cls: "" };
      return (
        <Card key={type} size="small" title={`${meta.label}（${items.length}）`}>
          {items.length === 0 ? (
            <Typography.Text type="secondary">本报告没有「{meta.label}」类结论</Typography.Text>
          ) : (
            <div className="report-claim-list">
              {items.map((claim) => {
                const scopeLabel = claimScopeSummary(claim.scope);
                return (
                  <button
                    key={claim.claim_id}
                    type="button"
                    className={`claim-card ${meta.cls}${selectedClaimId === claim.claim_id ? " selected" : ""}`}
                    onClick={() => onSelectClaim(claim)}
                    title={`声明编号 ${claim.claim_id}`}
                    aria-label={`查看第 ${claim.seq} 条${meta.label}的证据`}
                  >
                    <span className="claim-card-meta">
                      <Tag color={meta.color}>{meta.label}</Tag>
                      <span className="report-claim-index">第 {claim.seq} 条</span>
                      {claim.evidence_ids.length === 0 ? (
                        <Tag color="red">无证据引用</Tag>
                      ) : (
                        <Tag>{claim.evidence_ids.length} 条证据</Tag>
                      )}
                      {scopeLabel && <span className="report-claim-index">{scopeLabel}</span>}
                    </span>
                    <span className="claim-card-text">{reportBusinessText(claim.claim_text)}</span>
                    {claim.evidence_ids.length > 0 && (
                      <span className="claim-card-hint">点按查看证据与查询血缘</span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </Card>
      );
    })
  );

  return (
    <div className="stack report-view">
      {isDegraded && (
        <Alert
          type="warning"
          showIcon
          message="分析已降级"
          description={(
            <span>
              部分分析能力不可用，结果仅保留已核验的事实结论，请不要当作完整成功结果使用。
              {degradedReason !== undefined && degradedReason !== null && degradedReason !== "" && (
                <details className="tech-details">
                  <summary>查看降级原因</summary>
                  <div className="mono break">{String(degradedReason)}</div>
                </details>
              )}
            </span>
          )}
        />
      )}
      {isBlocked && (
        <Alert
          type="error"
          showIcon
          message={`分析未完成（${statusMeta.label}）`}
          description="当前没有可交付的成功结论；请查看「处理进度」了解具体原因。"
        />
      )}

      <Card size="small" className="report-summary-card">
        <div className="section-label">报告摘要</div>
        <Typography.Paragraph style={{ marginBottom: 8 }}>
          {reportBusinessText(header.summary || (typeof payload.summary === "string" ? payload.summary : "")) || "（无摘要）"}
        </Typography.Paragraph>
        <Space size={8} wrap>
          <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
          <Tag>版本 v{report.plan_version}</Tag>
          {typeof payload.title === "string" && <Typography.Text type="secondary">{payload.title}</Typography.Text>}
        </Space>
        <details className="tech-details">
          <summary>查看报告编号与技术状态</summary>
          <div className="report-tech-grid">
            <span>报告编号 <span className="mono">{header.report_id}</span></span>
            <span>原始状态 <span className="mono">{emptyDash(header.status)}</span></span>
            <span>任务状态 <span className="mono">{emptyDash(task_status)}</span></span>
          </div>
        </details>
      </Card>

      {claimsSection}

      <Card
        size="small"
        className="report-citations-card"
        title="引用与来源"
        extra={<Typography.Text type="secondary">共 {citations.length} 条引用 · {citationGroups.length} 种来源</Typography.Text>}
      >
        {citations.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="本报告没有登记可核验引用，结论依据不足，请谨慎使用。"
          />
        ) : (
          <Collapse
            ghost
            size="small"
            className="report-citations-collapse"
            defaultActiveKey={citations.length <= 4 ? ["citations"] : []}
            items={[{
              key: "citations",
              label: (
                <span>
                  {citations.length > 4 ? `展开查看全部 ${citations.length} 条引用` : `查看全部 ${citations.length} 条引用`}
                </span>
              ),
              children: (
                <div className="report-citation-groups">
                  {citationGroups.map((group) => (
                    <div key={group.label} className="report-citation-group">
                      <div className="report-citation-group-title">
                        <span>{group.label}</span>
                        <span>{group.items.length} 条</span>
                      </div>
                      <ul className="report-citation-list">
                        {group.items.map((item) => (
                          <li key={item.idx}>
                            <span className="mono break">{item.text}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              ),
            }]}
          />
        )}
      </Card>
    </div>
  );
}
