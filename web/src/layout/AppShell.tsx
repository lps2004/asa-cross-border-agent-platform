import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Avatar, Badge, Button, Layout, Menu, Space, Tag, Tooltip, Typography } from "antd";
import {
  AlertOutlined, AuditOutlined, BarChartOutlined, DashboardOutlined, DatabaseOutlined, LogoutOutlined,
  MessageOutlined, SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { checkReady, fmtTime, identityScope, loadIdentity, logoutSession } from "../api/client";

const { Header, Sider, Content } = Layout;

function ReplenishmentIcon() {
  return (
    <span className="anticon" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M3 4h2l2.4 10.2a2 2 0 0 0 2 1.6h7.8a2 2 0 0 0 1.9-1.4L21 8H7" />
        <circle cx="10" cy="20" r="1.5" fill="currentColor" stroke="none" />
        <circle cx="18" cy="20" r="1.5" fill="currentColor" stroke="none" />
      </svg>
    </span>
  );
}

const NAV = [
  { key: "/", icon: <DashboardOutlined />, label: "驾驶舱" },
  { key: "/replenishment", icon: <ReplenishmentIcon />, label: "补货计划" },
  { key: "/analysis", icon: <MessageOutlined />, label: "经营问答" },
  { key: "/alerts", icon: <AlertOutlined />, label: "预警与方案" },
  { key: "/approvals", icon: <AuditOutlined />, label: "审批与执行" },
  { key: "/quality", icon: <DatabaseOutlined />, label: "数据健康" },
  { key: "/evaluations", icon: <BarChartOutlined />, label: "评测看板" },
];

export default function AppShell() {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const identity = loadIdentity()!;
  const [collapsed, setCollapsed] = useState(false);
  const ready = useQuery({
    queryKey: ["ready", ...identityScope(identity)],
    queryFn: () => checkReady(identity),
    refetchInterval: 30_000,
    retry: false,
  });
  const selectedKey = NAV.find((n) => n.key !== "/" && location.pathname.startsWith(n.key))?.key ?? "/";
  const readyOk = ready.isSuccess && ready.data?.status === "ready";
  const readyText = readyOk ? "API 就绪" : ready.isLoading ? "探测中" : "API 未就绪";

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider
        width={216}
        theme="dark"
        breakpoint="lg"
        collapsedWidth={64}
        collapsed={collapsed}
        onCollapse={(value) => setCollapsed(value)}
      >
        <div className={`sider-brand${collapsed ? " collapsed" : ""}`} title="ASA 工作台">
          <span className="brand-dot" />
          {!collapsed && <span>ASA 工作台</span>}
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={NAV}
          onClick={({ key }) => navigate(key)}
        />
      </Sider>
      <Layout>
        <Header className="app-header">
          <Space size={8} className="app-header-left">
            <SafetyCertificateOutlined style={{ color: "#1f5fbf", flexShrink: 0 }} />
            <Typography.Text strong className="app-header-title">多 Agent 经营分析 · 人工审批 · 受控执行</Typography.Text>
          </Space>
          <div className="app-header-right">
            <Tooltip title={ready.isError ? String((ready.error as Error)?.message ?? "后端不可达") : "Runtime API 依赖探测结果"}>
              <Badge status={readyOk ? "success" : ready.isLoading ? "processing" : "error"} text={readyText} />
            </Tooltip>
            {ready.dataUpdatedAt > 0 && (
              <Typography.Text type="secondary" className="mono hide-xl">探测 {fmtTime(new Date(ready.dataUpdatedAt).toISOString())}</Typography.Text>
            )}
            <Avatar size={30} style={{ background: "#1f5fbf", flexShrink: 0 }}>{identity.user_id.replace(/^U-/, "").slice(0, 2)}</Avatar>
            <div style={{ lineHeight: 1.25, minWidth: 0 }}>
              <div className="header-user-name">{identity.user_id} · {identity.label.replace(/（.*）/, "")}</div>
              <div className="identity-meta mono hide-lg">{identity.tenant_id} / {identity.env_id}</div>
            </div>
            <Space size={4} className="hide-lg">
              {identity.roles.map((role) => <Tag key={role} color="blue">{role}</Tag>)}
              {identity.warehouse_id && <Tag color="cyan">{identity.warehouse_id}</Tag>}
            </Space>
            <Button
              className="header-switch-btn"
              aria-label="切换身份"
              icon={<LogoutOutlined />}
              onClick={() => {
                queryClient.clear();
                void logoutSession();
                navigate("/login", { replace: true });
              }}
            >
              <span className="header-switch-label">切换身份</span>
            </Button>
          </div>
        </Header>
        <Content className="content-padding" style={{ padding: 20, maxWidth: 1600, width: "100%", margin: "0 auto" }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}