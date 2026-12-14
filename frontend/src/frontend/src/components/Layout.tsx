import {
  Sidebar,
  SidebarContent,
  SidebarInset,
  SidebarProvider,
} from "@/components/ui/sidebar";
import { apiClient } from "@/lib/api-client";
import { Outlet } from "@tanstack/react-router";
import { useSyncExternalStore } from "react";
import { Sidebar as NavSidebar } from "./Sidebar";
import { Topbar } from "./Topbar";

interface LayoutProps {
  title: string;
  subtitle?: string;
  isRefreshing?: boolean;
  onRefresh?: () => void;
}

function DataCollectionStatus() {
  const isCollecting = useSyncExternalStore(
    apiClient.subscribeToDataActivity,
    apiClient.isCollectingData,
  );

  return (
    <div role="status">
      {isCollecting && (
        <div
          data-ocid="dashboard.loading_overlay"
          className="pointer-events-none fixed inset-0 z-40 grid place-items-center bg-background/75 p-4 backdrop-blur-[2px]"
        >
          <div className="grid min-w-56 justify-items-center gap-4 rounded-2xl border border-border bg-card px-8 py-7 text-card-foreground shadow-lg">
            <div className="flex items-center gap-2 text-primary" aria-hidden="true">
              <span className="size-2.5 rounded-full bg-current motion-safe:animate-bounce" />
              <span className="size-2.5 rounded-full bg-current motion-safe:animate-bounce motion-safe:[animation-delay:120ms]" />
              <span className="size-2.5 rounded-full bg-current motion-safe:animate-bounce motion-safe:[animation-delay:240ms]" />
            </div>
            <span className="text-sm font-semibold">Collecting data…</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function Layout({
  title,
  subtitle,
  isRefreshing,
  onRefresh,
}: LayoutProps) {
  return (
    <SidebarProvider>
      <Sidebar collapsible="icon">
        <SidebarContent>
          <NavSidebar />
        </SidebarContent>
      </Sidebar>
      <SidebarInset className="bg-background">
        <Topbar
          title={title}
          subtitle={subtitle}
          isRefreshing={isRefreshing}
          onRefresh={onRefresh}
        />
        <main className="min-w-0 flex-1 p-4 md:p-6">
          <Outlet />
        </main>
        <DataCollectionStatus />
        <footer className="border-t border-border bg-muted/40 px-4 py-4 md:px-6">
          <div className="flex flex-col items-start justify-between gap-2 text-xs text-muted-foreground sm:flex-row sm:items-center">
            <p>
              © 2026 Powered by techDefender Systems Private Limited | All
              Rights Reserved · Endpoint Security
            </p>
          </div>
        </footer>
      </SidebarInset>
    </SidebarProvider>
  );
}
