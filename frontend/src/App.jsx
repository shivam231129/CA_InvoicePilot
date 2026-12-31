import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./hooks/useAuth.jsx";
import AppLayout from "./layouts/AppLayout.jsx";
import Account from "./pages/Account.jsx";
import Activity from "./pages/Activity.jsx";
import Clients from "./pages/Clients.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Export from "./pages/Export.jsx";
import InvoiceDetail from "./pages/InvoiceDetail.jsx";
import Pages from "./pages/Pages.jsx";
import ResetPassword from "./pages/ResetPassword.jsx";
import Review from "./pages/Review.jsx";
import SignIn from "./pages/SignIn.jsx";
import TaxMonth from "./pages/TaxMonth.jsx";
import Team from "./pages/Team.jsx";
import Upload from "./pages/Upload.jsx";

const NotFound = () => (
  <p className="py-16 text-center text-slate-600">
    This page does not exist. <Link to="/" className="text-indigo-700 underline">Go to the dashboard</Link>
  </p>
);

export default function App() {
  const { user, canReview, isAdmin } = useAuth();
  const { pathname } = useLocation();
  if (user === undefined) return <p className="p-10 text-center text-slate-500">Loading…</p>;
  if (pathname === "/reset-password") return <ResetPassword />; // also when someone is signed in
  if (user === null) return <SignIn />;
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<Dashboard />} />
        <Route path="clients" element={<Clients />} />
        <Route path="upload" element={<Upload />} />
        <Route path="upload/:id" element={<Pages />} />
        <Route path="review" element={<Review />} />
        <Route path="review/:id" element={<InvoiceDetail />} />
        <Route path="tax" element={<TaxMonth />} />
        <Route path="export" element={<Export />} />
        <Route path="account" element={<Account />} />
        <Route path="activity" element={canReview ? <Activity /> : <Navigate to="/" />} />
        <Route path="team" element={isAdmin ? <Team /> : <Navigate to="/" />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
