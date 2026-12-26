param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-f]{64}$')]
    [string] $OriginalTxId
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$scripts = Join-Path $repo 'blockchain/network/scripts'
$report = Join-Path $repo 'docs/reports/网关与部署.md'
$collector = Join-Path $PSScriptRoot 'collect-05-order-evidence.ps1'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$runId = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$relativeLog = "runtime/test-reports/05/init-replay-$runId"
$logDir = Join-Path $repo $relativeLog
$log = Join-Path $logDir 'initialize-replay.log'

function Get-WalletSnapshot {
    $output = @(& $collector -Phase before 6>&1 | ForEach-Object { $_.ToString() })
    $saved = @($output | Where-Object { $_.StartsWith('EVIDENCE_SAVED=') })
    if ($saved.Count -ne 1) { throw 'The wallet collector did not produce one snapshot.' }
    $path = $saved[0].Substring('EVIDENCE_SAVED='.Length)
    return (Get-Content -Raw -Encoding UTF8 -LiteralPath $path | ConvertFrom-Json)
}

$source = [IO.File]::ReadAllText((Join-Path $scripts 'initialize-finance.sh'), $utf8)
$oldKey = '(?<![\w-])finance-initialize-v1(?![\w-])'
$replay = [regex]::Replace($source, $oldKey, 'initialize-finance-v1')
foreach ($value in @('initialize-finance-v1', 'SVC-AI-REVIEWER', 'USR-005')) {
    if (-not $replay.Contains($value)) {
        throw "Confirm the initializer's actual key and payload before replay. Missing: $value"
    }
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$name = "finance-init-replay-$runId.sh"
$temp = Join-Path $scripts $name

Push-Location $repo
try {
    $before = Get-WalletSnapshot
    [IO.File]::WriteAllText($temp, ($replay -replace "`r`n", "`n"), $utf8)

    . (Join-Path $scripts 'network-common.ps1')
    Initialize-NetworkManagement
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        Invoke-FabricScript -ScriptName $name 2>&1 6>&1 |
            ForEach-Object { $_.ToString() } |
            Tee-Object -FilePath $log | Out-Host
        $invokeExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($invokeExit -ne 0) {
        throw "Fabric CLI exited with code $invokeExit. See $log"
    }

    $after = Get-WalletSnapshot
    [IO.File]::WriteAllText(
        (Join-Path $logDir 'wallets.json'),
        ([ordered]@{ before = $before; after = $after } | ConvertTo-Json -Depth 15),
        $utf8
    )

    foreach ($walletId in @('USR-001', 'USR-002', 'ORG-002', 'ORG-003')) {
        $old = $before.wallets.PSObject.Properties[$walletId].Value
        $new = $after.wallets.PSObject.Properties[$walletId].Value
        if ($null -eq $old -or $null -eq $new -or
            $old.available_balance -ne $new.available_balance -or
            $old.frozen_balance -ne $new.frozen_balance) {
            throw "Unexpected balance change for $walletId. See $logDir"
        }
    }

    $originalReturned = Select-String -LiteralPath $log -SimpleMatch 'Chaincode invoke successful' |
        Where-Object { $_.Line.Contains($OriginalTxId) }
    if (-not $originalReturned) {
        throw "Balances match, but the invoke output did not confirm the original transaction. See $log"
    }

    $entry = @(
        '',
        "## 受限初始化同键重放 $runId",
        '',
        '- 使用 Org4 离线初始化身份和原幂等键 `initialize-finance-v1` 提交。',
        "- 调用返回原交易 ``$OriginalTxId``，其回执此前已核对为第 11 块 ``VALID``。",
        '- 四个钱包的可用和冻结余额在重放前后均一致。',
        "- 原始日志与余额快照：$relativeLog/"
    ) -join "`r`n"
    [IO.File]::AppendAllText($report, $entry + "`r`n", $utf8)
    Write-Host 'FINANCE_INIT_REPLAY=PASS'
    Write-Host "Logs: $logDir"
} finally {
    Remove-Item -LiteralPath $temp -ErrorAction SilentlyContinue
    Pop-Location
}