#Requires -Version 5.1
param([string]$ScratchRoot = [IO.Path]::GetTempPath())

$ErrorActionPreference = 'Stop'
$state = Join-Path $ScratchRoot ('es-signed-update-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($state)
try {
    $agent = Join-Path $PSScriptRoot 'package\windows-agent.ps1'
    . $agent -Mode Library -DataDir $state
    $key = Join-Path $state 'fixture.key'
    $pem = Join-Path $state 'fixture.pem'
    $der = Join-Path $state 'fixture.der'
    $body = Join-Path $state 'manifest.json'
    $signature = Join-Path $state 'signature'
    try {
        $ErrorActionPreference = 'Continue'
        & openssl req -x509 -newkey rsa:2048 -nodes -subj '/CN=Endpoint Sentinel Isolated Fixture' -days 1 -keyout $key -out $pem 2>$null
        if ($LASTEXITCODE) { throw 'Could not generate the isolated fixture certificate' }
    } finally { $ErrorActionPreference = 'Stop' }
    & openssl x509 -in $pem -outform DER -out $der
    if ($LASTEXITCODE) { throw 'Could not encode the fixture certificate' }
    $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new($der)
    $Config = @{ publisher_thumbprint = $certificate.Thumbprint }
    $target = '2.1.4'
    $hashes = [ordered]@{}
    $files = [ordered]@{}
    foreach ($name in 'windows-agent.ps1','windows-audit.ps1','windows-integrity.ps1','windows-version.txt') {
        $hashes[$name] = 'a' * 64
        $files[$name] = @{ path = "/api/agent/windows/releases/$target/$name"; sha256 = $hashes[$name] }
    }
    $document = @{ kind = 'EndpointSentinel.WindowsRelease.v1'; version = $target
        signer_thumbprint = $certificate.Thumbprint; sha256 = $hashes; notes = 'Isolated fixture' }
    [IO.File]::WriteAllText($body,(ConvertTo-Json -InputObject $document -Compress),[Text.UTF8Encoding]::new($false))
    & openssl dgst -sha256 -sign $key -out $signature $body
    if ($LASTEXITCODE) { throw 'Could not sign the fixture manifest' }
    $offer = ConvertFrom-Json (ConvertTo-Json -Depth 7 -InputObject @{
        operation = 'update'; package = @{ version = $target; files = $files }
        envelope = @{ manifest = [Convert]::ToBase64String([IO.File]::ReadAllBytes($body))
            certificate = [Convert]::ToBase64String($certificate.RawData)
            signature = [Convert]::ToBase64String([IO.File]::ReadAllBytes($signature)) }
    })
    Test-AutomaticReleaseOffer $offer
    'PASS PowerShell 5.1 accepts the pinned RSA-signed manifest'

    function Assert-Rejected($Check, [string]$Message) {
        try { & $Check }
        catch {
            if ($_.Exception.Message -like "*$Message*") { "PASS $Message"; return }
            throw
        }
        throw "Expected rejection: $Message"
    }
    $originalPin = $Config.publisher_thumbprint
    $Config.publisher_thumbprint = '0' * 40
    Assert-Rejected { Test-AutomaticReleaseOffer $offer } 'differs from the configured publisher pin'
    $Config.publisher_thumbprint = $originalPin
    $savedSignature = $offer.envelope.signature
    $offer.envelope.signature = [Convert]::ToBase64String([byte[]]@(1,2,3))
    Assert-Rejected { Test-AutomaticReleaseOffer $offer } 'Invalid release manifest signature'
    $offer.envelope.signature = $savedSignature
    $offer.package.files.'windows-agent.ps1'.sha256 = 'b' * 64
    Assert-Rejected { Test-AutomaticReleaseOffer $offer } 'differs from the signed manifest'
    $offer.package.files.'windows-agent.ps1'.sha256 = 'a' * 64
    $offer.package.files.'windows-agent.ps1'.path = '/api/agent/windows/package/windows-agent.ps1'
    Assert-Rejected { Test-AutomaticReleaseOffer $offer } 'differs from the signed manifest'
    Write-UpdateTrial $target
    $trial = Get-Content -LiteralPath (Join-Path $state 'pending-package.json') -Raw | ConvertFrom-Json
    if ($trial.previous -ne '2.1.3' -or $trial.version -ne $target) { throw 'Interrupted trial recovery metadata is invalid' }
    'PASS Trial journal is compatible with the installed launcher'
} finally {
    if ($certificate) { $certificate.Dispose() }
    foreach ($name in 'fixture.key','fixture.pem','fixture.der','manifest.json','signature','pending-package.json') {
        $path = Join-Path $state $name
        if ([IO.File]::Exists($path)) { [IO.File]::Delete($path) }
    }
    [IO.Directory]::Delete($state)
}
