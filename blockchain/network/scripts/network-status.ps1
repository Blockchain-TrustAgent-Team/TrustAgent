# ============================================================
# TrustAgent Fabric Network - Status
#
# Default:
#   Display managed container states.
#
# -Verify:
#   Verify CA connectivity, infrastructure and ledger.
#
# -Resources:
#   Display Docker resource usage for running Fabric services.
# ============================================================

[CmdletBinding()]
param(
    [switch]$Verify,

    [switch]$Resources
)

. (Join-Path $PSScriptRoot "network-common.ps1")

try {

    Write-Host ""
    Write-Host "========================================"
    Write-Host " TrustAgent Fabric Network Status"
    Write-Host "========================================"

    Initialize-NetworkManagement

    $projectName = Get-NetworkConfigValue `
        -Name "COMPOSE_PROJECT_NAME"

    $networkName = Get-NetworkConfigValue `
        -Name "FABRIC_NETWORK_NAME"

    $channel = Get-NetworkConfigValue `
        -Name "FABRIC_CHANNEL"

    $chaincode = Get-NetworkConfigValue `
        -Name "FABRIC_CHAINCODE"

    Write-Host ""
    Write-Host "Compose project: $projectName"
    Write-Host "Docker network: $networkName"
    Write-Host "Channel: $channel"
    Write-Host "Chaincode name: $chaincode"

    # --------------------------------------------------------
    # Container status
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== CONTAINER STATUS ====="

    $states = @(
        Get-FabricServiceStates
    )

    $states | Format-Table -AutoSize

    $running = @(
        $states |
            Where-Object {
                $_.State -eq "running"
            }
    )

    $healthy = @(
        $states |
            Where-Object {
                $_.Health -eq "healthy"
            }
    )

    $unhealthy = @(
        $states |
            Where-Object {
                $_.State -eq "running" -and
                $_.Health -ne "-" -and
                $_.Health -ne "healthy"
            }
    )

    Write-Host "Running services: $($running.Count)/10"
    Write-Host "Healthy services: $($healthy.Count)/9"

    if (
        $running.Count -eq 10 -and
        $unhealthy.Count -eq 0
    ) {

        Write-NetworkLog `
            -Message "All managed services are running." `
            -Level "OK"

    } elseif ($running.Count -eq 0) {

        Write-NetworkLog `
            -Message "Fabric network is stopped." `
            -Level "WARN"

    } else {

        Write-NetworkLog `
            -Message "Fabric network is partially running or unhealthy." `
            -Level "WARN"
    }

    # --------------------------------------------------------
    # Compose details and published ports
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== COMPOSE DETAILS ====="

    Invoke-NetworkCompose `
        -CommandArguments @("ps", "-a") `
        -Description "Compose status query"

    # --------------------------------------------------------
    # Persistent volume listing
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== PERSISTENT VOLUMES ====="

    Invoke-NetworkDocker `
        -DockerArguments @(
            "volume",
            "ls",
            "--filter",
            "label=com.docker.compose.project=$projectName"
        ) `
        -Description "Fabric volume query"

    # --------------------------------------------------------
    # Optional resource usage
    # --------------------------------------------------------

    if ($Resources) {

        Write-Host ""
        Write-Host "===== RESOURCE USAGE ====="

        $arguments = @(
            $script:ComposeArguments
        ) + @(
            "ps",
            "-q",
            "--status",
            "running"
        )

        $containerIds = @(
            & docker @arguments
        )

        if ($LASTEXITCODE -ne 0) {

            throw "Unable to query running Fabric containers."
        }

        $containerIds = @(
            $containerIds |
                Where-Object {
                    -not [string]::IsNullOrWhiteSpace($_)
                }
        )

        if ($containerIds.Count -gt 0) {

            $statsArguments = @(
                "stats",
                "--no-stream"
            ) + $containerIds

            Invoke-NetworkDocker `
                -DockerArguments $statsArguments `
                -Description "Fabric resource query"

        } else {

            Write-Host "No running Fabric containers."
        }
    }

    # --------------------------------------------------------
    # Optional full verification
    # --------------------------------------------------------

    if ($Verify) {

        if (
            $running.Count -ne 10 -or
            $unhealthy.Count -gt 0
        ) {

            throw "Full verification requires all Fabric services to be ready."
        }

        Assert-ToolsImage

        Write-Host ""
        Write-Host "===== CA VERIFICATION ====="

        Invoke-FabricScript `
            -ScriptName "verify-bootstrap.sh"

        Write-Host ""
        Write-Host "===== INFRASTRUCTURE VERIFICATION ====="

        Invoke-FabricScript `
            -ScriptName "verify-identities.sh" `
            -ScriptArguments @("infrastructure")

        Write-Host ""
        Write-Host "===== LEDGER VERIFICATION ====="

        Invoke-FabricScript `
            -ScriptName "verify-network.sh"

        Write-NetworkLog `
            -Message "Full network verification passed." `
            -Level "OK"
    }

    Write-Host ""
    Write-Host "========================================"
    Write-Host " NETWORK STATUS CHECK COMPLETED"
    Write-Host "========================================"

    exit 0

} catch {

    Write-NetworkLog `
        -Message $_.Exception.Message `
        -Level "ERROR"

    exit 1
}