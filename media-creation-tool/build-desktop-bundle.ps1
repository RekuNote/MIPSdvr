param([Parameter(Mandatory=$true)][string]$SevenZipDirectory,[string]$StagePath='')
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$desktop=[IO.Path]::GetFullPath((Join-Path $root '..\desktop'))
$fonts=@{
    'assets/fonts/HelveticaNeue-Roman.otf'='cff37b09f737496760ef2752edb9a9e44f12f0741890bfdb8a03dd38efce1350'
    'assets/fonts/HelveticaNeueBold.ttf'='bf5f69e35e6c7c7aa5fa53521fc06b6eb78d86692dc5975be789344438ee7e85'
}
foreach($name in $fonts.Keys){
    $path=Join-Path $desktop $name
    if(-not(Test-Path -LiteralPath $path) -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $fonts[$name]){
        throw "Supply the original Helvetica Neue face before building: $name"
    }
}
$bundle=Join-Path $root 'desktop-bundle'
$allowed=@('template.exe','tools/7z.exe','tools/7z.dll','tools/License.txt','manifest.json')
if(Test-Path -LiteralPath $bundle){foreach($file in Get-ChildItem -LiteralPath $bundle -File -Recurse){$relative=$file.FullName.Substring($bundle.TrimEnd('\').Length+1).Replace('\','/');if($relative -cnotin $allowed){throw "Unexpected existing Desktop bundle file: $relative"}}}
$stage=if($StagePath){[IO.Path]::GetFullPath($StagePath)}else{Join-Path ([IO.Path]::GetTempPath()) ('MIPSdvr-DesktopTemplate-'+[guid]::NewGuid().ToString('N'))}
foreach($name in @('7z.exe','7z.dll','License.txt')){if(-not(Test-Path -LiteralPath (Join-Path $SevenZipDirectory $name))){throw "Supply the upstream Windows 7-Zip folder containing $name"}}
New-Item -ItemType Directory -Force -Path $stage | Out-Null
$icon=Join-Path $stage 'desktop-icon-slots.ico'
& (Join-Path $root 'desktop-icon-slots.ps1') -OutputPath $icon
& dotnet publish (Join-Path $desktop 'MIPSdvr.Desktop.csproj') -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true -p:UseSharedCompilation=false ("-p:ApplicationIcon=$icon") ("-p:BaseIntermediateOutputPath=$stage/obj/") ("-p:MSBuildProjectExtensionsPath=$stage/obj/") ("-p:BaseOutputPath=$stage/bin/") -o (Join-Path $stage 'publish') --nologo
if($LASTEXITCODE -ne 0){throw 'Desktop template publish failed'}
$template=Join-Path $stage 'publish\OpenTiVo Desktop.exe'
$report=Join-Path $stage 'template-audit.json'
$process=Start-Process -FilePath $template -ArgumentList @('--verify-template',('"'+$report+'"')) -WindowStyle Hidden -Wait -PassThru
if($process.ExitCode -ne 0){throw 'The Desktop template failed its logo/font self-check'}
$audit=Get-Content -LiteralPath $report -Raw | ConvertFrom-Json
if(-not $audit.tivo_asset_free -or $audit.personalized -or $audit.embedded_prior_font_count -ne 2 -or $audit.font_policy -ne 'embedded-prior-helvetica'){throw 'The Desktop template must have no TiVo assets and must contain the two original Helvetica Neue faces'}
New-Item -ItemType Directory -Force -Path $bundle,(Join-Path $bundle 'tools') | Out-Null
Copy-Item -LiteralPath $template -Destination (Join-Path $bundle 'template.exe') -Force
foreach($name in @('7z.exe','7z.dll','License.txt')){Copy-Item -LiteralPath (Join-Path $SevenZipDirectory $name) -Destination (Join-Path (Join-Path $bundle 'tools') $name) -Force}
$files=@(Get-ChildItem -LiteralPath $bundle -File -Recurse | Where-Object {$_.FullName -ne (Join-Path $bundle 'manifest.json')} | Sort-Object FullName | ForEach-Object {@{path=$_.FullName.Substring($bundle.TrimEnd('\').Length+1).Replace('\','/');size=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}})
@{schema=1;desktop_version='0.2.7';template='template.exe';template_logo_free=$true;template_personalized=$false;template_font_policy='embedded-prior-helvetica';files=$files;tools=@{name='7-Zip';version='See upstream tool version';upstream='https://www.7-zip.org/';license='tools/License.txt'};provenance='Desktop with the earlier Helvetica Neue Roman/Bold fonts and blank generated icon slots; unchanged upstream Windows extraction tools and license. No TiVo logo or VHD assets bundled in the Desktop template.'}|ConvertTo-Json -Depth 8|Set-Content -LiteralPath (Join-Path $bundle 'manifest.json') -Encoding UTF8
Write-Output 'Desktop generator bundle ready. The personal TiVo logo is added from the user-supplied VHD.'
