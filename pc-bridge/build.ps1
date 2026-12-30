param(
    [string]$OutExe = ""
)

$ErrorActionPreference = 'Stop'

$SrcDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutExe) {
    $OutExe = Join-Path (Join-Path $SrcDir 'dist') 'Frame-PC-Bridge.exe'
}
$OutExe = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutExe)

$Csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $Csc)) {
    throw "csc.exe not found at $Csc (.NET Framework 4.x x64 required)"
}

$OutDir = Split-Path -Parent $OutExe
if (-not (Test-Path -LiteralPath $OutDir)) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
}

$Sources = @(
    (Join-Path $SrcDir 'Protocol.cs'),
    (Join-Path $SrcDir 'KeyboardInjector.cs'),
    (Join-Path $SrcDir 'ViGEmDirectClient.cs'),
    (Join-Path $SrcDir 'VJoyDynamicClient.cs'),
    (Join-Path $SrcDir 'SystemProbe.cs'),
    (Join-Path $SrcDir 'SnapshotStore.cs'),
    (Join-Path $SrcDir 'AdminWorker.cs'),
    (Join-Path $SrcDir 'MainForm.cs'),
    (Join-Path $SrcDir 'TrayApp.cs'),
    (Join-Path $SrcDir 'Program.cs')
)

foreach ($src in $Sources) {
    if (-not (Test-Path -LiteralPath $src)) {
        throw "Missing C# source file: $src"
    }
}

$cscArgs = @(
    '/nologo',
    '/optimize+',
    '/platform:x64',
    '/target:winexe',
    ('/out:' + $OutExe),
    '/r:System.dll',
    '/r:System.Drawing.dll',
    '/r:System.Windows.Forms.dll',
    '/r:System.Web.Extensions.dll',
    '/r:System.ServiceProcess.dll',
    '/r:System.Management.dll'
) + $Sources

Write-Host "Compiling Frame-PC-Bridge.exe (x64)..."
& $Csc @cscArgs
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}

$exeInfo = Get-Item -LiteralPath $OutExe
$sha = (Get-FileHash -LiteralPath $OutExe -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host ("Built: " + $OutExe + " (" + [string]$exeInfo.Length + " bytes, sha256=" + $sha + ")")

Write-Host "Running --self-test..."
$selfOut = (& $OutExe --self-test | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $selfOut) {
    throw "Self-test failed with exit code $LASTEXITCODE"
}
Write-Host $selfOut

Write-Host "Probing host drivers (informational; optional drivers may not be installed yet)..."
$probeOut = (& $OutExe --probe-drivers | Out-String).Trim()
if ($probeOut) {
    Write-Host $probeOut
}
Write-Host ("BUILD_OK " + $sha)
