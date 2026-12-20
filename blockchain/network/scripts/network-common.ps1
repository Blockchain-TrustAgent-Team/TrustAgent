# ============================================================
# TrustAgent Fabric Network Management - Common Functions
#
# Compatible with Windows PowerShell 5.1 and PowerShell 7.
# ============================================================

Set-StrictMode -Version Latest

$ErrorActionPreference = "Stop"

$script:NetworkRoot = (
    Resolve-Path (Join-Path $PSScriptRoot "..")
).Path

$script:ProjectRoot = (
    Resolve-Path (Join-Path $script:NetworkRoot "../..")
).Path

$script:NetworkEnvFile = Join-Path `
    $script:NetworkRoot ".env"

$script:CaComposeFile = Join-Path `
    $script:NetworkRoot "compose/compose-ca.yaml"

$script:NetworkComposeFile = Join-Path `
    $script:NetworkRoot "compose/compose-network.yaml"

$script:OrganizationsDirectory = Join-Path `
    $script:NetworkRoot "organizations"

$script:ChannelArtifactsDirectory = Join-Path `
    $script:NetworkRoot "channel-artifacts"

$script:NetworkConfig = @{}

$script:ComposeArguments = @()

$script:FabricServices = @(
    "ca-orderer",
    "ca-org1",
    "ca-org2",
    "ca-org3",
    "ca-org4",
    "orderer",
    "peer0-org1",
    "peer0-org2",
    "peer0-org3",
    "peer0-org4"
)

# ------------------------------------------------------------
# Logging
# ------------------------------------------------------------

function Write-NetworkLog {

    param(
        [Parameter(Mandatory = $true)]
        [string]$Message,

        [ValidateSet("INFO", "OK", "WARN", "ERROR")]
        [string]$Level = "INFO"
    )

    $timestamp = [DateTime]::UtcNow.ToString(
        "yyyy-MM-ddTHH:mm:ssZ"
    )

    $color = switch ($Level) {
        "OK"    { "Green" }
        "WARN"  { "Yellow" }
        "ERROR" { "Red" }
        default { "Cyan" }
    }

    Write-Host `
        "[$timestamp] [$Level] $Message" `
        -ForegroundColor $color
}

# ------------------------------------------------------------
# File and directory validation
# ------------------------------------------------------------

function Assert-NetworkFile {

    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {

        throw "Required file not found: $Path"
    }
}

function Assert-NetworkDirectory {

    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (-not (
        Test-Path -LiteralPath $Path -PathType Container
    )) {

        throw "Required directory not found: $Path"
    }
}

# ------------------------------------------------------------
# Read network environment without executing its contents
# ------------------------------------------------------------

function Import-NetworkEnvironment {

    Assert-NetworkFile $script:NetworkEnvFile

    $script:NetworkConfig = @{}

    $lines = Get-Content `
        -LiteralPath $script:NetworkEnvFile `
        -Encoding UTF8

    foreach ($rawLine in $lines) {

        $line = $rawLine.Trim()

        if (
            [string]::IsNullOrWhiteSpace($line) -or
            $line.StartsWith("#")
        ) {
            continue
        }

        if ($line -notmatch '^([A-Z_][A-Z0-9_]*)=(.*)$') {

            throw "Invalid network environment entry."
        }

        $key = $Matches[1]

        $value = $Matches[2]

        if ($value.Length -ge 2) {

            $doubleQuoted = (
                $value.StartsWith('"') -and
                $value.EndsWith('"')
            )

            $singleQuoted = (
                $value.StartsWith("'") -and
                $value.EndsWith("'")
            )

            if ($doubleQuoted -or $singleQuoted) {

                $value = $value.Substring(
                    1,
                    $value.Length - 2
                )
            }
        }

        $script:NetworkConfig[$key] = $value
    }

    $requiredKeys = @(
        "COMPOSE_PROJECT_NAME",
        "FABRIC_NETWORK_NAME",
        "FABRIC_TOOLS_IMAGE",
        "FABRIC_CHANNEL",
        "FABRIC_CHAINCODE"
    )

    foreach ($key in $requiredKeys) {

        $value = Get-NetworkConfigValue -Name $key

        if ([string]::IsNullOrWhiteSpace($value)) {

            throw "Required network configuration missing: $key"
        }
    }

    Write-NetworkLog `
        -Message "Network environment loaded." `
        -Level "OK"
}

function Get-NetworkConfigValue {

    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,

        [string]$Default = ""
    )

    # Match Docker Compose environment precedence.
    $processValue = [Environment]::GetEnvironmentVariable(
        $Name,
        "Process"
    )

    if ($null -ne $processValue) {

        return $processValue
    }

    if ($script:NetworkConfig.ContainsKey($Name)) {

        return [string]$script:NetworkConfig[$Name]
    }

    return $Default
}

# ------------------------------------------------------------
# Docker command execution
# ------------------------------------------------------------

function Invoke-NetworkDocker {

    param(
        [Parameter(Mandatory = $true)]
        [string[]]$DockerArguments,

        [string]$Description = "Docker command"
    )

    & docker @DockerArguments

    $exitCode = $LASTEXITCODE

    if ($exitCode -ne 0) {

        throw "$Description failed. Exit code: $exitCode"
    }
}

function Invoke-NetworkCompose {

    param(
        [Parameter(Mandatory = $true)]
        [string[]]$CommandArguments,

        [string]$Description = "Docker Compose command"
    )

    $dockerArguments = @(
        $script:ComposeArguments
    ) + $CommandArguments

    Invoke-NetworkDocker `
        -DockerArguments $dockerArguments `
        -Description $Description
}

# ------------------------------------------------------------
# Docker readiness
# ------------------------------------------------------------

function Assert-DockerReady {

    if (-not (
        Get-Command docker -ErrorAction SilentlyContinue
    )) {

        throw "Docker CLI was not found."
    }

    & docker info `
        --format '{{.OSType}}' > $null

    if ($LASTEXITCODE -ne 0) {

        throw "Docker Desktop is not ready."
    }

    $osType = & docker info `
        --format '{{.OSType}}'

    if ($LASTEXITCODE -ne 0) {

        throw "Unable to determine Docker container mode."
    }

    if ("$osType".Trim() -ne "linux") {

        throw "Docker must use Linux containers."
    }

    & docker compose version > $null

    if ($LASTEXITCODE -ne 0) {

        throw "Docker Compose is not available."
    }

    Write-NetworkLog `
        -Message "Docker and Docker Compose are ready." `
        -Level "OK"
}

function Assert-ToolsImage {

    $toolsImage = Get-NetworkConfigValue `
        -Name "FABRIC_TOOLS_IMAGE"

    & docker image inspect $toolsImage `
        --format '{{.Id}}' > $null

    if ($LASTEXITCODE -ne 0) {

        throw "Fabric tools image not found: $toolsImage"
    }

    Write-NetworkLog `
        -Message "Fabric tools image is available." `
        -Level "OK"
}

# ------------------------------------------------------------
# Initialize management environment
# ------------------------------------------------------------

function Initialize-NetworkManagement {

    Assert-NetworkFile $script:CaComposeFile

    Assert-NetworkFile $script:NetworkComposeFile

    Import-NetworkEnvironment

    Assert-DockerReady

    $projectName = Get-NetworkConfigValue `
        -Name "COMPOSE_PROJECT_NAME"

    $script:ComposeArguments = @(
        "compose",
        "--project-name",
        $projectName,
        "--env-file",
        $script:NetworkEnvFile,
        "-f",
        $script:CaComposeFile,
        "-f",
        $script:NetworkComposeFile
    )

    Invoke-NetworkCompose `
        -CommandArguments @("config", "--quiet") `
        -Description "Compose configuration validation"

    Write-NetworkLog `
        -Message "Compose configuration is valid." `
        -Level "OK"
}

