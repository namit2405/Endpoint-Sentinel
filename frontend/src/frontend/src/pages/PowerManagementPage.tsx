import { connectionStatus } from "@/lib/format";
import { EndpointLoadError } from "@/components/EndpointLoadError";
import { Badge } from "@/components/ui/badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { apiClient } from "@/lib/api-client";
import { connectionStatusBg } from "@/lib/format";
import { useEndpoints } from "@/lib/useEndpoints";
import { Download, Power, PowerOff, RefreshCw, RotateCcw, Zap } from "lucide-react";
import { useState } from "react";

type Action = "on" | "shutdown" | "restart";

export default function PowerManagementPage() {
  const { endpoints, refresh, isRefreshing, hasLoaded, error } = useEndpoints();
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    hostname: string;
    action: Exclude<Action, "on">;
  } | null>(null);
  const [pushAllDialogOpen, setPushAllDialogOpen] = useState(false);

  const runAction = async (hostname: string, action: Action) => {
    setBusy(`${hostname}:${action}`);
    setMessage(null);
    try {
      const result = await apiClient.powerAction(hostname, action);
      setMessage(result.message);
      refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Power action failed");
    } finally {
      setBusy(null);
    }
  };

  const requestAction = (hostname: string, action: Action) => {
    if (action === "on") {
      void runAction(hostname, action);
      return;
    }
    setPendingAction({ hostname, action });
  };

  const runScriptUpdate = async (hostname: string) => {
    setBusy(`${hostname}:update_scripts`);
    setMessage(null);
    try {
      const result = await apiClient.pushScriptUpdate(hostname);
      setMessage(result.message);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Script update failed");
    } finally {
      setBusy(null);
    }
  };

  const runScriptUpdateAll = async () => {
    setBusy("all:update_scripts");
    setMessage(null);
    try {
      const result = await apiClient.pushScriptUpdateAll();
      setMessage(result.message);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Script update failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div>
            <CardTitle className="font-display">Endpoint Power</CardTitle>
            <CardDescription>Control only endpoints assigned to this account.</CardDescription>
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={busy === "all:update_scripts"}
              onClick={() => setPushAllDialogOpen(true)}
            >
              <Download className={busy === "all:update_scripts" ? "mr-2 size-4 animate-spin" : "mr-2 size-4"} />
              Push Update to All
            </Button>
            <Button variant="outline" size="icon" onClick={refresh} disabled={isRefreshing} aria-label="Refresh endpoints">
              <RefreshCw className={isRefreshing ? "size-4 animate-spin" : "size-4"} />
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {message && <p className="mb-4 rounded-lg border border-border bg-muted/40 p-3 text-sm text-foreground">{message}</p>}
          <div className="divide-y divide-border">
            {endpoints.map((endpoint) => {
              const online = connectionStatus(endpoint.last_seen) !== "offline";
              const actionBusy = busy?.startsWith(`${endpoint.hostname}:`);
              return (
                <div key={endpoint.mac_address} className="flex flex-col gap-4 py-4 first:pt-0 last:pb-0 lg:flex-row lg:items-center lg:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="font-mono text-sm font-semibold">{endpoint.hostname}</p>
                      <Badge className={`rounded-full border-transparent ${connectionStatusBg(online ? "online" : "offline")}`}>
                        {online ? "Online" : "Offline"}
                      </Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">{endpoint.ip_address} · {endpoint.mac_address}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {endpoint.device_type === "vm"
                        ? "Wake-on-LAN not applicable (virtual machine)"
                        : endpoint.wol_enabled === true
                          ? "Wake-on-LAN available"
                          : endpoint.wol_enabled === false
                            ? "Wake-on-LAN disabled"
                            : "Wake-on-LAN status unknown"}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {!online && (
                      endpoint.device_type === "vm" ? (
                        <TooltipProvider>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <span>
                                <Button size="sm" variant="outline" disabled>
                                  <Zap className="mr-2 size-4" /> Wake
                                </Button>
                              </span>
                            </TooltipTrigger>
                            <TooltipContent>
                              Wake-on-LAN is not supported for virtual machines
                            </TooltipContent>
                          </Tooltip>
                        </TooltipProvider>
                      ) : (
                        <Button size="sm" variant="outline" disabled={Boolean(actionBusy) || endpoint.wol_enabled !== true} onClick={() => requestAction(endpoint.hostname, "on")}>
                          <Zap className="mr-2 size-4" /> Wake
                        </Button>
                      )
                    )}
                    {online && (
                      <>
                        <Button size="sm" variant="outline" disabled={Boolean(actionBusy)} onClick={() => requestAction(endpoint.hostname, "restart")}>
                          <RotateCcw className="mr-2 size-4" /> Restart
                        </Button>
                        <Button size="sm" variant="destructive" disabled={Boolean(actionBusy)} onClick={() => requestAction(endpoint.hostname, "shutdown")}>
                          <PowerOff className="mr-2 size-4" /> Shut down
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={Boolean(actionBusy)}
                          onClick={() => void runScriptUpdate(endpoint.hostname)}
                        >
                          <Download className="mr-2 size-4" /> Push Update
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          {error && !hasLoaded && !isRefreshing && (
            <EndpointLoadError hasLoaded={false} retry={refresh} />
          )}
          {hasLoaded && !isRefreshing && endpoints.length === 0 && (
            <div className="py-10 text-center text-sm text-muted-foreground">
              <Power className="mx-auto mb-2 size-5" />
              No endpoints available.
            </div>
          )}
        </CardContent>
      </Card>
      <AlertDialog open={pendingAction !== null} onOpenChange={(open) => !open && setPendingAction(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {pendingAction?.action === "shutdown" ? "Shut down" : "Restart"} endpoint?
            </AlertDialogTitle>
            <AlertDialogDescription>
              {pendingAction?.hostname} will receive this command from the monitoring agent. This action may interrupt active work.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className={pendingAction?.action === "shutdown" ? "bg-destructive text-destructive-foreground hover:bg-destructive/90" : ""}
              onClick={() => {
                if (pendingAction) void runAction(pendingAction.hostname, pendingAction.action);
                setPendingAction(null);
              }}
            >
              Confirm {pendingAction?.action === "shutdown" ? "shutdown" : "restart"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={pushAllDialogOpen} onOpenChange={setPushAllDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Push script update to all online endpoints?</AlertDialogTitle>
            <AlertDialogDescription>
              Every currently online endpoint will receive an update_scripts command. Each agent will download the latest scripts from the server and reload within one polling interval.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setPushAllDialogOpen(false);
                void runScriptUpdateAll();
              }}
            >
              Push to all
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
