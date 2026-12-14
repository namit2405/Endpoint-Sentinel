import {
  Sidebar,
  SidebarContent,
  SidebarInset,
  SidebarProvider,
} from "@/components/ui/sidebar";
import { apiClient } from "@/lib/api-client";
import { Outlet } from "@tanstack/react-router";
import { Loader2 } from "lucide-react";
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
    <div
      role="status"
      className="pointer-events-none fixed bottom-4 right-4 z-20 md:bottom-6 md:right-6"
    >
      {isCollecting && (
        <div className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium text-card-foreground shadow-md">
          <Loader2
            className="size-4 text-primary motion-safe:animate-spin"
            aria-hidden="true"
          />
          Collecting data…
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
