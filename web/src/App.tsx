import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { loadIdentity } from "./api/client";
import AppShell from "./layout/AppShell";
import LoginPage from "./pages/LoginPage";
import DashboardPage from "./pages/DashboardPage";
import AnalysisPage from "./pages/AnalysisPage";
import AnalysisDetailPage from "./pages/AnalysisDetailPage";
import AlertsPage from "./pages/AlertsPage";
import ApprovalsPage from "./pages/ApprovalsPage";
import QualityPage from "./pages/QualityPage";
import EvaluationsPage from "./pages/EvaluationsPage";

function RequireAuth({ children }: { children: JSX.Element }) {
  const location = useLocation();
  if (!loadIdentity()) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return children;
}

export default function App() {
  return (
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
        <Route path="analysis" element={<AnalysisPage />} />
        <Route path="analysis/:analysisId" element={<AnalysisDetailPage />} />
        <Route path="alerts" element={<AlertsPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="quality" element={<QualityPage />} />
        <Route path="evaluations" element={<EvaluationsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}