$ErrorActionPreference = "Stop"

$ProjectRoot = (
    Resolve-Path (
        Join-Path $PSScriptRoot "../../.."
    )
).Path

$ConfigDirectory = Join-Path `
    $ProjectRoot `
    "runtime/signers/config"

$SignerIds = @(
    "buyer1",
    "buyer2",
    "platform-service",
    "provider2",
    "org2-service",
    "provider3",
    "org3-service",
    "ai-reviewer",
    "supervisor"
)

$Utf8 = [System.Text.UTF8Encoding]::new($false)

$Routes = [ordered]@{}

$SeenTokens = @{}

$Created = 0
$Reused = 0

function New-InternalToken {

    $Bytes = New-Object byte[] 32

    $Generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()

    try {

        $Generator.GetBytes($Bytes)

        return (
            [System.BitConverter]::ToString($Bytes)
        ).Replace("-", "").ToLowerInvariant()

    }
    finally {

        $Generator.Dispose()
    }
}

Push-Location $ProjectRoot

try {

    git check-ignore -q `
        "runtime/signers/config/router.env"

    if ($LASTEXITCODE -ne 0) {

        throw "Signer configuration directory is not ignored by Git."
    }

    New-Item `
        -ItemType Directory `
        -Path $ConfigDirectory `
        -Force | Out-Null

    foreach ($SignerId in $SignerIds) {

        $File = Join-Path `
            $ConfigDirectory `
            "$SignerId.env"

        if (Test-Path -LiteralPath $File) {

            $Content = [System.IO.File]::ReadAllText($File).Trim()

            if (
                $Content -cnotmatch `
                '^SIGNER_INTERNAL_TOKEN=([a-f0-9]{64})$'
            ) {

                throw "Invalid existing configuration: $SignerId"
            }

            $Token = $Matches[1]

            $Reused++

        }
        else {

            $Token = New-InternalToken

            [System.IO.File]::WriteAllText(
                $File,
                "SIGNER_INTERNAL_TOKEN=$Token`n",
                $Utf8
            )

            $Created++
        }

        if ($SeenTokens.ContainsKey($Token)) {

            throw "Duplicate internal token detected."
        }

        $SeenTokens[$Token] = $true

        $Routes[$SignerId] = [ordered]@{

            base_url = "http://signer-${SignerId}:3100"

            internal_token = $Token
        }

        Write-Host `
            "[PASS] Signer configuration: $SignerId" `
            -ForegroundColor Green
    }

    $RoutesJson = $Routes |
        ConvertTo-Json -Depth 5 -Compress

    $RouterFile = Join-Path `
        $ConfigDirectory `
        "router.env"

    [System.IO.File]::WriteAllText(
        $RouterFile,
        "GATEWAY_SIGNER_ROUTES='$RoutesJson'`n",
        $Utf8
    )

    Write-Host ""
    Write-Host "Signer configurations: 9/9"
    Write-Host "Unique internal tokens: $($SeenTokens.Count)/9"
    Write-Host "Created: $Created"
    Write-Host "Reused: $Reused"
    Write-Host "Router configuration prepared."
    Write-Host "No credentials printed."

}
finally {

    Pop-Location
}