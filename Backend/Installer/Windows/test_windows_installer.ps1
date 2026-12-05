# Exercise the real installer parameter binder and control flow under Windows PowerShell.
param([string]$ScratchRoot = [IO.Path]::GetTempPath())
$ErrorActionPreference = 'Stop'
$root = Join-Path $ScratchRoot ('endpoint-installer-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($root)
$root = (Resolve-Path -LiteralPath $root).ProviderPath
$originalProgramData = $env:ProgramData
$originalProgramFiles = $env:ProgramFiles
$script:passed = 0

function Assert-True([bool]$Condition,[string]$Description) {
    if (-not $Condition) { throw $Description }
    $script:passed++
    Write-Output "PASS $Description"
}

function Expect-InstallerError([hashtable]$Arguments,[string]$Expected) {
    $failure = $null
    try { & $installer @Arguments | Out-Null } catch { $failure = $_ }
    if (-not $failure -or ($failure.Exception.Message -notlike "*$Expected*" -and
        $failure.FullyQualifiedErrorId -notlike "$Expected*")) {
        throw "Expected installer failure '$Expected', got '$($failure.Exception.Message)'. $($failure.ScriptStackTrace)"
    }
}

function Set-SavedEnrollment([string]$Origin,[object]$Pin) {
    $data = @{
        base_url = $Origin; mac_address = '02:00:00:00:00:01'
        device_token = ('t' * 43); report_dir = (Join-Path $root 'reports')
        enrolled = $true; publisher_thumbprint = $Pin
    }
    [IO.File]::WriteAllText($configFile, (ConvertTo-Json $data))
}

try {
    $env:ProgramData = Join-Path $root 'ProgramData'
    $env:ProgramFiles = Join-Path $root 'ProgramFiles'
    $state = Join-Path $env:ProgramData 'EndpointAgent'
    $install = Join-Path $env:ProgramFiles 'EndpointAgent'
    $packages = Join-Path $install 'Versions'
    [void][IO.Directory]::CreateDirectory($state)
    [void][IO.Directory]::CreateDirectory($packages)
    $configFile = Join-Path $state 'agent.json'
    $active = Join-Path $state 'active-version.txt'
    [IO.File]::WriteAllText($active, '2.1.1')

    # Only the elevation requirement and mutex name differ in the scratch copy.
    $source = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'install_endpoint_agent.ps1') -Raw
    $source = $source -replace '(?m)^#Requires -RunAsAdministrator\r?\n', ''
    $source = $source.Replace('Global\EndpointSentinel-Installer', "Local\$(Split-Path $root -Leaf)")
    $installer = Join-Path $root 'installer-under-test.ps1'
    [IO.File]::WriteAllText($installer,$source)

    # All task, ACL, and network interactions are intercepted. Files live only
    # in the temporary ProgramData and ProgramFiles roots above.
    function Set-Acl { param($LiteralPath,$AclObject) }
    function Get-ScheduledTask {
        param($TaskName,$TaskPath,$ErrorAction)
        if ($TaskName -eq 'EndpointSentinelMonitor') {
            [pscustomobject]@{ TaskName = $TaskName; TaskPath = $TaskPath }
        }
    }
    function Stop-ScheduledTask { param($InputObject) $fixture.stops++ }
    function Disable-ScheduledTask { param($InputObject) }
    function Unregister-ScheduledTask { param($InputObject,$Confirm) $fixture.unregisters++ }
    function Enable-ScheduledTask { param($TaskName,$TaskPath) }
    function Start-ScheduledTask { param($TaskName,$TaskPath) $fixture.starts++ }
    function Invoke-RestMethod {
        param($Uri,$Headers,$TimeoutSec,$MaximumRedirection)
        $fixture.manifestRequests++
        if ($Uri -notlike '*/api/agent/manifest/') { throw 'Unexpected lab fixture API request' }
        return @{ windows_package = $fixture.manifest }
    }
    function Invoke-WebRequest {
        param($Uri,$OutFile,$Headers,$TimeoutSec,$MaximumRedirection,$UseBasicParsing)
        $fixture.downloads++
        if (-not $fixture.writeFixture) { throw 'fixture reached package download' }
        [IO.File]::WriteAllText($OutFile, $fixture.downloadBody)
    }
    function Get-AuthenticodeSignature {
        param($LiteralPath)
        $fixture.signatureChecks++
        [pscustomobject]@{ Status='NotSigned'; SignerCertificate=$null }
    }

    $fixture = @{}
    $lab = 'https://localhost:8443'
    $production = 'https://47.21.197.149'
    $pin = 'A' * 40
    $fixture.stops = 0; $fixture.starts = 0; $fixture.unregisters = 0
    $fixture.downloads = 0; $fixture.manifestRequests = 0; $fixture.signatureChecks = 0
    $fixture.writeFixture = $false
    $fixture.downloadBody = 'unsigned synthetic package'
    $artifact = Join-Path $root 'download-fixture.ps1'
    [IO.File]::WriteAllText($artifact,$fixture.downloadBody)
    $entry = [pscustomobject]@{
        path = '/api/agent/windows/package/windows-agent.ps1'
        sha256 = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $fixture.manifest = [pscustomobject]@{
        signer_thumbprint = ''; files = [pscustomobject]@{'windows-agent.ps1' = $entry}
    }

    Set-SavedEnrollment $lab ''
    $originalConfig = [IO.File]::ReadAllText($configFile)
    Expect-InstallerError @{ ApiBase=$lab } 'fixture reached package download'
    Assert-True ($fixture.downloads -eq 1) 'Omitted pin with an empty saved pin reaches unsigned lab package download'
    Expect-InstallerError @{ ApiBase=$lab; PublisherThumbprint='' } 'fixture reached package download'
    Assert-True ($fixture.downloads -eq 2) 'PowerShell binds an explicitly empty pin for an unsigned upgrade'
    Assert-True (([IO.File]::ReadAllText($configFile) -ceq $originalConfig) -and
        ([IO.File]::ReadAllText($active) -eq '2.1.1') -and $fixture.stops -eq 0) 'Preflight failure leaves the live configuration and tasks unchanged'

    Set-SavedEnrollment $lab $pin.ToLowerInvariant()
    $fixture.manifest.signer_thumbprint = $pin
    Expect-InstallerError @{ ApiBase=$lab } 'fixture reached package download'
    Expect-InstallerError @{ ApiBase=$lab; PublisherThumbprint='' } 'fixture reached package download'
    Assert-True ($fixture.downloads -eq 4) 'Omitted or empty input preserves a valid saved pin case-insensitively'
    Expect-InstallerError @{ ApiBase=$lab; PublisherThumbprint=('B'*40) } 'publisher pin change'
    Assert-True ($fixture.manifestRequests -eq 4) 'An independently provisioned existing pin cannot be replaced'

    foreach ($badPin in @('short',('G'*40),(('A'*40) + "`n"))) {
        Expect-InstallerError @{ ApiBase=$lab; PublisherThumbprint=$badPin } 'ParameterArgumentValidationError'
    }
    Assert-True ($fixture.manifestRequests -eq 4) 'PowerShell parameter binding rejects short, non-hex and newline-terminated pins'
    Set-SavedEnrollment $lab (('A'*40) + "`n")
    Expect-InstallerError @{ ApiBase=$lab } 'Invalid saved publisher certificate pin'
    Assert-True ($fixture.manifestRequests -eq 4) 'A malformed persisted pin fails before contacting the backend'

    Set-SavedEnrollment $production ''
    Expect-InstallerError @{} 'production endpoint requires an independently provisioned publisher pin'
    Assert-True ($fixture.manifestRequests -eq 4) 'The production origin rejects an unpinned install before an API request'
    Set-SavedEnrollment $production $pin
    $fixture.manifest.signer_thumbprint = ''
    Expect-InstallerError @{} 'manifest publisher does not match'
    Assert-True ($fixture.downloads -eq 4) 'An unsigned production manifest is rejected before download'

    $fixture.manifest.signer_thumbprint = $pin
    $fixture.writeFixture = $true
    Expect-InstallerError @{} 'Bootstrap publisher signature validation failed'
    Assert-True ($fixture.signatureChecks -eq 1) 'A hash-matching unsigned production artifact is rejected by Authenticode verification'
    $fixture.downloadBody += ' altered'
    Expect-InstallerError @{} 'Bootstrap checksum mismatch'
    Assert-True ($fixture.signatureChecks -eq 1) 'Checksum mismatch is rejected before signature verification'

    $target = Join-Path $packages '2.1.0'
    [void][IO.Directory]::CreateDirectory($target)
    $receipt = [ordered]@{ version='2.1.0'; signer_thumbprint=''; files=@{} }
    foreach ($name in @('windows-agent.ps1','windows-audit.ps1','windows-integrity.ps1','windows-version.txt')) {
        $file = Join-Path $target $name
        [IO.File]::WriteAllText($file,'verified rollback fixture')
        $receipt.files[$name] = @{ sha256=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() }
    }
    [IO.File]::WriteAllText((Join-Path $target 'package-receipt.json'), (ConvertTo-Json $receipt -Depth 5))
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'package\windows-integrity.ps1') -Destination (Join-Path $install 'windows-integrity.ps1')
    Set-SavedEnrollment $lab ''
    & $installer -Action Rollback -RollbackVersion '2.1.0'
    Assert-True (([IO.File]::ReadAllText($active) -eq '2.1.0') -and $fixture.stops -eq 1 -and $fixture.starts -eq 3) 'Rollback without a supplied pin verifies the retained unsigned lab package'
    & $installer -Action Start
    & $installer -Action Stop
    & $installer -Action Uninstall
    Assert-True ($fixture.starts -eq 6 -and $fixture.stops -eq 3 -and $fixture.unregisters -eq 1 -and
        -not (Test-Path -LiteralPath $packages)) 'Start, Stop and Uninstall bind without a publisher pin and stay within the fixture'

    foreach ($badHour in @('24:00','08.15','12:60')) {
        Expect-InstallerError @{ ApiBase=$lab; AuditHour=$badHour } 'ParameterArgumentValidationError'
    }
    Assert-True $true 'AuditHour binding rejects malformed or out-of-range times'
    Write-Output "$script:passed Windows installer checks passed"
} finally {
    $env:ProgramData = $originalProgramData
    $env:ProgramFiles = $originalProgramFiles
    if ((Split-Path $root -Leaf) -match '^endpoint-installer-test-[0-9a-f]{32}$' -and
        (Test-Path -LiteralPath $root)) {
        Remove-Item -LiteralPath $root -Recurse -Force
    }
}
