import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "react-hot-toast";
import LandingPage from "./pages/LandingPage";
import LoginPage from "./pages/LoginPage";
import DashboardLayout from "./layouts/DashboardLayout";
import DashboardPage from "./pages/DashboardPage";
import ClipStudioPage from "./pages/ClipStudioPage";
import AppShell from "./app/AppShell";
import { isNative } from "./app/api";

export default function App() {
  return (
    <BrowserRouter>
      <Toaster
        position="bottom-center"
        containerStyle={{ bottom: "calc(env(safe-area-inset-bottom) + 84px)" }}
        toastOptions={{
          style: {
            background: "rgba(23,23,23,0.9)",
            color: "#e5e5e5",
            border: "1px solid rgba(255,255,255,0.06)",
            backdropFilter: "blur(12px)",
            fontSize: "0.875rem",
          },
        }}
      />
      <Routes>
        <Route path="/" element={isNative() ? <Navigate to="/app" replace /> : <LandingPage />} />
        <Route path="/app" element={<AppShell />} />
        <Route path="/studio" element={<ClipStudioPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/dashboard" element={<DashboardLayout />}>
          <Route index element={<DashboardPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
