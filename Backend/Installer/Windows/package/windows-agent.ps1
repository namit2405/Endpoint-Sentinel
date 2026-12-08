[CmdletBinding()]
param(
    [ValidateSet('Monitor','Inventory','Management','Audit','Sample','InventorySample','Library')]
    [string]$Mode = 'Monitor',
    [string]$DataDir = (Join-Path $env:ProgramData 'EndpointAgent')
)
$ErrorActionPreference = 'Stop'
$Version = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'windows-version.txt') -Raw).Trim()
$ScriptPath = $PSCommandPath
. (Join-Path $PSScriptRoot 'windows-integrity.ps1')

function Write-AgentLog([string]$Message) {
    $path = Join-Path (Join-Path $DataDir 'Logs') "$Mode.log"
    try {
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
        if ((Test-Path -LiteralPath $path) -and (Get-Item -LiteralPath $path).Length -ge 2MB) {
            for ($i = 3; $i -ge 1; $i--) {
                $old = if ($i -eq 1) { $path } else { "$path.$($i - 1)" }
                if (Test-Path -LiteralPath $old) {
                    Move-Item -LiteralPath $old -Destination "$path.$i" -Force
                }
            }
        }
        [IO.File]::AppendAllText($path, "[$([DateTime]::UtcNow.ToString('o'))] $Message" + [Environment]::NewLine)
    } catch {
        [Console]::Error.WriteLine("Endpoint Agent log write failed ($($_.Exception.GetType().Name))")
    }
}

function Read-Configuration {
    $settings = Get-Content -LiteralPath (Join-Path $DataDir 'agent.json') -Raw | ConvertFrom-Json
    $uri = [uri]$settings.base_url
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -ne 'https' -or $uri.UserInfo -or
        $uri.AbsolutePath -ne '/' -or $uri.Query -or $uri.Fragment) { throw 'Invalid HTTPS API origin' }
    if ($settings.device_token -notmatch '^[A-Za-z0-9_-]{43,64}$' -or
        $settings.mac_address -notmatch '^(?:[0-9a-f]{2}[:-]?){5}[0-9a-f]{2}$') {
        throw 'Invalid device enrollment'
    }
    return $settings
}

function Invoke-AgentApi {
    param([string]$Path, [hashtable]$Body, [int]$Attempts = 2, [int]$Timeout = 6)
    if ($Path -notmatch '^/api/[A-Za-z0-9/_%.:-]+$') { throw 'Invalid API path' }
    $args = @{
        Uri = $Config.base_url.TrimEnd('/') + $Path
        Headers = @{ Authorization = "Bearer $($Config.device_token)"; 'X-Endpoint-MAC' = $Config.mac_address; 'X-Agent-Version' = $Version }
        Method = 'GET'; TimeoutSec = $Timeout; MaximumRedirection = 0; ErrorAction = 'Stop'
    }
    if ($PSBoundParameters.ContainsKey('Body')) {
        $args.Method = 'POST'
        $args.ContentType = 'application/json; charset=utf-8'
        $args.Body = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $Body -Depth 10 -Compress))
    }
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        try {
            $response = Invoke-RestMethod @args
            if ($args.Method -eq 'POST' -and $response.status -ne 'ok') { throw 'Invalid API acknowledgement' }
            return $response
        } catch {
            $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            Write-AgentLog "API $($args.Method) $Path failed (attempt $attempt/$Attempts, HTTP $status, $($_.Exception.GetType().Name))"
            if ($attempt -eq $Attempts -or ($status -ge 400 -and $status -lt 500 -and $status -notin @(408,429))) {
                throw
            }
            Start-Sleep -Milliseconds 750
        }
    }
}

function Format-CollectorError($Record) {
    # Keep verbose exception messages out of logs because HTTP and provider errors can echo secrets.
    $errorId = ([string]$Record.FullyQualifiedErrorId -split ',', 2)[0]
    if ($errorId -notmatch '^[\w.:-]{1,100}$') { $errorId = 'provider-error' }
    return "$($Record.Exception.GetType().Name), $errorId, HRESULT $($Record.Exception.HResult)"
}

function Get-Measurement([string]$Name, [scriptblock]$Collect) {
    try { & $Collect }
    catch {
        Write-AgentLog "$Name unavailable ($(Format-CollectorError $_))"
        return $null
    }
}

function Test-UsableAddress([string]$Text) {
    $address = $null
    if (-not [Net.IPAddress]::TryParse($Text, [ref]$address)) { return $false }
    if ($address.IsIPv4MappedToIPv6) { $address = $address.MapToIPv4() }
    return (-not [Net.IPAddress]::IsLoopback($address) -and -not $address.IsIPv6LinkLocal -and
        -not $address.IsIPv6Multicast -and $address.ToString() -notmatch '^(?:169\.254\.|0\.0\.0\.0$|::$)')
}

function Find-LocalDeviceAddress {
    $adapters = @(Get-Measurement 'Local adapters' { Get-NetAdapter -IncludeHidden | Where-Object Status -eq 'Up' })
    $defaults = @(Get-Measurement 'Default routes' {
        Get-NetRoute | Where-Object DestinationPrefix -in @('0.0.0.0/0','::/0')
    })
    $addresses = @(Get-Measurement 'Local addresses' { Get-NetIPAddress })
    $registered = $Config.mac_address -replace '[:-]', ''
    $candidates = foreach ($address in $addresses) {
        if (-not (Test-UsableAddress $address.IPAddress) -or $address.SkipAsSource -or
            ($address.AddressState -and $address.AddressState -ne 'Preferred')) { continue }
        $adapter = $adapters | Where-Object InterfaceIndex -eq $address.InterfaceIndex | Select-Object -First 1
        if (-not $adapter) { continue }
        $default = $defaults | Where-Object InterfaceIndex -eq $address.InterfaceIndex |
            Sort-Object RouteMetric | Select-Object -First 1
        [pscustomobject]@{
            Source = $address; Registered = ($adapter.MacAddress -replace '[:-]', '') -eq $registered
            Physical = $adapter.HardwareInterface -eq $true; HasDefault = $null -ne $default
            Metric = if ($default) { $default.RouteMetric } else { [int]::MaxValue }
        }
    }
    $best = $candidates | Sort-Object @{Expression='Registered';Descending=$true},
        @{Expression='Physical';Descending=$true}, @{Expression='HasDefault';Descending=$true},
        Metric, @{Expression={$_.Source.InterfaceIndex}} | Select-Object -First 1
    if ($best) { return $best.Source }

    # The networking CIM provider is optional for a local backend. Keep the
    # address, MAC and counters on the same adapter in the native fallback.
    $nativeCandidates = foreach ($nic in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($nic.OperationalStatus -ne 'Up' -or $nic.NetworkInterfaceType -in @('Loopback','Tunnel')) { continue }
        $properties = Get-Measurement 'Native adapter properties' { $nic.GetIPProperties() }
        if (-not $properties) { continue }
        foreach ($address in $properties.UnicastAddresses) {
            if (Test-UsableAddress $address.Address.ToString()) {
                [pscustomobject]@{
                    IPAddress = $address.Address.ToString(); Nic = $nic
                    Registered = $nic.GetPhysicalAddress().ToString() -eq $registered
                    Physical = $nic.NetworkInterfaceType -in @('Ethernet','Wireless80211') -and
                        $nic.Description -notmatch 'virtual|hyper-v|wsl|vpn|tap|tunnel'
                    HasDefault = $properties.GatewayAddresses.Count -gt 0
                }
            }
        }
    }
    return $nativeCandidates | Sort-Object @{Expression='Registered';Descending=$true},
        @{Expression='Physical';Descending=$true}, @{Expression='HasDefault';Descending=$true},
        @{Expression={$_.Nic.Id}}, IPAddress | Select-Object -First 1
}

