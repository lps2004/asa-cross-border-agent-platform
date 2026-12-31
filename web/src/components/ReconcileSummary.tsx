import { Alert, Card, Col, Empty, Row, Statistic, Table, Typography } from "antd";
import type { Json } from "../api/types";
import { emptyDash, fmtMoney, fmtTime } from "../api/client";

const MISMATCH_LABELS: Record<string, string> = {
  receipt_mismatch: "回执金额或内容不一致",
  orphan_control: "控制面有执行记录但域回执缺失",
  orphan_failed_write: "执行失败但域存在回执",
  orphan_supply: "供应域存在未登记回执",
  orphan_trade: "交易域存在未登记回执",
  orphan_crm: "CRM 域存在未登记回执",
};

interface Props {
  data?: Json | null;
  loading?: boolean;
}

export default function ReconcileSummary({ data, loading }: Props) {
  if (loading) return <Card size="small" loading />;
  if (!data || Object.keys(data).length === 0) {
    return <Card size="small"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无对账结果" /></Card>;
  }
  const ok = Boolean(data.ok);
  const unknown = Array.isArray(data.unknown) ? (data.unknown as string[]) : [];
  const mismatches = Array.isArray(data.mismatches) ? (data.mismatches as Json[]) : [];
  return (
    <Card size="small" title="执行对账摘要">
      <Alert
        type={ok ? "success" : "error"}
        showIcon
        className="mb-12"
        message={ok ? "对账通过：控制面与域回执一致，无重复/孤儿/金额不一致" : "对账发现异常，请查看不匹配明细"}
        description={<span className="mono">核对时间 {fmtTime(String(data.checked_at ?? ""))} · 对账只读，不自动重发或改写</span>}
      />
      <Row gutter={12} style={{ marginBottom: 12 }}>
        <Col span={6}><Statistic title="控制面执行" value={Number(data.control_executions ?? 0)} /></Col>
        <Col span={6}><Statistic title="域回执" value={Number(data.domain_receipts ?? 0)} /></Col>
        <Col span={6}><Statistic title="重复" value={Number(data.duplicates ?? 0)} valueStyle={{ color: Number(data.duplicates ?? 0) > 0 ? "var(--danger-text)" : undefined }} /></Col>
        <Col span={6}><Statistic title="孤儿 / 金额不一致" value={`${Number(data.orphans ?? 0)} / ${Number(data.amount_mismatches ?? 0)}`} /></Col>
      </Row>
      <div className="section-label">UNKNOWN / EXECUTING 待确认（{unknown.length}）</div>
      {unknown.length === 0 ? <Typography.Text type="secondary">无待确认执行</Typography.Text> : (
        <div className="gap-8 mb-12">{unknown.map((id) => <span key={id} className="mono" style={{ background: "var(--warning-bg)", border: "1px solid rgba(138, 75, 0, 0.18)", padding: "2px 6px", borderRadius: 8 }}>{id}</span>)}</div>
      )}
      {mismatches.length > 0 && (
        <>
          <div className="section-label mt-16">不匹配明细（{mismatches.length}）</div>
          <Table
            rowKey={(r, i) => `${String(r.change_id ?? i)}-${i}`}
            size="small"
            pagination={false}
            dataSource={mismatches}
            columns={[
              { title: "类型", dataIndex: "type", render: (v: unknown) => MISMATCH_LABELS[String(v)] ?? emptyDash(v) },
              { title: "变更编号", dataIndex: "change_id", render: (v: unknown) => <span className="mono">{emptyDash(v)}</span> },
              {
                title: "详情",
                render: (_: unknown, r: Json) => (
                  <div>
                    {r.type === "receipt_mismatch" && (
                      <div>控制面金额 {fmtMoney(r.control as number | null)} / 域回执金额 {fmtMoney(r.domain as number | null)}</div>
                    )}
                    <details className="tech-details">
                      <summary>查看原始字段</summary>
                      <pre className="code-block">{JSON.stringify(r, null, 2)}</pre>
                    </details>
                  </div>
                ),
              },
            ]}
          />
        </>
      )}
    </Card>
  );
}