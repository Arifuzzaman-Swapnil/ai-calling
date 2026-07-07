import { X } from "lucide-react";
import { useState } from "react";
import { Outlet } from "react-router-dom";

import Sidebar, { SidebarContent } from "./Sidebar";
import TopBar from "./TopBar";

export default function Layout() {
  const [navOpen, setNavOpen] = useState(false);

  return (
    <div className="flex min-h-screen">
      <Sidebar />

      {/* Mobile drawer */}
      {navOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={() => setNavOpen(false)} />
          <aside className="absolute left-0 top-0 h-full w-72 max-w-[80vw] animate-fade-in border-r border-line shadow-pop">
            <button
              onClick={() => setNavOpen(false)}
              className="btn-ghost absolute right-2 top-2 z-10 p-2"
              aria-label="Close menu"
            >
              <X className="h-5 w-5" />
            </button>
            <SidebarContent onNavigate={() => setNavOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onMenu={() => setNavOpen(true)} />
        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-7xl p-4 sm:p-6">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
