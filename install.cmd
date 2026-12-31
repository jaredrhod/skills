@echo off
setlocal DisableDelayedExpansion
set "CORE_MEMORY_BOOTSTRAP_FILE=%~f0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command "$body=[IO.File]::ReadAllText($env:CORE_MEMORY_BOOTSTRAP_FILE); & ([scriptblock]::Create(($body -split '(?m)^# CORE_MEMORY_POWERSHELL\r?$',2)[1]))"
exit /b %errorlevel%
# CORE_MEMORY_POWERSHELL
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$packageSha = 'd17bbf9c17340ca3fa043ae3497d5a91e24b550a1436fef0bece36414b099831'
$downloadUrl = if ($env:CORE_MEMORY_DOWNLOAD_URL) { $env:CORE_MEMORY_DOWNLOAD_URL } else { 'https://github.com/jaredrhod/skills/releases/download/core-memory-eb1e287fc3c7/core-memory.zip' }
$downloadRoot = if ($env:CORE_MEMORY_DOWNLOAD_ROOT) { $env:CORE_MEMORY_DOWNLOAD_ROOT } else { Join-Path $env:USERPROFILE '.local\share\core-memory\downloads' }
$work = $null
$downloadLock = $null
$clientExit = 1

function Find-Agent([string]$Name) {
    foreach ($command in @(Get-Command $Name -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if ([IO.Path]::GetExtension($command.Source) -in @('.exe', '.cmd')) { return $command.Source }
    }
    return $null
}

function Save-Download([string]$Address, [string]$Destination) {
    Add-Type -AssemblyName System.Net.Http
    $uri = [Uri]$Address
    $localMirror = $uri.Scheme -eq 'http' -and $uri.Host -eq '127.0.0.1'
    if ($uri.Scheme -ne 'https' -and -not $localMirror) { throw 'The download must use HTTPS; only a local loopback test mirror may use HTTP.' }
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $http = New-Object System.Net.Http.HttpClient($handler)
    $http.Timeout = [TimeSpan]::FromSeconds(180)
    try {
        for ($redirect = 0; $redirect -le 5; $redirect++) {
            $response = $http.GetAsync($uri).GetAwaiter().GetResult()
            try {
                if ([int]$response.StatusCode -in @(301, 302, 303, 307, 308)) {
                    if ($localMirror -or -not $response.Headers.Location) { throw 'The download returned an unexpected redirect.' }
                    $uri = New-Object Uri($uri, $response.Headers.Location)
                    if ($uri.Scheme -ne 'https') { throw 'The download tried to redirect away from HTTPS.' }
                    continue
                }
                $response.EnsureSuccessStatusCode() | Out-Null
                $output = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew)
                try { $response.Content.CopyToAsync($output).GetAwaiter().GetResult() } finally { $output.Dispose() }
                return
            } finally { $response.Dispose() }
        }
        throw 'The download redirected too many times.'
    } finally { $http.Dispose(); $handler.Dispose() }
}

function Tree-Files([string]$Root) {
    $pending = New-Object 'System.Collections.Generic.Stack[string]'
    $pending.Push($Root)
    while ($pending.Count) {
        foreach ($item in Get-ChildItem -LiteralPath $pending.Pop() -Force) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'The existing download contains a link. It was preserved.' }
            if ($item.PSIsContainer) {
                if ($item.Name -notin @('__pycache__', '.claude')) { $pending.Push($item.FullName) }
            } elseif ($item.Name -ne '.DS_Store') { $item }
        }
    }
}

