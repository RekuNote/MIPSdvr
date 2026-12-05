# The user paused full-system emulation on 2026-11-23. Use the translation
# launcher explicitly; never resume the paused VM through the default entry.
param(
    [ValidateSet('MfsCheck','Splash','Ui','Check')][string]$Mode='Ui',
    [ValidateRange(0,86400)][int]$Seconds=0,
    [switch]$Attach
)
& (Join-Path $PSScriptRoot 'Start-OpenTE3-Translation.ps1') @PSBoundParameters
exit $LASTEXITCODE