# ------------------------------------------------------------
# Execute Fabric tools scripts
# ------------------------------------------------------------

function Invoke-FabricScript {

    param(
        [Parameter(Mandatory = $true)]
        [string]$ScriptName,

        [string[]]$ScriptArguments = @(),

        [switch]$WritableOrganizations,

        [switch]$WritableChannelArtifacts
    )

    if ($ScriptName -notmatch '^[a-zA-Z0-9_-]+\.sh$') {

        throw "Invalid Fabric script name."
    }

    $scriptPath = Join-Path `
        $script:NetworkRoot `
        "scripts/$ScriptName"

    Assert-NetworkFile $scriptPath

    $toolsImage = Get-NetworkConfigValue `
        -Name "FABRIC_TOOLS_IMAGE"

    $networkName = Get-NetworkConfigValue `
        -Name "FABRIC_NETWORK_NAME"

    $dockerArguments = @(
        "run",
        "--rm",
        "--network",
        $networkName,
        "--mount",
        "type=bind,source=$script:ProjectRoot,target=/workspace,readonly"
    )

    if ($WritableOrganizations) {

        Assert-NetworkDirectory `
            $script:OrganizationsDirectory

        $dockerArguments += @(
            "--mount",
            "type=bind,source=$script:OrganizationsDirectory,target=/workspace/blockchain/network/organizations"
        )
    }

    if ($WritableChannelArtifacts) {

        Assert-NetworkDirectory `
            $script:ChannelArtifactsDirectory

        $dockerArguments += @(
            "--mount",
            "type=bind,source=$script:ChannelArtifactsDirectory,target=/workspace/blockchain/network/channel-artifacts"
        )
    }

    $dockerArguments += @(
        $toolsImage,
        "bash",
        "scripts/$ScriptName"
    )

    $dockerArguments += $ScriptArguments

    Invoke-NetworkDocker `
        -DockerArguments $dockerArguments `
        -Description "Fabric script $ScriptName"
}

