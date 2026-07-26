import { Navigate, Route, Routes } from "react-router-dom";

import RequireAuth from "./auth/RequireAuth";
import RequireStaff from "./auth/RequireStaff";
import Layout from "./components/Layout";
import Admin from "./pages/Admin";
import CallDetail from "./pages/CallDetail";
import DeadLetters from "./pages/ops/DeadLetters";
import FeatureFlags from "./pages/ops/FeatureFlags";
import Health from "./pages/ops/Health";
import Idempotency from "./pages/ops/Idempotency";
import Suppressions from "./pages/ops/Suppressions";
import Appointments from "./pages/Appointments";
import Calendar from "./pages/Calendar";
import Bin from "./pages/Bin";
import LeadDetail from "./pages/LeadDetail";
import Leads from "./pages/Leads";
import LiveCalls from "./pages/LiveCalls";
import Logs from "./pages/Logs";
import Login from "./pages/Login";
import Prompts from "./pages/Prompts";
import ManageAppointment from "./pages/ManageAppointment";
import Overview from "./pages/Overview";
import PublicLeadForm from "./pages/PublicLeadForm";
import Questions from "./pages/Questions";
import ReviewQueue from "./pages/ReviewQueue";
import Settings from "./pages/Settings";
import Signup from "./pages/Signup";
import TestAgent from "./pages/TestAgent";

export default function App() {
  return (
    <Routes>
      {/* Public, standalone (no dashboard chrome) */}
      <Route path="/apply" element={<PublicLeadForm />} />
      <Route path="/manage/:token" element={<ManageAppointment />} />
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />

      {/* Dashboard (auth-gated) */}
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route path="/" element={<Overview />} />
        <Route path="/leads" element={<Leads />} />
        <Route path="/leads/bin" element={<Bin />} />
        <Route path="/leads/:id" element={<LeadDetail />} />
        <Route path="/calls/live" element={<LiveCalls />} />
        {/* Declared AFTER /calls/live, per the /leads/bin precedent: a static sub-path must
            precede its :id sibling or the param route swallows it. */}
        <Route path="/calls/:id" element={<CallDetail />} />
        <Route path="/appointments" element={<Appointments />} />
        <Route path="/calendar" element={<Calendar />} />
        <Route path="/test-agent" element={<TestAgent />} />
        <Route path="/logs" element={<Logs />} />
        <Route path="/prompts" element={<Prompts />} />
        {/* Phase 4 (P4-05/P4-08) — tenant-scoped, NOT staff-only: these are the tenant's
            own leads, and their admins adjudicate them. The server gates the resolve
            action on IsTenantAdmin. */}
        <Route path="/review-queue" element={<ReviewQueue />} />
        {/* Phase 4 (P4-09…P4-11) — the question builder and sets. Tenant-scoped; the
            server gates authoring on IsTenantAdmin. */}
        <Route path="/questions" element={<Questions />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/admin" element={<Admin />} />

        {/* Operations (Phase 3) — staff only. The server enforces IsAdminUser; RequireStaff
            is the UX gate, and a wrapper rather than an in-component early return because
            these pages call hooks. */}
        <Route
          path="/ops/suppression"
          element={
            <RequireStaff>
              <Suppressions />
            </RequireStaff>
          }
        />
        <Route
          path="/ops/idempotency"
          element={
            <RequireStaff>
              <Idempotency />
            </RequireStaff>
          }
        />
        <Route
          path="/ops/health"
          element={
            <RequireStaff>
              <Health />
            </RequireStaff>
          }
        />
        <Route
          path="/ops/flags"
          element={
            <RequireStaff>
              <FeatureFlags />
            </RequireStaff>
          }
        />
        <Route
          path="/ops/dead-letters"
          element={
            <RequireStaff>
              <DeadLetters />
            </RequireStaff>
          }
        />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
