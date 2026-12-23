function Get-EgressDnsName([System.Net.IPAddress]$Address) {
    $bytes = $Address.GetAddressBytes()
    if ($bytes.Length -eq 4) {
        [array]::Reverse($bytes)
        return ($bytes -join '.') + '.in-addr.arpa.'
    }
    $digits = ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant().ToCharArray()
    [array]::Reverse($digits)
    return ($digits -join '.') + '.ip6.arpa.'
}

function Get-CachedPublicEgress {
    $at = [DateTime]::UtcNow
    if ($null -eq $script:PublicEgressNextCheck -or $at -ge $script:PublicEgressNextCheck) {
        $script:PublicEgressNextCheck = $at.AddMinutes(2)
        $reply = Get-Measurement 'Public network lookup' {
            Invoke-AgentApi -Path '/api/agent/windows/egress/' -Attempts 1 -Timeout 5
        }
        $address = $null
        if ($reply.address -is [string] -and [System.Net.IPAddress]::TryParse($reply.address, [ref]$address)) {
            $family = if ($address.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetwork) { 'ipv4' } else { 'ipv6' }
            $ptr = $null
            try {
                $ptr = Resolve-DnsName -Name (Get-EgressDnsName $address) -Type PTR -DnsOnly -QuickTimeout -ErrorAction Stop |
                    Where-Object { $_.NameHost } | Select-Object -First 1 -ExpandProperty NameHost
            } catch {
                # A missing PTR must not discard the observed address.
            }
            $script:PublicEgressSample = @{
                observed_at = $at.ToString('o')
                $family = @{ address = $address.ToString(); ptr = $ptr }
            }
            $script:PublicEgressNextCheck = $at.AddMinutes(15)
        }
    }
    if ($script:PublicEgressSample -and $at -le ([DateTime]$script:PublicEgressSample.observed_at).ToUniversalTime().AddMinutes(30)) {
        return $script:PublicEgressSample
    }
}
