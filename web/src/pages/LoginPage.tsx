import { useState } from "react";
import { Alert, Button, Card, Radio, Space, Tag, Typography } from "antd";
import { ArrowRightOutlined, ExperimentOutlined } from "@ant-design/icons";
import { useLocation, useNavigate } from "react-router-dom";
import { FIXTURE_IDENTITIES, saveIdentity } from "../api/client";

export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [selected, setSelected] = useState(0);
  const identity = FIXTURE_IDENTITIES[selected];

  const enter = () => {
    saveIdentity(identity);
    const from = (location.state as { from?: string } | null)?.from;
    navigate(from && from !== "/login" ? from : "/", { replace: true });
  };

  return (
    <div className="login-bg">
      <Card className="login-card">
        <Space direction="vertical" size={16} className="full-width">
          <div>
            <Typography.Title level={3} style={{ marginBottom: 4 }}>
              <ExperimentOutlined style={{ color: "#1f5fbf", marginRight: 8 }} />
              ASA 多 Agent 工作台 · 开发登录
            </Typography.Title>
            <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
              仅用于本地开发与验收：选择 fixtures 中的租户 / 用户 / 环境组合，身份写入 sessionStorage 并随请求头发送，
              不保存密码、不接入真实认证。所有读写仍由服务端校验角色与数据范围。
            </Typography.Paragraph>
          </div>

          <Alert
            type="info"
            showIcon
            message="身份只在当前浏览器标签页会话内有效"
            description="切换租户或角色可验证跨用户/跨环境隔离；写操作（审批、执行、认领/关闭预警）仍受服务端权限和二次确认保护。"
          />

          <Radio.Group
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
            style={{ width: "100%", display: "flex", flexDirection: "column", gap: 8 }}
          >
            {FIXTURE_IDENTITIES.map((item, idx) => (
              <Radio key={`${item.tenant_id}-${item.env_id}-${item.user_id}`} value={idx} style={{ width: "100%", padding: "8px 10px", border: "1px solid #e5e7eb", borderRadius: 6, margin: 0 }}>
                <div className="identity-option">
                  <Space size={6} wrap>
                    <strong>{item.user_id}</strong>
                    <span>{item.label}</span>
                    {item.roles.map((role) => <Tag key={role} color="blue" style={{ marginInlineEnd: 0 }}>{role}</Tag>)}
                    {item.warehouse_id && <Tag color="cyan" style={{ marginInlineEnd: 0 }}>{item.warehouse_id}</Tag>}
                  </Space>
                  <span className="identity-meta mono">{item.tenant_id} · {item.env_id}</span>
                </div>
              </Radio>
            ))}
          </Radio.Group>

          <Button type="primary" size="large" block icon={<ArrowRightOutlined />} onClick={enter}>
            以 {identity.user_id}（{identity.roles.join(" / ")}）进入工作台
          </Button>
          <Typography.Text type="secondary" className="mono">
            开发后端：http://127.0.0.1:8030 · 前端代理 /api → 8030
          </Typography.Text>
        </Space>
      </Card>
    </div>
  );
}