function Read-InterfaceMeasurement($Source, [string]$Selection) {
    if (-not (Test-UsableAddress $Source.IPAddress)) { return $null }
    $adapter = $null
    $nic = $Source.Nic
    if (-not $nic) {
        $adapter = Get-Measurement 'Route adapter' {
            Get-NetAdapter -InterfaceIndex $Source.InterfaceIndex -IncludeHidden | Select-Object -First 1
        }
    }
    if (-not $nic) { $nic = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        if ($adapter -and $adapter.InterfaceGuid) {
            ($_.Id -replace '[{}]', '') -eq ([string]$adapter.InterfaceGuid -replace '[{}]', '')
        } else {
            $ips = $_.GetIPProperties().UnicastAddresses
            @($ips | Where-Object { $_.Address.Equals([Net.IPAddress]::Parse($Source.IPAddress)) }).Count -gt 0
        }
    } | Select-Object -First 1 }
    if (-not $adapter -and -not $nic) { return $null }
    $result = @{
        interface = if ($adapter) { $adapter.Name } else { $nic.Name }
        address = $Source.IPAddress; selection = $Selection
        local_mac = if ($adapter) { $adapter.MacAddress } else { $nic.GetPhysicalAddress().ToString() }
    }
    if ($nic -and $nic.Speed -gt 0) { $result.link_speed_bps = [long]$nic.Speed }
    if ($adapter) {
        $counters = Get-Measurement 'Network counters' { Get-NetAdapterStatistics -Name $adapter.Name }
        if ($null -ne $counters) {
            if ($null -ne $counters.SentBytes) { $result.bytes_sent = [uint64]$counters.SentBytes }
            if ($null -ne $counters.ReceivedBytes) { $result.bytes_received = [uint64]$counters.ReceivedBytes }
        }
    } elseif ($nic) {
        $counters = Get-Measurement 'Native network counters' { $nic.GetIPv4Statistics() }
        if ($counters -and $counters.BytesSent -ge 0 -and $counters.BytesReceived -ge 0) {
            $result.bytes_sent = [uint64]$counters.BytesSent
            $result.bytes_received = [uint64]$counters.BytesReceived
        }
    }
    return $result
}

function Get-NetworkMeasurement {
    $destinations = @([Net.Dns]::GetHostAddresses(([uri]$Config.base_url).DnsSafeHost) | ForEach-Object {
        if ($_.IsIPv4MappedToIPv6) { $_.MapToIPv4() } else { $_ }
    })
    $remote = @($destinations | Where-Object { -not [Net.IPAddress]::IsLoopback($_) })
    if ($destinations.Count -and -not $remote.Count) {
        $local = Find-LocalDeviceAddress
        if ($local) { return Read-InterfaceMeasurement $local 'local_backend' }
        return $null
    }
    foreach ($destination in $remote) {
        $measurement = Get-Measurement 'Backend route' {
            $source = Find-NetRoute -RemoteIPAddress $destination.IPAddressToString |
                Where-Object { $_.CimClass.CimClassName -eq 'MSFT_NetIPAddress' } | Select-Object -First 1
            if ($source) { Read-InterfaceMeasurement $source 'backend_route' }
        }
        if ($measurement) { return $measurement }
    }
    return $null
}

