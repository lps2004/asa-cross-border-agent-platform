import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import "./styles.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 10_000 },
  },
});

const FONT_SANS = [
  "-apple-system",
  "BlinkMacSystemFont",
  "\"SF Pro Text\"",
  "\"PingFang SC\"",
  "\"Segoe UI\"",
  "\"Microsoft YaHei\"",
  "Roboto",
  "\"Helvetica Neue\"",
  "Arial",
  "sans-serif",
].join(", ");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: "#0071ec",
          colorInfo: "#0071ec",
          colorLink: "#0062ce",
          colorError: "#de332a",
          colorText: "#1d1d1f",
          colorTextSecondary: "rgba(60, 60, 67, 0.73)",
          colorTextDescription: "rgba(60, 60, 67, 0.73)",
          colorTextTertiary: "rgba(60, 60, 67, 0.73)",
          colorTextPlaceholder: "rgba(60, 60, 67, 0.76)",
          colorBgLayout: "#f2f2f7",
          colorBgContainer: "#ffffff",
          colorBgElevated: "#ffffff",
          colorBorder: "rgba(60, 60, 67, 0.22)",
          colorBorderSecondary: "rgba(60, 60, 67, 0.12)",
          colorSplit: "rgba(60, 60, 67, 0.12)",
          borderRadius: 10,
          borderRadiusLG: 14,
          borderRadiusSM: 8,
          fontFamily: FONT_SANS,
          fontSize: 14,
          boxShadow: "0 8px 24px rgba(0, 0, 0, 0.08)",
          boxShadowSecondary: "0 8px 24px rgba(0, 0, 0, 0.08)",
        },
        components: {
          Table: {
            headerBg: "rgba(118, 118, 128, 0.08)",
            headerColor: "rgba(60, 60, 67, 0.73)",
            headerSplitColor: "transparent",
            headerSortActiveBg: "rgba(118, 118, 128, 0.12)",
            headerSortHoverBg: "rgba(118, 118, 128, 0.10)",
            rowHoverBg: "rgba(118, 118, 128, 0.06)",
            borderColor: "rgba(60, 60, 67, 0.12)",
            cellFontSize: 13,
          },
        },
      }}
    >
      <AntApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
);
