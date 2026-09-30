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
$relayPort = if ($env:RELAY_PORT) { $env:RELAY_PORT } else { '8787' }
$nodePort = if ($env:SIENNA_NODE_PORT) { $env:SIENNA_NODE_PORT } else { '8092' }
$env:RELAY_PORT = $relayPort
$env:SIENNA_NODE_PORT = $nodePort
$env:SIENNA_NODE_INTERNAL_URL = "http://127.0.0.1:$nodePort/internal"
$secretBytes = New-Object byte[] 32
$random = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $random.GetBytes($secretBytes) } finally { $random.Dispose() }
$env:SIENNA_INTERNAL_SECRET = -join ($secretBytes | ForEach-Object { $_.ToString('x2') })
$env:SIENNA_DB_PATH = if ($env:RELAY_DB) { $env:RELAY_DB } else { "$PSScriptRoot\backend\relay.db" }
$env:SIENNA_UPLOAD_DIR = if ($env:RELAY_UPLOAD_DIR) { $env:RELAY_UPLOAD_DIR } else { "$PSScriptRoot\backend\uploads" }
$node = Start-Process `
  -FilePath 'C:\Program Files\nodejs\node.exe' `
  -ArgumentList @("--env-file-if-exists=$PSScriptRoot\.env", "$PSScriptRoot\backend\server.mjs") `
  -WorkingDirectory $PSScriptRoot `
  -WindowStyle Hidden `
  -PassThru

$relayExitCode = 1
try {
  $ready = $false
  for ($attempt = 0; $attempt -lt 40; $attempt++) {
    try {
      $ready = (Invoke-RestMethod `
        -Uri "http://127.0.0.1:$nodePort/internal/health" `
        -Headers @{ 'X-Sienna-Internal' = $env:SIENNA_INTERNAL_SECRET } `
        -TimeoutSec 1).ok
      if ($ready) { break }
    } catch {
      Start-Sleep -Milliseconds 250
    }
  }
  if (-not $ready) { throw 'Node executor did not become ready.' }

  & "$PSScriptRoot\.venv\Scripts\python.exe" -m uvicorn server.main:app --host 127.0.0.1 --port $relayPort
  $relayExitCode = $LASTEXITCODE
} finally {
  if ($node -and -not $node.HasExited) { Stop-Process -Id $node.Id }
}

exit $relayExitCode