function Initialize-WindowsInterop {
    if ('EndpointSentinel.WindowsSession' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;

namespace EndpointSentinel {
    public sealed class WindowsSession {
        public int Id;
        public string User;
        public string State;
        public string Protocol;

        [StructLayout(LayoutKind.Sequential)]
        struct SessionInfo {
            public int Id;
            public IntPtr Name;
            public int State;
        }

        [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern bool WTSEnumerateSessionsW(IntPtr server, int reserved, int version,
                                                out IntPtr sessions, out int count);
        [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern bool WTSQuerySessionInformationW(IntPtr server, int id, int info,
                                                      out IntPtr buffer, out int bytes);
        [DllImport("wtsapi32.dll")]
        static extern void WTSFreeMemory(IntPtr buffer);
        [DllImport("kernel32.dll")]
        public static extern ulong GetTickCount64();

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetSystemTimes(out long idle, out long kernel, out long user);

        public static long[] CpuTimes() {
            long idle, kernel, user;
            if (!GetSystemTimes(out idle, out kernel, out user))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            return new[] { idle, kernel + user };
        }

        [StructLayout(LayoutKind.Sequential)]
        struct MemoryStatus {
            public uint Size, Load;
            public ulong Total, Available, TotalPage, AvailablePage, TotalVirtual, AvailableVirtual, AvailableExtended;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GlobalMemoryStatusEx(ref MemoryStatus status);

        public static double MemoryPercent() {
            var status = new MemoryStatus { Size = (uint)Marshal.SizeOf(typeof(MemoryStatus)) };
            if (!GlobalMemoryStatusEx(ref status))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            if (status.Total == 0 || status.Available > status.Total)
                throw new InvalidOperationException("Physical memory counters are unavailable.");
            return 100.0 * (status.Total - status.Available) / status.Total;
        }

        static string Text(int id, int info) {
            IntPtr buffer;
            int bytes;
            if (!WTSQuerySessionInformationW(IntPtr.Zero, id, info, out buffer, out bytes))
                return null;
            try { return bytes > 2 ? Marshal.PtrToStringUni(buffer) : ""; }
            finally { WTSFreeMemory(buffer); }
        }

        static int ProtocolType(int id) {
            IntPtr buffer;
            int bytes;
            if (!WTSQuerySessionInformationW(IntPtr.Zero, id, 16, out buffer, out bytes))
                return -1;
            try { return bytes >= 2 ? Marshal.ReadInt16(buffer) : -1; }
            finally { WTSFreeMemory(buffer); }
        }

        public static WindowsSession[] Read() {
            IntPtr buffer;
            int count;
            if (!WTSEnumerateSessionsW(IntPtr.Zero, 0, 1, out buffer, out count))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            var results = new List<WindowsSession>();
            try {
                int stride = Marshal.SizeOf(typeof(SessionInfo));
                for (int index = 0; index < count; index++) {
                    var entry = (SessionInfo)Marshal.PtrToStructure(
                        IntPtr.Add(buffer, index * stride), typeof(SessionInfo));
                    if (entry.Id == 0 || entry.State == 6) continue;
                    string user = Text(entry.Id, 5);
                    if (String.IsNullOrEmpty(user)) continue;
                    string domain = Text(entry.Id, 7);
                    int protocol = ProtocolType(entry.Id);
                    string station = Marshal.PtrToStringUni(entry.Name) ?? "";
                    string kind = protocol == 2 || station.StartsWith("RDP-", StringComparison.OrdinalIgnoreCase)
                        ? "rdp" : protocol == 0 || station.Equals("Console", StringComparison.OrdinalIgnoreCase)
                        ? "console" : "unknown";
                    results.Add(new WindowsSession {
                        Id = entry.Id, User = String.IsNullOrEmpty(domain) ? user : domain + "\\" + user,
                        State = entry.State == 0 ? "active" : entry.State == 4 ? "disconnected" : "other",
                        Protocol = kind
                    });
                }
            } finally { WTSFreeMemory(buffer); }
            return results.ToArray();
        }
    }
}
'@
}

function Get-SecurityMeasurement([string]$Kind = 'Both') {
    $data = @{ firewall_active = $null; antivirus_active = $null }
    if ($Kind -ne 'Antivirus') {
        $profiles = @(Get-Measurement 'Windows Firewall profiles' { Get-NetFirewallProfile -PolicyStore ActiveStore })
        if ($profiles[0]) {
            $data.firewall_products = @($profiles | ForEach-Object {
                @{ name = "Windows Defender Firewall ($($_.Name))"; enabled = ($_.Enabled -eq 'True') }
            })
            $data.firewall_active = @($data.firewall_products | Where-Object { -not $_.enabled }).Count -eq 0
        }
    }
    if ($Kind -ne 'Firewall') {
        $products = [Collections.Generic.List[object]]::new()
        $center = @(Get-Measurement 'Security Center antivirus' {
            Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -OperationTimeoutSec 3
        })
        foreach ($product in $center) {
            if ($product -and $product.displayName) {
                $state = ([int]$product.productState -shr 8) -band 0xf0
                $products.Add(@{ name = $product.displayName; enabled = ($state -eq 0x10) })
            }
        }
        $defender = Get-Measurement 'Microsoft Defender' {
            if (Get-Command Get-MpComputerStatus -ErrorAction SilentlyContinue) { Get-MpComputerStatus }
            else {
                Get-CimInstance -Namespace root/Microsoft/Windows/Defender -ClassName MSFT_MpComputerStatus -OperationTimeoutSec 3
            }
        }
        if ($defender) {
            if ($defender -and $null -ne $defender.AntivirusEnabled) {
                $existing = $products | Where-Object { $_.name -match '^(Microsoft|Windows) Defender' } |
                    Select-Object -First 1
                $enabled = [bool]($defender.AntivirusEnabled -and $defender.RealTimeProtectionEnabled)
                if ($existing) { $existing.enabled = $enabled }
                else { $products.Add(@{ name = 'Microsoft Defender Antivirus'; enabled = $enabled }) }
            }
        }
        if ($products.Count -gt 0) {
            $data.antivirus_products = $products.ToArray()
            $data.antivirus_active = @($products | Where-Object { $_.enabled }).Count -gt 0
        }
    }
    return $data
}

function Get-CpuMeasurement {
    $value = Get-Measurement 'GetSystemTimes CPU counter' {
        Initialize-WindowsInterop
        $first = [EndpointSentinel.WindowsSession]::CpuTimes()
        Start-Sleep -Milliseconds 350
        $second = [EndpointSentinel.WindowsSession]::CpuTimes()
        $total = $second[1] - $first[1]
        if ($total -gt 0) {
            return [math]::Round([math]::Max(0, [math]::Min(100,
                100 * (1 - ($second[0] - $first[0]) / $total))), 1)
        }
        throw 'CPU tick interval is unavailable'
    }
    if ($null -ne $value) { return $value }
    return Get-Measurement 'CIM CPU fallback' {
        $counter = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -OperationTimeoutSec 3
        if ($null -ne $counter.PercentProcessorTime) { return [double]$counter.PercentProcessorTime }
    }
}

function Get-ProcessMeasurements {
    $prior = $global:EndpointSentinelProcessSamples
    $next = @{}
    $stamp = [Diagnostics.Stopwatch]::GetTimestamp()
    $items = @(foreach ($process in (Get-Process | Select-Object -First 2048)) {
        try {
            $entry = @{
                name = $process.ProcessName; pid = $process.Id
                memory_mb = [math]::Round($process.WorkingSet64 / 1MB, 1); cpu_percent = $null
            }
            try {
                $key = "$($process.Id):$($process.StartTime.ToUniversalTime().Ticks)"
                $seconds = $process.TotalProcessorTime.TotalSeconds
                $next[$key] = @{ Time = $stamp; Cpu = $seconds }
                if ($prior -and $prior.ContainsKey($key)) {
                    $elapsed = ($stamp - $prior[$key].Time) / [Diagnostics.Stopwatch]::Frequency
                    $delta = $seconds - $prior[$key].Cpu
                    if ($elapsed -gt 0 -and $delta -ge 0) {
                        $entry.cpu_percent = [math]::Round([math]::Min(100,
                            100 * $delta / ($elapsed * [Environment]::ProcessorCount)), 2)
                    }
                }
            } catch {
                # Protected or exited processes do not expose cumulative CPU time.
            }
            $entry
        } finally { $process.Dispose() }
    })
    $global:EndpointSentinelProcessSamples = $next
    return @{ running_apps = $items; process_count = $items.Count }
}

function Invoke-TelemetryCollector([string]$Name) {
    $data = @{}
    switch ($Name) {
        'CPU' { $data.cpu_percent = Get-CpuMeasurement }
        'OSMemory' {
            $data.memory_percent = Get-Measurement 'Native physical memory' {
                [math]::Round([EndpointSentinel.WindowsSession]::MemoryPercent(), 1)
            }
            $data.os = Get-Measurement 'Windows version registry' {
                $nt = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
                if ($nt.ProductName -match '^Windows 10\b' -and [int]$nt.CurrentBuildNumber -ge 22000) {
                    return ($nt.ProductName -replace '^Windows 10', 'Windows 11')
                }
                return $nt.ProductName
            }
        }
        'Uptime' { $data.uptime_seconds = [long][math]::Floor([EndpointSentinel.WindowsSession]::GetTickCount64() / 1000) }
        'Disk' {
            $data.disk_details = @(foreach ($disk in [IO.DriveInfo]::GetDrives()) {
                if ($disk.DriveType -ne 'Fixed') { continue }
                Get-Measurement 'Fixed disk capacity' {
                    if (-not $disk.IsReady -or $disk.TotalSize -le 0) { return }
                    $total = $disk.TotalSize
                    $free = $disk.TotalFreeSpace
                    $used = [math]::Round(100 * (1 - $free / $total), 1)
                    $drive = $disk.Name.TrimEnd('\')
                    if ($drive -eq $env:SystemDrive) { $data.disk_percent = $used }
                    @{
                        drive = $drive; label = Get-Measurement 'Volume label' { $disk.VolumeLabel }
                        total_gb = [math]::Round($total / 1GB, 2)
                        used_gb = [math]::Round(($total - $free) / 1GB, 2)
                        free_gb = [math]::Round($free / 1GB, 2)
                        percent = $used; used_percent = $used
                    }
                }
            })
        }
        'Sessions' {
            $sessions = Get-Measurement 'Windows sessions' {
                Initialize-WindowsInterop
                ,@([EndpointSentinel.WindowsSession]::Read() | ForEach-Object {
                    @{ id = $_.Id; username = $_.User; state = $_.State; type = $_.Protocol }
                })
            }
            if ($null -ne $sessions) {
                $data.username = ''
                $data.user_sessions = @($sessions)
                $primary = $sessions | Where-Object state -eq 'active' |
                    Sort-Object @{ Expression = { $_.type -ne 'console' } }, id | Select-Object -First 1
                if ($primary) { $data.username = $primary.username.Substring(0, [math]::Min(100, $primary.username.Length)) }
            }
        }
        'Platform' {
            $platform = Get-Measurement 'Windows device type' {
                Get-CimInstance Win32_ComputerSystem -OperationTimeoutSec 3
            }
            if ($platform) {
                $virtual = ($platform.Model + ' ' + $platform.Manufacturer) -match 'Virtual Machine|VMware|VirtualBox|KVM|QEMU|Xen|Amazon EC2|Google Compute|HVM domU'
                $data.device_type = if ($virtual) { 'vm' } else { 'physical' }
                if ($virtual) { $data.wol_enabled = $false }
                else {
                    $registered = $Config.mac_address -replace '[:-]',''
                    $data.wol_enabled = Get-Measurement 'Wake on LAN' {
                        $adapter = Get-NetAdapter -Physical | Where-Object { ($_.MacAddress -replace '[:-]','') -eq $registered } |
                            Select-Object -First 1
                        if ($adapter) {
                            $power = Get-NetAdapterPowerManagement -Name $adapter.Name
                            if ($power.WakeOnMagicPacket -in @('Enabled','Disabled')) {
                                return $power.WakeOnMagicPacket -eq 'Enabled'
                            }
                        }
                        return $null
                    }
                }
            }
        }
        'Network' {
            $result = Get-NetworkMeasurement
            if ($result) { $data.network = $result; $data.ip_address = $result.address }
        }
        'Firewall' { return Get-SecurityMeasurement 'Firewall' }
        'Antivirus' { return Get-SecurityMeasurement 'Antivirus' }
        'Processes' { return Get-ProcessMeasurements }
    }
    return $data
}

$CollectorNames = @('CPU','OSMemory','Uptime','Disk','Sessions','Platform','Network','Firewall','Antivirus','Processes')

function Get-Telemetry {
    Initialize-WindowsInterop
    $result = @{}
    foreach ($name in $CollectorNames) {
        $sample = Get-Measurement $name { Invoke-TelemetryCollector $name }
        foreach ($key in $sample.Keys) {
            if ($null -ne $sample[$key]) { $result[$key] = $sample[$key] }
        }
    }
    return $result
}

function Get-SoftwareInventory {
    $items = [Collections.Generic.List[object]]::new()
    $hosts = @(@{ Hive = [Microsoft.Win32.RegistryHive]::LocalMachine; Key = ''; Scope = 'machine' })
    $users = [Microsoft.Win32.RegistryKey]::OpenBaseKey('Users', 'Registry64')
    try {
        foreach ($sid in $users.GetSubKeyNames() | Where-Object { $_ -match '^S-1-(5-21|12-1)-[\d-]+$' }) {
            $hosts += @{ Hive = [Microsoft.Win32.RegistryHive]::Users; Key = "$sid\"; Scope = 'user' }
        }
    } finally { $users.Dispose() }

    foreach ($hostInfo in $hosts) {
        foreach ($view in @('Registry64','Registry32')) {
            $root = [Microsoft.Win32.RegistryKey]::OpenBaseKey($hostInfo.Hive, $view)
            try {
                $key = $root.OpenSubKey($hostInfo.Key + 'Software\Microsoft\Windows\CurrentVersion\Uninstall')
                if (-not $key) { continue }
                try {
                    foreach ($child in $key.GetSubKeyNames()) {
                        $entry = $key.OpenSubKey($child)
                        if (-not $entry) { continue }
                        try {
                            $name = [string]$entry.GetValue('DisplayName')
                            if ($name -and $entry.GetValue('SystemComponent') -ne 1) {
                                $items.Add([pscustomobject]@{
                                    name = $name; version = [string]$entry.GetValue('DisplayVersion')
                                    publisher = [string]$entry.GetValue('Publisher'); scope = $hostInfo.Scope
                                })
                            }
                        } finally { $entry.Dispose() }
                    }
                } finally { $key.Dispose() }
            } finally { $root.Dispose() }
        }
    }
    if (Get-Command Get-AppxPackage -ErrorAction SilentlyContinue) {
        $packages = @(Get-Measurement 'Packaged applications' { Get-AppxPackage -AllUsers -PackageTypeFilter Main })
        foreach ($app in $packages) {
            if ($app -and $app.Name) {
                $items.Add([pscustomobject]@{
                    name = $app.Name; version = [string]$app.Version; publisher = $app.Publisher; scope = 'package'
                })
            }
        }
    }
    ,@($items | Sort-Object -Property name,version,publisher,scope -Unique)
}

function Read-SampleWithDeadline([string]$Kind, [int]$Timeout) {
    $job = Start-Job -ScriptBlock {
        param($Path, $StateDir, $JobMode)
        & $Path -Mode $JobMode -DataDir $StateDir
    } -ArgumentList $ScriptPath,$DataDir,$Kind
    try {
        if ((Wait-Job -Job $job -Timeout $Timeout) -and $job.State -eq "Completed") {
            $sample = Receive-Job -Job $job
            if ($Kind -eq "InventorySample" -and $sample -is [hashtable]) { return ,@($sample.items) }
            if ($sample -is [hashtable]) { return $sample }
        }
        throw 'Telemetry collector did not return a sample'
    } finally {
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
    }
}

function Send-Heartbeat {
    $body = @{
        hostname = $env:COMPUTERNAME; mac_address = $Config.mac_address
        os = $script:ReportedOS; agent_version = $Version; collection_type = 'heartbeat'
        timestamp = [DateTime]::UtcNow.ToString('o')
    }
    Invoke-AgentApi -Path '/api/heartbeat/' -Body $body | Out-Null
    [IO.File]::WriteAllText((Join-Path $DataDir 'heartbeat.ok'), [DateTime]::UtcNow.ToString('o'))
    Write-AgentLog 'Presence heartbeat acknowledged'
}

function Send-Telemetry([hashtable]$Values) {
    $Values.hostname = $env:COMPUTERNAME
    $Values.mac_address = $Config.mac_address
    $Values.agent_version = $Version
    $Values.collection_type = 'telemetry'
    $Values.timestamp = [DateTime]::UtcNow.ToString('o')
    $response = Invoke-AgentApi -Path '/api/agent/health-monitoring/' -Body $Values
    if ($response.telemetry_accepted -ne $true) {
        Write-AgentLog 'Partial telemetry stored without a fresh core measurement'
        return
    }
    $ack = Join-Path $DataDir 'telemetry.ok'
    $temporary = "$ack.$PID.tmp"
    [IO.File]::WriteAllText($temporary, (ConvertTo-Json -Compress -InputObject @{
        version = $Version; time = [DateTime]::UtcNow.ToString('o')
    }))
    if ([IO.File]::Exists($ack)) { [IO.File]::Replace($temporary,$ack,[NullString]::Value) }
    else { [IO.File]::Move($temporary,$ack) }
    Write-AgentLog 'Core telemetry acknowledged'
    $trialPath = Join-Path $DataDir 'pending-package.json'
    if (Test-Path -LiteralPath $trialPath) {
        $trial = Get-Content -LiteralPath $trialPath -Raw | ConvertFrom-Json
        if ($trial.version -eq $Version) { Remove-Item -LiteralPath $trialPath -Force }
    }
    $confirm = Join-Path $DataDir 'confirm-enrollment'
    if ((Test-Path -LiteralPath $confirm) -and (Get-Content -LiteralPath $confirm -Raw).Trim() -eq $Version) {
        try {
            Invoke-AgentApi -Path '/api/agent/windows/confirm/' -Body @{} -Attempts 1 -Timeout 2 | Out-Null
            Remove-Item -LiteralPath $confirm -Force
        } catch { Write-AgentLog 'Enrollment confirmation will retry after the next accepted telemetry' }
    }
}

# One reusable runspace per collector. A timed-out invocation is cancelled
# asynchronously and cannot overlap its replacement.
function New-CollectorSlot {
    $space = [runspacefactory]::CreateRunspace()
    $space.Open()
    $pipeline = [powershell]::Create()
    $pipeline.Runspace = $space
    return @{ Pipeline = $pipeline; Space = $space; Next = 0; Async = $null; Stop = $null; Started = 0 }
}

function Update-CollectorSlots([hashtable]$Slots, [double]$At, [hashtable]$Pending, [int]$Deadline = 24) {
    foreach ($name in $Slots.Keys) {
        $slot = $Slots[$name]
        if ($slot.Async) {
            $elapsed = $At - $slot.Started
            if ($slot.Async.IsCompleted -and (-not $slot.Stop -or $slot.Stop.IsCompleted)) {
                try {
                    if ($slot.Stop) { $slot.Pipeline.EndStop($slot.Stop) }
                    $returned = @($slot.Pipeline.EndInvoke($slot.Async))
                    if (-not $slot.Stop) {
                        if ($returned.Count -ne 1 -or $returned[0].PSObject.BaseObject -isnot [hashtable]) {
                            throw 'Collector returned an invalid result'
                        }
                        $sample = $returned[0].PSObject.BaseObject
                        $measurements = 0
                        foreach ($key in $sample.Keys) {
                            if ($null -ne $sample[$key]) { $Pending[$key] = $sample[$key]; $measurements++ }
                        }
                        Write-AgentLog "Collector $name completed in $([math]::Round($elapsed,2))s ($measurements values)"
                    }
                } catch {
                    if (-not $slot.Stop) { Write-AgentLog "Collector $name failed after $([math]::Round($elapsed,2))s ($(Format-CollectorError $_))" }
                } finally {
                    $slot.Async = $null; $slot.Stop = $null
                    $slot.Pipeline.Commands.Clear()
                    $slot.Pipeline.Streams.ClearStreams()
                }
            } elseif (-not $slot.Stop -and $elapsed -ge $Deadline) {
                Write-AgentLog "Collector $name timed out after $([math]::Round($elapsed,2))s; cancellation requested"
                $slot.Stop = $slot.Pipeline.BeginStop($null,$null)
            } elseif ($elapsed -ge 120) {
                Write-AgentLog "Collector $name did not stop after $([math]::Round($elapsed,2))s; restarting the monitor process"
                return $false
            }
        }
        if (-not $slot.Async -and $At -ge $slot.Next) {
            $null = $slot.Pipeline.AddScript({
                param($Path, $StateDir, $Collector)
                if (-not $global:EndpointSentinelCollectorReady) {
                    . $Path -Mode Library -DataDir $StateDir
                    $global:Config = Read-Configuration
                    $global:Mode = "Collector-$Collector"
                    $global:EndpointSentinelCollectorReady = $true
                }
                Invoke-TelemetryCollector $Collector
            }.ToString(),$false).AddArgument($ScriptPath).AddArgument($DataDir).AddArgument($name)
            $slot.Started = $At
            $slot.Next = $At + 30
            $slot.Async = $slot.Pipeline.BeginInvoke()
        }
    }
    return $true
}

function Start-TelemetryMonitor {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $script:ReportedOS = 'Windows'
    $slots = @{}
    $pending = @{}
    $nextHeartbeat = 0
    $failed = 0
    while ($true) {
        $at = $clock.Elapsed.TotalSeconds
        if ($at -ge $nextHeartbeat) {
            $nextHeartbeat += 30
            if ($nextHeartbeat -le $at) { $nextHeartbeat = $at + 30 }
            try { Send-Heartbeat; $failed = 0 }
            catch {
                Write-AgentLog "Presence heartbeat failed ($(Format-CollectorError $_))"
                $failed++
                if ($failed -ge 3) { [Environment]::Exit(2) }
            }
        }
        if (-not $slots.Count) {
            # The interop assembly is shared by all in-process runspaces.
            Initialize-WindowsInterop
            foreach ($name in $CollectorNames) { $slots[$name] = New-CollectorSlot }
        }
        if (-not (Update-CollectorSlots $slots $clock.Elapsed.TotalSeconds $pending)) {
            [Environment]::Exit(2)
        }
        if ($pending.os) { $script:ReportedOS = $pending.os }
        # Leave time for both bounded HTTP attempts before starting a send.
        if ($pending.Count -and $nextHeartbeat - $clock.Elapsed.TotalSeconds -ge 16) {
            $sample = $pending
            $pending = @{}
            try { Send-Telemetry $sample }
            catch { Write-AgentLog "Telemetry submission failed ($(Format-CollectorError $_))" }
        }
        $active = (Get-Content -LiteralPath (Join-Path $DataDir 'active-version.txt') -Raw).Trim()
        if ($active -ne $Version) { [Environment]::Exit(10) }
        $trialPath = Join-Path $DataDir 'pending-package.json'
        if (Test-Path -LiteralPath $trialPath) {
            $trial = Get-Content -LiteralPath $trialPath -Raw | ConvertFrom-Json
            if ($trial.version -eq $Version -and $trial.deadline -le [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) {
                Write-AgentLog 'Update trial expired without accepted telemetry'
                [Environment]::Exit(2)
            }
        }
        Start-Sleep -Milliseconds 400
    }
}

function Send-Inventory {
    if ($null -eq $script:PendingInventory) { $script:PendingInventory = Read-SampleWithDeadline InventorySample 180 }
    $items = $script:PendingInventory
    Invoke-AgentApi -Path '/api/agent/health-monitoring/' -Body @{
        hostname = $env:COMPUTERNAME; mac_address = $Config.mac_address
        collection_type = 'inventory'; timestamp = [DateTime]::UtcNow.ToString('o')
        installed_apps = @($items)
    } | Out-Null
    $script:PendingInventory = $null
    Write-AgentLog "Software inventory accepted ($($items.Count) entries)"
}

function Set-ActivePackage([string]$Name) {
    Set-VerifiedVersion (Join-Path $DataDir 'active-version.txt') $Name
}

function Save-WindowsPackage([object]$Package, [object]$Settings, [string]$PackageRoot, [switch]$VersionScoped) {
    $targetVersion = [string]$Package.version
    if ($targetVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid manifest version' }
    if ([string]$Package.signer_thumbprint -ne [string]$Settings.publisher_thumbprint) {
        throw 'The manifest publisher does not match the independently provisioned pin'
    }
    $target = Join-Path $PackageRoot $targetVersion
    $stage = Join-Path $PackageRoot ('.stage-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stage)
    try {
        foreach ($name in @('windows-agent.ps1','windows-audit.ps1','windows-version.txt','windows-integrity.ps1')) {
            $entry = $Package.files.PSObject.Properties[$name].Value
            $expectedPath = if ($VersionScoped) { "/api/agent/windows/releases/$targetVersion/$name" }
                else { "/api/agent/windows/package/$name" }
            if ($entry.path -cne $expectedPath -or $entry.sha256 -notmatch '^[0-9a-f]{64}$') {
                throw 'Invalid package file in manifest'
            }
            $file = Join-Path $stage $name
            $download = @{
                Uri = $Settings.base_url.TrimEnd('/') + $entry.path; OutFile = $file
                Headers = @{ Authorization = "Bearer $($Settings.device_token)"; 'X-Endpoint-MAC' = $Settings.mac_address }
                TimeoutSec = 25; MaximumRedirection = 0; UseBasicParsing = $true
            }
            Invoke-WebRequest @download
            if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $entry.sha256) {
                throw "Package hash mismatch: $name"
            }
            if ($name.EndsWith('.ps1')) {
                Assert-Publisher $file ([string]$Settings.publisher_thumbprint)
                Unblock-File -LiteralPath $file
                $tokens = $null; $parseErrors = $null
                [void][Management.Automation.Language.Parser]::ParseFile($file,[ref]$tokens,[ref]$parseErrors)
                if ($parseErrors.Count) { throw "Package script has parse errors: $name" }
            }
        }
        if ((Get-Content -LiteralPath (Join-Path $stage 'windows-version.txt') -Raw).Trim() -ne $targetVersion) {
            throw 'Package version mismatch'
        }
        $receiptPath = Join-Path $stage 'package-receipt.json'
        [IO.File]::WriteAllText($receiptPath, (ConvertTo-Json -InputObject $Package -Depth 10))
        Assert-RetainedPackage $stage $targetVersion ([string]$Settings.publisher_thumbprint)
        if ([IO.Directory]::Exists($target)) {
            Assert-RetainedPackage $target $targetVersion ([string]$Settings.publisher_thumbprint)
            foreach ($file in Get-ChildItem -LiteralPath $stage -File | Where-Object Name -ne 'package-receipt.json') {
                $existing = Join-Path $target $file.Name
                if (-not (Test-Path -LiteralPath $existing) -or
                    (Get-FileHash -LiteralPath $existing).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
                    throw 'A different package already uses this version'
                }
            }
        } else { [IO.Directory]::Move($stage, $target) }
        return $targetVersion
    } finally {
        $resolved = [IO.Path]::GetFullPath($stage)
        $parent = [IO.Path]::GetFullPath($PackageRoot).TrimEnd('\') + '\'
        if ($resolved.StartsWith($parent,[StringComparison]::OrdinalIgnoreCase) -and
            (Test-Path -LiteralPath $resolved)) {
            foreach ($name in @('windows-agent.ps1','windows-audit.ps1','windows-version.txt','windows-integrity.ps1','package-receipt.json')) {
                $stagedFile = Join-Path $resolved $name
                if (Test-Path -LiteralPath $stagedFile) { Remove-Item -LiteralPath $stagedFile -Force }
            }
            Remove-Item -LiteralPath $resolved -Force
        }
    }
}

function Test-AutomaticReleaseOffer($Offer) {
    $manifestBytes = [Convert]::FromBase64String([string]$Offer.envelope.manifest)
    $certificateBytes = [Convert]::FromBase64String([string]$Offer.envelope.certificate)
    $signature = [Convert]::FromBase64String([string]$Offer.envelope.signature)
    $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new($certificateBytes)
    try {
        if (-not $Config.publisher_thumbprint -or $certificate.Thumbprint -ne $Config.publisher_thumbprint) {
            throw 'Release certificate differs from the configured publisher pin'
        }
        $publicKey = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($certificate)
        try {
            if (-not $publicKey -or -not $publicKey.VerifyData($manifestBytes, $signature,
                [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
                throw 'Invalid release manifest signature'
            }
        } finally { if ($publicKey) { $publicKey.Dispose() } }
    } finally { $certificate.Dispose() }

    $signed = [Text.Encoding]::UTF8.GetString($manifestBytes) | ConvertFrom-Json
    $package = $Offer.package
    if ($signed.kind -cne 'EndpointSentinel.WindowsRelease.v1' -or
        $signed.signer_thumbprint -ne $Config.publisher_thumbprint -or $signed.version -ne $package.version -or
        [string]$signed.version -notmatch '^\d+\.\d+\.\d+$') {
        throw 'Release manifest identity mismatch'
    }
    if (($Offer.operation -eq 'update' -and [version]$signed.version -le [version]$Version) -or
        ($Offer.operation -eq 'rollback' -and [version]$signed.version -ge [version]$Version) -or
        $Offer.operation -notin @('update','rollback')) {
        throw 'Release version does not match the requested operation'
    }
    foreach ($name in @('windows-agent.ps1','windows-audit.ps1','windows-version.txt','windows-integrity.ps1')) {
        $entry = $package.files.PSObject.Properties[$name].Value
        if ($entry.sha256 -cne $signed.sha256.PSObject.Properties[$name].Value -or
            $entry.path -cne "/api/agent/windows/releases/$($signed.version)/$name") {
            throw 'Release package differs from the signed manifest'
        }
    }
}

function Test-CurrentPackage {
    return (Get-Content -LiteralPath (Join-Path $DataDir 'active-version.txt') -Raw).Trim() -eq $Version
}

function Enter-VersionActivity($Gate, [int]$Milliseconds) {
    try { return $Gate.WaitOne($Milliseconds) }
    catch [Threading.AbandonedMutexException] { return $true }
}

function Invoke-VersionActivity([string]$Role, [scriptblock]$Work) {
    $gate = [Threading.Mutex]::new($false, "Global\EndpointSentinel-VersionActivity-$Role")
    $owned = $false
    try {
        $owned = Enter-VersionActivity $gate 30000
        if (-not $owned) { throw 'Waiting for agent version activation' }
        if (-not (Test-CurrentPackage)) { exit 10 }
        & $Work
    } finally {
        if ($owned) { $gate.ReleaseMutex() }
        $gate.Dispose()
    }
}

function Write-UpdateTrial([string]$Target) {
    $trialFile = Join-Path $DataDir 'pending-package.json'
    $trial = @{ version = $Target; previous = $Version
        deadline = [DateTimeOffset]::UtcNow.AddMinutes(4).ToUnixTimeSeconds() }
    $temporary = "$trialFile.$PID.tmp"
    [IO.File]::WriteAllText($temporary, (ConvertTo-Json -InputObject $trial -Compress))
    if ([IO.File]::Exists($trialFile)) { [IO.File]::Replace($temporary,$trialFile,[NullString]::Value) }
    else { [IO.File]::Move($temporary,$trialFile) }
}

function Invoke-AutomaticUpdate {
    $updatePath = '/api/agent/windows/updates/'
    $response = Invoke-AgentApi -Path $updatePath -Body @{ action = 'check' } -Attempts 1
    $script:UpdateInterval = [math]::Max(60, [math]::Min(3600, [int]$response.interval_seconds))
    $script:UpdateJitter = [math]::Max(0, [math]::Min(300, [int]$response.jitter_seconds))
    $offer = $response.offer
    if (-not $offer) { return }

    $report = @{ assignment = [long]$offer.assignment; attempt = [int]$offer.attempt }
    $audit = [Threading.Mutex]::new($false, 'Global\EndpointSentinel-VersionActivity-Audit')
    $inventory = [Threading.Mutex]::new($false, 'Global\EndpointSentinel-VersionActivity-Inventory')
    $ownsAudit = $false
    $ownsInventory = $false
    $failureReason = 'manifest_verification_failed'
    try {
        Test-AutomaticReleaseOffer $offer
        $failureReason = 'package_staging_failed'
        # Let long-running work proceed throughout the download.
        $root = Split-Path -Parent $PSScriptRoot
        $installed = Save-WindowsPackage $offer.package $Config $root -VersionScoped
        Assert-RetainedPackage $PSScriptRoot $Version ([string]$Config.publisher_thumbprint)
        $ownsAudit = Enter-VersionActivity $audit 0
        if (-not $ownsAudit) { return }
        $ownsInventory = Enter-VersionActivity $inventory 0
        if (-not $ownsInventory -or -not (Test-CurrentPackage)) { return }
        $failureReason = 'activation_failed'
        $report.action = 'begin'
        Invoke-AgentApi -Path $updatePath -Body $report -Attempts 1 | Out-Null
        Write-UpdateTrial $installed
        Set-ActivePackage $installed
        Write-AgentLog "Activated update trial for $installed"
    } catch {
        Write-AgentLog "Automatic update failed ($(Format-CollectorError $_))"
        $isPolicyRejection = $_.Exception.Response -and [int]$_.Exception.Response.StatusCode -in @(401,404,409)
        if (-not $isPolicyRejection -and (Test-CurrentPackage)) {
            $report.action = 'failed'
            $report.reason = $failureReason
            Invoke-AgentApi -Path $updatePath -Body $report -Attempts 1 | Out-Null
        }
    } finally {
        if ($ownsInventory) { $inventory.ReleaseMutex() }
        if ($ownsAudit) { $audit.ReleaseMutex() }
        $inventory.Dispose()
        $audit.Dispose()
    }
}

function Invoke-Management {
    $hostname = [uri]::EscapeDataString($env:COMPUTERNAME)
    $response = Invoke-AgentApi -Path "/api/agent/commands/$hostname/"
    if ($response.ready -eq $false) { Write-AgentLog 'Management awaiting the first acknowledged heartbeat'; return }
    $commands = $response.commands
    foreach ($command in $commands) {
        $id = [long]$command.id
        $journal = Join-Path $DataDir "command-$id.json"
        if (Test-Path -LiteralPath $journal) {
            $prior = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
            Invoke-AgentApi -Path "/api/agent/commands/$id/result/" -Body @{
                status = $prior.status; message = $prior.message
            } | Out-Null
            Remove-Item -LiteralPath $journal -Force
            continue
        }
        $result = @{ status = 'success'; message = 'Command completed' }
        try {
            switch ($command.command) {
                'update_scripts' {
                    $script:NextUpdateCheck = 0
                    $result.message = 'Requested an immediate signed release check'
                }
                { $_ -in @('shutdown','restart') } {
                    $dispatch = @{ status = 'failed'; message = 'Dispatch was interrupted; verify the device state' }
                    [IO.File]::WriteAllText($journal, (ConvertTo-Json -InputObject $dispatch -Compress))
                    $flag = if ($_ -eq 'restart') { '/r' } else { '/s' }
                    & (Join-Path $env:SystemRoot 'System32\shutdown.exe') $flag /t 30 /d p:4:1
                    if ($LASTEXITCODE -ne 0) { throw 'Windows rejected the power action' }
                    $result.message = "Windows scheduled $($command.command)"
                }
                default { throw 'Unsupported management command' }
            }
        } catch {
            $result.status = 'failed'
            $result.message = "Command failed ($($_.Exception.GetType().Name))"
            Write-AgentLog "Management command $id failed ($($_.Exception.GetType().Name))"
        }
        $temporary = "$journal.$PID.tmp"
        [IO.File]::WriteAllText($temporary, (ConvertTo-Json -InputObject $result -Compress))
        if ([IO.File]::Exists($journal)) { [IO.File]::Replace($temporary,$journal,[NullString]::Value) }
        else { [IO.File]::Move($temporary,$journal) }
        Invoke-AgentApi -Path "/api/agent/commands/$id/result/" -Body $result | Out-Null
        Remove-Item -LiteralPath $journal -Force
    }
}

function Invoke-DailyAudit {
    $pending = Join-Path $DataDir 'pending-audit.txt'
    $buffer = Join-Path $DataDir 'pending-audit.html'
    if (Test-Path -LiteralPath $pending) {
        $auditId = (Get-Content -LiteralPath $pending -Raw).Trim()
        if ($auditId -notmatch '^[0-9a-f]{32}$') { throw 'Invalid pending audit ID' }
    } else {
        $env:ENDPOINT_MANAGED_AUDIT = '1'
        $env:REPORT_DIR = $Config.report_dir
        $audit = Join-Path $PSScriptRoot 'windows-audit.ps1'
        & (Join-Path $PSHOME 'powershell.exe') -NoLogo -NoProfile -NonInteractive -File $audit *> $null
        if ($LASTEXITCODE -ne 0) { throw "Audit child exit code $LASTEXITCODE" }
        $report = Join-Path $Config.report_dir "$env:COMPUTERNAME.html"
        Copy-Item -LiteralPath $report -Destination $buffer -Force
        $auditId = [guid]::NewGuid().ToString('N')
        $temporary = "$pending.$PID.tmp"
        [IO.File]::WriteAllText($temporary, $auditId)
        [IO.File]::Move($temporary, $pending)
    }
    $file = Get-Item -LiteralPath $buffer
    $upload = Invoke-AgentApi -Path '/api/agent/windows/audit-upload/' -Body @{ size = $file.Length; audit_id = $auditId }
    $uri = [uri]$upload.url
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -ne 'https' -or $uri.UserInfo) { throw 'Invalid audit upload URL' }
    $headers = @{}
    foreach ($header in $upload.headers.PSObject.Properties) { $headers[$header.Name] = [string]$header.Value }
    $request = @{
        Uri = $uri; Method = 'PUT'; Headers = $headers; ContentType = 'text/html'; InFile = $file.FullName
        TimeoutSec = 90; MaximumRedirection = 0; UseBasicParsing = $true
    }
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try { Invoke-WebRequest @request | Out-Null; break }
        catch {
            $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            if ($attempt -eq 2 -or ($status -ge 400 -and $status -lt 500 -and $status -notin @(408,429))) { throw }
            Write-AgentLog "Audit upload will retry (HTTP $status)"
            Start-Sleep -Seconds 2
        }
    }
    Remove-Item -LiteralPath $pending -Force
    Remove-Item -LiteralPath $buffer -Force
    Write-AgentLog 'Daily audit uploaded successfully'
}


if ($Mode -eq 'Library') { return }
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $Config = Read-Configuration
    if ($Mode -eq 'Sample') { Get-Telemetry; return }
    if ($Mode -eq 'InventorySample') { @{ items = (Get-SoftwareInventory) }; return }

    $mutex = [Threading.Mutex]::new($false, "Global\EndpointSentinel-$Mode")
    try {
        $owned = $false
        try { $owned = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $owned = $true }
        if (-not $owned) { Write-AgentLog 'Existing task instance is running'; return }
        Write-AgentLog "Started agent version $Version"
        if ($Mode -eq 'Audit') { Invoke-VersionActivity Audit { Invoke-DailyAudit }; return }
        if ($Mode -eq 'Monitor') { Start-TelemetryMonitor; return }
        $interval = if ($Mode -eq 'Inventory') { 21600 } else { 30 }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $script:UpdateInterval = 300
        $script:UpdateJitter = 60
        $script:NextUpdateCheck = Get-Random -Minimum 0 -Maximum 61
        $consecutiveFailures = 0
        do {
            $next = $clock.Elapsed.TotalSeconds + $interval
            try {
                switch ($Mode) {
                    'Inventory' { Invoke-VersionActivity Inventory { Send-Inventory } }
                    'Management' {
                        if ($clock.Elapsed.TotalSeconds -ge $script:NextUpdateCheck) {
                            $script:NextUpdateCheck = $clock.Elapsed.TotalSeconds + $script:UpdateInterval
                            try { Invoke-AutomaticUpdate }
                            catch { Write-AgentLog "Update check failed ($(Format-CollectorError $_))" }
                            $script:NextUpdateCheck = $clock.Elapsed.TotalSeconds + $script:UpdateInterval +
                                (Get-Random -Minimum 0 -Maximum ($script:UpdateJitter + 1))
                            if (-not (Test-CurrentPackage)) { exit 10 }
                        }
                        Invoke-Management
                    }
                }
                $consecutiveFailures = 0
            } catch {
                Write-AgentLog "Cycle failed ($($_.Exception.GetType().Name))"
                $consecutiveFailures++
                if ($Mode -eq 'Inventory') { $next = [math]::Min($next,$clock.Elapsed.TotalSeconds + 60) }
            }
            do {
                $active = (Get-Content -LiteralPath (Join-Path $DataDir 'active-version.txt') -Raw).Trim()
                if ($active -ne $Version) { exit 10 }
                $remaining = $next - $clock.Elapsed.TotalSeconds
                if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int][math]::Min(5000,$remaining * 1000)) }
            } while ($remaining -gt 0)
        } while ($true)
    } finally {
        if ($owned) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
} catch {
    Write-AgentLog "Task terminated ($($_.Exception.GetType().Name))"
    exit 1
}
