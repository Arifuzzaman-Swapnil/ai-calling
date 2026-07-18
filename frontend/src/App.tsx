import { Navigate, Route, Routes } from "react-router-dom";

import RequireAuth from "./auth/RequireAuth";
import Layout from "./components/Layout";
import Admin from "./pages/Admin";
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
        <Route path="/appointments" element={<Appointments />} />
        <Route path="/calendar" element={<Calendar />} />
        <Route path="/test-agent" element={<TestAgent />} />
        <Route path="/logs" element={<Logs />} />
        <Route path="/prompts" element={<Prompts />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/admin" element={<Admin />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
