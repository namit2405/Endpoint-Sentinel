export type OS = "Windows" | "Linux" | "macOS" | "Unknown";

export interface ServiceInfo {
  name: string;
  display?: string;
  status: string;
}

export interface PortInfo {
  address: string;
  port: string | number;
  process: string;
}

export interface SoftwareInfo {
  name: string;
  version?: string;
  publisher?: string;
  scope?: "machine" | "user" | "package";
}

export interface UserInfo {
  name: string;
  enabled?: boolean;
  pwd_never_expires?: boolean;
}

export interface TaskInfo {
  name: string;
  path?: string;
  state?: string;
}

export interface PatchInfo {
  id: string;
  description?: string;
  installed_on?: string;
}

export interface RawData {
  // Windows
  running_services?: ServiceInfo[] | string[];
  open_ports?: PortInfo[];
  installed_software?: SoftwareInfo[];
  browser_extensions?: Array<{ browser: string; id: string }>;
  admin_accounts?: string[];
  all_users?: UserInfo[];
  scheduled_tasks?: TaskInfo[];
  installed_patches?: PatchInfo[];
  // Linux
  world_writable_dirs?: number;
  network_shares?: string[];
  network_listeners?: string[];
  installed_packages_count?: number;
}

export type ScoredHealthStatus = "healthy" | "warning" | "critical";
export type HealthStatus = ScoredHealthStatus | "unknown" | "incomplete" | "stale";
export type HealthCategory = "healthy" | "warning" | "unscored";
export type EndpointHealthGroup = HealthCategory | `offline-${HealthCategory}`;
export type HealthFilter = "all" | EndpointHealthGroup;

export interface WindowsSecurityCoverage {
  reporting: number;
  total: number;
  checks: Record<"firewall" | "antivirus" | "signatures", boolean | null>;
}

export interface HealthBreakdown {
  score: number | null;
  status: HealthStatus;
  security_score: number | null;
  security_coverage?: WindowsSecurityCoverage;
  cpu_percent: number | null;
  memory_percent: number | null;
  disk_percent: number | null;
  cpu_averaged: boolean;
  memory_averaged: boolean;
  disk_drive: string | null;
  evaluated_at: string;
  deductions: { reason: string; points: number }[];
  caps: { reason: string; limit: number; points: number }[];
  missing: string[];
}

export interface LastReportedHealth {
  sample_at: string;
  cpu_percent: number | null;
  memory_percent: number | null;
  disk_percent: number | null;
  uptime_seconds?: number | null;
  health_score: number | null;
  health_status: HealthStatus;
  breakdown?: HealthBreakdown;
  observed_at?: Partial<Record<"cpu_percent" | "memory_percent" | "disk_percent" | "uptime_seconds", string>>;
}

export interface ProcessInfo {
  name: string;
  display_name?: string;
  pid: number;
  cpu_percent: number | null;
  memory_mb: number | null;
}

export type RiskLevel = "low" | "medium" | "high";

export type ConnectionStatus = "online" | "offline";

export type DeviceType = "physical" | "vm" | "container";

export interface SecurityProduct {
  name: string;
  enabled: boolean;
  up_to_date?: boolean;
}

export interface DiskDetail {
  drive: string;
  total_gb: number;
  used_gb: number;
  free_gb: number;
  percent: number;
}

export interface SecurityControls {
  firewall: boolean | null;
  encryption: boolean | null;
  antivirus: boolean | null;
  secureBoot: boolean | null;
  tpm: boolean | null;
  ssh: boolean | null;
  auditd: boolean | null;
  passwordlessSudo: boolean | null;
  sip: boolean | null;
  gatekeeper: boolean | null;
}

export interface RiskFinding {
  id: string;
  title: string;
  severity: "low" | "medium" | "high" | "critical";
  impact: number;
  description: string;
}