try {
    if (-not $env:USERPROFILE -or -not (Test-Path -LiteralPath $env:USERPROFILE -PathType Container)) { throw 'Your home folder could not be found.' }
    $env:PATH = $env:PATH + ';' + (Join-Path $env:USERPROFILE '.local\bin')
    $client = Find-Agent 'claude'
    $harness = 'claude-code'
    $label = 'Claude Code'
    if (-not $client) { throw 'Install Claude Code and sign in, then run this command again. See https://code.claude.com/docs/en/setup' }
    $downloadRoot = [IO.Path]::GetFullPath($downloadRoot)
    $profileRoot = [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\') + '\'
    if (-not $downloadRoot.StartsWith($profileRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'The download folder must be inside your home folder.' }
    $cursor = $profileRoot.TrimEnd('\')
    foreach ($component in $downloadRoot.Substring($profileRoot.Length).Split('\')) {
        $cursor = Join-Path $cursor $component
        if (Test-Path -LiteralPath $cursor) {
            $rootItem = Get-Item -LiteralPath $cursor -Force
            if (-not $rootItem.PSIsContainer -or ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'The download path must contain only regular directories inside your home folder.' }
        } else { New-Item -ItemType Directory -Path $cursor | Out-Null }
    }
    try { $downloadLock = [IO.File]::Open((Join-Path $downloadRoot ('.' + $packageSha + '.lock')), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
    catch { throw 'Another download is using this location. Let it finish, then retry.' }
    $work = Join-Path $downloadRoot ('.incoming-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    $archive = Join-Path $work 'core-memory.zip'
    Write-Host "Downloading Core Memory for $label..."
    Save-Download $downloadUrl $archive
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $packageSha) { throw 'The download checksum did not match. Nothing was extracted or installed.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $names = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
        if ($zip.Entries.Count -eq 0) { throw 'The package is empty.' }
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            if (-not $name.StartsWith('core-memory/', [StringComparison]::Ordinal) -or $name -notmatch '^[A-Za-z0-9_./-]+$' -or $name -match '(^|/)\.\.?(/|$)|//|\.(/|$)') { throw 'The package contains an unsafe path.' }
            foreach ($segment in $name.Split('/')) {
                if ($segment -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)') { throw 'The package contains a reserved Windows path.' }
            }
            if (-not $names.Add($name)) { throw 'The package contains duplicate paths.' }
            $kind = ($entry.ExternalAttributes -shr 16) -band 0xF000
            if ($kind -notin @(0, 0x8000, 0x4000)) { throw 'The package contains a link or special file.' }
        }
    } finally { $zip.Dispose() }
    $unpacked = Join-Path $work 'unpacked'
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $unpacked)
    $incoming = Join-Path $unpacked 'core-memory'
    foreach ($required in @('README.md', 'jaredrhod_vault_setup\SKILL.md', 'jaredrhod_vault_setup\PROGRAM.md')) {
        if (-not (Test-Path -LiteralPath (Join-Path $incoming $required) -PathType Leaf)) { throw 'The package is missing its setup instructions.' }
    }
    $destination = Join-Path $downloadRoot $packageSha
    $package = Join-Path $destination 'core-memory'
    if (Test-Path -LiteralPath $destination) {
        if (-not (Test-Path -LiteralPath $destination -PathType Container) -or -not (Test-Path -LiteralPath $package -PathType Container) -or -not (Test-Path -LiteralPath (Join-Path $destination 'package.sha256') -PathType Leaf)) { throw "An incomplete or unrecognized folder exists at $destination. It was preserved; move it aside before retrying." }
        foreach ($path in @($destination, $package, (Join-Path $destination 'package.sha256'))) {
            $item = Get-Item -LiteralPath $path -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'The existing download contains a link. It was preserved.' }
        }
        if ((Get-Content -LiteralPath (Join-Path $destination 'package.sha256') -Raw).Trim() -ne $packageSha) { throw "An unrecognized folder already exists at $destination. It was preserved; move it aside before retrying." }
        $expected = @{}
        foreach ($file in @(Tree-Files $incoming)) { $expected[$file.FullName.Substring($incoming.Length + 1)] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash }
        $found = @(Tree-Files $package)
        if ($found.Count -ne $expected.Count) { throw "The existing download was changed. Keep your changes and move this download folder aside before retrying: $destination" }
        foreach ($file in $found) {
            $relative = $file.FullName.Substring($package.Length + 1)
            if (-not $expected.ContainsKey($relative) -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne $expected[$relative]) { throw "The existing download was changed. It was preserved: $destination" }
        }
        Write-Host 'Reusing the verified download so setup can resume.'
    } else {
        $staged = Join-Path $work 'staged'
        New-Item -ItemType Directory -Path $staged | Out-Null
        [IO.Directory]::Move($incoming, (Join-Path $staged 'core-memory'))
        [IO.File]::WriteAllText((Join-Path $staged 'package.sha256'), $packageSha + [Environment]::NewLine)
        [IO.Directory]::Move($staged, $destination)
    }
    $downloadLock.Dispose()
    $downloadLock = $null
    Remove-Item -LiteralPath $work -Recurse -Force
    $work = $null
    if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { throw "The download is ready at $package. Open an interactive PowerShell window and rerun this command to start $label." }
    Write-Host "Opening $label. Review its normal folder-trust prompt; your agent will guide setup."
    $env:PYTHONDONTWRITEBYTECODE = '1'
    Push-Location -LiteralPath $package
    try {
        & $client "Set up my memory. Read jaredrhod_vault_setup/SKILL.md and its PROGRAM.md completely, then follow the setup driver for $harness."
        $clientExit = $LASTEXITCODE
    } finally { Pop-Location }
} catch {
    Write-Host ('Core Memory: ' + $_.Exception.Message) -ForegroundColor Red
    $clientExit = 1
} finally {
    if ($downloadLock) { $downloadLock.Dispose() }
    if ($work -and (Test-Path -LiteralPath $work)) { Remove-Item -LiteralPath $work -Recurse -Force }
}
exit $clientExit
