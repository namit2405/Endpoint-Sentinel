# Functions used by the installer, runtime, and agent launcher.
function Assert-Publisher([string]$Path,[string]$Thumbprint) {
    if (-not $Thumbprint) { return }
    if ($Thumbprint -notmatch '^[A-Fa-f0-9]{40}$') { throw 'Invalid publisher certificate pin' }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $Thumbprint) {
        throw 'Agent publisher signature validation failed'
    }
}

function Assert-RetainedPackage([string]$Directory,[string]$Version,[string]$Publisher) {
    $receiptPath = Join-Path $Directory 'package-receipt.json'
    if ((Get-Item -LiteralPath $Directory -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Package cannot be a reparse point'
    }
    if ((Get-Item -LiteralPath $receiptPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Package receipt cannot be a reparse point'
    }
    $receipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
    if ($receipt.version -ne $Version -or [string]$receipt.signer_thumbprint -ne [string]$Publisher) {
        throw 'Package receipt version or publisher mismatch'
    }
    foreach ($name in @('windows-agent.ps1','windows-audit.ps1','windows-version.txt','windows-integrity.ps1')) {
        $file = Join-Path $Directory $name
        if ((Get-Item -LiteralPath $file -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Package file cannot be a reparse point'
        }
        $entry = $receipt.files.PSObject.Properties[$name].Value
        if ($entry.sha256 -notmatch '^[0-9a-f]{64}$' -or
            (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $entry.sha256) {
            throw "Retained package hash mismatch: $name"
        }
        if ($name.EndsWith('.ps1')) { Assert-Publisher $file $Publisher }
    }
}

function Set-VerifiedVersion([string]$ActiveFile,[string]$Version) {
    if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid package version' }
    $temporary = "$ActiveFile.$PID.tmp"
    [IO.File]::WriteAllText($temporary,$Version)
    if ([IO.File]::Exists($ActiveFile)) { [IO.File]::Replace($temporary,$ActiveFile,[NullString]::Value) }
    else { [IO.File]::Move($temporary,$ActiveFile) }
}

function Restore-UnhealthyPackage([string]$State,[string]$Packages,[string]$Publisher) {
    $trialPath = Join-Path $State 'pending-package.json'
    $active = Join-Path $State 'active-version.txt'
    if (-not (Test-Path -LiteralPath $trialPath)) { return }
    $trial = Get-Content -LiteralPath $trialPath -Raw | ConvertFrom-Json
    $selected = (Get-Content -LiteralPath $active -Raw).Trim()
    if ($trial.version -ne $selected -or
        [DateTimeOffset]::UtcNow -lt [DateTimeOffset]::FromUnixTimeSeconds([long]$trial.deadline)) { return }
    if ($trial.previous -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid previous version' }
    Assert-RetainedPackage (Join-Path $Packages $trial.previous) $trial.previous $Publisher
    Set-VerifiedVersion $active $trial.previous
    Remove-Item -LiteralPath $trialPath -Force
    [IO.File]::AppendAllText((Join-Path $State 'package-recovery.log'),
        "[$([DateTime]::UtcNow.ToString('o'))] Restored verified agent version $($trial.previous)." + [Environment]::NewLine)
}
