# ============================================================
# TrustAgent Fabric Network - Start
#
# Start an existing Fabric network.
# Preserve certificates, channel artifacts and ledger volumes.
# ============================================================

[CmdletBinding()]
param(
    [ValidateRange(30, 600)]
    [int]$WaitTimeoutSeconds = 180
)

. (Join-Path $PSScriptRoot "network-common.ps1")

try {

    Write-Host ""
    Write-Host "========================================"
    Write-Host " TrustAgent Fabric Network Startup"
    Write-Host "========================================"

    Initialize-NetworkManagement

    Assert-ToolsImage

    Assert-FabricInfrastructure

    # --------------------------------------------------------
    # Start the existing network
    # --------------------------------------------------------

    Write-NetworkLog `
        -Message "Starting Fabric containers."

    Invoke-NetworkCompose `
        -CommandArguments @(
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "$WaitTimeoutSeconds"
        ) `
        -Description "Fabric network startup"

    Write-NetworkLog `
        -Message "Fabric containers started." `
        -Level "OK"

    # --------------------------------------------------------
    # Verify CA connectivity
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== CA VERIFICATION ====="

    Invoke-FabricScript `
        -ScriptName "verify-bootstrap.sh"

    # --------------------------------------------------------
    # Verify infrastructure certificates
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== INFRASTRUCTURE VERIFICATION ====="

    Invoke-FabricScript `
        -ScriptName "verify-identities.sh" `
        -ScriptArguments @("infrastructure")

    # --------------------------------------------------------
    # Create or recover channel membership
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== CHANNEL INITIALIZATION ====="

    Invoke-FabricScript `
        -ScriptName "create-channel.sh" `
        -WritableChannelArtifacts

    # --------------------------------------------------------
    # Verify channel and ledger
    # --------------------------------------------------------

    Write-Host ""
    Write-Host "===== NETWORK VERIFICATION ====="

    Invoke-FabricScript `
        -ScriptName "verify-network.sh"

    # --------------------------------------------------------
    # Final service states
    # --------------------------------------------------------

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

    $unhealthy = @(
        $states |
            Where-Object {
                $_.Health -ne "-" -and
                $_.Health -ne "healthy"
            }
    )

    if ($running.Count -ne 10) {

        throw "Not all Fabric services are running."
    }

    if ($unhealthy.Count -gt 0) {

        throw "One or more Fabric services are unhealthy."
    }

    $channel = Get-NetworkConfigValue `
        -Name "FABRIC_CHANNEL"

    Write-Host ""
    Write-Host "========================================"
    Write-Host " NETWORK STARTUP COMPLETED"
    Write-Host "========================================"

    Write-Host "Running services: 10/10"
    Write-Host "Channel: $channel"
    Write-Host "Ledger verification: PASS"

    exit 0

} catch {

    Write-NetworkLog `
        -Message $_.Exception.Message `
        -Level "ERROR"

    Write-NetworkLog `
        -Message "Startup stopped. Existing data has not been intentionally deleted." `
        -Level "WARN"

    exit 1
}