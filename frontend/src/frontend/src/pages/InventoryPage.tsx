import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiClient } from "@/lib/api-client";
import { EndpointLoadError } from "@/components/EndpointLoadError";
import { LastReportedData } from "@/components/LastReportedData";
import { SecurityHealthBadge } from "@/components/SecurityHealthBadge";
import { SECURITY_HEALTH_OPTIONS, securityHealthBand, securityHealthScore, type SecurityHealthBand } from "@/lib/security-health";
import { displayedHealthReadings, isStaleReading, offlineHealthReport } from "@/lib/endpoint-readings";
import { EndpointUsers } from "@/components/EndpointUsers";
import {
  formatPercent,
  riskScoreColor,
  timeAgo,
} from "@/lib/format";
import type { DeviceType, EndpointStatus, OS } from "@/lib/types";
import { useEndpoints } from "@/lib/useEndpoints";
import { Link } from "@tanstack/react-router";
import { jsPDF } from "jspdf";
import autoTable from "jspdf-autotable";
import {
  ChevronDown,
  ChevronUp,
  ChevronsUpDown,
  Download,
  Filter,
  RefreshCw,
  Search,
  Server,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";

type MetricSortKey = "risk" | "lastSeen" | "cpu" | "memory";
type SortKey = MetricSortKey | "location";
type SortDir = "asc" | "desc";

interface Filters {
  os: OS | "all";
  risk: SecurityHealthBand | "all";
  firewall: "all" | "on" | "off";
  antivirus: "all" | "on" | "off";
  deviceType: DeviceType | "all";
  cpuModel: string;
  ramMin: number;
  ramMax: number;
  diskMin: number;
  diskMax: number;
}

const DEFAULT_FILTERS: Filters = {
  os: "all",
  risk: "all",
  firewall: "all",
  antivirus: "all",
  deviceType: "all",
  cpuModel: "",
  ramMin: 0,
  ramMax: 256,
  diskMin: 0,
  diskMax: 100,
};

const OS_OPTIONS: OS[] = ["Windows", "Linux", "macOS"];
function securityHealthLabel(e: EndpointStatus): string {
  const score = securityHealthScore(e);
  return SECURITY_HEALTH_OPTIONS.find(({ value }) => value === securityHealthBand(score))?.label ?? "Unavailable";
}

function matchesFilters(e: EndpointStatus, f: Filters): boolean {
  if (f.os !== "all" && e.os !== f.os) return false;
  if (f.risk !== "all" && securityHealthBand(securityHealthScore(e)) !== f.risk) return false;
  if (f.firewall === "on" && !e.firewall_active) return false;
  if (f.firewall === "off" && e.firewall_active !== false) return false;
  if (f.antivirus === "on" && !e.antivirus_active) return false;
  if (f.antivirus === "off" && e.antivirus_active !== false) return false;
  if (f.deviceType !== "all" && e.device_type !== f.deviceType) return false;
  if (
    f.cpuModel &&
    !e.audit.hardware.cpuModel.toLowerCase().includes(f.cpuModel.toLowerCase())
  )
    return false;
  const ram = e.audit.hardware.ramGb;
  if (ram < f.ramMin || ram > f.ramMax) return false;
  const disk = e.audit.hardware.diskPercent;
  if (disk != null && (disk < f.diskMin || disk > f.diskMax)) return false;
  return true;
}

function endpointLocation(endpoint: EndpointStatus): string | null {
  if (endpoint.location) return endpoint.location;
  for (const entry of [endpoint.public_egress?.ipv4, endpoint.public_egress?.ipv6]) {
    const location = entry?.location;
    if (!location) continue;
    if (location.city === "Paterson" && location.region === "New Jersey") {
      return "Chester, New Jersey";
    }
    if (location.city === "Staten Island" && location.region === "New York") {
      return "Brooklyn, New York";
    }
    const label = [...new Set([location.city, location.region, location.country].filter(Boolean))].join(", ");
    if (label) return label;
  }
  return null;
}

function sortValue(e: EndpointStatus, key: MetricSortKey): number | null {
  switch (key) {
    case "risk":
      return securityHealthScore(e);
    case "lastSeen":
      return e.last_seen;
    case "cpu":
      return displayedHealthReadings(e).cpu_percent ?? -1;
    case "memory":
      return displayedHealthReadings(e).memory_percent ?? -1;
  }
}

function toCsv(endpoints: EndpointStatus[]): string {
  const header = [
    "Hostname",
    "OS",
    "IP",
    "MAC",
    "Health Score",
    "Health Status",
    "Security Health",
    "Security Health Category",
    "CPU Model",
    "CPU Cores",
    "RAM (GB)",
    "CPU %",
    "Memory %",
    "Disk % Used",
    "Updates Pending",
    "Firewall",
    "Antivirus",
    "Secure Boot",
    "TPM",
    "Wake-on-LAN",
    "Last Audit",
  ];
  const rows = endpoints.map((e) => [
    e.hostname,
    e.os,
    e.ip_address,
    e.mac_address,
    e.health_score == null ? e.health_status : String(e.health_score),
    e.health_status,
    String(securityHealthScore(e) ?? "Unavailable"),
    securityHealthLabel(e),
    e.audit.hardware.cpuModel,
    String(e.audit.hardware.cpuCores),
    String(e.audit.hardware.ramGb),
    String(e.cpu_percent ?? ""),
    String(e.memory_percent ?? ""),
    String(e.audit.hardware.diskPercent ?? ""),
    String(e.audit.pendingUpdates),
    e.firewall_active ? "Active" : "Disabled",
    e.antivirus_active ? "Active" : "Disabled",
    e.audit.security.secureBoot ? "Enabled" : "Disabled",
    e.audit.security.tpm ? "Present" : "Not detected",
    e.wol_enabled === null ? "Unknown" : e.wol_enabled ? "Enabled" : "Disabled",
    formatReportDate(e.audit.reportDate),
  ]);
  const csvEscape = (v: string) => `"${v.replace(/"/g, '""')}"`;
  return [header, ...rows].map((r) => r.map(csvEscape).join(",")).join("\n");
}

function formatReportDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Unavailable"
    : date.toLocaleDateString();
}

