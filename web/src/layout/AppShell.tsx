import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Avatar, Badge, Button, Drawer, Layout, Menu, Space, Tag, Tooltip, Typography } from "antd";
import {
  AlertOutlined, AppstoreOutlined, AuditOutlined, BarChartOutlined, DashboardOutlined, DatabaseOutlined,
  MenuOutlined, MessageOutlined, SafetyCertificateOutlined, SwapOutlined, TruckOutlined, UserOutlined,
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
  { key: "/operations", icon: <AppstoreOutlined />, label: "经营视图" },
  { key: "/replenishment", icon: <ReplenishmentIcon />, label: "补货计划" },
  { key: "/procurement", icon: <TruckOutlined />, label: "采购履约" },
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
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const ready = useQuery({
    queryKey: ["ready", ...identityScope(identity)],
    queryFn: () => checkReady(identity),
    refetchInterval: 30_000,
    retry: false,
  });
  const selectedKey = NAV.find((n) => n.key !== "/" && location.pathname.startsWith(n.key))?.key ?? "/";
  const readyOk = ready.isSuccess && ready.data?.status === "ready";
  const readyText = readyOk ? "服务正常" : ready.isLoading ? "正在连接" : "服务连接中断";

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider
        className="app-shell-sider"
        width={232}
        theme="light"
        breakpoint="lg"
        collapsedWidth={64}
        collapsed={collapsed}
        onCollapse={(value) => setCollapsed(value)}
      >
        <div className={`sider-brand${collapsed ? " collapsed" : ""}`} title="ASA 工作台">
          <span className="brand-mark" aria-hidden="true">A</span>
          {!collapsed && <span className="brand-name">ASA 工作台</span>}
        </div>
        <Menu
          className="app-nav-menu"
          theme="light"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={NAV}
          onClick={({ key }) => navigate(key)}
        />
      </Sider>
      <Layout>
        <Header className="app-header">
          <div className="app-header-left">
            <Button
              className="mobile-nav-trigger"
              type="text"
              icon={<MenuOutlined />}
              aria-label="打开导航"
              onClick={() => setMobileNavOpen(true)}
            />
            <span className="mobile-brand">ASA 工作台</span>
            <SafetyCertificateOutlined className="header-tagline-icon" />
            <Typography.Text strong className="app-header-title">多 Agent 经营分析 · 人工审批 · 受控执行</Typography.Text>
          </div>
          <div className="app-header-right">
            <Tooltip title={ready.isError ? `服务连接失败：${String((ready.error as Error)?.message ?? "暂时无法连接，请稍后重试")}` : "显示工作台与数据服务的连接状态"}>
              <span className="header-service-status" role="status" aria-live="polite" aria-label={`服务状态：${readyText}`}>
                <Badge status={readyOk ? "success" : ready.isLoading ? "processing" : "error"} text={readyText} />
              </span>
            </Tooltip>
            {ready.dataUpdatedAt > 0 && (
              <Typography.Text type="secondary" className="mono hide-xl">探测 {fmtTime(new Date(ready.dataUpdatedAt).toISOString())}</Typography.Text>
            )}
            <Avatar size={30} icon={<UserOutlined />} aria-hidden="true" style={{ background: "var(--accent-fill)", flexShrink: 0 }} />
            <div className="header-user-block">
              <div className="header-user-name">{identity.user_id} · {identity.label.replace(/（.*）/, "")}</div>
              <div className="identity-meta mono hide-lg">{identity.tenant_id} / {identity.env_id}</div>
            </div>
            <Space size={4} className="hide-lg header-role-tags">
              {identity.roles.map((role) => <Tag key={role} color="blue">{role}</Tag>)}
              {identity.warehouse_id && <Tag color="cyan">{identity.warehouse_id}</Tag>}
            </Space>
            <Button
              className="header-switch-btn"
              aria-label="切换身份"
              icon={<SwapOutlined />}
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
      <Drawer
        open={mobileNavOpen}
        onClose={() => setMobileNavOpen(false)}
        placement="left"
        width={280}
        rootClassName="mobile-nav-drawer"
        title={(
          <span className="mobile-nav-brand">
            <span className="brand-mark" aria-hidden="true">A</span>
            ASA 工作台
          </span>
        )}
      >
        <Menu
          className="mobile-nav-menu"
          theme="light"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={NAV}
          onClick={({ key }) => {
            setMobileNavOpen(false);
            navigate(key);
          }}
        />
      </Drawer>
    </Layout>
  );
}
