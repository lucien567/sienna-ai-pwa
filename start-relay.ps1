$ErrorActionPreference = 'Stop'
$env:DYNAMIC_MIND_TOKEN = [Environment]::GetEnvironmentVariable('DYNAMIC_MIND_TOKEN', 'User')
$env:SIENNA_PYTHON_CHAT_URL = 'http://127.0.0.1:8091/api/chat/stream'
$env:SIENNA_PYTHON_STORAGE_URL = 'http://127.0.0.1:8091/internal/storage'
$env:SIENNA_PYTHON_EVENTS_URL = 'http://127.0.0.1:8091/internal/events'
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
