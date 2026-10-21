$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$envFile = Join-Path $PSScriptRoot '.env'
$xinchaoUrlFromFile = $null
$relaySecretFromFile = $null
if (Test-Path -LiteralPath $envFile) {
  foreach ($line in Get-Content -LiteralPath $envFile -Encoding UTF8) {
    if ($line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') { continue }
    $name = $Matches[1]
    $value = $Matches[2].Trim()
    if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
      $value = $value.Substring(1, $value.Length - 2)
    }
    if ($name -eq 'XINCHAO_URL') {
      $xinchaoUrlFromFile = $value
      continue
    }
    if ($name -eq 'RELAY_SECRET') {
      $relaySecretFromFile = $value
      continue
    }
    if (-not [Environment]::GetEnvironmentVariable($name, 'Process')) {
      [Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }
  }
}
if ($null -ne $relaySecretFromFile) { $env:RELAY_SECRET = $relaySecretFromFile }
$mindUrl = [Environment]::GetEnvironmentVariable('XINCHAO_URL', 'User')
if (-not $mindUrl) { $mindUrl = [Environment]::GetEnvironmentVariable('XINCHAO_URL', 'Machine') }
if (-not $mindUrl) { $mindUrl = $xinchaoUrlFromFile }
if (-not $mindUrl) { $mindUrl = 'http://127.0.0.1:18110' }
$env:XINCHAO_URL = $mindUrl
$mindToken = [Environment]::GetEnvironmentVariable('DYNAMIC_MIND_TOKEN', 'User')
if ($mindToken) { $env:DYNAMIC_MIND_TOKEN = $mindToken }
if (-not $env:CODEX_BIN) {
  $codexCommand = Get-Command codex -ErrorAction SilentlyContinue
  if ($codexCommand) {
    $env:CODEX_BIN = $codexCommand.Source
  } else {
    $codexPackage = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue
    $codexCandidate = if ($codexPackage) { Join-Path $codexPackage.InstallLocation 'app\resources\codex.exe' }
    if ($codexCandidate -and (Test-Path -LiteralPath $codexCandidate -PathType Leaf)) {
      $env:CODEX_BIN = $codexCandidate
    }
  }
}
$relayPort = if ($env:RELAY_PORT) { $env:RELAY_PORT } else { '8787' }
$env:RELAY_PORT = $relayPort
$env:SIENNA_DB_PATH = if ($env:RELAY_DB) { $env:RELAY_DB } else { "$PSScriptRoot\backend\relay.db" }
$env:SIENNA_UPLOAD_DIR = if ($env:RELAY_UPLOAD_DIR) { $env:RELAY_UPLOAD_DIR } else { "$PSScriptRoot\backend\uploads" }
& "$PSScriptRoot\.venv\Scripts\python.exe" -m uvicorn server.main:app --host 127.0.0.1 --port $relayPort
exit $LASTEXITCODE
