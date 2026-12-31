import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Spin } from "antd";
import { loadIdentity } from "./api/client";
import AppShell from "./layout/AppShell";

const LoginPage = lazy(() => import("./pages/LoginPage"));
const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const OperationsPage = lazy(() => import("./pages/OperationsPage"));
const AnalysisPage = lazy(() => import("./pages/AnalysisPage"));
const AnalysisDetailPage = lazy(() => import("./pages/AnalysisDetailPage"));
const AlertsPage = lazy(() => import("./pages/AlertsPage"));
const ApprovalsPage = lazy(() => import("./pages/ApprovalsPage"));
const QualityPage = lazy(() => import("./pages/QualityPage"));
const EvaluationsPage = lazy(() => import("./pages/EvaluationsPage"));
const ReplenishmentPage = lazy(() => import("./pages/ReplenishmentPage"));
const ProcurementPage = lazy(() => import("./pages/ProcurementPage"));

function RequireAuth({ children }: { children: JSX.Element }) {
  const location = useLocation();
  if (!loadIdentity()) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return children;
}

function PageFallback() {
  return (
    <div className="page-loading">
      <Spin size="large" tip="页面加载中..." />
    </div>
  );
}

export default function App() {
  return (
    <Suspense fallback={<PageFallback />}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<DashboardPage />} />
          <Route path="operations" element={<OperationsPage />} />
          <Route path="analysis" element={<AnalysisPage />} />
          <Route path="replenishment" element={<ReplenishmentPage />} />
          <Route path="procurement" element={<ProcurementPage />} />
          <Route path="analysis/:analysisId" element={<AnalysisDetailPage />} />
          <Route path="alerts" element={<AlertsPage />} />
          <Route path="approvals" element={<ApprovalsPage />} />
          <Route path="quality" element={<QualityPage />} />
          <Route path="evaluations" element={<EvaluationsPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}
