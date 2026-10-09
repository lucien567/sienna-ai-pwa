$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$envPath = Join-Path $projectRoot '.env'

if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
  throw "Missing $envPath"
}

function Read-PlainPassword([string]$Prompt) {
  $secure = Read-Host $Prompt -AsSecureString
  $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try {
    return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
  } finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
  }
}

$password = Read-PlainPassword 'Enter the new home password'
$confirmation = Read-PlainPassword 'Enter it again'
if ($password -cne $confirmation) { throw 'The two passwords do not match.' }
if ($password.Length -lt 12 -or $password.Length -gt 128 -or $password -notmatch '^[!-~]+$') {
  throw 'Use 12-128 ASCII letters, numbers, or symbols without spaces.'
}

$lines = Get-Content -LiteralPath $envPath -Encoding UTF8
$replacement = "RELAY_SECRET=$password"
$found = $false
$updated = foreach ($line in $lines) {
  if ($line -match '^\s*RELAY_SECRET\s*=') {
    $found = $true
    $replacement
  } else {
    $line
  }
}
if (-not $found) { $updated = @($replacement) + $updated }
Set-Content -LiteralPath $envPath -Value $updated -Encoding UTF8

Stop-ScheduledTask -TaskName 'Sienna AI Relay' -ErrorAction SilentlyContinue
$listener = Get-NetTCPConnection -State Listen -LocalPort 8787 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
  $relayProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)"
  if ($relayProcess.CommandLine -notmatch 'uvicorn server\.main:app') {
    throw 'Port 8787 is owned by an unexpected process; refusing to stop it.'
  }
  Stop-Process -Id $listener.OwningProcess -Force
}
Start-ScheduledTask -TaskName 'Sienna AI Relay'
$deadline = (Get-Date).AddSeconds(20)
do {
  Start-Sleep -Milliseconds 500
  $listener = Get-NetTCPConnection -State Listen -LocalPort 8787 -ErrorAction SilentlyContinue
} until ($listener -or (Get-Date) -gt $deadline)
if (-not $listener) { throw 'The relay did not restart on port 8787.' }
$password = $null
$confirmation = $null
Write-Host 'Home password changed. The service is restarting.' -ForegroundColor Green
