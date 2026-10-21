[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$ContainerName,
    [Parameter(Mandatory)] [string]$ExpectedSource,
    [Parameter(Mandatory)] [string]$ExpectedImageId,
    [Parameter(Mandatory)] [ValidatePattern('^[a-fA-F0-9]{64}$')] [string]$ExpectedSha256,
    [Parameter(Mandatory)] [string]$ExpectedComposeFile,
    [Parameter(Mandatory)] [string]$ExpectedProjectName,
    [Parameter(Mandatory)] [string]$ExpectedWorkingDirectory,
    [Parameter(Mandatory)] [string]$SnapshotPath,
    [string]$ExpectedTarget = '/app/src/mcp-protocol.js',
    [string]$ExpectedService = 'dynamic-mind',
    [switch]$CaptureOnly
)

$ErrorActionPreference = 'Stop'

function Normalize-WindowsPath([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $dockerDesktopPath = [regex]::Match(
        $Path,
        '^/run/desktop/mnt/host/([A-Za-z])(?:/([^/:\\]+(?:/[^/:\\]+)*))?$'
    )
    if ($dockerDesktopPath.Success) {
        $relativePath = $dockerDesktopPath.Groups[2].Value
        if (-not @($relativePath -split '/' | Where-Object { $_ -eq '.' -or $_ -eq '..' })) {
            $Path = $dockerDesktopPath.Groups[1].Value + ':\' + $relativePath.Replace('/', '\')
        }
    }
    [IO.Path]::GetFullPath($Path).Replace('/', '\').TrimEnd('\').ToLowerInvariant()
}

function Write-Snapshot([hashtable]$Snapshot, [string]$Path) {
    $destination = [IO.Path]::GetFullPath($Path)
    $directory = [IO.Path]::GetDirectoryName($destination)
    [IO.Directory]::CreateDirectory($directory) | Out-Null
    $temporary = Join-Path $directory ('.' + [IO.Path]::GetFileName($destination) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText(
            $temporary,
            ($Snapshot | ConvertTo-Json -Depth 8),
            [Text.UTF8Encoding]::new($false)
        )
        [IO.File]::Move($temporary, $destination, $true)
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
    $destination
}

$expectedSourcePath = Normalize-WindowsPath $ExpectedSource
$expectedComposePath = Normalize-WindowsPath $ExpectedComposeFile
$expectedWorkingDirectory = Normalize-WindowsPath $ExpectedWorkingDirectory
$snapshot = [ordered]@{
    schema = 1
    captured_at = [DateTimeOffset]::Now.ToString('o')
    container = $ContainerName
    expected = [ordered]@{
        image_id = $ExpectedImageId.ToLowerInvariant()
        source = $expectedSourcePath
        target = $ExpectedTarget
        read_only = $true
        file_sha256 = $ExpectedSha256.ToLowerInvariant()
        compose_file = $expectedComposePath
        project = $ExpectedProjectName
        service = $ExpectedService
        working_directory = $expectedWorkingDirectory
    }
    actual = $null
    checks = $null
    capture_error = $null
}

try {
    $inspectOutput = & docker inspect $ContainerName
    if ($LASTEXITCODE -ne 0) { throw 'docker_inspect_failed' }
    $inspect = @($inspectOutput | ConvertFrom-Json)
    if ($inspect.Count -ne 1) { throw 'docker_inspect_count_invalid' }
    $container = $inspect[0]
    $labels = $container.Config.Labels
    $mounts = @($container.Mounts | Where-Object { $null -ne $_ } | ForEach-Object {
        [ordered]@{
            type = [string]$_.Type
            source = [string]$_.Source
            destination = [string]$_.Destination
            rw = [bool]$_.RW
            propagation = [string]$_.Propagation
        }
    })
    $hostMounts = @($container.HostConfig.Mounts | Where-Object { $null -ne $_ } | ForEach-Object {
        [ordered]@{
            type = [string]$_.Type
            source = [string]$_.Source
            target = [string]$_.Target
            read_only = [bool]$_.ReadOnly
            consistency = [string]$_.Consistency
        }
    })
    $binds = @($container.HostConfig.Binds | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) } | ForEach-Object { [string]$_ })
    $networks = @($container.NetworkSettings.Networks.PSObject.Properties.Name)

    $fileHash = ''
    $hashOutput = & docker exec $ContainerName sha256sum $ExpectedTarget
    if ($LASTEXITCODE -eq 0 -and $hashOutput) {
        $fileHash = ([string]$hashOutput).Split()[0].ToLowerInvariant()
    }

    $snapshot.actual = [ordered]@{
        container_id = [string]$container.Id
        image_id = ([string]$container.Image).ToLowerInvariant()
        readonly_rootfs = [bool]$container.HostConfig.ReadonlyRootfs
        cap_drop = @($container.HostConfig.CapDrop)
        security_opt = @($container.HostConfig.SecurityOpt)
        health = [string]$container.State.Health.Status
        project = [string]$labels.'com.docker.compose.project'
        service = [string]$labels.'com.docker.compose.service'
        working_directory = [string]$labels.'com.docker.compose.project.working_dir'
        compose_files = [string]$labels.'com.docker.compose.project.config_files'
        compose_version = [string]$labels.'com.docker.compose.version'
        binds = $binds
        host_config_mounts = $hostMounts
        mounts = $mounts
        networks = $networks
        target_sha256 = $fileHash
    }

    $targetMounts = @($mounts | Where-Object { $_.destination -eq $ExpectedTarget })
    $targetMount = if ($targetMounts.Count -eq 1) { $targetMounts[0] } else { $null }
    $actualSourcePath = if ($targetMount) { Normalize-WindowsPath $targetMount.source } else { '' }
    $bindSuffix = ":${ExpectedTarget}:ro"
    $bindDeclarationMatches = @($binds | Where-Object {
        $_.EndsWith($bindSuffix, [StringComparison]::OrdinalIgnoreCase) -and
        (Normalize-WindowsPath $_.Substring(0, $_.Length - $bindSuffix.Length)) -eq $expectedSourcePath
    }).Count -eq 1
    $hostMountDeclarationMatches = @($hostMounts | Where-Object {
        $_.type -eq 'bind' -and $_.target -eq $ExpectedTarget -and $_.read_only -and
        (Normalize-WindowsPath $_.source) -eq $expectedSourcePath
    }).Count -eq 1
    $actualComposePaths = @(
        ([string]$labels.'com.docker.compose.project.config_files' -split ',') |
            Where-Object { $_ } |
            ForEach-Object { Normalize-WindowsPath $_ }
    )
    $checks = [ordered]@{
        image_id = ([string]$container.Image).ToLowerInvariant() -eq $ExpectedImageId.ToLowerInvariant()
        readonly_rootfs = [bool]$container.HostConfig.ReadonlyRootfs
        target_count = $targetMounts.Count -eq 1
        mount_type = $null -ne $targetMount -and $targetMount.type -eq 'bind'
        mount_read_only = $null -ne $targetMount -and -not $targetMount.rw
        source_path = $null -ne $targetMount -and $actualSourcePath -eq $expectedSourcePath
        host_declaration = $bindDeclarationMatches -or $hostMountDeclarationMatches
        target_sha256 = $fileHash -eq $ExpectedSha256.ToLowerInvariant()
        compose_project = [string]$labels.'com.docker.compose.project' -eq $ExpectedProjectName
        compose_service = [string]$labels.'com.docker.compose.service' -eq $ExpectedService
        compose_file = $actualComposePaths.Count -eq 1 -and $actualComposePaths[0] -eq $expectedComposePath
        working_directory = (Normalize-WindowsPath ([string]$labels.'com.docker.compose.project.working_dir')) -eq $expectedWorkingDirectory
    }
    $checks.all_passed = @($checks.GetEnumerator() | Where-Object { $_.Key -ne 'all_passed' -and -not $_.Value }).Count -eq 0
    $snapshot.checks = $checks
} catch {
    $snapshot.capture_error = $_.Exception.Message
}

$saved = Write-Snapshot $snapshot $SnapshotPath
Write-Output "snapshot=$saved"

if ($CaptureOnly) { return }
if ($snapshot.capture_error) { throw "gateway mount capture failed: $($snapshot.capture_error)" }
if (-not $snapshot.checks.all_passed) {
    $failed = @($snapshot.checks.GetEnumerator() | Where-Object { $_.Key -ne 'all_passed' -and -not $_.Value } | ForEach-Object { $_.Key })
    throw ('gateway mount validation failed: ' + ($failed -join ', '))
}
