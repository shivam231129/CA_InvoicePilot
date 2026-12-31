import { NavLink } from "react-router-dom";
import { useAuth } from "../hooks/useAuth.jsx";

export default function Sidebar() {
  const { canReview, isAdmin } = useAuth();
  const links = [
    ["/", "Dashboard"], ["/clients", "Clients"], ["/upload", "Upload"], ["/review", "Review"],
    ["/tax", "GST and TDS"], ["/export", "Export"], canReview && ["/activity", "Activity"], isAdmin && ["/team", "Team"],
  ].filter(Boolean);
  return (
    <aside className="bg-slate-900 text-slate-300 md:w-52 md:shrink-0">
      <div className="px-5 py-4 text-lg font-semibold text-white">InvoicePilot AI</div>
      <nav className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col">
        {links.map(([path, title]) => (
          <NavLink key={path} to={path} end={path === "/"}
            className={({ isActive }) =>
              `whitespace-nowrap rounded-lg px-3 py-2 text-sm ${isActive ? "bg-indigo-600 text-white" : "hover:bg-slate-800"}`}>
            {title}
          </NavLink>
        ))}
      </nav>
    </aside>
  );
}
