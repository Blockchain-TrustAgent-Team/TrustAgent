$ErrorActionPreference = "Stop"

$ProjectRoot = (
    Resolve-Path (
        Join-Path $PSScriptRoot "../../.."
    )
).Path

$ComposeFile = "deploy/docker/compose-gateway.yaml"

$Image = "trustagent/gateway-router:0.1.0"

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


Push-Location $ProjectRoot

try {

    Write-Host "===== CHECK SIGNER AVAILABILITY ====="

    foreach ($Id in $SignerIds) {

        $Health = docker inspect `
            --format '{{.State.Health.Status}}' `
            "trustagent-signer-$Id"

        if (
            $LASTEXITCODE -ne 0 -or
            $Health -cne "healthy"
        ) {

            throw "Required signer is not healthy: $Id"
        }
    }

    Write-Host "Required signers: 9/9 healthy"

    Write-Host ""

    Write-Host "===== PREPARE GATEWAY CONFIGURATION ====="

    & (
        Join-Path $PSScriptRoot "prepare-gateway.ps1"
    )

    Write-Host ""

    Write-Host "===== CHECK COMPOSE CONFIGURATION ====="

    docker compose `
        -f $ComposeFile `
        config --quiet

    if ($LASTEXITCODE -ne 0) {

        throw "Gateway Compose configuration is invalid."
    }

    Write-Host ""

    Write-Host "===== BUILD GATEWAY ROUTER IMAGE ====="

    docker build `
        --pull=false `
        -t $Image `
        -f blockchain/gateway/Dockerfile `
        blockchain/gateway

    if ($LASTEXITCODE -ne 0) {

        throw "Gateway Router image build failed."
    }

    Write-Host ""

    Write-Host "===== START GATEWAY ROUTER ====="

    docker compose `
        -f $ComposeFile `
        up -d --wait --wait-timeout 90

    if ($LASTEXITCODE -ne 0) {

        throw "Gateway Router startup failed."
    }

    docker compose `
        -f $ComposeFile `
        ps

    if ($LASTEXITCODE -ne 0) {

        throw "Cannot inspect Gateway Router."
    }

    Write-Host ""

    Write-Host "Gateway URL: http://127.0.0.1:3000"

    Write-Host "GATEWAY ROUTER STARTED" `
        -ForegroundColor Green

}
finally {

    Pop-Location
}