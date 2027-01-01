import { useMemo } from "react";
import { Alert, Empty, Tag, Timeline, Typography } from "antd";
import type { RunEvent } from "../api/types";
import { fmtTime } from "../api/client";
import { useEventStream } from "../hooks/useEventStream";
import {
  buildBusinessTimeline,
  timelineStreamStatusDisplay,
  type TimelineEventView,
} from "../presentation";

const TONE_COLOR: Record<TimelineEventView["tone"], string> = {
  info: "blue",
  success: "green",
  warning: "orange",
  danger: "red",
  neutral: "default",
};

export function summarizeEvent(event: RunEvent): string {
  const p = (event.payload || {}) as Record<string, unknown>;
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
  taskStatus?: string | null;
  scene?: string | null;
}

export default function TraceTimeline({ runId, events: external, live = false, compact = false, taskStatus, scene }: Props) {
  const stream = useEventStream(runId, live && !external);
  const events = external ?? stream.events;
  const showStreamState = live && !external;
  const businessEvents = useMemo(() => buildBusinessTimeline(events, scene), [events, scene]);
  const status = timelineStreamStatusDisplay({
    taskStatus,
    connected: stream.connected,
    reconnecting: stream.reconnecting,
    ended: stream.ended,
    error: stream.error,
    eventCount: events.length,
    live: showStreamState,
  });
  const rawStreamState = stream.connected
    ? "SSE 已连接"
    : stream.reconnecting
      ? "SSE 重连中…"
      : stream.ended
        ? "任务完成后正常关闭"
        : stream.error
          ? "连接异常"
          : "SSE 未连接";

  return (
    <div className="analysis-progress">
      {showStreamState && (
        <div className="gap-8 mb-12 analysis-progress-summary">
          <Tag color={status.color}>{status.label}</Tag>
          <Typography.Text type="secondary">{status.summary}</Typography.Text>
        </div>
      )}
      {showStreamState && stream.error && (
        <Alert
          type="warning"
          showIcon
          className="mb-12"
          message="处理记录加载遇到问题"
          description="实时连接多次重试失败，请点击页面右上角「刷新」重试。"
        />
      )}
      {businessEvents.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无处理记录。提交分析后这里会显示处理进度。" />
      ) : (
        <Timeline
          className="analysis-timeline"
          items={businessEvents.map((item) => ({
            color: TONE_COLOR[item.tone],
            children: (
              <div className="timeline-event timeline-event--business">
                <div className="gap-8">
                  <span className="event-title">{item.title}</span>
                  <Tag color={TONE_COLOR[item.tone]}>{item.statusLabel}</Tag>
                  {item.at && <Typography.Text type="secondary" className="mono">{fmtTime(item.at)}</Typography.Text>}
                </div>
                {item.detail && <div className="event-detail">{item.detail}</div>}
              </div>
            ),
          }))}
        />
      )}

      {!compact && (
        <details className="tech-details analysis-tech-details">
          <summary>查看技术明细（事件流、原始字段）</summary>
          <div className="tech-details-body">
            {showStreamState && (
              <div className="gap-8 mb-12 tech-stream-meta">
                <Tag>{rawStreamState}</Tag>
                <Typography.Text type="secondary" className="mono">
                  Last-Event-ID: {stream.lastEventId ?? "—"} · 已收 {events.length} 条事件
                  {stream.error ? ` · 错误：${stream.error}` : ""}
                </Typography.Text>
              </div>
            )}
            {events.length === 0 ? (
              <Typography.Text type="secondary">暂无原始事件记录。</Typography.Text>
            ) : (
              <ol className="raw-event-list">
                {events.map((event) => (
                  <li key={`${event.id ?? "seq"}-${event.seq}-${event.kind}`} className="raw-event-item">
                    <div className="gap-8">
                      <span className="event-kind mono">{event.kind}</span>
                      <Tag>#{event.seq}</Tag>
                      <Typography.Text type="secondary" className="mono">{fmtTime(event.at)}</Typography.Text>
                    </div>
                    <div className="break">{summarizeEvent(event)}</div>
                    <details className="raw-event-payload">
                      <summary>原始数据</summary>
                      <pre className="code-block mt-8">{JSON.stringify(event.payload, null, 2)}</pre>
                    </details>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </details>
      )}
    </div>
  );
}
