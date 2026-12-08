# Windows PowerShell 5.1 local regression tests. All API and package traffic is mocked.
param([string]$ScratchRoot = [IO.Path]::GetTempPath())
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).ProviderPath
$agent = Join-Path $root 'Backend\Installer\Windows\package\windows-agent.ps1'
$scratch = Join-Path $ScratchRoot ('endpoint-agent-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($scratch)
$passed = 0

function Assert-True([bool]$Condition,[string]$Message) {
    if (-not $Condition) { throw $Message }
    $script:passed++
    Write-Output "PASS $Message"
}

try {
    . $agent -Mode Library -DataDir $scratch
    & (Join-Path $PSScriptRoot 'test_windows_installer.ps1') -ScratchRoot $ScratchRoot
    foreach ($name in @(
        'Backend\Installer\Windows\install_endpoint_agent.ps1',
        'Backend\Installer\Windows\windows_audit.ps1',
        'Backend\Installer\Windows\package\windows-agent.ps1',
        'Backend\dashboard\static\agents\heartbeat-agent-windows.ps1',
        'Backend\dashboard\static\agents\health-monitor-windows.ps1',
        'Backend\heartbeat\windows\heartbeat.ps1'
    )) {
        $tokens = $null; $parseErrors = $null
        [void][Management.Automation.Language.Parser]::ParseFile(
            (Join-Path $root $name), [ref]$tokens, [ref]$parseErrors
        )
        Assert-True ($parseErrors.Count -eq 0) "$name parses"
    }

    Initialize-WindowsInterop
    Assert-True ([bool]('EndpointSentinel.WindowsSession' -as [type])) 'WTS bindings compile'

    $installerPath = Join-Path $PSScriptRoot 'install_endpoint_agent.ps1'
    $installerTokens = $null; $installerErrors = $null
    $installerAst = [Management.Automation.Language.Parser]::ParseFile($installerPath,[ref]$installerTokens,[ref]$installerErrors)
    $publisher = $installerAst.Find({
        param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-BootstrapPublisher'
    },$true)
    . ([scriptblock]::Create($publisher.Extent.Text))
    function Get-AuthenticodeSignature {
        param($LiteralPath)
        [pscustomobject]@{ Status='Valid'; SignerCertificate=[pscustomobject]@{Thumbprint=('A'*40)} }
    }
    Assert-BootstrapPublisher (Join-Path $scratch 'fixture.ps1') ('A'*40)
    $rejectedPublisher = $false
    try { Assert-BootstrapPublisher (Join-Path $scratch 'fixture.ps1') ('B'*40) } catch { $rejectedPublisher = $true }
    Assert-True $rejectedPublisher 'Bootstrap accepts the pinned signer and rejects a different certificate'
    Assert-True ($installerAst.Extent.Text -match "UserId 'S-1-5-18' -LogonType ServiceAccount") 'Scheduled tasks use the SYSTEM principal'

    $Config = [pscustomobject]@{
        base_url = 'https://mock.invalid'; device_token = ('t' * 43); mac_address = '02:01:02:03:04:05'
    }
    $script:attempts = 0
    $script:ack = 'ok'
    function Invoke-RestMethod {
        param($Uri,$Headers,$Method,$TimeoutSec,$MaximumRedirection,$ErrorAction,$ContentType,$Body)
        $script:attempts++
        $script:wire = [Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
        if ($script:attempts -eq 1) { throw 'mock transient transport failure' }
        return @{status = $script:ack}
    }
    function Start-Sleep { param($Milliseconds) }
    $unicodeName = 'A "quoted" app ' + [char]0x03A9
    $null = Invoke-AgentApi -Path '/api/heartbeat/' -Body @{
        cpu_percent = 0; memory_percent = $null; user_sessions = @()
        installed_apps = @(@{name=$unicodeName})
    }
    Assert-True ($script:attempts -eq 2) 'Temporary submission failure retries within the configured limit'
    Assert-True ($script:wire.cpu_percent -eq 0 -and $null -eq $script:wire.memory_percent) 'JSON preserves real zero and unavailable telemetry'
    Assert-True ($script:wire.user_sessions.Count -eq 0 -and $script:wire.installed_apps.Count -eq 1 -and
        $script:wire.installed_apps[0].name -ceq $unicodeName) 'UTF-8 JSON preserves quotes, Unicode, and array shape'
    $script:ack = 'error'
    $rejected = $false
    try { Invoke-AgentApi -Path '/api/heartbeat/' -Body @{} | Out-Null } catch { $rejected = $true }
    Assert-True ($rejected -and $script:attempts -eq 4) 'Unacknowledged HTTP response is a failed submission'

    function Get-NetFirewallProfile {
        param($PolicyStore)
        [pscustomobject]@{ Name='Domain'; Enabled=$true }
    }
    function Get-CimInstance {
        param($Namespace,$ClassName,$OperationTimeoutSec)
        throw 'Security Center unavailable on mocked Server'
    }
    function Get-MpComputerStatus {
        [pscustomobject]@{ AntivirusEnabled=$true; RealTimeProtectionEnabled=$true }
    }
    $serverSecurity = Get-SecurityMeasurement
    Assert-True ($serverSecurity.firewall_active -eq $true -and $serverSecurity.antivirus_active -eq $true) 'Windows Server reports Firewall and Defender without Security Center'
    function Get-MpComputerStatus { throw 'No Defender provider' }
    Assert-True ($null -eq (Get-SecurityMeasurement).antivirus_active) 'Missing antivirus provider is unavailable'

    $Config.base_url = 'https://192.0.2.50'
    function Find-NetRoute {
        param($RemoteIPAddress)
        [pscustomobject]@{ CimClass = @{ CimClassName = 'MSFT_NetIPAddress' }; InterfaceIndex = 21; IPAddress = '192.0.2.10' }
    }
    function Get-NetAdapter {
        param($InterfaceIndex,[switch]$IncludeHidden)
        if ($PSBoundParameters.ContainsKey('InterfaceIndex') -and $InterfaceIndex -notin @(21,22)) { throw 'Wrong route interface index' }
        if ($InterfaceIndex -ne 22) {
            [pscustomobject]@{ Name='Corporate VPN'; MacAddress='02-01-02-03-04-99'; InterfaceGuid=[guid]::Empty
                Status='Up'; InterfaceIndex=21; HardwareInterface=$false }
        }
        if ($InterfaceIndex -ne 21) {
            [pscustomobject]@{ Name='Wi-Fi'; MacAddress='02-01-02-03-04-05'; InterfaceGuid=[guid]::Empty
                Status='Up'; InterfaceIndex=22; HardwareInterface=$true }
        }
    }
    function Get-NetIPAddress {
        [pscustomobject]@{ InterfaceIndex=1; IPAddress='127.0.0.1'; AddressState='Preferred' }
        [pscustomobject]@{ InterfaceIndex=21; IPAddress='192.0.2.10'; AddressState='Preferred' }
        [pscustomobject]@{ InterfaceIndex=22; IPAddress='192.0.2.20'; AddressState='Preferred' }
    }
    function Get-NetRoute { param($ErrorAction) }
    function Get-NetAdapterStatistics {
        param($Name)
        [pscustomobject]@{ SentBytes=0; ReceivedBytes=1024 }
    }
    $network = Get-NetworkMeasurement
    Assert-True ($network.address -eq '192.0.2.10' -and $network.local_mac -eq '02-01-02-03-04-99' -and
        $network.bytes_sent -eq 0 -and $network.interface -eq 'Corporate VPN' -and
        $Config.mac_address -eq '02:01:02:03:04:05') 'Remote VPN route keeps consistent identity and zero counters'
    foreach ($origin in @('https://127.0.0.1:8443','https://[::1]:8443')) {
        $Config.base_url = $origin
        $network = Get-NetworkMeasurement
        Assert-True ($network.selection -eq 'local_backend' -and $network.address -eq '192.0.2.20' -and
            $network.interface -eq 'Wi-Fi') "$origin reports the preferred usable device adapter, never loopback"
    }
    $Config.base_url = 'https://mock.invalid'

    $log = Join-Path $scratch 'Logs\Library.log'
    [IO.File]::WriteAllBytes($log, [byte[]]::new(2MB))
    Write-AgentLog 'test after rotation'
    Assert-True ((Get-Item -LiteralPath "$log.1").Length -eq 2MB -and
        (Get-Content -LiteralPath $log -Raw).Contains('test after rotation')) 'Logs rotate and retain the previous file'

    $unsafe = @{ base_url = 'http://mock.invalid'; device_token = ('t' * 43); mac_address = '02:01:02:03:04:05' }
    $configFile = Join-Path $scratch 'agent.json'
    [IO.File]::WriteAllText($configFile, (ConvertTo-Json -InputObject $unsafe))
    $rejected = $false
    try { $null = Read-Configuration } catch { $rejected = $true }
    Assert-True $rejected 'Agent rejects plaintext API origins'

    $fixtures = @{
        'windows-agent.ps1' = 'param()'
        'windows-integrity.ps1' = 'param()'
        'windows-audit.ps1' = 'param()'
        'windows-version.txt' = '3.1.0'
    }
    $manifest = [pscustomobject]@{ version = '3.1.0'; files = [pscustomobject]@{} }
    foreach ($name in $fixtures.Keys) {
        $file = Join-Path $scratch $name
        [IO.File]::WriteAllText($file,$fixtures[$name])
        Add-Member -InputObject $manifest.files -NotePropertyName $name -NotePropertyValue ([pscustomobject]@{
            path = "/api/agent/windows/package/$name"
            sha256 = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        })
    }
    $script:tamper = $true
    $script:interruptDownload = $false
    function Invoke-WebRequest {
        param($Uri,$OutFile,$Headers,$TimeoutSec,$MaximumRedirection,[switch]$UseBasicParsing)
        $name = ([uri]$Uri).Segments[-1]
        $body = if ($script:tamper -and $name -eq 'windows-audit.ps1') { 'altered' } else { $fixtures[$name] }
        [IO.File]::WriteAllText($OutFile,$body)
        if ($script:interruptDownload -and $name -eq 'windows-audit.ps1') { throw 'Fixture transport interrupted' }
    }
    $packages = Join-Path $scratch 'packages'
    $rejected = $false
    try { $null = Save-WindowsPackage $manifest $Config $packages } catch { $rejected = $true }
    Assert-True ($rejected -and -not (Test-Path -LiteralPath (Join-Path $packages '3.1.0'))) 'Tampered package never becomes an installed version'
    $script:tamper = $false
    $script:interruptDownload = $true
    $rejected = $false
    try { $null = Save-WindowsPackage $manifest $Config $packages } catch { $rejected = $true }
    Assert-True ($rejected -and @(Get-ChildItem -LiteralPath $packages -Force).Count -eq 0) 'Interrupted transport leaves no staged or active version'
    $script:interruptDownload = $false
    Assert-True ((Save-WindowsPackage $manifest $Config $packages) -eq '3.1.0') 'Verified package is installed as one version'
    Assert-True ((Save-WindowsPackage $manifest $Config $packages) -eq '3.1.0') 'Reinstalling identical package is idempotent'
    foreach ($name in $fixtures.Keys) { $manifest.files.$name.path = "/api/agent/windows/releases/3.1.0/$name" }
    Assert-True ((Save-WindowsPackage $manifest $Config $packages -VersionScoped) -eq '3.1.0') 'Version-specific downloads preserve package integrity'
    Set-ActivePackage '3.1.0'
    Set-ActivePackage '3.0.0'
    Assert-True ((Get-Content -LiteralPath (Join-Path $scratch 'active-version.txt') -Raw) -eq '3.0.0') 'Version pointer can be replaced atomically'

    $pending = Join-Path $scratch 'pending-package.json'
    [IO.File]::WriteAllText($pending, (ConvertTo-Json @{
        version = '3.0.0'; previous = '3.1.0'
        deadline = [DateTimeOffset]::UtcNow.AddSeconds(-1).ToUnixTimeSeconds()
    }))
    Restore-UnhealthyPackage $scratch $packages ''
    Assert-True ((Get-Content -LiteralPath (Join-Path $scratch 'active-version.txt') -Raw) -eq '3.1.0') 'Missed heartbeat restores the verified package'
    $bad = Join-Path $packages '3.1.0\windows-agent.ps1'
    [IO.File]::AppendAllText($bad, '# tampered')
    $rejected = $false
    try { Assert-RetainedPackage (Join-Path $packages '3.1.0') '3.1.0' '' }
    catch { $rejected = $true }
    Assert-True $rejected 'Rollback rejects tampering after the original download'

    $fixturePath = Join-Path $scratch 'collector-fixture.ps1'
    Set-Content -LiteralPath $fixturePath -Encoding ascii -Value @'
param($Mode,$DataDir)
function Read-Configuration { @{ base_url = 'https://127.0.0.1' } }
function Invoke-TelemetryCollector($Name) {
    switch ($Name) {
        'Fast' { return @{cpu_percent=0; user_sessions=@()} }
        'Slow' {
            Start-Sleep -Milliseconds 15500
            return @{disk_percent=45; user_sessions=@(
                @{id=1; username='console-fixture'; type='console'; state='active'},
                @{id=2; username='rdp-fixture'; type='rdp'; state='disconnected'}
            )}
        }
        'Failure' { throw 'fixture failure' }
        'Timeout' { Start-Sleep -Seconds 45; return @{memory_percent=90} }
    }
}
if ($Mode -eq 'Sample') { return @{cpu_percent=0; disk_percent=42} }
'@
    $savedPath = $ScriptPath
    $ScriptPath = $fixturePath
    $slots = @{}
    $pendingValues = @{}
    try {
        $serialized = Read-SampleWithDeadline Sample 6
        Assert-True ($serialized -is [hashtable] -and $serialized.cpu_percent -eq 0) 'PowerShell background serialization preserves the hashtable and zeros'
        foreach ($name in @('Fast','Slow','Failure','Timeout')) { $slots[$name] = New-CollectorSlot }
        $watch = [Diagnostics.Stopwatch]::StartNew()
        $sawFast = $false
        do {
            $null = Update-CollectorSlots $slots $watch.Elapsed.TotalSeconds $pendingValues -Deadline 20
            if ($pendingValues.ContainsKey('cpu_percent') -and -not $pendingValues.ContainsKey('disk_percent')) {
                $sawFast = $pendingValues.cpu_percent -eq 0 -and $pendingValues.user_sessions.Count -eq 0
            }
            Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds 100
        } while ($watch.Elapsed.TotalSeconds -lt 22)
        Assert-True $sawFast 'Fast collector publishes zero and an empty session list before slow collectors finish'
        Assert-True ($pendingValues.disk_percent -eq 45 -and $pendingValues.user_sessions.Count -eq 2) 'Collector exceeding 14 seconds completes and preserves console and RDP sessions'
        Assert-True (-not $pendingValues.ContainsKey('memory_percent') -and
            (Get-Content -LiteralPath $log -Raw) -match 'Collector Timeout timed out' -and
            (Get-Content -LiteralPath $log -Raw) -match 'Collector Failure failed') 'Slow and failed lanes are bounded and logged independently'
    } finally {
        foreach ($slot in $slots.Values) { $slot.Pipeline.Dispose(); $slot.Space.Dispose() }
        $ScriptPath = $savedPath
    }

    $auditID = 'a' * 32
    $pendingAudit = Join-Path $scratch 'pending-audit.txt'
    [IO.File]::WriteAllText($pendingAudit, $auditID)
    [IO.File]::WriteAllText((Join-Path $scratch 'pending-audit.html'), '<html>Synthetic audit</html>')
    $script:uploadIds = @()
    $script:putFails = $true
    function Invoke-AgentApi {
        param([string]$Path,[hashtable]$Body)
        if ($Path -ne '/api/agent/windows/audit-upload/') { throw 'Unexpected audit request' }
        $script:uploadIds += $Body.audit_id
        return @{ url = 'https://b2.mock.invalid/put'; headers = [pscustomobject]@{} }
    }
    function Invoke-WebRequest {
        param($Uri,$Method,$Headers,$ContentType,$InFile,$TimeoutSec,$MaximumRedirection,[switch]$UseBasicParsing)
        if ($script:putFails) { throw 'Mock upload failed' }
        if ($Method -ne 'PUT' -or -not (Get-Content -LiteralPath $InFile -Raw).Contains('Synthetic audit')) {
            throw 'Unexpected audit upload'
        }
    }
    $rejected = $false
    try { Invoke-DailyAudit } catch { $rejected = $true }
    Assert-True ($rejected -and (Test-Path -LiteralPath $pendingAudit)) 'Failed audit upload retains the same queued report'
    $script:putFails = $false
    Invoke-DailyAudit
    Assert-True ($script:uploadIds.Count -eq 2 -and $script:uploadIds[0] -eq $script:uploadIds[1] -and
        -not (Test-Path -LiteralPath $pendingAudit)) 'Successful audit retry reuses its immutable ID and clears the pending state'

    Write-Output "$passed Windows agent checks passed"
} finally {
    $resolved = [IO.Path]::GetFullPath($scratch)
    $allowed = [IO.Path]::GetFullPath($ScratchRoot).TrimEnd('\') + '\'
    if ($resolved.StartsWith($allowed,[StringComparison]::OrdinalIgnoreCase) -and
        (Split-Path -Leaf $resolved) -like 'endpoint-agent-test-*') {
        Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction SilentlyContinue
    }
}