export interface EndpointAudit {
  hardware: {
    cpuCores: number;
    cpuModel: string;
    ramGb: number;
    architecture: string;
    diskPercent: number | null;
  };
  security: SecurityControls;
  pendingUpdates: number;
  lastPatchDate: string;
  passMaxDays: number;
  riskScore: number;
  riskLevel: RiskLevel;
  riskFindings: RiskFinding[];
  reportDate: string;
  reportId: number | null;
  s3ObjectKey: string;
  history: Array<{
    reportId: number;
    reportDate: string;
    s3ObjectKey: string;
  }>;
  raw_data?: RawData;
}

export interface UserSession {
  id: number;
  username: string;
  state: "active" | "disconnected" | "other";
  type: "console" | "rdp" | "unknown";
}

export interface PublicEgressAddress {
  address: string;
  ptr: string | null;
  location?: {
    city: string | null;
    region: string | null;
    country: string | null;
    accuracy_radius_km: number | null;
  } | null;
}

export interface PublicEgress {
  observed_at: string;
  ipv4?: PublicEgressAddress;
  ipv6?: PublicEgressAddress;
}

export interface EndpointNetwork {
  interface?: string;
  address?: string;
  local_mac?: string;
  link_speed_bps?: number | null;
  bytes_sent?: number | null;
  bytes_received?: number | null;
}

export interface EndpointStatus {
  hostname: string;
  location?: string | null;
  mac_address: string;
  ip_address: string;
  os: OS;
  cpu_percent: number | null;
  memory_percent: number | null;
  disk_percent: number | null;
  uptime_seconds: number | null;
  health_score: number | null;
  health_status: HealthStatus;
  wol_enabled: boolean | null;
  device_type: DeviceType;
  firewall_active: boolean | null;
  antivirus_active: boolean | null;
  firewall_products: SecurityProduct[];
  antivirus_products: SecurityProduct[];
  disk_details: DiskDetail[];
  running_apps: ProcessInfo[];
  installed_apps: SoftwareInfo[];
  process_count: number | null;
  last_seen: number;
  last_health_check: number | null;
  last_inventory_check?: number | null;
  metrics_state?: "fresh" | "stale" | "unavailable";
  health_breakdown?: HealthBreakdown | null;
  last_reported_health?: LastReportedHealth | null;
  metric_states?: Record<string, "fresh" | "stale" | "unavailable">;
  user_sessions?: UserSession[] | null;
  last_active_user?: string | null;
  network?: EndpointNetwork | null;
  public_egress?: PublicEgress | null;
  connection_uptime: number;
  audit: EndpointAudit;
}

export interface DashboardSummary {
  total: number;
  online: number;
  offline: number;
  healthCounts: Record<EndpointHealthGroup, number>;
  avgHealthScore: number;
  compliance: number;
}

export interface HealthTrendPoint {
  date: string;
  score: number;
}

export interface OSDistribution {
  os: OS;
  count: number;
}

export interface QuickAlert {
  id: string;
  hostname: string;
  title: string;
  description: string;
  severity: "critical" | "warning" | "healthy";
  timestamp: number;
}

export interface WatchGuardDevice {
  id: string;
  hostname: string;
  device_type: "desktop" | "laptop" | "server";
  os: string;
  ip_address: string;
  mac_address: string;
  last_seen: string;
  user: string;
  protection_status: "protected" | "error" | "isolated" | "unknown";
  encryption: "none" | "BitLocker" | "BitLocker+TPM";
  site: string;
  agent_version: string;
  policy: string;
  domain: string;
  group_path: string;
  ad_path: string;
  reboot_requested: boolean;
  reinstall_protection: boolean;
  reinstall_agent: boolean;
  isolation_state: number;
  platform_id: number;
}

export interface WatchGuardDevicesResponse {
  devices: WatchGuardDevice[];
  total: number;
  assigned_licenses?: number;
  unassigned_licenses?: number;
  timestamp: string;
  error?: string;
}
