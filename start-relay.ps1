$ErrorActionPreference = 'Stop'
$env:DYNAMIC_MIND_TOKEN = [Environment]::GetEnvironmentVariable('DYNAMIC_MIND_TOKEN', 'User')
& 'C:\Program Files\nodejs\node.exe' --env-file-if-exists="$PSScriptRoot\.env" "$PSScriptRoot\backend\server.mjs"
exit $LASTEXITCODE
