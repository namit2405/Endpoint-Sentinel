#Requires -Version 5.1
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [ValidateSet('Install','Start','Stop','Uninstall','Rollback')]
    [string]$Action = 'Install',
    [string]$ApiBase = 'https://47.21.197.149',
    [string]$RegisteredMac,
    [string]$ReportPath,
    [ValidatePattern('\A(?:[01][0-9]|2[0-3]):[0-5][0-9]\z')][string]$AuditHour = '08:00',
    [string]$RollbackVersion,
    [AllowEmptyString()][ValidatePattern('\A(?:[A-Fa-f0-9]{40})?\z')][string]$PublisherThumbprint = '',
    [switch]$ResetEnrollment
)

$ErrorActionPreference = 'Stop'
$State = Join-Path $env:ProgramData 'EndpointAgent'
$InstallDir = Join-Path $env:ProgramFiles 'EndpointAgent'
$Packages = Join-Path $InstallDir 'Versions'
$Launcher = Join-Path $InstallDir 'windows-launch.ps1'
$Integrity = Join-Path $InstallDir 'windows-integrity.ps1'
$ConfigFile = Join-Path $State 'agent.json'
$PendingEnrollment = Join-Path $State 'pending-enrollment.json'
$ActiveFile = Join-Path $State 'active-version.txt'
$LegacyConfig = Join-Path $State 'endpoint-heartbeat.env'
$Roles = [ordered]@{
    EndpointSentinelMonitor = 'Monitor'
    EndpointSentinelInventory = 'Inventory'
    EndpointSentinelManagement = 'Management'
    EndpointSentinelAudit = 'Audit'
}
$LegacyNames = @('EndpointHeartbeat','EndpointHealthMonitor','EndpointDailyAudit')
$PowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Get-AgentTasks {
    foreach ($name in @($Roles.Keys) + $LegacyNames) {
        Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
    }
    Get-ScheduledTask -TaskName 'Heartbeat' -TaskPath '\EndpointAgent\' -ErrorAction SilentlyContinue
}

function Stop-AgentTasks([object[]]$Items) {
    foreach ($task in $Items) {
        Disable-ScheduledTask -InputObject $task | Out-Null
        Stop-ScheduledTask -InputObject $task
    }
}

function Start-AgentTasks {
    foreach ($name in $Roles.Keys) {
        Enable-ScheduledTask -TaskName $name -TaskPath '\' | Out-Null
        if ($Roles[$name] -ne 'Audit') { Start-ScheduledTask -TaskName $name -TaskPath '\' }
    }
}

function Assert-NoLink([string]$Path) {
    if ((Test-Path -LiteralPath $Path) -and
        ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected reparse point: $Path"
    }
}

function Protect-AgentDirectory([string]$Path) {
    Assert-NoLink $Path
    [void][IO.Directory]::CreateDirectory($Path)
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true,$false)
    $administrators = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $acl.SetOwner($administrators)
    foreach ($sid in @($administrators,[Security.Principal.SecurityIdentifier]::new('S-1-5-18'))) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            $sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'
        )
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
}

function Write-AtomicFile([string]$Path,[string]$Content) {
    Assert-NoLink $Path
    $temporary = "$Path.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($temporary,$Content,[Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary,$Path,[NullString]::Value) }
    else { [IO.File]::Move($temporary,$Path) }
}

function Read-Secret([string]$Prompt) {
    $secret = Read-Host $Prompt -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
    try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer); $secret.Dispose() }
}

function Assert-BootstrapPublisher([string]$Path, [string]$Thumbprint) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $Thumbprint) {
        throw 'Bootstrap publisher signature validation failed'
    }
}

function Resolve-PublisherThumbprint([string]$Requested, [object]$Saved, [uri]$Origin) {
    if ($null -ne $Saved -and ($Saved -isnot [string] -or $Saved -notmatch '\A(?:[A-Fa-f0-9]{40})?\z')) {
        throw 'Invalid saved publisher certificate pin'
    }
    if ($Saved -and $Requested -and $Requested -ne $Saved) {
        throw 'A publisher pin change requires separate endpoint provisioning'
    }
    $pin = if ($Requested) { $Requested } else { [string]$Saved }
    if (-not $pin -and $Origin -and $Origin.IsAbsoluteUri -and $Origin.IdnHost -eq '47.21.197.149') {
        throw 'The production endpoint requires an independently provisioned publisher pin'
    }
    return $pin.ToUpperInvariant()
}

