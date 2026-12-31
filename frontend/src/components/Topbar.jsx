import { Link } from "react-router-dom";
import { useAuth } from "../hooks/useAuth.jsx";

export default function Topbar() {
  const { user, signOut } = useAuth();
  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-3 text-sm">
      <span className="font-semibold">{user.firm_name}</span>
      <span className="flex items-center gap-4">
        <Link to="/account" className="text-slate-600 hover:text-indigo-700">
          {user.full_name} <span className="text-slate-400">({user.role})</span>
        </Link>
        <button type="button" onClick={signOut} className="font-medium text-indigo-700 hover:underline">Sign out</button>
      </span>
    </header>
  );
}
