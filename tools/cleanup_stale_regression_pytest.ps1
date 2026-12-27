param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectRoot,
    [int]$MinAgeMinutes = 30
)

$ErrorActionPreference = "Stop"
$root = [System.IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
$cutoff = (Get-Date).AddMinutes(-1 * [Math]::Abs($MinAgeMinutes))
$knownStaleTokens = @(
    "test_v4270_module_authoring_ui_spatial_projection_closure.py",
    "test_v4270_mainwindow_authoring_actions_integrate_document_history_and_projection",
    "test_real_window_toy_continuous_moveto_",
    "test_real_window_toy_prelive_",
    "test_toy_visual_runtime_stress.py"
)

$candidates = Get-CimInstance Win32_Process | Where-Object {
    if ($_.Name -notmatch '^(python|pythonw)\.exe$') { return $false }
    if (-not $_.CreationDate -or $_.CreationDate -gt $cutoff) { return $false }
    $cmd = [string]$_.CommandLine
    $exe = [string]$_.ExecutablePath
    $isPytest = $cmd -match '(?i)(^|\s)(-m\s+pytest|pytest(?:\.exe)?)(\s|$)'
    if (-not $isPytest) { return $false }
    $projectOwned = $false
    if ($exe) {
        try { $projectOwned = [System.IO.Path]::GetFullPath($exe).StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase) } catch {}
    }
    $knownNode = $false
    foreach ($token in $knownStaleTokens) {
        if ($cmd -like "*$token*") { $knownNode = $true; break }
    }
    return $projectOwned -or $knownNode -or ($cmd -like "*$root*")
}

if (-not $candidates) {
    Write-Output "[INFO] no stale project pytest process found"
    exit 0
}

foreach ($process in $candidates) {
    Write-Output ("[INFO] terminating stale pytest PID={0} created={1}" -f $process.ProcessId, $process.CreationDate)
    & taskkill.exe /PID $process.ProcessId /T /F | Out-Host
}