function Register-AgentTasks {
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    foreach ($name in $Roles.Keys) {
        $role = $Roles[$name]
        $arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "{0}" -Mode {1}' -f $Launcher,$role
        $taskAction = New-ScheduledTaskAction -Execute $PowerShell -Argument $arguments -WorkingDirectory $InstallDir
        $settingsArgs = @{
            AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true; StartWhenAvailable = $true
            MultipleInstances = 'IgnoreNew'; RestartCount = 3; RestartInterval = (New-TimeSpan -Minutes 1)
            ExecutionTimeLimit = [TimeSpan]::Zero
        }
        if ($role -eq 'Audit') {
            $timeOfDay = [TimeSpan]::ParseExact($AuditHour, 'hh\:mm', [Globalization.CultureInfo]::InvariantCulture)
            $trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.Add($timeOfDay))
            $settingsArgs.ExecutionTimeLimit = New-TimeSpan -Minutes 25
        } else {
            $watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
            $trigger = @((New-ScheduledTaskTrigger -AtStartup), $watchdog)
        }
        $settings = New-ScheduledTaskSettingsSet @settingsArgs
        $registration = @{
            TaskName = $name; TaskPath = '\'; Action = $taskAction; Principal = $principal
            Settings = $settings; Trigger = $trigger; Force = $true
        }
        Register-ScheduledTask @registration | Out-Null
    }
}

