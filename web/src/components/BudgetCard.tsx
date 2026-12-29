import { Card, Empty, Progress, Tag, Typography } from "antd";
import { modeLabel } from "../presentation";
import type { Json } from "../api/types";

interface Props {
  budget?: Json | null;
  title?: string;
}

function num(value: unknown, fallback = 0): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

export default function BudgetCard({ budget, title = "共享预算使用" }: Props) {
  if (!budget || Object.keys(budget).length === 0) {
    return <Card size="small" title={title}><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无预算快照" /></Card>;
  }
  const used = (budget.used && typeof budget.used === "object" ? budget.used : {}) as Json;
  const limits = (budget.limits && typeof budget.limits === "object" ? budget.limits : {}) as Json;
  const toolCalls = num(used.tool_calls);
  const maxTools = num(used.max_tool_calls ?? limits.max_tool_calls, 0);
  const modelCalls = num(used.model_calls);
  const maxModels = num(used.max_model_calls ?? limits.max_model_calls, 0);
  const elapsed = num(used.elapsed_s);
  const timeout = num(used.timeout_s ?? limits.timeout_s, 0);
  const pct = (a: number, b: number) => (b > 0 ? Math.min(100, Math.round((a / b) * 100)) : 0);
  const tokens = num(budget.tokens);
  const replansUsed = num(budget.replans_used);
  const maxReplans = num(budget.max_replans ?? limits.max_replans);

  return (
    <Card size="small" title={title}>
      <div className="stack">
        <div>
          <div className="gap-8" style={{ justifyContent: "space-between" }}>
            <span>工具调用</span>
            <span className="mono">{toolCalls} / {maxTools || "—"}</span>
          </div>
          <Progress percent={pct(toolCalls, maxTools)} size="small" status={maxTools > 0 && toolCalls >= maxTools ? "exception" : "normal"} />
        </div>
        <div>
          <div className="gap-8" style={{ justifyContent: "space-between" }}>
            <span>模型调用</span>
            <span className="mono">{modelCalls} / {maxModels || "—"}</span>
          </div>
          <Progress percent={pct(modelCalls, maxModels)} size="small" status={maxModels > 0 && modelCalls >= maxModels ? "exception" : "normal"} />
        </div>
        <div>
          <div className="gap-8" style={{ justifyContent: "space-between" }}>
            <span>耗时</span>
            <span className="mono">{elapsed}s / {timeout || "—"}s</span>
          </div>
          <Progress percent={pct(elapsed, timeout)} size="small" status={timeout > 0 && elapsed >= timeout ? "exception" : "normal"} />
        </div>
        <div className="gap-8">
          <Tag>重规划 {replansUsed} / {maxReplans || "—"}</Tag>
          <Tag color={tokens > 0 ? "blue" : "default"}>tokens {tokens}</Tag>
          <Tag color={budget.requested_mode ? "geekblue" : "default"}>请求模式 {modeLabel(budget.requested_mode ? String(budget.requested_mode) : null)}</Tag>
          {Boolean(used.cancelled) && <Tag color="red">已取消</Tag>}
          {Boolean(budget.error_code) && <Tag color="red">错误码 {String(budget.error_code)}</Tag>}
        </div>
        {Boolean(used.cancelled) && <Typography.Text type="danger">预算已取消，后续调用被拒绝。</Typography.Text>}
      </div>
    </Card>
  );
}