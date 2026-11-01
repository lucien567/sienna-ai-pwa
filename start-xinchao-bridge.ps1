$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$envFile = Join-Path $PSScriptRoot '.env'
if (Test-Path -LiteralPath $envFile) {
  foreach ($line in Get-Content -LiteralPath $envFile -Encoding UTF8) {
    if ($line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') { continue }
    $name = $Matches[1]
    $value = $Matches[2].Trim()
    if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
      $value = $value.Substring(1, $value.Length - 2)
    }
    if (-not [Environment]::GetEnvironmentVariable($name, 'Process')) {
      [Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }
  }
}

$bridgeRoot = Join-Path $PSScriptRoot 'vendor\xinchao-nian\bridge'
$bridgeCli = Join-Path $bridgeRoot 'src\cli.js'
if (-not (Test-Path -LiteralPath $bridgeCli -PathType Leaf)) {
  throw 'Xinchao Runtime Bridge is not initialized. Run: git submodule update --init --recursive'
}

$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { throw 'Node.js 20+ is required for Xinchao Runtime Bridge.' }

$machineToken = [Environment]::GetEnvironmentVariable('XINCHAO_BRIDGE_MACHINE_TOKEN', 'Process')
$webhookToken = [Environment]::GetEnvironmentVariable('XINCHAO_BRIDGE_WEBHOOK_TOKEN', 'Process')
if (-not $machineToken -or $machineToken.Length -lt 24) {
  throw 'XINCHAO_BRIDGE_MACHINE_TOKEN must contain at least 24 characters.'
}
if (-not $webhookToken -or $webhookToken.Length -lt 24) {
  throw 'XINCHAO_BRIDGE_WEBHOOK_TOKEN must contain at least 24 characters.'
}

if ($machineToken -eq $webhookToken) {
  throw 'Bridge machine token and webhook token must be different.'
}

$xinchaoUrl = [Environment]::GetEnvironmentVariable('XINCHAO_URL', 'Process')
if (-not $xinchaoUrl) { $xinchaoUrl = 'http://127.0.0.1:18110' }
$relayPort = if ($env:RELAY_PORT) { $env:RELAY_PORT } else { '8787' }
$relaySecret = [Environment]::GetEnvironmentVariable('RELAY_SECRET', 'Process')
if (-not $relaySecret) { throw 'RELAY_SECRET is required. Start Home with the same .env first.' }

try {
  Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:$relayPort/relay/healthz" -Headers @{ Authorization = "Bearer $relaySecret" } -TimeoutSec 3 | Out-Null
} catch {
  throw 'Home is not reachable. Start start-relay.ps1 before starting the Xinchao Runtime Bridge.'
}

$env:XINCHAO_BRIDGE_BASE_URL = $xinchaoUrl.TrimEnd('/')
$env:XINCHAO_BRIDGE_INJECTOR_MODE = 'webhook'
$env:XINCHAO_BRIDGE_WEBHOOK_URL = "http://127.0.0.1:$relayPort/xinchao/wake"
$env:XINCHAO_BRIDGE_ACCEPT_SELF_SIGNALS = 'true'

Write-Host 'Starting vendored Xinchao Runtime Bridge (webhook mode)...'
& $node.Source $bridgeCli run
exit $LASTEXITCODE
