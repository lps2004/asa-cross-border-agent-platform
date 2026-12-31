import type { ReactNode } from "react";
import { CheckCircleFilled, CloseCircleFilled, InfoCircleFilled, WarningFilled } from "@ant-design/icons";

type StatusTone = "info" | "success" | "warning" | "danger";

interface Props {
  tone: StatusTone;
  title: ReactNode;
  detail?: ReactNode;
  action?: ReactNode;
  className?: string;
}

const ICON = {
  info: InfoCircleFilled,
  success: CheckCircleFilled,
  warning: WarningFilled,
  danger: CloseCircleFilled,
} as const;

export default function StatusStrip({ tone, title, detail, action, className }: Props) {
  const Icon = ICON[tone];
  return (
    <div className={`status-strip status-strip--${tone}${className ? ` ${className}` : ""}`} role={tone === "danger" ? "alert" : "status"}>
      <div className="status-strip-main">
        <Icon className="status-strip-icon" aria-hidden="true" />
        <span className="status-strip-title">{title}</span>
        {detail && <span className="status-strip-detail">{detail}</span>}
      </div>
      {action && <div className="status-strip-actions">{action}</div>}
    </div>
  );
}
