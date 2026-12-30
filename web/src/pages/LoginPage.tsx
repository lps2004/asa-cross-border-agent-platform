import { useEffect, useState } from "react";
import { Alert, Button, Card, Form, Input, Radio, Space, Tag, Typography } from "antd";
import { ArrowRightOutlined, ExperimentOutlined, LockOutlined } from "@ant-design/icons";
import { useLocation, useNavigate } from "react-router-dom";
import {
  FIXTURE_IDENTITIES, formatError, getAuthConfig, loginWithPassword, saveIdentity,
} from "../api/client";

export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [mode, setMode] = useState<"dev" | "jwt">("dev");
  const [selected, setSelected] = useState(0);
  const [username, setUsername] = useState("u-2001");
  const [password, setPassword] = useState("asa-demo-pass");
  const [envId, setEnvId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const identity = FIXTURE_IDENTITIES[selected];
  const from = (location.state as { from?: string } | null)?.from;
  const destination = from && from !== "/login" ? from : "/";

  useEffect(() => {
    let cancelled = false;
    void getAuthConfig()
      .then((config) => {
        if (!cancelled) setMode(config.mode);
      })
      .catch(() => {
        // keep dev fallback for older backends / offline local UI
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const enterDev = () => {
    saveIdentity(identity);
    navigate(destination, { replace: true });
  };

  const enterPassword = async () => {
    setError(null);
    setSubmitting(true);
    try {
      await loginWithPassword(username, password, envId);
      navigate(destination, { replace: true });
    } catch (err) {
      setError(formatError(err));
    } finally {
      setSubmitting(false);
    }
  };

  if (mode === "jwt") {
    return (
      <div className="login-bg">
        <Card className="login-card">
          <Space direction="vertical" size={16} className="full-width">
            <div>
              <Typography.Title level={3} style={{ marginBottom: 4 }}>
                <LockOutlined style={{ color: "#1f5fbf", marginRight: 8 }} />
                ASA 多 Agent 工作台 · 账号登录
              </Typography.Title>
              <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
                服务端已启用 JWT 认证：access token 仅保存在当前页面内存，refresh token 通过 HttpOnly Cookie 轮换；
                退出或令牌重放会吊销刷新令牌族。
              </Typography.Paragraph>
            </div>
            {error && <Alert type="error" showIcon message="登录失败" description={error} />}
            <Form layout="vertical" onFinish={() => void enterPassword()}>
              <Form.Item label="用户名" required>
                <Input
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username"
                  placeholder="例如 u-2001 / a-01 / u-1005"
                />
              </Form.Item>
              <Form.Item label="密码" required>
                <Input.Password
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  placeholder="演示默认密码 asa-demo-pass"
                />
              </Form.Item>
              <Form.Item label="环境（可选）">
                <Input
                  value={envId}
                  onChange={(e) => setEnvId(e.target.value)}
                  placeholder="留空使用租户默认环境，如 ENV-000001"
                />
              </Form.Item>
              <Button
                type="primary"
                htmlType="submit"
                size="large"
                block
                loading={submitting}
                icon={<ArrowRightOutlined />}
              >
                登录工作台
              </Button>
            </Form>
            <Typography.Text type="secondary">
              演示账号：u-2001（采购）、a-01（审批）、u-1005（执行）、u-1001（管理员）、u-3001（租户二管理员）；
              默认密码 asa-demo-pass（可用 ASA_DEMO_PASSWORD 覆盖种子）。
            </Typography.Text>
          </Space>
        </Card>
      </div>
    );
  }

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

          <Button type="primary" size="large" block icon={<ArrowRightOutlined />} onClick={enterDev}>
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