# ------------------------------------------------------------
# Infrastructure validation
# ------------------------------------------------------------

function Assert-FabricInfrastructure {

    Assert-NetworkDirectory `
        $script:OrganizationsDirectory

    Assert-NetworkDirectory `
        $script:ChannelArtifactsDirectory

    $requiredFiles = @(
        "ordererOrganizations/trustagent/msp/config.yaml",
        "ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/server.crt",
        "ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/server.key",
        "ordererOrganizations/trustagent/orderers/orderer.trustagent/tls/ca.crt",
        "ordererOrganizations/trustagent/users/Admin@trustagent/tls/server.crt",
        "ordererOrganizations/trustagent/users/Admin@trustagent/tls/server.key"
    )

    foreach ($file in $requiredFiles) {

        Assert-NetworkFile (
            Join-Path $script:OrganizationsDirectory $file
        )
    }

    foreach ($orgNumber in 1..4) {

        $domain = "org$orgNumber.trustagent"

        $orgPath = Join-Path `
            $script:OrganizationsDirectory `
            "peerOrganizations/$domain"

        Assert-NetworkFile (
            Join-Path $orgPath "msp/config.yaml"
        )

        Assert-NetworkDirectory (
            Join-Path $orgPath "users/Admin@$domain/msp"
        )

        $peerPath = Join-Path `
            $orgPath `
            "peers/peer0.$domain"

        Assert-NetworkDirectory (
            Join-Path $peerPath "msp"
        )

        foreach ($tlsFile in @(
            "server.crt",
            "server.key",
            "ca.crt"
        )) {

            Assert-NetworkFile (
                Join-Path $peerPath "tls/$tlsFile"
            )
        }
    }

    Write-NetworkLog `
        -Message "Required infrastructure files are present." `
        -Level "OK"
}

# ------------------------------------------------------------
# Container state inspection
# ------------------------------------------------------------

function Get-FabricServiceState {

    param(
        [Parameter(Mandatory = $true)]
        [string]$ServiceName
    )

    $arguments = @(
        $script:ComposeArguments
    ) + @(
        "ps",
        "-a",
        "-q",
        $ServiceName
    )

    $containerIds = @(
        & docker @arguments
    )

    if ($LASTEXITCODE -ne 0) {

        throw "Unable to inspect service: $ServiceName"
    }

    $containerIds = @(
        $containerIds |
            Where-Object {
                -not [string]::IsNullOrWhiteSpace($_)
            }
    )

    if ($containerIds.Count -eq 0) {

        return [PSCustomObject]@{
            Service = $ServiceName
            State   = "missing"
            Health  = "-"
        }
    }

    if ($containerIds.Count -ne 1) {

        throw "Unexpected container count: $ServiceName"
    }

    $stateJson = & docker inspect `
        --format '{{json .State}}' `
        $containerIds[0]

    if ($LASTEXITCODE -ne 0) {

        throw "Container inspection failed: $ServiceName"
    }

    $state = $stateJson | ConvertFrom-Json

    $health = "-"

    if ($null -ne $state.PSObject.Properties["Health"]) {

        $health = [string]$state.Health.Status
    }

    return [PSCustomObject]@{
        Service = $ServiceName
        State   = [string]$state.Status
        Health  = $health
    }
}

function Get-FabricServiceStates {

    foreach ($service in $script:FabricServices) {

        Get-FabricServiceState `
            -ServiceName $service
    }
}