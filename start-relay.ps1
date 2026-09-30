$ErrorActionPreference = 'Stop'
$envFile = Join-Path $PSScriptRoot '.env'
if (Test-Path -LiteralPath $envFile) {
  foreach ($line in Get-Content -LiteralPath $envFile) {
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
$mindToken = [Environment]::GetEnvironmentVariable('DYNAMIC_MIND_TOKEN', 'User')
if ($mindToken) { $env:DYNAMIC_MIND_TOKEN = $mindToken }
$env:SIENNA_PYTHON_STORAGE_URL = 'http://127.0.0.1:8091/internal/storage'
$env:SIENNA_PYTHON_EVENTS_URL = 'http://127.0.0.1:8091/internal/events'
$env:SIENNA_PYTHON_REPLIES_URL = 'http://127.0.0.1:8091/internal/replies'
$relayPort = if ($env:RELAY_PORT) { $env:RELAY_PORT } else { '8787' }
$env:SIENNA_NODE_INTERNAL_URL = "http://127.0.0.1:$relayPort/internal"
$env:SIENNA_INTERNAL_SECRET = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SIENNA_DB_PATH = if ($env:RELAY_DB) { $env:RELAY_DB } else { "$PSScriptRoot\backend\relay.db" }
$env:SIENNA_UPLOAD_DIR = if ($env:RELAY_UPLOAD_DIR) { $env:RELAY_UPLOAD_DIR } else { "$PSScriptRoot\backend\uploads" }
$python = Start-Process `
  -FilePath "$PSScriptRoot\.venv\Scripts\python.exe" `
  -ArgumentList @('-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', '8091') `
  -WorkingDirectory $PSScriptRoot `
  -WindowStyle Hidden `
  -PassThru

try {
  $ready = $false
  for ($attempt = 0; $attempt -lt 40; $attempt++) {
    try {
      $ready = (Invoke-RestMethod 'http://127.0.0.1:8091/health' -TimeoutSec 1).ok
      if ($ready) { break }
    } catch {
      Start-Sleep -Milliseconds 250
    }
  }
  if (-not $ready) { throw 'FastAPI backend did not become ready.' }

  & 'C:\Program Files\nodejs\node.exe' --env-file-if-exists="$PSScriptRoot\.env" "$PSScriptRoot\backend\server.mjs"
  $relayExitCode = $LASTEXITCODE
} finally {
  if ($python -and -not $python.HasExited) { Stop-Process -Id $python.Id }
}

exit $relayExitCode
