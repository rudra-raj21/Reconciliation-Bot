"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  Mail,
  Scale,
  TrendingUp,
} from "lucide-react";
import { LiveStreamProvider } from "@/lib/sse";
import { RoiBanner } from "./RoiBanner";

const NAV_ITEMS = [
  { href: "/", label: "Operations Workbench", icon: LayoutDashboard },
  { href: "/inbox", label: "Omnichannel Comms Hub", icon: Mail },
  { href: "/policies", label: "NL Policy Studio", icon: Scale },
  { href: "/treasury", label: "Treasury & Vendor Risk", icon: TrendingUp },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <LiveStreamProvider>
      <div className="min-h-screen">
        <RoiBanner />
        <nav className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/85 backdrop-blur-md">
          <div className="mx-auto flex max-w-[1600px] items-center gap-1 overflow-x-auto px-6">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active =
                item.href === "/"
                  ? pathname === "/" || pathname.startsWith("/cases")
                  : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`group flex items-center gap-2 border-b-2 px-4 py-3.5 text-sm whitespace-nowrap transition-all duration-200 ease-out ${
                    active
                      ? "border-blue-600 font-semibold text-slate-900"
                      : "border-transparent font-medium text-slate-500 hover:border-slate-300 hover:text-slate-800"
                  }`}
                >
                  <Icon
                    className={`h-4 w-4 transition-colors duration-200 ${
                      active
                        ? "text-blue-600"
                        : "text-slate-400 group-hover:text-slate-600"
                    }`}
                  />
                  {item.label}
                </Link>
              );
            })}
          </div>
        </nav>
        <main className="mx-auto max-w-[1600px] px-6 py-7">{children}</main>
      </div>
    </LiveStreamProvider>
  );
}
