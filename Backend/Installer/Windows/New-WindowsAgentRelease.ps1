#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PackageDirectory,
    [Parameter(Mandatory)][ValidatePattern('\A[0-9a-fA-F]{40}\z')][string]$PublisherThumbprint,
    [Parameter(Mandatory)][string]$NotesFile,
    [Parameter(Mandatory)][string]$OutputFile,
    [switch]$LocalMachineStore
)

$ErrorActionPreference = 'Stop'
$store = if ($LocalMachineStore) { 'LocalMachine' } else { 'CurrentUser' }
$certificate = Get-Item -LiteralPath "Cert:\$store\My\$PublisherThumbprint"
if (-not $certificate.HasPrivateKey) { throw 'The approved signing key is unavailable' }
$version = (Get-Content -LiteralPath (Join-Path $PackageDirectory 'windows-version.txt') -Raw).Trim()
if ($version -notmatch '\A(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\z') {
    throw 'Invalid package version'
}
$notes = [string](Get-Content -LiteralPath $NotesFile -Raw -Encoding UTF8)
if ($notes.Length -gt 8000) { throw 'Release notes exceed 8,000 characters' }
$artifacts = [ordered]@{}
$hashes = [ordered]@{}
foreach ($name in 'windows-agent.ps1','windows-audit.ps1','windows-integrity.ps1','windows-version.txt') {
    $path = Join-Path $PackageDirectory $name
    $bytes = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $path).Path)
    if (-not $bytes.Length -or $bytes.Length -gt 256KB) { throw "Invalid artifact size: $name" }
    if ($name.EndsWith('.ps1')) {
        $authenticode = Get-AuthenticodeSignature -LiteralPath $path
        if ($authenticode.Status -ne 'Valid' -or
            $authenticode.SignerCertificate.Thumbprint -ne $PublisherThumbprint -or
            -not $authenticode.TimeStamperCertificate) { throw "Expected a valid timestamped publisher signature: $name" }
    }
    $artifacts[$name] = [Convert]::ToBase64String($bytes)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hashes[$name] = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
$manifest = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -Compress -Depth 4 -InputObject ([ordered]@{
    kind = 'EndpointSentinel.WindowsRelease.v1'; version = $version; sha256 = $hashes
    signer_thumbprint = $certificate.Thumbprint; notes = $notes
})))
$key = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($certificate)
if (-not $key) { throw 'The approved publisher does not have an accessible RSA signing key' }
try {
    $signature = $key.SignData($manifest, [Security.Cryptography.HashAlgorithmName]::SHA256,
        [Security.Cryptography.RSASignaturePadding]::Pkcs1)
} finally { $key.Dispose() }
$envelope = [ordered]@{
    manifest = [Convert]::ToBase64String($manifest)
    certificate = [Convert]::ToBase64String($certificate.RawData)
    signature = [Convert]::ToBase64String($signature)
}
$payload = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -Compress -Depth 5 -InputObject @{
    envelope = $envelope; artifacts = $artifacts
}))
$file = [IO.File]::Open($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputFile),
    [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try { $file.Write($payload, 0, $payload.Length) }
finally { $file.Dispose() }
Get-FileHash -LiteralPath $OutputFile -Algorithm SHA256