function exportPdf(endpoints: EndpointStatus[]): void {
  const doc = new jsPDF({ orientation: "landscape", unit: "mm", format: "a4" });
  const generated = new Date().toLocaleString();

  doc.setFillColor(22, 31, 42);
  doc.rect(0, 0, 297, 31, "F");
  doc.setFillColor(41, 190, 184);
  doc.rect(0, 28, 297, 3, "F");
  doc.setTextColor(108, 232, 221);
  doc.setFontSize(18);
  doc.setFont("helvetica", "bold");
  doc.text("ENDPOINT SENTINEL", 14, 12);
  doc.setTextColor(225, 232, 238);
  doc.setFontSize(9);
  doc.setFont("helvetica", "normal");
  doc.text("Fleet Inventory & Health Report", 14, 20);
  doc.setTextColor(190, 205, 215);
  doc.text(`Generated ${generated}`, 207, 16);

  doc.setTextColor(31, 42, 55);
  doc.setFontSize(15);
  doc.setFont("helvetica", "bold");
  doc.text("Dashboard Snapshot", 14, 43);
  const scores = endpoints.flatMap((endpoint) => endpoint.health_score == null ? [] : [endpoint.health_score]);
  autoTable(doc, {
    startY: 48,
    theme: "plain",
    head: [
      [
        "Endpoints",
        "Avg Health",
        "Healthy",
        "Warning",
        "Critical",
        "Critical Security Health",
        "WoL Enabled",
      ],
    ],
    body: [
      [
        endpoints.length,
        scores.length ? `${Math.round(scores.reduce((sum, score) => sum + score, 0) / scores.length)}%` : "Unavailable",
        endpoints.filter((e) => e.health_status === "healthy").length,
        endpoints.filter((e) => e.health_status === "warning").length,
        endpoints.filter((e) => e.health_status === "critical").length,
        endpoints.filter((e) => securityHealthBand(securityHealthScore(e)) === "critical").length,
        endpoints.filter((e) => e.wol_enabled === true).length,
      ],
    ],
    headStyles: {
      fillColor: [231, 246, 244],
      textColor: [48, 91, 91],
      fontStyle: "normal",
    },
    bodyStyles: { fontSize: 14, fontStyle: "bold", textColor: [22, 31, 42] },
    margin: { left: 14, right: 14 },
  });

  doc.setFontSize(13);
  doc.text("Attention Queue", 14, 85);
  autoTable(doc, {
    startY: 89,
    head: [["Dashboard signal", "Count", "Affected endpoints"]],
    body: [
      [
        "Firewall disabled",
        endpoints.filter((e) => !e.firewall_active).length,
        endpoints
          .filter((e) => !e.firewall_active)
          .map((e) => e.hostname)
          .join(", ") || "-",
      ],
      [
        "Antivirus disabled",
        endpoints.filter((e) => !e.antivirus_active).length,
        endpoints
          .filter((e) => !e.antivirus_active)
          .map((e) => e.hostname)
          .join(", ") || "-",
      ],
      [
        "Pending updates",
        endpoints.filter((e) => e.audit.pendingUpdates > 0).length,
        endpoints
          .filter((e) => e.audit.pendingUpdates > 0)
          .map((e) => e.hostname)
          .join(", ") || "-",
      ],
      [
        "Critical health",
        endpoints.filter((e) => e.health_status === "critical").length,
        endpoints
          .filter((e) => e.health_status === "critical")
          .map((e) => e.hostname)
          .join(", ") || "-",
      ],
    ],
    styles: { fontSize: 8, cellPadding: 2.5 },
    headStyles: { fillColor: [38, 92, 99] },
    columnStyles: {
      0: { cellWidth: 62 },
      1: { cellWidth: 18 },
      2: { cellWidth: 190 },
    },
    margin: { left: 14, right: 14 },
  });

  const detailStart =
    (doc as jsPDF & { lastAutoTable?: { finalY: number } }).lastAutoTable
      ?.finalY ?? 115;
  doc.setFontSize(13);
  doc.text("Endpoint Register", 14, detailStart + 12);
  autoTable(doc, {
    startY: detailStart + 16,
    head: [
      [
        "Hostname",
        "OS",
        "IP",
        "MAC",
        "Health",
        "Status",
        "Security Health",
        "CPU %",
        "Mem %",
        "Disk %",
        "FW",
        "AV",
        "WoL",
        "Updates",
      ],
    ],
    body: endpoints.map((e) => [
      e.hostname,
      e.os,
      e.ip_address,
      e.mac_address,
      e.health_score == null ? e.health_status : `${e.health_score}%`,
      e.health_status,
      `${securityHealthScore(e) ?? "Unavailable"} / ${securityHealthLabel(e)}`,
      `${e.cpu_percent}%`,
      `${e.memory_percent}%`,
      `${e.audit.hardware.diskPercent}%`,
      e.firewall_active == null ? "Unavailable" : e.firewall_active ? "On" : "Off",
      e.antivirus_active == null ? "Unavailable" : e.antivirus_active ? "On" : "Off",
      e.wol_enabled === null ? "?" : e.wol_enabled ? "On" : "Off",
      String(e.audit.pendingUpdates),
    ]),
    styles: { fontSize: 6.5, cellPadding: 1.8, overflow: "linebreak" },
    headStyles: { fillColor: [38, 92, 99] },
    alternateRowStyles: { fillColor: [248, 250, 252] },
    margin: { left: 14, right: 14 },
  });

  doc.save("endpoint-sentinel-fleet-report.pdf");
}

