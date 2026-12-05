param([switch]$Publish,[string]$StageName='mipsdvr-desktop-build')
$ErrorActionPreference='Stop'
if($StageName -notmatch '^[a-z0-9-]+$'){throw 'Use a simple build stage name'}
$stage=Join-Path (Join-Path $env:LOCALAPPDATA 'Temp') $StageName
New-Item -ItemType Directory -Path $stage -Force|Out-Null
$project=Join-Path $PSScriptRoot 'MIPSdvr.Desktop.csproj'
$arguments=@($project,'-c','Release',('-p:BaseIntermediateOutputPath='+$stage+'/obj/'),('-p:MSBuildProjectExtensionsPath='+$stage+'/obj/'),('-p:BaseOutputPath='+$stage+'/bin/'),'--nologo')
if($Publish){& dotnet publish @arguments -r win-x64 --self-contained true -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true -o (Join-Path $stage 'publish')}
else{& dotnet build @arguments}
if($LASTEXITCODE -ne 0){throw 'OpenTiVo Desktop build failed'}
