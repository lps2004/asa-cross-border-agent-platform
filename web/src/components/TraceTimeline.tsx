import { Alert, Empty, Tag, Timeline, Typography } from "antd";
import type { RunEvent } from "../api/types";
import { fmtTime } from "../api/client";
import { useEventStream } from "../hooks/useEventStream";

const KIND_COLOR: Record<string, string> = {
  "run.started": "blue",
  "run.completed": "green",
  "run.failed": "red",
  "model.degraded": "orange",
  "budget.exhausted": "red",
  "review_result": "purple",
  "evidence.recorded": "cyan",
  "agent.started": "gray",
  "agent.completed": "blue",
};

export function summarizeEvent(event: RunEvent): string {
  const p = event.payload || {};
  if (event.kind === "agent.started") return `agent ${String(p.role ?? "?")} 开始`;
  if (event.kind === "agent.completed") return `agent ${String(p.role ?? "?")} → ${String(p.status ?? "?")}`;
  if (event.kind === "run.completed") return `运行结束：${String(p.status ?? "?")}${p.verdict ? ` · 复核 ${String(p.verdict)}` : ""}${p.report_id ? ` · 报告 ${String(p.report_id)}` : ""}`;
  if (event.kind === "run.failed") return `运行失败：${String(p.error_code ?? p.status ?? "?")}${p.message ? ` · ${String(p.message)}` : ""}`;
  if (event.kind === "model.degraded") return `模型降级：${String(p.reason ?? "?")}`;
  if (event.kind === "budget.exhausted") return `预算耗尽：${JSON.stringify(p.usage ?? p)}`;
  const keys = Object.keys(p).filter((k) => k !== "analysis_id");
  return keys.slice(0, 3).map((k) => `${k}=${typeof p[k] === "object" ? JSON.stringify(p[k]) : String(p[k])}`).join(" · ") || "—";
}

interface Props {
  runId?: string | null;
  events?: RunEvent[];
  live?: boolean;
  compact?: boolean;
}

export default function TraceTimeline({ runId, events: external, live = false, compact = false }: Props) {
  const stream = useEventStream(runId, live);
  const events = external ?? stream.events;
  const showStreamState = live && !external;

  return (
    <div>
      {showStreamState && (
        <div className="gap-8 mb-12">
          <Tag color={stream.connected ? "green" : stream.reconnecting ? "orange" : "default"}>
            {stream.connected ? "SSE 已连接" : stream.reconnecting ? "SSE 重连中…" : "SSE 未连接"}
          </Tag>
          <Typography.Text type="secondary" className="mono">
            Last-Event-ID: {stream.lastEventId ?? "—"} · 已收 {stream.events.length} 条事件
          </Typography.Text>
        </div>
      )}
      {stream.error && <Alert type="warning" showIcon message={`事件流提示：${stream.error}`} className="mb-12" />}
      {events.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无事件。提交分析后通过 SSE 实时接收，或等待轮询刷新。" />
      ) : (
        <Timeline
          items={events.map((event) => {
            const flagged = ["model.degraded", "budget.exhausted", "run.failed"].includes(event.kind);
            return {
              color: KIND_COLOR[event.kind] ?? "blue",
              children: (
                <div className="timeline-event">
                  <div className="gap-8">
                    <span className="event-kind mono">{event.kind}</span>
                    <Tag>#{event.seq}</Tag>
                    <Typography.Text type="secondary" className="mono">{fmtTime(event.at)}</Typography.Text>
                  </div>
                  <div className={flagged ? "break" : "break"} style={{ color: flagged ? "#b45309" : undefined }}>
                    {summarizeEvent(event)}
                  </div>
                  {!compact && flagged && (
                    <div className="code-block mt-8">{JSON.stringify(event.payload, null, 2)}</div>
                  )}
                </div>
              ),
            };
          })}
        />
      )}
    </div>
  );
}