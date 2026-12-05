$ErrorActionPreference='Stop'
$stage=Join-Path $env:LOCALAPPDATA 'Temp\mipsdvr-desktop-tests'
$project=Join-Path $PSScriptRoot 'tests\MIPSdvr.Desktop.Tests.csproj'
& dotnet run --project $project -c Release ('-p:BaseIntermediateOutputPath='+$stage+'/obj/') ('-p:MSBuildProjectExtensionsPath='+$stage+'/obj/') ('-p:BaseOutputPath='+$stage+'/bin/') --no-launch-profile
if($LASTEXITCODE -ne 0){throw 'OpenTiVo Desktop tests failed'}
