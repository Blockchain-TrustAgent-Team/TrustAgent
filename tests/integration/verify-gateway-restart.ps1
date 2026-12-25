param(
    [Parameter(Mandatory = $true)]
    [string] $OrderId
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$collector = Join-Path $PSScriptRoot 'collect-05-order-evidence.ps1'
$report = Join-Path $repo 'docs/reports/网关与部署.md'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$runId = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$logDir = Join-Path $repo "runtime/test-reports/05/gateway-restart-$runId"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

function Read-SettledOrder {
    $output = @(& $collector -Phase after -OrderId $OrderId 6>&1 |
        ForEach-Object { $_.ToString() })
    $saved = @($output | Where-Object { $_.StartsWith('EVIDENCE_SAVED=') })
    if ($saved.Count -ne 1) { throw 'The collector did not save an order snapshot.' }

    $path = $saved[0].Substring('EVIDENCE_SAVED='.Length)
    $data = Get-Content -Raw -Encoding UTF8 -LiteralPath $path | ConvertFrom-Json
    if ($data.order.order_id -ne $OrderId -or $data.order.status -ne 'SETTLED' -or
        $data.order.escrow_amount -ne 0 -or $data.settlement.status -ne 'SETTLED' -or
        $data.review.status -ne 'APPROVED' -or $data.review.review_policy -ne 'BUYER_V1') {
        throw "Unexpected settled order state. Evidence: $path"
    }

    $votes = @($data.review.votes)
    if ($votes.Count -ne 1 -or $votes[0].role -ne 'CLIENT' -or
        $votes[0].decision -ne 'APPROVE' -or
        $votes[0].tx_id -ne $data.order.settlement_tx_id) {
        throw "Unexpected closing vote. Evidence: $path"
    }

    $transactions = [ordered]@{}
    foreach ($name in @('escrow', 'settlement')) {
        $tx = $data.transactions.$name
        if ($tx.validation_status -ne 'VALID' -or [string]$tx.block_number -notmatch '^[0-9]+$' -or
            $tx.tx_id -ne $tx.original_receipt.original_tx_id) {
            throw "Missing or invalid $name receipt. Evidence: $path"
        }
        $transactions[$name] = [ordered]@{
            tx_id = $tx.tx_id
            block = $tx.block_number
            status = $tx.validation_status
        }
    }

    $wallets = [ordered]@{}
    foreach ($id in @('USR-001', 'USR-002', 'ORG-002', 'ORG-003')) {
        $wallet = $data.wallets.PSObject.Properties[$id].Value
        if ($null -eq $wallet) { throw "Missing wallet $id. Evidence: $path" }
        $wallets[$id] = @($wallet.available_balance, $wallet.frozen_balance)
    }

    return [pscustomobject]@{
        path = $path
        state = [ordered]@{
            order_id = $data.order.order_id
            total_amount = $data.order.total_amount
            review_id = $data.review.review_id
            settlement_id = $data.settlement.settlement_id
            manifest_hash = $data.review.artifact_manifest_hash
            manifest = @($data.review.manifest | Sort-Object artifact_id | ForEach-Object {
                "$($_.artifact_id)/$($_.version)/$($_.sha256)"
            })
            distributions = @($data.settlement.distributions | Sort-Object org_id | ForEach-Object {
                "$($_.org_id)/$($_.amount)"
            })
            closing_voter = $votes[0].voter_id
            transactions = $transactions
            wallets = $wallets
        }
    }
}

$before = Read-SettledOrder

docker restart trustagent-gateway
if ($LASTEXITCODE -ne 0) { throw 'Gateway restart failed.' }

$deadline = (Get-Date).AddSeconds(45)
do {
    $health = docker inspect --format '{{.State.Health.Status}}' trustagent-gateway
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect gateway health.' }
    if ($health -eq 'healthy') { break }
    Start-Sleep -Seconds 2
} while ((Get-Date) -lt $deadline)
if ($health -ne 'healthy') { throw "Gateway health after restart: $health" }

$after = Read-SettledOrder
$beforeJson = $before.state | ConvertTo-Json -Depth 12 -Compress
$afterJson = $after.state | ConvertTo-Json -Depth 12 -Compress
$evidenceLog = Join-Path $logDir 'restart-evidence.json'
$record = [ordered]@{ before = $before; after = $after }
[IO.File]::WriteAllText($evidenceLog, ($record | ConvertTo-Json -Depth 15), $utf8)

if ($beforeJson -cne $afterJson) {
    throw "Order evidence changed after restart. See $evidenceLog"
}

$entry = @(
    '',
    "## 网关重启后回查 $runId",
    '',
    "- 重启网关并等待容器恢复 healthy 后，重新查询订单 ``$OrderId``。",
    '- 订单结算状态、买家同意票、5 项存证、组织分账和四钱包余额均与重启前一致。',
    "- 托管与结算仍返回原交易，区块分别为 $($after.state.transactions.escrow.block) 和 $($after.state.transactions.settlement.block)，均为 VALID。",
    "- 回查对照：runtime/test-reports/05/gateway-restart-$runId/restart-evidence.json"
) -join "`r`n"
[IO.File]::AppendAllText($report, $entry + "`r`n", $utf8)
Write-Host 'APP_RESTART_LOOKUP=PASS'
Write-Host "Evidence: $evidenceLog"