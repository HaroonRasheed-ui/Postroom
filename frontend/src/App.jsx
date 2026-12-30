import React, { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ProtectedRoute, PublicOnlyRoute } from "./components/AppShell";
import MotionBackground from "./components/MotionBackground";
import MotionRouteSync from "./components/MotionRouteSync";
import { AuthProvider, useAuth } from "./context/AuthContext";
import AccountsPage from "./pages/AccountsPage";
import DashboardPage from "./pages/DashboardPage";
import ForgotPasswordPage from "./pages/ForgotPasswordPage";
import HistoryPage from "./pages/HistoryPage";
import CalendarPage from "./pages/CalendarPage";
import IntegrationsPage from "./pages/IntegrationsPage";
import NotificationsPage from "./pages/NotificationsPage";
import LoginPage from "./pages/LoginPage";
import ProfilePage from "./pages/ProfilePage";
import RegisterPage from "./pages/RegisterPage";
import ResetPasswordPage from "./pages/ResetPasswordPage";
import { SPINNER_CLS } from "./ui/classes";

const ControlCenterPage = lazy(() => import("./pages/ControlCenterPage"));
import SlowLoading from "./components/SlowLoading";
const CreatePage = lazy(() => import("./pages/CreatePage"));

function HomeRedirect() {
  const { loading, authenticated } = useAuth();
  if (loading) {
    return <SlowLoading />;
  }
  return <Navigate to={authenticated ? "/dashboard" : "/login"} replace />;
}

export default function App() {
  return (
    <AuthProvider>
      <MotionBackground />
      <BrowserRouter>
        <MotionRouteSync />
        <div className="relative z-[1]">
          <Suspense
            fallback={
              <main className="mx-auto max-w-[1200px] pt-8 pb-16 px-[clamp(1rem,3.2vw,2.5rem)]">
                <div className="flex items-center gap-2.5 py-6 text-sm text-muted">
                  <span className={SPINNER_CLS} aria-hidden="true" />
                  <span>Loading page...</span>
                </div>
              </main>
            }
          >
          <Routes>
          <Route path="/" element={<HomeRedirect />} />
          <Route
            path="/login"
            element={
              <PublicOnlyRoute>
                <LoginPage />
              </PublicOnlyRoute>
            }
          />
          <Route
            path="/register"
            element={
              <PublicOnlyRoute>
                <RegisterPage />
              </PublicOnlyRoute>
            }
          />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />

          <Route
            path="/dashboard"
            element={
              <ProtectedRoute>
                <DashboardPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/create"
            element={
              <ProtectedRoute>
                <CreatePage />
              </ProtectedRoute>
            }
          />
          <Route path="/studio" element={<Navigate to="/create?platform=linkedin" replace />} />
          <Route
            path="/video-studio"
            element={<Navigate to="/create?platform=facebook_page" replace />}
          />
          <Route
            path="/calendar"
            element={
              <ProtectedRoute>
                <CalendarPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/history"
            element={
              <ProtectedRoute>
                <HistoryPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/accounts"
            element={
              <ProtectedRoute>
                <AccountsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/profile"
            element={
              <ProtectedRoute>
                <ProfilePage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/admin"
            element={
              <ProtectedRoute requireAdmin>
                <ControlCenterPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/notifications"
            element={
              <ProtectedRoute>
                <NotificationsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/integrations"
            element={
              <ProtectedRoute requireAdmin>
                <IntegrationsPage />
              </ProtectedRoute>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
          </Suspense>
        </div>
      </BrowserRouter>
    </AuthProvider>
  );
}
