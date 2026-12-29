import { Alert, Card, Descriptions, Empty, Space, Table, Tag, Typography } from "antd";
import type { ProposalData } from "../api/types";
import { emptyDash, fmtTime } from "../api/client";

interface Props {
  data?: ProposalData;
  loading?: boolean;
  onSelectVersion?: (version: number) => void;
}

function renderValue(value: unknown) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return <span className="mono break">{JSON.stringify(value)}</span>;
  return String(value);
}

export default function ProposalCompare({ data, loading, onSelectVersion }: Props) {
  if (loading) return <Card size="small" loading />;
  if (!data) return <Card size="small"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="选择方案查看版本与候选对比" /></Card>;
  const { proposal, versions, candidates, selected_candidate_id, snapshot_id } = data;
  const candidateKeys = Array.from(new Set(candidates.flatMap((c) => Object.keys(c).filter((k) => k !== "candidate_id"))));
  const candidateColumns = [
    {
      title: "候选", dataIndex: "candidate_id", width: 180, fixed: "left" as const,
      render: (id: string) => (
        <Space size={4}>
          <strong className="mono">{id ?? "—"}</strong>
          {id === selected_candidate_id && <Tag color="green">已选</Tag>}
        </Space>
      ),
    },
    ...candidateKeys.map((key) => ({
      title: key,
      dataIndex: key,
      key,
      render: (value: unknown) => renderValue(value),
    })),
  ];
  return (
    <div className="stack">
      <Card size="small" title={<span>方案 <span className="mono">{proposal.proposal_id}</span></span>}>
        <Descriptions size="small" column={1} bordered>
          <Descriptions.Item label="版本 / 状态">
            <Tag color="blue">v{proposal.version ?? "—"}</Tag>
            <Tag>{emptyDash(proposal.status)}</Tag>
            {proposal.action && <Tag color="geekblue">{proposal.action}</Tag>}
          </Descriptions.Item>
          <Descriptions.Item label="快照">{snapshot_id ?? proposal.snapshot_id ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="创建时间">{fmtTime(proposal.created_at)}</Descriptions.Item>
          <Descriptions.Item label="目标 target">{renderValue(proposal.target_json)}</Descriptions.Item>
          <Descriptions.Item label="参数 params">{renderValue(proposal.params_json)}</Descriptions.Item>
          <Descriptions.Item label="证据 evidence">{renderValue(proposal.evidence_json)}</Descriptions.Item>
        </Descriptions>
      </Card>

      <Card size="small" title={`同快照候选比较（${candidates.length} 个候选）`}>
        <Alert
          type="info" showIcon className="mb-12"
          message={`所有候选基于同一快照 ${snapshot_id ?? "—"}；当前选中：${selected_candidate_id ?? "未选择"}`}
          description="比较表只展示方案 params 中登记的候选字段，不对缺失字段补 0 或推断优劣。"
        />
        {candidates.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该方案没有候选比较数据" />
        ) : (
          <Table
            rowKey={(row) => String(row.candidate_id ?? JSON.stringify(row))}
            size="small"
            pagination={false}
            dataSource={candidates}
            columns={candidateColumns as never}
            scroll={{ x: "max-content" }}
            rowClassName={(row) => (row.candidate_id === selected_candidate_id ? "claim-card selected" : "")}
          />
        )}
      </Card>

      <Card size="small" title={`历史版本（${versions.length}）`}>
        <Table<Record<string, unknown>>
          rowKey={(row) => `${String(row.proposal_id ?? proposal.proposal_id)}-${String(row.version ?? Math.random())}`}
          size="small"
          pagination={false}
          dataSource={versions}
          columns={[
            { title: "版本", dataIndex: "version", width: 80, render: (v: number) => <Tag color={v === proposal.version ? "blue" : "default"}>v{v}</Tag> },
            { title: "状态", dataIndex: "status", render: (v: string) => <Tag>{emptyDash(v)}</Tag> },
            { title: "动作", dataIndex: "action", render: (v: string) => emptyDash(v) },
            { title: "快照", dataIndex: "snapshot_id", render: (v: string) => <span className="mono">{emptyDash(v)}</span> },
            { title: "创建时间", dataIndex: "created_at", render: (v: string) => <span className="mono">{fmtTime(v)}</span> },
            {
              title: "操作",
              render: (_: unknown, row: { version?: number }) => row.version ? (
                <ButtonLike onClick={() => onSelectVersion?.(row.version!)} label={row.version === proposal.version ? "当前查看" : "查看该版本"} />
              ) : "—",
            },
          ]}
        />
        <Typography.Paragraph type="secondary" className="mt-8" style={{ marginBottom: 0 }}>
          切换历史版本会重新请求 /proposals/{proposal.proposal_id}?version=N，比较候选与快照随版本返回。
        </Typography.Paragraph>
      </Card>
    </div>
  );
}

function ButtonLike({ label, onClick }: { label: string; onClick: () => void }) {
  return <a onClick={onClick}>{label}</a>;
}

// Keep Table import used in isolated type builds.
void Table;