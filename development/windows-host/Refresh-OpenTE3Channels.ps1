$ErrorActionPreference = 'Stop'
$python = Get-Command py -ErrorAction SilentlyContinue
$pythonArgs = @()
if ($python) {$pythonArgs = @('-3')}
else {$python = Get-Command python -ErrorAction Stop}
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\runtime')).Path
& $python.Source @pythonArgs -u (Join-Path $projectRoot 'tools/curate_live_tv.py') --apply @args
