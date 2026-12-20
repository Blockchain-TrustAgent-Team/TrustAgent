# ============================================================
# TrustAgent Fabric Network - Safe Stop
#
# Stop Fabric containers without removing:
#   - containers
#   - Docker network
#   - ledger volumes
#   - CA databases
#   - certificates
#   - channel artifacts
# ============================================================

[CmdletBinding()]
param(
    [ValidateRange(10, 120)]
    [int]$TimeoutSeconds = 30
)

. (Join-Path $PSScriptRoot "network-common.ps1")

try {

    Write-Host ""
    Write-Host "========================================"
    Write-Host " TrustAgent Fabric Network Safe Stop"
    Write-Host "========================================"

    Initialize-NetworkManagement

    Write-NetworkLog `
        -Message "Stopping Fabric peer containers."

    Invoke-NetworkCompose `
        -CommandArguments @(
            "stop",
            "--timeout",
            "$TimeoutSeconds",
            "peer0-org1",
            "peer0-org2",
            "peer0-org3",
            "peer0-org4"
        ) `
        -Description "Peer shutdown"

    Write-NetworkLog `
        -Message "Stopping Fabric orderer."

    Invoke-NetworkCompose `
        -CommandArguments @(
            "stop",
            "--timeout",
            "$TimeoutSeconds",
            "orderer"
        ) `
        -Description "Orderer shutdown"

    Write-NetworkLog `
        -Message "Stopping Fabric CA containers."

    Invoke-NetworkCompose `
        -CommandArguments @(
            "stop",
            "--timeout",
            "$TimeoutSeconds",
            "ca-orderer",
            "ca-org1",
            "ca-org2",
            "ca-org3",
            "ca-org4"
        ) `
        -Description "CA shutdown"

    # --------------------------------------------------------
    # Confirm service states
    # --------------------------------------------------------

    $states = @(
        Get-FabricServiceStates
    )

    $states | Format-Table -AutoSize

    $active = @(
        $states |
            Where-Object {
                $_.State -notin @(
                    "exited",
                    "created",
                    "missing"
                )
            }
    )

    if ($active.Count -gt 0) {

        throw "Some Fabric services are still active."
    }

    Write-Host ""
    Write-Host "========================================"
    Write-Host " NETWORK STOP COMPLETED"
    Write-Host "========================================"

    Write-Host "Active managed services: 0"
    Write-Host "Ledger volumes: preserved"
    Write-Host "Certificates: preserved"
    Write-Host "Channel artifacts: preserved"

    exit 0

} catch {

    Write-NetworkLog `
        -Message $_.Exception.Message `
        -Level "ERROR"

    exit 1
}