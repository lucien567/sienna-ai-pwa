$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$verifier = Join-Path $root 'verify_gateway_mount.ps1'
$fixture = Join-Path $root 'fixtures\docker-desktop-inspect.json'
$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ('mv2-mount-verifier-' + [guid]::NewGuid().ToString('N'))
$expectedHash = '6a32ab16d730eb3cf0135f786b1f3a1af80482b3c460f0a231a613eca59f725b'
$wrongHash = '0' * 64

function global:docker {
    if ($args[0] -eq 'inspect') {
        $global:MountVerifierInspectJson
        $global:LASTEXITCODE = 0
        return
    }
    if ($args[0] -eq 'exec') {
        "$global:MountVerifierTargetHash  /app/src/mcp-protocol.js"
        $global:LASTEXITCODE = 0
        return
    }
    throw "unexpected docker arguments: $args"
}

function Invoke-Case(
    [string]$Name,
    [string]$ActualSource,
    [string]$ActualHash,
    [string[]]$ExpectedFailures
) {
    $inspect = @(Get-Content -Raw -LiteralPath $fixture | ConvertFrom-Json)
    $target = @($inspect[0].Mounts | Where-Object { $_.Destination -eq '/app/src/mcp-protocol.js' })[0]
    $target.Source = $ActualSource
    $inspect[0].HostConfig.Binds[2] = "${ActualSource}:/app/src/mcp-protocol.js:ro"
    $global:MountVerifierInspectJson = $inspect | ConvertTo-Json -Depth 10
    $global:MountVerifierTargetHash = $ActualHash
    $snapshotPath = Join-Path $tempRoot "$Name.json"
    $threw = $false
    try {
        & $verifier `
            -ContainerName 'fixture-container' `
            -ExpectedSource 'D:\Codex\xinchao-nian-lab\xinchao\src\mcp-protocol.js' `
            -ExpectedImageId 'sha256:fe4c35c4f42ceceaadff802a375d9824d120efe81b4b80b157459c097ec7c434' `
            -ExpectedSha256 $expectedHash `
            -ExpectedComposeFile 'D:\Codex\xinchao-nian-lab\compose.yaml' `
            -ExpectedProjectName 'xinchao-nian-lab' `
            -ExpectedWorkingDirectory 'D:\Codex\xinchao-nian-lab' `
            -SnapshotPath $snapshotPath
    } catch {
        $threw = $true
    }

    $snapshot = Get-Content -Raw -LiteralPath $snapshotPath | ConvertFrom-Json
    $actualFailures = @(
        $snapshot.checks.PSObject.Properties |
            Where-Object { $_.Name -ne 'all_passed' -and -not $_.Value } |
            ForEach-Object { $_.Name }
    )
    if (@($ExpectedFailures).Count -eq 0) {
        if ($threw -or -not $snapshot.checks.all_passed) { throw "$Name should pass" }
    } else {
        if (-not $threw -or $snapshot.checks.all_passed) { throw "$Name should fail closed" }
        if ((Compare-Object $ExpectedFailures $actualFailures).Count -ne 0) {
            throw "$Name failures differ: $($actualFailures -join ', ')"
        }
    }
}

try {
    [IO.Directory]::CreateDirectory($tempRoot) | Out-Null
    Invoke-Case 'snapshot-positive' `
        '/run/desktop/mnt/host/d/Codex/xinchao-nian-lab/xinchao/src/mcp-protocol.js' `
        $expectedHash @()
    Invoke-Case 'wrong-drive' `
        '/run/desktop/mnt/host/e/Codex/xinchao-nian-lab/xinchao/src/mcp-protocol.js' `
        $expectedHash @('source_path', 'host_declaration')
    Invoke-Case 'wrong-path' `
        '/run/desktop/mnt/host/d/Codex/xinchao-nian-lab/xinchao/src/not-the-overlay.js' `
        $expectedHash @('source_path', 'host_declaration')
    Invoke-Case 'wrong-hash' `
        '/run/desktop/mnt/host/d/Codex/xinchao-nian-lab/xinchao/src/mcp-protocol.js' `
        $wrongHash @('target_sha256')
    Write-Output 'verify_gateway_mount tests: 4 passed'
} finally {
    $resolvedTempRoot = [IO.Path]::GetFullPath($tempRoot)
    $resolvedTempBase = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    if ($resolvedTempRoot.StartsWith($resolvedTempBase, [StringComparison]::OrdinalIgnoreCase) -and
        [IO.Path]::GetFileName($resolvedTempRoot).StartsWith('mv2-mount-verifier-', [StringComparison]::Ordinal)) {
        Remove-Item -LiteralPath $resolvedTempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item Function:\global:docker -ErrorAction SilentlyContinue
    Remove-Variable MountVerifierInspectJson -Scope Global -ErrorAction SilentlyContinue
    Remove-Variable MountVerifierTargetHash -Scope Global -ErrorAction SilentlyContinue
}
