$ErrorActionPreference = "Stop"

$ProjectRoot = (
    Resolve-Path (
        Join-Path $PSScriptRoot "../../.."
    )
).Path

$ConfigDirectory = Join-Path `
    $ProjectRoot `
    "runtime/gateway/config"

$ActorFile = Join-Path `
    $ConfigDirectory `
    "actors.env"

$RouterFile = Join-Path `
    $ProjectRoot `
    "runtime/signers/config/router.env"

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$ActorIds = @(

    "USR-001",

    "USR-002",

    "SVC-PLATFORM",

    "USR-003",

    "SVC-ORG2",

    "USR-004",

    "SVC-ORG3",

    "SVC-AI-REVIEWER",

    "USR-005"
)


function New-ActorToken {

    $Bytes = New-Object byte[] 32

    $Rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()

    try {

        $Rng.GetBytes($Bytes)

        return (
            [System.BitConverter]::ToString($Bytes)
        ).Replace("-", "").ToLowerInvariant()

    }
    finally {

        $Rng.Dispose()
    }
}


Push-Location $ProjectRoot

try {

    git check-ignore -q -- "runtime/gateway/config/actors.env"

    if ($LASTEXITCODE -ne 0) {

        throw "Actor token file is not protected by .gitignore."
    }

    if (-not (Test-Path $RouterFile -PathType Leaf)) {

        throw "Signer route configuration does not exist."
    }

    New-Item `
        -ItemType Directory `
        -Path $ConfigDirectory `
        -Force | Out-Null

    $Created = 0

    $Reused = 0

    if (Test-Path $ActorFile -PathType Leaf) {

        $Content = [System.IO.File]::ReadAllText(
            $ActorFile
        ).Trim()

        $Match = [regex]::Match(

            $Content,

            "^GATEWAY_ACTOR_TOKENS='(.+)'$"
        )

        if (-not $Match.Success) {

            throw "Existing actor token file has invalid format."
        }

        try {

            $Parsed = $Match.Groups[1].Value |
                ConvertFrom-Json

        }
        catch {

            throw "Existing actor token JSON is invalid."
        }

        $Tokens = [ordered]@{}

        foreach ($Property in $Parsed.PSObject.Properties) {

            $Tokens[$Property.Name] = $Property.Value
        }

        $Reused = $ActorIds.Count

    }
    else {

        $Tokens = [ordered]@{}

        foreach ($ActorId in $ActorIds) {

            $Tokens[$ActorId] = New-ActorToken

            $Created++
        }
    }

    if ($Tokens.Count -ne $ActorIds.Count) {

        throw "Unexpected actor token count."
    }

    $Seen = @{}

    foreach ($ActorId in $ActorIds) {

        if (-not $Tokens.Contains($ActorId)) {

            throw "Missing actor configuration: $ActorId"
        }

        $Token = $Tokens[$ActorId]

        if (
            $Token -isnot [string] -or
            $Token -cnotmatch '^[a-f0-9]{64}$'
        ) {

            throw "Invalid token format for actor: $ActorId"
        }

        if ($Seen.ContainsKey($Token)) {

            throw "Duplicate actor token detected."
        }

        $Seen[$Token] = $true
    }

    # 对外 Actor Token 不得与内部签名 Token 相同。

    $RouterContent = [System.IO.File]::ReadAllText(
        $RouterFile
    ).Trim()

    $RouterMatch = [regex]::Match(

        $RouterContent,

        "^GATEWAY_SIGNER_ROUTES='(.+)'$"
    )

    if (-not $RouterMatch.Success) {

        throw "Invalid signer route configuration format."
    }

    try {

        $RouterRoutes = $RouterMatch.Groups[1].Value |
            ConvertFrom-Json

    }
    catch {

        throw "Invalid signer route configuration JSON."
    }

    if (
        @($RouterRoutes.PSObject.Properties).Count -ne 9
    ) {

        throw "Unexpected signer route count."
    }

    foreach ($Property in $RouterRoutes.PSObject.Properties) {

        $InternalToken = $Property.Value.internal_token

        if (
            $InternalToken -isnot [string] -or
            $InternalToken -cnotmatch '^[a-f0-9]{64}$'
        ) {

            throw "Invalid internal signer token."
        }

        if ($Seen.ContainsKey($InternalToken)) {

            throw "Actor token overlaps with internal signer token."
        }
    }

    if ($Created -gt 0) {

        $Json = $Tokens |
            ConvertTo-Json -Compress -Depth 4

        $Line = "GATEWAY_ACTOR_TOKENS='$Json'"

        [System.IO.File]::WriteAllText(

            $ActorFile,

            $Line + [Environment]::NewLine,

            $Utf8NoBom
        )
    }

    Write-Host ""

    Write-Host "===== GATEWAY ACTOR CONFIGURATION ====="

    Write-Host "Expected actors: $($ActorIds.Count)"

    Write-Host "Configured actors: $($Tokens.Count)"

    Write-Host "Created tokens: $Created"

    Write-Host "Reused tokens: $Reused"

    Write-Host "Unique actor tokens: $($Seen.Count)"

    Write-Host "External/internal token separation: PASS"

    Write-Host "Git ignore protection: PASS"

    Write-Host "GATEWAY CONFIGURATION READY" `
        -ForegroundColor Green

}
finally {

    Pop-Location
}