if (-not [Environment]::Is64BitProcess) { throw 'Run from 64-bit Windows PowerShell' }
$installLock = [Threading.Mutex]::new($false,'Global\EndpointSentinel-Installer')
$owned = $false
try {
    try { $owned = $installLock.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $owned = $true }
    if (-not $owned) { throw 'Another agent lifecycle operation is running' }

    if ($Action -in @('Stop','Uninstall')) {
        $items = @(Get-AgentTasks)
        Stop-AgentTasks $items
        if ($Action -eq 'Uninstall') {
            foreach ($task in $items) { Unregister-ScheduledTask -InputObject $task -Confirm:$false }
            foreach ($path in @($InstallDir,$Packages,$Launcher)) { Assert-NoLink $path }
            foreach ($file in @($Launcher,$Integrity)) {
                Assert-NoLink $file
                if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
            }
            if (Test-Path -LiteralPath $Packages) {
                $resolved = (Resolve-Path -LiteralPath $Packages).ProviderPath
                if ($resolved -ne [IO.Path]::GetFullPath((Join-Path $InstallDir 'Versions'))) {
                    throw 'Unexpected agent package path'
                }
                if (@(Get-ChildItem -LiteralPath $resolved -Force -Recurse -Attributes ReparsePoint).Count) {
                    throw 'Agent package contains a reparse point'
                }
                Remove-Item -LiteralPath $resolved -Recurse -Force
            }
        }
        return
    }
    if ($Action -eq 'Start') { Start-AgentTasks; return }
    if ($Action -eq 'Rollback') {
        if ($RollbackVersion -notmatch '^\d+\.\d+\.\d+$' -or
            -not (Test-Path -LiteralPath (Join-Path $Packages "$RollbackVersion\windows-agent.ps1"))) {
            throw 'Supply a previously verified installed package version'
        }
        Assert-NoLink $Integrity
        . $Integrity
        $saved = Get-Content -LiteralPath $ConfigFile -Raw | ConvertFrom-Json
        $pin = Resolve-PublisherThumbprint $PublisherThumbprint $saved.publisher_thumbprint ([uri]$saved.base_url)
        Assert-RetainedPackage (Join-Path $Packages $RollbackVersion) $RollbackVersion $pin
        Stop-AgentTasks @(Get-AgentTasks | Where-Object { $_.TaskName -in @($Roles.Keys) })
        $pending = Join-Path $State 'pending-package.json'
        if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending -Force }
        Write-AtomicFile $ActiveFile $RollbackVersion
        Start-AgentTasks
        return
    }

    $origin = [uri]$ApiBase
    if (-not $origin.IsAbsoluteUri -or $origin.Scheme -ne 'https' -or $origin.UserInfo -or
        $origin.AbsolutePath -ne '/' -or $origin.Query -or $origin.Fragment) { throw 'Supply a verified HTTPS origin' }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

    foreach ($directory in @($State,$InstallDir,$Packages)) { Protect-AgentDirectory $directory }
    foreach ($path in @($ConfigFile,$PendingEnrollment,$ActiveFile,$Launcher,$LegacyConfig,$Integrity)) { Assert-NoLink $path }
    $previousVersion = if (Test-Path -LiteralPath $ActiveFile) { (Get-Content -LiteralPath $ActiveFile -Raw).Trim() }
    $priorState = if (Test-Path -LiteralPath $ConfigFile) { Get-Content -LiteralPath $ConfigFile -Raw }
    $saved = if ($priorState) { $priorState | ConvertFrom-Json }
    $pending = if (Test-Path -LiteralPath $PendingEnrollment) { Get-Content -LiteralPath $PendingEnrollment -Raw | ConvertFrom-Json }
    $legacy = (Test-Path -LiteralPath $LegacyConfig) -or @(Get-AgentTasks | Where-Object TaskName -In $LegacyNames).Count -gt 0
    if ($saved -and $saved.base_url.TrimEnd('/') -ne $ApiBase.TrimEnd('/')) { throw 'Existing enrollment uses a different origin' }

    if (-not $ReportPath -and $saved) { $ReportPath = $saved.report_dir }
    if (-not $ReportPath -and (Test-Path -LiteralPath $LegacyConfig)) {
        $line = Get-Content -LiteralPath $LegacyConfig | Where-Object { $_ -match '^REPORT_DIR=' } | Select-Object -First 1
        if ($line) { $ReportPath = ($line -split '=',2)[1].Trim().Trim('"') }
    }
    if (-not $ReportPath) { $ReportPath = Join-Path $State 'Reports\Windows' }

    $settings = @{
        base_url = $ApiBase.TrimEnd('/'); mac_address = ''; device_token = ''; report_dir = $ReportPath
        publisher_thumbprint = Resolve-PublisherThumbprint $PublisherThumbprint $saved.publisher_thumbprint $origin
    }
    if ($saved) {
        $settings.device_token = $saved.device_token
        $settings.mac_address = $saved.mac_address
        if ($ResetEnrollment -and $saved.enrolled) { $settings.device_token = '' }
    }
    $needsEnrollment = $ResetEnrollment -or -not ($saved -and $saved.mac_address -and $saved.enrolled)
    if ($needsEnrollment -and $pending) {
        if ($pending.base_url -ne $settings.base_url) { throw 'Pending enrollment uses a different origin' }
        if ($pending.mac_address -and $settings.mac_address -and
            ($pending.mac_address -replace '[:-]','') -ne ($settings.mac_address -replace '[:-]','')) {
            throw 'Pending enrollment belongs to another identity'
        }
        $settings.device_token = $pending.device_token
        if ($pending.mac_address) { $settings.mac_address = $pending.mac_address }
    }
    if ($RegisteredMac) {
        if ($RegisteredMac -notmatch '^(?:[0-9a-f]{2}[:-]?){5}[0-9a-f]{2}$') { throw 'Invalid registered MAC' }
        if ($settings.mac_address -and ($settings.mac_address -replace '[:-]','') -ne ($RegisteredMac -replace '[:-]','')) {
            throw 'Registered MAC must match existing enrollment'
        }
        $settings.mac_address = $RegisteredMac
    }
    if (-not $settings.device_token) {
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        $bytes = New-Object byte[] 32
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $settings.device_token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
    }

    if ($needsEnrollment) {
        if (-not $legacy -and -not $settings.mac_address) {
            $adapter = Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | Sort-Object ifIndex | Select-Object -First 1
            if (-not $adapter) { throw 'Supply the corporate adapter MAC using -RegisteredMac' }
            $settings.mac_address = $adapter.MacAddress
        }
        # A failed request leaves the in-service configuration available.
        Write-AtomicFile $PendingEnrollment (ConvertTo-Json -InputObject $settings -Compress)
        $bootstrap = $env:ENDPOINT_SENTINEL_ENROLLMENT_KEY
        if (-not $bootstrap) { $bootstrap = Read-Secret 'Enrollment key' }
        $license = $env:ENDPOINT_SENTINEL_LICENSE_KEY
        if (-not $license) { $license = Read-Secret 'License key' }
        try {
            $data = @{
                hostname = $env:COMPUTERNAME; mac_address = $settings.mac_address
                license_key = $license; device_token = $settings.device_token; existing_install = [bool]($legacy -or $ResetEnrollment)
            }
            $request = @{
                Uri = "$($settings.base_url)/api/agent/windows/enroll/"; Method = 'POST'
                Headers = @{Authorization = "Bearer $bootstrap"}; TimeoutSec = 20; MaximumRedirection = 0
                ContentType = 'application/json; charset=utf-8'
                Body = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $data -Compress))
            }
            $enrollment = Invoke-RestMethod @request
        } finally { $license = $null; $bootstrap = $null; $data = $null; $request = $null }
        if ($enrollment.status -ne 'ok' -or -not $enrollment.mac_address) { throw 'Enrollment was not acknowledged' }
        $settings.mac_address = $enrollment.mac_address
        Write-AtomicFile $PendingEnrollment (ConvertTo-Json -InputObject $settings -Compress)
    }
    $settings.enrolled = $true

    $headers = @{ Authorization = "Bearer $($settings.device_token)"; 'X-Endpoint-MAC' = $settings.mac_address; 'X-Agent-Version' = '2.1.0' }
    $manifestArgs = @{
        Uri = "$($settings.base_url)/api/agent/manifest/"; Headers = $headers; TimeoutSec = 20; MaximumRedirection = 0
    }
    $package = (Invoke-RestMethod @manifestArgs).windows_package
    if ([string]$package.signer_thumbprint -ne [string]$settings.publisher_thumbprint) {
        throw 'The manifest publisher does not match the independently provisioned pin'
    }
    $stage = Join-Path $Packages ('.bootstrap-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stage)
    try {
        foreach ($name in @('windows-agent.ps1','windows-version.txt','windows-integrity.ps1')) {
            $file = $package.files.PSObject.Properties[$name].Value
            if ($file.path -ne "/api/agent/windows/package/$name" -or $file.sha256 -notmatch '^[0-9a-f]{64}$') {
                throw 'Invalid bootstrap package manifest'
            }
            $download = @{
                Uri = $settings.base_url + $file.path; OutFile = (Join-Path $stage $name); Headers = $headers
                TimeoutSec = 25; MaximumRedirection = 0; UseBasicParsing = $true
            }
            Invoke-WebRequest @download
            if ((Get-FileHash -LiteralPath $download.OutFile -Algorithm SHA256).Hash -ne $file.sha256) {
                throw 'Bootstrap checksum mismatch'
            }
            if ($name.EndsWith('.ps1') -and $settings.publisher_thumbprint) {
                Assert-BootstrapPublisher $download.OutFile $settings.publisher_thumbprint
            }
        }
        Unblock-File -LiteralPath (Join-Path $stage 'windows-agent.ps1')
        Unblock-File -LiteralPath (Join-Path $stage 'windows-integrity.ps1')
        $version = & {
            . (Join-Path $stage 'windows-agent.ps1') -Mode Library -DataDir $State
            Save-WindowsPackage $package $settings $Packages
        }
    } finally {
        foreach ($name in @('windows-agent.ps1','windows-version.txt','windows-integrity.ps1')) {
            $file = Join-Path $stage $name
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
        }
        Remove-Item -LiteralPath $stage
    }
    if ($previousVersion -and [version]$version -lt [version]$previousVersion) {
        throw 'Use the explicit Rollback action for downgrades'
    }


    if (-not $PSBoundParameters.ContainsKey('AuditHour')) {
        $priorAudit = Get-AgentTasks | Where-Object {
            $_.TaskName -in @('EndpointSentinelAudit','EndpointDailyAudit')
        } | Select-Object -First 1
        if ($priorAudit) {
            $daily = $priorAudit.Triggers | Where-Object {
                $_.CimClass.CimClassName -eq 'MSFT_TaskDailyTrigger'
            } | Select-Object -First 1
            if ($daily -and $daily.StartBoundary) {
                $AuditHour = ([datetime]$daily.StartBoundary).ToString('HH:mm', [Globalization.CultureInfo]::InvariantCulture)
            }
        }
    }
    $previous = @(Get-AgentTasks | ForEach-Object {
        @{ Name = $_.TaskName; Path = $_.TaskPath
           Xml = Export-ScheduledTask -TaskName $_.TaskName -TaskPath $_.TaskPath }
    })
    $priorLauncher = if (Test-Path -LiteralPath $Launcher) { [IO.File]::ReadAllBytes($Launcher) }
    $priorIntegrity = if (Test-Path -LiteralPath $Integrity) { [IO.File]::ReadAllBytes($Integrity) }
    $changedAt = [datetime]::UtcNow
    try {
        Stop-AgentTasks @(Get-AgentTasks)
        Write-AtomicFile $ConfigFile (ConvertTo-Json -InputObject $settings -Compress)
    $helperTemp = "$Integrity.$PID.tmp"
    [IO.File]::Copy((Join-Path $Packages "$version\windows-integrity.ps1"), $helperTemp)
    if ([IO.File]::Exists($Integrity)) { [IO.File]::Replace($helperTemp,$Integrity,[NullString]::Value) }
    else { [IO.File]::Move($helperTemp,$Integrity) }
    Write-AtomicFile $Launcher @'
param([ValidateSet('Monitor','Inventory','Management','Audit')][string]$Mode)
$ErrorActionPreference = 'Stop'
try {
    $state = Join-Path $env:ProgramData 'EndpointAgent'
    $config = Get-Content -LiteralPath (Join-Path $state 'agent.json') -Raw | ConvertFrom-Json
    . (Join-Path $PSScriptRoot 'windows-integrity.ps1')
    $versions = Join-Path $PSScriptRoot 'Versions'
    if ($Mode -eq 'Monitor') { Restore-UnhealthyPackage $state $versions ([string]$config.publisher_thumbprint) }
    $version = (Get-Content -LiteralPath (Join-Path $state 'active-version.txt') -Raw).Trim()
    if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid active package version' }
    Assert-RetainedPackage (Join-Path $versions $version) $version ([string]$config.publisher_thumbprint)
    $script = Join-Path $PSScriptRoot "Versions\$version\windows-agent.ps1"
    $global:LASTEXITCODE = 0
    & $script -Mode $Mode
    exit $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine("Agent launcher failed ($($_.Exception.GetType().Name))")
    exit 1
}
'@

        Write-AtomicFile $ActiveFile $version
        Register-AgentTasks
        Start-AgentTasks
        $ack = Join-Path $State 'telemetry.ok'
        for ($attempt = 0; $attempt -lt 60; $attempt++) {
            $accepted = $null
            if ((Test-Path -LiteralPath $ack) -and (Get-Item -LiteralPath $ack).LastWriteTimeUtc -ge $changedAt) {
                $accepted = Get-Content -LiteralPath $ack -Raw | ConvertFrom-Json
            }
            if ($accepted.version -eq $version) {
                try {
                    Write-AtomicFile (Join-Path $State 'confirm-enrollment') $version
                    if ($needsEnrollment -and (Test-Path -LiteralPath $PendingEnrollment)) {
                        Remove-Item -LiteralPath $PendingEnrollment -Force
                    }
                } catch { Write-Warning 'Telemetry was acknowledged. Authentication cutover is pending an administrator retry.' }
                Write-Host "Endpoint Sentinel $version installed and core telemetry acknowledged."
                return
            }
            Start-Sleep -Seconds 2
        }
        throw 'No core telemetry acknowledgement arrived during the installation check'
    } catch {
        Stop-AgentTasks @(Get-AgentTasks)
        foreach ($name in $Roles.Keys) {
            if (Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue) {
                Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
            }
        }
        if ($previousVersion) { Write-AtomicFile $ActiveFile $previousVersion }
        elseif (Test-Path -LiteralPath $ActiveFile) { Remove-Item -LiteralPath $ActiveFile -Force }
        if ($priorState) { Write-AtomicFile $ConfigFile $priorState }
        elseif (Test-Path -LiteralPath $ConfigFile) { Remove-Item -LiteralPath $ConfigFile -Force }
        if ($priorLauncher) { [IO.File]::WriteAllBytes($Launcher, $priorLauncher) }
        elseif (Test-Path -LiteralPath $Launcher) { Remove-Item -LiteralPath $Launcher -Force }
        if ($priorIntegrity) { [IO.File]::WriteAllBytes($Integrity, $priorIntegrity) }
        elseif (Test-Path -LiteralPath $Integrity) { Remove-Item -LiteralPath $Integrity -Force }
        foreach ($task in $previous) {
            Register-ScheduledTask -TaskName $task.Name -TaskPath $task.Path -Xml $task.Xml -Force | Out-Null
        }
        throw
    }
} finally {
    if ($owned) { $installLock.ReleaseMutex() }
    $installLock.Dispose()
}
