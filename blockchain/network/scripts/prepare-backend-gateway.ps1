param(

    [switch]$Apply
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (
    Resolve-Path (
        Join-Path $PSScriptRoot "../../.."
    )
).Path

$ActorFile = Join-Path `
    $ProjectRoot `
    "runtime/gateway/config/actors.env"

$EnvFile = Join-Path `
    $ProjectRoot `
    "runtime/backend/config/gateway.env"

$Utf8 = New-Object System.Text.UTF8Encoding($false)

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

$UserIds = @(

    "USR-001",
    "USR-002",
    "USR-003",
    "USR-004",
    "USR-005"
)


function Assert-IgnoredFile {

    param(
        [string]$RelativePath
    )

    git check-ignore -q -- $RelativePath

    if ($LASTEXITCODE -ne 0) {

        throw "File is not protected by Git ignore: $RelativePath"
    }
}


function Read-ActorTokens {

    if (-not (
        Test-Path -LiteralPath $ActorFile -PathType Leaf
    )) {

        throw "Gateway actor configuration does not exist."
    }

    $Content = [IO.File]::ReadAllText(
        $ActorFile
    ).Trim()

    $Match = [regex]::Match(

        $Content,

        "^GATEWAY_ACTOR_TOKENS='(.+)'$"
    )

    if (-not $Match.Success) {

        throw "Invalid Gateway actor configuration format."
    }

    try {

        $Parsed = $Match.Groups[1].Value |
            ConvertFrom-Json

    }
    catch {

        throw "Invalid Gateway actor configuration JSON."
    }

    $Tokens = [ordered]@{}

    foreach ($Property in $Parsed.PSObject.Properties) {

        $Tokens[$Property.Name] = $Property.Value
    }

    if ($Tokens.Count -ne $ActorIds.Count) {

        throw "Unexpected Gateway actor count."
    }

    $Seen = @{}

    foreach ($ActorId in $ActorIds) {

        if (-not $Tokens.Contains($ActorId)) {

            throw "Missing Gateway actor: $ActorId"
        }

        $Token = $Tokens[$ActorId]

        if (
            $Token -isnot [string] -or
            $Token -cnotmatch '^[a-f0-9]{64}$'
        ) {

            throw "Invalid credential format: $ActorId"
        }

        if ($Seen.ContainsKey($Token)) {

            throw "Duplicate Gateway credential detected."
        }

        $Seen[$Token] = $true
    }

    return $Tokens
}


function Set-EnvEntry {

    param(

        [string]$Content,

        [string]$Name,

        [string]$Value,

        [string]$NewLine
    )

    $Pattern = "(?m)^[ \t]*(?:export[ \t]+)?" +
        [regex]::Escape($Name) +
        "[ \t]*=[^\r\n]*"

    $Entries = [regex]::Matches(
        $Content,
        $Pattern
    )

    if ($Entries.Count -gt 1) {

        throw "Duplicate environment entry: $Name"
    }

    $Entry = "$Name=$Value"

    if ($Entries.Count -eq 1) {

        $Match = $Entries[0]

        return $Content.Remove(
            $Match.Index,
            $Match.Length
        ).Insert(
            $Match.Index,
            $Entry
        )
    }

    if (
        $Content.Length -gt 0 -and
        -not $Content.EndsWith("`n")
    ) {

        $Content += $NewLine
    }

    return $Content + $Entry + $NewLine
}


Push-Location $ProjectRoot

try {

    Assert-IgnoredFile `
        "runtime/gateway/config/actors.env"

    Assert-IgnoredFile `
        "runtime/backend/config/gateway.env"

    $Tokens = Read-ActorTokens

    Write-Host "[PASS] Gateway actor credentials: 9/9"

    $UserTokens = [ordered]@{}

    foreach ($UserId in $UserIds) {

        $UserTokens[$UserId] = $Tokens[$UserId]
    }

    $PlatformToken = $Tokens["SVC-PLATFORM"]

    $UserJson = $UserTokens |
        ConvertTo-Json -Compress -Depth 3

    $Updated = Set-EnvEntry `
        -Content "" `
        -Name "BLOCKCHAIN_GATEWAY_TOKEN" `
        -Value $PlatformToken `
        -NewLine "`n"

    $Updated = Set-EnvEntry `
        -Content $Updated `
        -Name "GATEWAY_USER_TOKENS" `
        -Value "'$UserJson'" `
        -NewLine "`n"

    Write-Host "[PASS] Platform credential selected"

    Write-Host "[PASS] Independent user credentials: 5/5"

    Write-Host "[PASS] AI service credentials excluded"

    Write-Host "[PASS] Internal signer credentials not accessed"

    Write-Host "[PASS] Git ignore protection"

    $Exists = Test-Path `
        -LiteralPath $EnvFile `
        -PathType Leaf

    $Original = $null

    if ($Exists) {

        $Original = [IO.File]::ReadAllText(
            $EnvFile
        )
    }

    if (-not $Apply) {

        Write-Host ""

        Write-Host "CHECK MODE: No files modified."

        Write-Host "BACKEND GATEWAY CONFIGURATION CHECK PASSED" `
            -ForegroundColor Green

        return
    }

    if ($Exists -and $Updated -ceq $Original) {

        Write-Host ""

        Write-Host "Configuration unchanged."

        Write-Host "BACKEND GATEWAY CONFIGURATION READY" `
            -ForegroundColor Green

        return
    }

    $Directory = Split-Path `
        $EnvFile -Parent

    [IO.Directory]::CreateDirectory(
        $Directory
    ) | Out-Null

    $Suffix = [guid]::NewGuid().ToString("N")

    $TemporaryFile = Join-Path `
        $Directory `
        "gateway.env.tmp-$Suffix"

    $BackupFile = Join-Path `
        $Directory `
        "gateway.env.backup-$Suffix"

    Assert-IgnoredFile `
        "runtime/backend/config/gateway.env.tmp-$Suffix"

    Assert-IgnoredFile `
        "runtime/backend/config/gateway.env.backup-$Suffix"

    try {

        [IO.File]::WriteAllText(

            $TemporaryFile,

            $Updated,

            $Utf8
        )

        if ($Exists) {

            $Current = [IO.File]::ReadAllText(
                $EnvFile
            )

            if ($Current -cne $Original) {

                throw "Backend configuration changed during preparation."
            }

            [IO.File]::Replace(

                $TemporaryFile,

                $EnvFile,

                $BackupFile
            )

            if (Test-Path -LiteralPath $BackupFile) {

                Remove-Item `
                    -LiteralPath $BackupFile `
                    -Force
            }
        }
        else {

            # File.Move refuses to overwrite an existing target.

            [IO.File]::Move(

                $TemporaryFile,

                $EnvFile
            )
        }

    }
    finally {

        if (Test-Path -LiteralPath $TemporaryFile) {

            Remove-Item `
                -LiteralPath $TemporaryFile `
                -Force
        }
    }

    Write-Host ""

    Write-Host "Dedicated Backend credential file prepared."

    Write-Host "Existing Gateway credentials reused."

    Write-Host "Root .env unchanged."

    Write-Host "No credentials printed."

    Write-Host "BACKEND GATEWAY CONFIGURATION READY" `
        -ForegroundColor Green
}
finally {

    Pop-Location
}
