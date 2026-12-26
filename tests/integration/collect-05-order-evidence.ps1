param(
    [ValidateSet('before', 'after')]
    [string] $Phase = 'before',
    [string] $OrderId
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$utf8 = [System.Text.UTF8Encoding]::new($false)
$config = [IO.File]::ReadAllText((Join-Path $root 'runtime/gateway/config/actors.env'), $utf8).Trim()
$match = [regex]::Match($config, "^GATEWAY_ACTOR_TOKENS='(.+)'$")
if (-not $match.Success) { throw 'Invalid gateway actor configuration.' }
$tokens = $match.Groups[1].Value | ConvertFrom-Json

function Read-Gateway($actor, $path) {
    $entry = $tokens.PSObject.Properties[$actor]
    if ($null -eq $entry -or -not $entry.Value) { throw "Missing gateway actor: $actor" }
    $headers = @{ Authorization = "Bearer $($entry.Value)" }
    $response = Invoke-RestMethod -TimeoutSec 15 `
        -Uri ('http://127.0.0.1:3000/api/v1' + $path) -Headers $headers
    if ($response.code -ne 0) { throw "Gateway query failed: $path" }
    return $response.data
}

$wallets = [ordered]@{
    'USR-001' = Read-Gateway 'USR-001' '/wallets/USR-001'
    'USR-002' = Read-Gateway 'USR-002' '/wallets/USR-002'
    'ORG-002' = Read-Gateway 'USR-003' '/wallets/ORG-002'
    'ORG-003' = Read-Gateway 'USR-004' '/wallets/ORG-003'
}
$record = [ordered]@{
    captured_at = (Get-Date).ToString('o')
    phase = $Phase
    wallets = $wallets
}

if ($Phase -eq 'after') {
    if ($OrderId -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$') {
        throw 'Provide the application order ID with -OrderId.'
    }

    $orderPath = "/orders/$OrderId"
    $order = Read-Gateway 'USR-001' $orderPath
    $record['order'] = $order
    $record['transactions'] = [ordered]@{}

    if ($order.escrow_tx_id) {
        $record.transactions['escrow'] = Read-Gateway 'USR-001' "/ledger/transactions/$($order.escrow_tx_id)"
    }
    if ($order.settlement_tx_id) {
        $settlement = Read-Gateway 'USR-001' "$orderPath/settlement"
        $record['settlement'] = $settlement
        $record['review'] = Read-Gateway 'USR-001' "/reviews/$($settlement.review_id)"
        $record.transactions['settlement'] = Read-Gateway 'USR-001' "/ledger/transactions/$($order.settlement_tx_id)"
    }
}

$directory = Join-Path $root 'runtime/test-reports/05/app-evidence'
New-Item -ItemType Directory -Path $directory -Force | Out-Null
$name = (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '-' + $Phase + '.json'
$file = Join-Path $directory $name
[IO.File]::WriteAllText($file, ($record | ConvertTo-Json -Depth 30) + "`r`n", $utf8)
Write-Host "EVIDENCE_SAVED=$file"