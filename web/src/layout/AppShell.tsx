import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Avatar, Badge, Button, Layout, Menu, Space, Tag, Tooltip, Typography } from "antd";
import {
  AlertOutlined, AuditOutlined, BarChartOutlined, DashboardOutlined, DatabaseOutlined, LogoutOutlined,
  MessageOutlined, SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { checkReady, clearIdentity, fmtTime, loadIdentity } from "../api/client";

const { Header, Sider, Content } = Layout;

const NAV = [
  { key: "/", icon: <DashboardOutlined />, label: "驾驶舱" },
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
  const ready = useQuery({
    queryKey: ["ready", identity.tenant_id, identity.user_id, identity.env_id],
    queryFn: () => checkReady(identity),
    refetchInterval: 30_000,
    retry: false,
  });
  const selectedKey = NAV.find((n) => n.key !== "/" && location.pathname.startsWith(n.key))?.key ?? "/";
  const readyOk = ready.isSuccess && ready.data?.status === "ready";

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider width={216} theme="dark" breakpoint="lg" collapsedWidth={64}>
        <div className="sider-brand">
          <span className="brand-dot" />
          <span>ASA 工作台</span>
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
        <Header
          style={{
            background: "#fff", padding: "0 20px", display: "flex", alignItems: "center",
            justifyContent: "space-between", borderBottom: "1px solid #e8ebf0", height: 64,
          }}
        >
          <Space size={8}>
            <SafetyCertificateOutlined style={{ color: "#1f5fbf" }} />
            <Typography.Text strong>多 Agent 经营分析 · 人工审批 · 受控执行</Typography.Text>
          </Space>
          <Space size={12} wrap>
            <Tooltip title={ready.isError ? String((ready.error as Error)?.message ?? "后端不可达") : "Runtime API 依赖探测结果"}>
              <Badge status={readyOk ? "success" : ready.isLoading ? "processing" : "error"} text={readyOk ? "API 就绪" : ready.isLoading ? "探测中" : "API 未就绪"} />
            </Tooltip>
            {ready.dataUpdatedAt > 0 && (
              <Typography.Text type="secondary" className="mono">探测 {fmtTime(new Date(ready.dataUpdatedAt).toISOString())}</Typography.Text>
            )}
            <Avatar size={30} style={{ background: "#1f5fbf" }}>{identity.user_id.replace(/^U-/, "").slice(0, 2)}</Avatar>
            <div style={{ lineHeight: 1.25 }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>{identity.user_id} · {identity.label.replace(/（.*）/, "")}</div>
              <div className="identity-meta mono">{identity.tenant_id} / {identity.env_id}</div>
            </div>
            <Space size={4}>
              {identity.roles.map((role) => <Tag key={role} color="blue">{role}</Tag>)}
              {identity.warehouse_id && <Tag color="cyan">{identity.warehouse_id}</Tag>}
            </Space>
            <Button
              size="small"
              icon={<LogoutOutlined />}
              onClick={() => {
                queryClient.clear();
                clearIdentity();
                navigate("/login", { replace: true });
              }}
            >
              切换身份
            </Button>
          </Space>
        </Header>
        <Content style={{ padding: 20, maxWidth: 1600, width: "100%", margin: "0 auto" }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}