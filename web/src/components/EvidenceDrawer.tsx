import { Alert, Drawer, Empty, Space, Spin, Tabs, Tag, Typography } from "antd";
import type { EvidenceData, EvidenceRef, QueryAudit } from "../api/types";
import { emptyDash, fmtTime } from "../api/client";

interface Props {
  open: boolean;
  onClose: () => void;
  analysisId: string;
  evidence?: EvidenceData;
  loading?: boolean;
  error?: string | null;
  evidenceIds: string[];
  onClearFilter: () => void;
}

const SOURCE_COLORS: Record<string, string> = {
  METRIC: "blue", SQL: "purple", SNAPSHOT: "cyan", KNOWLEDGE: "green", GRAPH: "magenta", DOC: "gold",
};

function EvidenceItem({ item }: { item: EvidenceRef }) {
  return (
    <div style={{ border: "1px solid var(--separator-soft)", borderRadius: "var(--radius-sm)", padding: "10px 12px", marginBottom: 8 }}>
      <Space size={6} wrap>
        <Tag color={SOURCE_COLORS[item.source_type.toUpperCase()] ?? "geekblue"}>{item.source_type}</Tag>
        <Tag color={item.valid ? "green" : "red"}>{item.valid ? "有效" : "无效"}</Tag>
        <Typography.Text strong className="mono">{item.evidence_id}</Typography.Text>
      </Space>
      <div className="mt-8"><strong>{item.source_id}</strong></div>
      {item.excerpt && <Typography.Paragraph className="mt-8" style={{ marginBottom: 4 }}>{item.excerpt}</Typography.Paragraph>}
      <div className="identity-meta mono">
        owner {item.owner_type}/{item.owner_id} · version {emptyDash(item.source_version)} · {fmtTime(item.created_at)}
      </div>
    </div>
  );
}

function AuditItem({ audit }: { audit: QueryAudit }) {
  return (
    <div style={{ border: "1px solid var(--separator-soft)", borderRadius: "var(--radius-sm)", padding: "10px 12px", marginBottom: 8 }}>
      <Space size={6} wrap>
        <Tag>{audit.query_type}</Tag>
        <Tag color={audit.status === "OK" || audit.status === "SUCCESS" ? "green" : "orange"}>{audit.status}</Tag>
        <Tag>{audit.row_count} 行</Tag>
        <Typography.Text className="mono">{audit.query_id}</Typography.Text>
      </Space>
      <div className="mt-8"><strong>编译查询</strong></div>
      <div className="code-block">{audit.compiled_query || "（空）"}</div>
      <div className="mt-8"><strong>血缘 lineage</strong></div>
      <div className="code-block">{JSON.stringify(audit.lineage ?? {}, null, 2)}</div>
      {audit.error_code && <Alert className="mt-8" type="error" showIcon message={`错误码：${audit.error_code}`} />}
      <div className="identity-meta mono mt-8">执行于 {fmtTime(audit.executed_at)}</div>
    </div>
  );
}

export default function EvidenceDrawer({ open, onClose, analysisId, evidence, loading, error, evidenceIds, onClearFilter }: Props) {
  const refs = evidence?.evidence_refs ?? [];
  const audits = evidence?.query_audits ?? [];
  const filtered = evidenceIds.length > 0 ? refs.filter((r) => evidenceIds.includes(r.evidence_id)) : refs;
  const filteredIds = new Set(filtered.map((r) => r.evidence_id));
  const relatedAudits = audits.filter((a) => {
    const hay = JSON.stringify({ plan: a.plan, lineage: a.lineage, query: a.compiled_query });
    return Array.from(filteredIds).some((id) => hay.includes(id)) || evidenceIds.length === 0 || filtered.length === 0;
  });

  return (
    <Drawer
      title={`证据与血缘 · ${analysisId}`}
      width={620}
      open={open}
      onClose={onClose}
      destroyOnClose={false}
    >
      {loading && <Spin className="mb-12" />}
      {error && <Alert type="error" showIcon message={error} className="mb-12" />}
      {evidenceIds.length > 0 && (
        <Alert
          type="info"
          showIcon
          className="mb-12"
          message={`已按声明筛选：${evidenceIds.length} 条 evidence_id`}
          description={<a onClick={onClearFilter}>清除筛选，显示全部分析证据</a>}
        />
      )}
      <Tabs
        items={[
          {
            key: "evidence",
            label: `证据引用（${filtered.length}/${refs.length}）`,
            children: loading ? null : filtered.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={evidenceIds.length > 0 ? "该声明引用的 evidence_id 在证据表中未找到" : "没有证据引用记录"} />
            ) : (
              <div>
                {filtered.map((item) => <EvidenceItem key={item.evidence_id} item={item} />)}
              </div>
            ),
          },
          {
            key: "audits",
            label: `查询血缘（${relatedAudits.length}/${audits.length}）`,
            children: loading ? null : relatedAudits.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有 query_audits 记录" />
            ) : (
              <div>
                {evidenceIds.length > 0 && filtered.length > 0 && (
                  <Typography.Paragraph type="secondary">
                    显示包含当前声明证据 ID 的查询；切换到「全部查询」可查看完整审计列表。
                  </Typography.Paragraph>
                )}
                {relatedAudits.map((a) => <AuditItem key={a.query_id} audit={a} />)}
              </div>
            ),
          },
          {
            key: "all",
            label: `全部查询（${audits.length}）`,
            children: audits.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有查询审计记录" />
            ) : (
              <div>{audits.map((a) => <AuditItem key={a.query_id} audit={a} />)}</div>
            ),
          },
        ]}
      />
    </Drawer>
  );
}