export default function InventoryPage() {
  const { endpoints, isRefreshing, refresh, error: endpointsError, hasLoaded } = useEndpoints();
  const [search, setSearch] = useState("");
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [sortKey, setSortKey] = useState<SortKey>("risk");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [fetchingLatest, setFetchingLatest] = useState(false);
  const [fetchLatestError, setFetchLatestError] = useState<string | null>(null);
  const [fetchLatestNotice, setFetchLatestNotice] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = endpoints.filter((e) => {
      if (
        q &&
        !e.hostname.toLowerCase().includes(q) &&
        !e.ip_address.toLowerCase().includes(q) &&
        !e.mac_address.toLowerCase().includes(q)
      )
        return false;
      return matchesFilters(e, filters);
    });
    const dir = sortDir === "asc" ? 1 : -1;
    return [...list].sort((a, b) => {
      if (sortKey === "location") {
        return (endpointLocation(a) ?? "").localeCompare(endpointLocation(b) ?? "") * dir;
      }
      const va = sortValue(a, sortKey);
      const vb = sortValue(b, sortKey);
      if (va === null) return vb === null ? 0 : 1;
      if (vb === null) return -1;
      return (va - vb) * dir;
    });
  }, [endpoints, search, filters, sortKey, sortDir]);

  const activeFilterCount = useMemo(() => {
    let n = 0;
    if (filters.os !== "all") n++;
    if (filters.risk !== "all") n++;
    if (filters.firewall !== "all") n++;
    if (filters.antivirus !== "all") n++;
    if (filters.deviceType !== "all") n++;
    if (filters.cpuModel) n++;
    if (filters.ramMin > 0 || filters.ramMax < 256) n++;
    if (filters.diskMin > 0 || filters.diskMax < 100) n++;
    return n;
  }, [filters]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "location" ? "asc" : "desc");
    }
  };

  const resetFilters = () => {
    setFilters(DEFAULT_FILTERS);
    setSearch("");
  };

  const handleExport = () => {
    const blob = new Blob([toCsv(filtered)], {
      type: "text/csv;charset=utf-8;",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "machine-inventory.csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleExportPdf = () => exportPdf(filtered);

  const handleFetchLatest = async () => {
    setFetchingLatest(true);
    setFetchLatestError(null);
    setFetchLatestNotice(null);
    try {
      const result = await apiClient.fetchLatestReports();
      if (result.status === "skipped") setFetchLatestNotice(result.message);
      refresh();
    } catch (error) {
      setFetchLatestError(
        error instanceof Error
          ? error.message
          : "Failed to fetch latest reports",
      );
    } finally {
      setFetchingLatest(false);
    }
  };

  const SortHeader = ({
    label,
    sortableKey,
    className,
  }: {
    label: string;
    sortableKey?: SortKey;
    className?: string;
  }) => {
    if (!sortableKey) {
      return <TableHead className={className}>{label}</TableHead>;
    }
    const active = sortKey === sortableKey;
    const Icon = active
      ? sortDir === "asc"
        ? ChevronUp
        : ChevronDown
      : ChevronsUpDown;
    return (
      <TableHead className={className}>
        <button
          type="button"
          onClick={() => toggleSort(sortableKey)}
          aria-label={`Sort by ${label} ${
            active && sortDir === "asc" ? "descending" : "ascending"
          }`}
          className="inline-flex w-full items-center justify-center gap-1 rounded font-medium text-foreground transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1"
        >
          {label}
          <Icon
            className={`size-3.5 ${
              active ? "text-primary" : "text-muted-foreground"
            }`}
          />
        </button>
      </TableHead>
    );
  };

  const loading = !hasLoaded || (filtered.length === 0 && (isRefreshing || fetchingLatest));
  if (endpointsError && !hasLoaded && !isRefreshing) return <EndpointLoadError hasLoaded={false} retry={refresh} />;

  return (
    <div className="min-w-0 space-y-6">
      {/* Toolbar: search + export */}
      <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative min-w-0 w-full sm:max-w-md">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            data-ocid="inventory.search_input"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by hostname, IP, or MAC…"
            aria-label="Search endpoints by hostname, IP, or MAC"
            className="pl-9"
          />
        </div>
        <div className="grid grid-cols-1 gap-2 sm:flex sm:flex-wrap sm:justify-end">
          <Button
            data-ocid="inventory.fetch_latest_button"
            variant="outline"
            onClick={handleFetchLatest}
            disabled={fetchingLatest}
            className="w-full sm:w-auto"
          >
            <RefreshCw
              className={`size-4 ${fetchingLatest ? "animate-spin" : ""}`}
            />
            {fetchingLatest ? "Fetching..." : "Fetch latest"}
          </Button>
          <Button
            data-ocid="inventory.export_pdf_button"
            variant="outline"
            onClick={handleExportPdf}
            disabled={filtered.length === 0}
            className="w-full sm:w-auto"
          >
            <Download className="size-4" />
            Export PDF
          </Button>
          <Button
            data-ocid="inventory.export_button"
            variant="outline"
            onClick={handleExport}
            disabled={filtered.length === 0}
            className="w-full sm:w-auto"
          >
            <Download className="size-4" />
            Export CSV
          </Button>
        </div>
      </div>
      {fetchLatestError && (
        <p className="text-sm text-destructive" role="alert">
          {fetchLatestError}
        </p>
      )}
      {fetchLatestNotice && (
        <p className="text-sm text-muted-foreground" role="status">
          {fetchLatestNotice}
        </p>
      )}
      {endpointsError && <EndpointLoadError hasLoaded={hasLoaded} retry={refresh} />}

      {/* Advanced filters */}
      <Collapsible
        open={filtersOpen}
        onOpenChange={setFiltersOpen}
        className="rounded-xl border border-border bg-card shadow-subtle"
      >
        <CollapsibleTrigger asChild>
          <button
            data-ocid="inventory.filters_toggle"
            type="button"
            className="flex w-full items-center justify-between gap-3 rounded-xl px-4 py-3 text-left transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="flex items-center gap-2 text-sm font-medium text-foreground">
              <SlidersHorizontal className="size-4 text-primary" />
              Advanced filters
              {activeFilterCount > 0 && (
                <Badge className="bg-primary text-primary-foreground">
                  {activeFilterCount}
                </Badge>
              )}
            </span>
            <ChevronDown
              className={`size-4 text-muted-foreground transition-transform ${
                filtersOpen ? "rotate-180" : ""
              }`}
            />
          </button>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <div className="border-t border-border px-4 py-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1.5">
                <label
                  htmlFor="filter-os"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Operating system
                </label>
                <Select
                  value={filters.os}
                  onValueChange={(v) =>
                    setFilters((f) => ({ ...f, os: v as Filters["os"] }))
                  }
                >
                  <SelectTrigger
                    id="filter-os"
                    data-ocid="inventory.filter.os"
                    className="w-full"
                  >
                    <SelectValue placeholder="All OS" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All OS</SelectItem>
                    {OS_OPTIONS.map((os) => (
                      <SelectItem key={os} value={os}>
                        {os}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-risk"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Security Health
                </label>
                <Select
                  value={filters.risk}
                  onValueChange={(v) =>
                    setFilters((f) => ({ ...f, risk: v as Filters["risk"] }))
                  }
                >
                  <SelectTrigger
                    id="filter-risk"
                    data-ocid="inventory.filter.risk"
                    className="w-full"
                  >
                    <SelectValue placeholder="All Security Health" />
                  </SelectTrigger>
                  <SelectContent>
                    {SECURITY_HEALTH_OPTIONS.map(({ value, label }) => (
                      <SelectItem key={value} value={value}>
                        {label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-firewall"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Firewall
                </label>
                <Select
                  value={filters.firewall}
                  onValueChange={(v) =>
                    setFilters((f) => ({
                      ...f,
                      firewall: v as Filters["firewall"],
                    }))
                  }
                >
                  <SelectTrigger
                    id="filter-firewall"
                    data-ocid="inventory.filter.firewall"
                    className="w-full"
                  >
                    <SelectValue placeholder="Any" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">Any</SelectItem>
                    <SelectItem value="on">Active</SelectItem>
                    <SelectItem value="off">Disabled</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-antivirus"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Antivirus
                </label>
                <Select
                  value={filters.antivirus}
                  onValueChange={(v) =>
                    setFilters((f) => ({
                      ...f,
                      antivirus: v as Filters["antivirus"],
                    }))
                  }
                >
                  <SelectTrigger
                    id="filter-antivirus"
                    data-ocid="inventory.filter.antivirus"
                    className="w-full"
                  >
                    <SelectValue placeholder="Any" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">Any</SelectItem>
                    <SelectItem value="on">Active</SelectItem>
                    <SelectItem value="off">Disabled</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-device-type"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Device type
                </label>
                <Select
                  value={filters.deviceType}
                  onValueChange={(v) =>
                    setFilters((f) => ({
                      ...f,
                      deviceType: v as Filters["deviceType"],
                    }))
                  }
                >
                  <SelectTrigger
                    id="filter-device-type"
                    data-ocid="inventory.filter.device_type"
                    className="w-full"
                  >
                    <SelectValue placeholder="All types" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All types</SelectItem>
                    <SelectItem value="physical">Physical</SelectItem>
                    <SelectItem value="vm">Virtual Machine</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-cpu"
                  className="text-xs font-medium text-muted-foreground"
                >
                  CPU model
                </label>
                <Input
                  id="filter-cpu"
                  data-ocid="inventory.filter.cpu"
                  value={filters.cpuModel}
                  onChange={(e) =>
                    setFilters((f) => ({ ...f, cpuModel: e.target.value }))
                  }
                  placeholder="e.g. Xeon, EPYC, M2"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-ram-min"
                  className="text-xs font-medium text-muted-foreground"
                >
                  RAM range (GB)
                </label>
                <div className="flex items-center gap-2">
                  <Input
                    id="filter-ram-min"
                    data-ocid="inventory.filter.ram_min"
                    type="number"
                    min={0}
                    value={filters.ramMin}
                    onChange={(e) =>
                      setFilters((f) => ({
                        ...f,
                        ramMin: Number(e.target.value) || 0,
                      }))
                    }
                    aria-label="Minimum RAM in GB"
                  />
                  <span className="text-muted-foreground">–</span>
                  <Input
                    data-ocid="inventory.filter.ram_max"
                    type="number"
                    min={0}
                    value={filters.ramMax}
                    onChange={(e) =>
                      setFilters((f) => ({
                        ...f,
                        ramMax: Number(e.target.value) || 0,
                      }))
                    }
                    aria-label="Maximum RAM in GB"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="filter-disk-min"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Disk usage (%)
                </label>
                <div className="flex items-center gap-2">
                  <Input
                    id="filter-disk-min"
                    data-ocid="inventory.filter.disk_min"
                    type="number"
                    min={0}
                    max={100}
                    value={filters.diskMin}
                    onChange={(e) =>
                      setFilters((f) => ({
                        ...f,
                        diskMin: Number(e.target.value) || 0,
                      }))
                    }
                    aria-label="Minimum disk usage percent"
                  />
                  <span className="text-muted-foreground">–</span>
                  <Input
                    data-ocid="inventory.filter.disk_max"
                    type="number"
                    min={0}
                    max={100}
                    value={filters.diskMax}
                    onChange={(e) =>
                      setFilters((f) => ({
                        ...f,
                        diskMax: Number(e.target.value) || 0,
                      }))
                    }
                    aria-label="Maximum disk usage percent"
                  />
                </div>
              </div>
            </div>

            <div className="mt-4 flex items-center justify-end gap-2">
              <Button
                data-ocid="inventory.filters_reset"
                variant="ghost"
                size="sm"
                onClick={resetFilters}
              >
                <X className="size-4" />
                Reset
              </Button>
            </div>
          </div>
        </CollapsibleContent>
      </Collapsible>

      {/* Result count */}
      <div className="flex items-center justify-between text-sm text-muted-foreground">
        <p data-ocid="inventory.result_count">
          {loading
            ? "Loading endpoints…"
            : `${filtered.length} of ${endpoints.length} endpoints`}
        </p>
        {isRefreshing && (
          <span className="flex items-center gap-1.5 text-xs">
            <span className="size-2 animate-pulse rounded-full bg-primary" />
            Refreshing
          </span>
        )}
      </div>

      {/* Table */}
      <div className="min-w-0 max-w-full overflow-hidden rounded-xl border border-border bg-card shadow-subtle">
        {loading ? (
          <div className="space-y-3 p-4" data-ocid="inventory.loading_state">
            {["row-1", "row-2", "row-3", "row-4", "row-5", "row-6"].map((k) => (
              <div key={k} className="flex items-center gap-4">
                <Skeleton className="h-4 w-32" />
                <Skeleton className="h-4 w-16" />
                <Skeleton className="h-4 w-24" />
                <Skeleton className="h-4 w-28" />
                <Skeleton className="h-4 w-20" />
                <Skeleton className="h-4 w-16" />
                <Skeleton className="h-4 w-16" />
                <Skeleton className="h-4 w-12" />
                <Skeleton className="h-6 w-14 rounded-full" />
                <Skeleton className="h-4 w-20" />
              </div>
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <div
            data-ocid="inventory.empty_state"
            className="flex flex-col items-center justify-center gap-3 px-6 py-16 text-center"
          >
            <div className="flex size-12 items-center justify-center rounded-full bg-muted">
              <Server className="size-6 text-muted-foreground" />
            </div>
            <h3 className="font-display text-lg font-semibold text-foreground">
              No endpoints match
            </h3>
            <p className="max-w-sm text-sm text-muted-foreground">
              No endpoints match your current search or filter criteria. Try
              adjusting the filters or clearing your search.
            </p>
            <Button
              data-ocid="inventory.empty_clear_button"
              variant="outline"
              size="sm"
              onClick={resetFilters}
            >
              <Filter className="size-4" />
              Clear filters
            </Button>
          </div>
        ) : (
          <Table className="min-w-[980px] [&_td]:text-center [&_th]:text-center">
            <TableHeader>
              <TableRow className="bg-muted/40">
                <TableHead className="text-center">Hostname</TableHead>
                <TableHead className="text-center">OS</TableHead>
                <TableHead className="text-center">Type</TableHead>
                <TableHead className="text-center">IP</TableHead>
                <TableHead className="text-center">Users</TableHead>
                <SortHeader label="Location" sortableKey="location" className="text-center" />
                <TableHead className="text-center">CPU</TableHead>
                <TableHead className="text-center">RAM</TableHead>
                <SortHeader
                  label="Security Health"
                  sortableKey="risk"
                  className="text-center"
                />
                <SortHeader
                  label="Last seen"
                  sortableKey="lastSeen"
                  className="text-center"
                />
                <SortHeader
                  label="CPU %"
                  sortableKey="cpu"
                  className="text-center"
                />
                <SortHeader
                  label="Mem %"
                  sortableKey="memory"
                  className="text-center"
                />
                <TableHead className="text-center">Disk Usage</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((e, i) => {
                const readings = displayedHealthReadings(e);
                const report = offlineHealthReport(e);
                return (
                  <TableRow key={e.mac_address}>
                    <TableCell>
                      <LastReportedData endpoint={e} />
                      <Link
                        to="/endpoints/$mac"
                        params={{ mac: e.mac_address }}
                        data-ocid={`inventory.row.${i + 1}.link`}
                        className="font-mono text-sm font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                      >
                        {e.hostname}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-medium">
                        {e.os}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      {e.device_type === "vm" ? (
                        <Badge className="rounded-full border-transparent bg-purple-500/15 text-purple-600 dark:text-purple-400">
                          VM
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          Physical
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-muted-foreground">
                      {e.ip_address}
                    </TableCell>
                    <TableCell><EndpointUsers endpoint={e} /></TableCell>
                    <TableCell className="text-muted-foreground">
                      {endpointLocation(e) ?? "Not set"}
                    </TableCell>
                    <TableCell>
                      <span className="text-foreground">
                        {e.audit.hardware.cpuCores} cores
                      </span>
                      <span className="block max-w-[10rem] truncate text-xs text-muted-foreground">
                        {e.audit.hardware.cpuModel}
                      </span>
                    </TableCell>
                    <TableCell className="text-foreground">
                      {e.audit.hardware.ramGb} GB
                    </TableCell>
                    <TableCell>
                      <SecurityHealthBadge endpoint={e} ocid={`inventory.row.${i + 1}.risk`} />
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {timeAgo(e.last_seen)}
                    </TableCell>
                    <TableCell
                      className={`font-mono ${riskScoreColor(readings.cpu_percent ?? 0)}`}
                    >
                      {isStaleReading(e, "cpu_percent") ? "Stale" : formatPercent(readings.cpu_percent)}
                    </TableCell>
                    <TableCell
                      className={`font-mono ${riskScoreColor(readings.memory_percent ?? 0)}`}
                    >
                      {isStaleReading(e, "memory_percent") ? "Stale" : formatPercent(readings.memory_percent)}
                    </TableCell>
                    <TableCell className="font-mono text-muted-foreground">
                      {formatPercent(report ? report.disk_percent : e.audit.hardware.diskPercent)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </div>
    </div>
  );
}
