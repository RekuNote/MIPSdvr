param(
    [ValidateSet('MfsCheck','Splash','Ui','Check')][string]$Mode='Ui',
    [ValidateRange(0,86400)][int]$Seconds=0,
    [switch]$Attach
)
$ErrorActionPreference='Stop'
$dataFolder='D:\OpenTE3-Translation'
if (-not (Test-Path -LiteralPath (Join-Path $dataFolder 'runtime.ext4'))) {
    throw 'Connect the OpenTE3 storage SSD. Its existing runtime.ext4 file is required.'
}
$python=Get-Command py -ErrorAction SilentlyContinue
$pythonArgs=@()
if ($python) {$pythonArgs=@('-3')}
else {$python=Get-Command python -ErrorAction Stop}
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..\..\runtime')).Path
$running=(& wsl.exe --list --running --quiet | Out-String).Replace([string][char]0,'')
if ($running -notmatch '(?m)^\s*Debian\s*$') {
    & $python.Source @pythonArgs (Join-Path $projectRoot 'tools/start_translation_wsl.py')
    if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
}
$linuxRoot=(& wsl.exe -d Debian --exec wslpath -u $projectRoot | Out-String).Trim()
if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
if ($Mode -eq 'Ui') {
    $viewerArgs=@()
    if ($Attach) {$viewerArgs+='--attach'}
    if ($Seconds -gt 0) {$viewerArgs+=@('--seconds',"$Seconds")}
    & $python.Source @pythonArgs (Join-Path $projectRoot 'tools/view_linux_translation.py') @viewerArgs
    exit $LASTEXITCODE
}
$probeArgs=@('--linux-adapter')
switch ($Mode) {
    'Check' {$probeArgs+=@('--check')}
    'MfsCheck' {$probeArgs+=@('--tool','tivosh','--storage','--mfs-session','--script',"$linuxRoot/native/probe_linux_mfs.tcl")}
    'Splash' {$probeArgs+=@('--graphics','--splash-session')}
    'Ui' {$probeArgs+=@('--graphics','--storage','--ui-session')}
}
if ($Seconds -eq 0) {$Seconds=if ($Mode -eq 'Ui') {180} else {15}}
$probeArgs+=@('--seconds',"$Seconds")
Write-Host "OpenTE3 Linux translation: $Mode. Original binaries and resources; full-system VM stays paused."
& wsl.exe -d Debian -u root --exec python3 "$linuxRoot/tools/run_linux_translation_host.py" @probeArgs
$probeExit=$LASTEXITCODE
if ($Mode -eq 'Splash') {
    & $python.Source @pythonArgs (Join-Path $projectRoot 'tools/export_linux_splash.py') $dataFolder
    if ($LASTEXITCODE -eq 0) {Invoke-Item -LiteralPath (Join-Path $dataFolder 'original-translated-splash.png')}
}
Write-Host "Reports: $dataFolder\latest-linux-result.json and latest-firmware.log"
exit $probeExit
