param([Parameter(Mandatory=$true)][string]$JobFile, [string]$StageOnly, [switch]$ResumeStage)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$j=Get-Content -LiteralPath $JobFile -Raw | ConvertFrom-Json
$script:ReplaceInstaller=$false
. (Join-Path $PSScriptRoot 'UsbSafety.ps1')
. (Join-Path $PSScriptRoot 'PremiereImage.ps1')
function Status([string]$s) { [IO.File]::WriteAllText($j.Progress,$s) }
function Assert-Identity {
 return Assert-UsbTargetSafety $j @($j.Iso,$j.Image,$j.Payload,$j.Installer,$JobFile,$j.Progress,$j.Result)
}
function Hash([string]$p) { (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant() }
function Copy-Tree([string]$src,[string]$dst) {
 foreach($file in Get-ChildItem -LiteralPath $src -Recurse -Force -File) {
  $target=Get-UsbCopyTarget $src $file.FullName $dst;$rel=$file.Name
  [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
  if($StageOnly -and $ResumeStage -and (Test-Path -LiteralPath $target) -and (Hash $target) -eq (Hash $file.FullName)){continue}
  if(Test-Path -LiteralPath $target){if(-not $script:ReplaceInstaller){throw "Destination already contains $rel"};(Get-Item -LiteralPath $target -Force).IsReadOnly=$false}
  [IO.File]::Copy($file.FullName,$target,$script:ReplaceInstaller)
  (Get-Item -LiteralPath $target -Force).IsReadOnly=$false
 }
}
function Cpio([string]$name,[byte[]]$content,[int]$mode) {
 $nameBytes=[Text.Encoding]::UTF8.GetBytes($name+[char]0)
 $fields=@(1,$mode,0,0,1,0,$content.Length,0,0,0,0,$nameBytes.Length,0)
 $head='070701'+(($fields|ForEach-Object { '{0:x8}' -f $_ }) -join '')
 $m=[IO.MemoryStream]::new();$b=[Text.Encoding]::ASCII.GetBytes($head);$m.Write($b,0,$b.Length);$m.Write($nameBytes,0,$nameBytes.Length)
 while($m.Length%4){$m.WriteByte(0)};$m.Write($content,0,$content.Length);while($m.Length%4){$m.WriteByte(0)}
 $result=$m.ToArray();$m.Dispose();return ,$result
}
function Assert-BootHelpers([string]$Initrd,[long]$Offset,[byte[]]$Expected) {
 $stream=[IO.File]::OpenRead($Initrd)
 try {
  $stream.Position=$Offset
  $gzip=[IO.Compression.GZipStream]::new($stream,[IO.Compression.CompressionMode]::Decompress,$true)
  $memory=[IO.MemoryStream]::new()
  try {$gzip.CopyTo($memory);$actual=$memory.ToArray()}finally{$gzip.Dispose();$memory.Dispose()}
  $hash=[Security.Cryptography.SHA256]::Create()
  try {if($actual.Length -ne $Expected.Length -or [BitConverter]::ToString($hash.ComputeHash($actual)) -ne [BitConverter]::ToString($hash.ComputeHash($Expected))){throw 'The installer boot helpers failed initramfs verification.'}}finally{$hash.Dispose()}
 }finally{$stream.Dispose()}
}
$mounted=$false;$preparedImage=$null
try {
 if(-not $StageOnly){[void](Assert-Identity);if($j.PartitionMode){[void](Assert-UsbSelectedPartition $j)}}
 Status 'Checking installer files and TiVo image...'
 $build=Get-Content -LiteralPath (Join-Path $j.Payload 'build.json') -Raw | ConvertFrom-Json
 foreach($line in Get-Content -LiteralPath (Join-Path $j.Payload 'SHA256SUMS')) {
  if($line -notmatch '^([a-f0-9]{64})  (.+)$'){throw 'Invalid payload manifest'}
  $expected=$matches[1];$rel=$matches[2];if($rel.Contains('..') -or [IO.Path]::IsPathRooted($rel)){throw 'Unsafe manifest path'}
  if((Hash (Join-Path $j.Payload $rel)) -ne $expected){throw "Payload checksum failed: $rel"}
 }
 Assert-PremiereImageReceipt $j.Image $j.ImageValidation $build.tivoapp_sha256
 # Prepare and verify the owner's actual image before any USB erasure or copy.
 $preparedImage=Join-Path ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($JobFile))) ('premiere-'+[guid]::NewGuid().ToString('N')+'.vhd.gz')
 Status 'Compressing and verifying your TiVo image...'
 Write-PremiereImageArchive $j.Image $preparedImage $j.ImageValidation
 if((Get-Item -LiteralPath $preparedImage).Length -gt 4294967295){throw 'The compressed TiVo image exceeds FAT32’s 4 GB file limit. Supply a reduced backup restored to a clean VHD.'}
 $already=Get-DiskImage -ImagePath $j.Iso -ErrorAction SilentlyContinue
 if(-not $already.Attached){Mount-DiskImage -ImagePath $j.Iso -Access ReadOnly | Out-Null;$mounted=$true}
 $isoVolume=Get-DiskImage -ImagePath $j.Iso | Get-Volume
 if(-not $isoVolume.DriveLetter){throw 'The ISO did not mount with a drive letter.'}
 $source=Get-UsbDriveRoot $isoVolume.DriveLetter
 $packages=Join-Path $source 'live\filesystem.packages'
 if(-not (Test-Path -LiteralPath $packages) -or -not (Select-String -LiteralPath $packages -Pattern '^python3\.13\s' -Quiet)){
  throw 'Choose a Linux base Live 13 LXDE amd64 ISO with Python 3.13. This native installer requires that runtime.'
 }
 foreach($f in @('EFI\BOOT\BOOTX64.EFI','boot\grub\grub.cfg','live\filesystem.squashfs','live\vmlinuz','live\initrd.img')) {if(-not(Test-Path -LiteralPath (Join-Path $source $f))){throw "Not a supported Debian Live amd64 ISO: missing $f"}}
 $files=@(Get-ChildItem -LiteralPath $source -Recurse -Force -File)
 if(@($files | Where-Object {$_.Length -gt 4294967295}).Count){throw 'This ISO has a file larger than FAT32 supports.'}
 $required=[long](($files|Measure-Object Length -Sum).Sum)+[long]((Get-ChildItem -LiteralPath $j.Payload -Recurse -File|Measure-Object Length -Sum).Sum)+(Get-Item -LiteralPath $preparedImage).Length+512MB
 if($StageOnly){
  $root=(Get-UsbLocalRoot $StageOnly).TrimEnd('\')
  if($root.Length -le 2){throw 'Stage-only destination must be a directory below a drive root.'}
  if(Test-Path -LiteralPath $root){
   if(-not $ResumeStage -or -not(Test-Path -LiteralPath (Join-Path $root '.opentivo-stage'))){throw 'Stage-only destination must not exist, or have a stage marker for explicit resume.'}
   $script:ReplaceInstaller=$true
  }else{[void][IO.Directory]::CreateDirectory($root);[IO.File]::WriteAllText((Join-Path $root '.opentivo-stage'),'MIPSdvr directory staging only')}
 }else{
  $disk=Assert-Identity
  if($j.PartitionMode){
   $state=Assert-UsbSelectedPartition $j;$part=$state.Partition;$v=$state.Volume;$root=$state.Root
   $occupied=@(Get-ChildItem -LiteralPath $root -Force | Where-Object {$_.Name -notin @('System Volume Information','$RECYCLE.BIN')})
   $oldBytes=0
   if($occupied.Count){
    $info=Join-Path $root '.disk\info';$efi=Join-Path $root 'EFI\BOOT\BOOTX64.EFI'
    if($v.FileSystemLabel -notin @('DEBIAN_LXDE','OPENTIVO','MIPSDVR') -or -not (Test-Path -LiteralPath $info) -or -not (Test-Path -LiteralPath $efi) -or (Get-Content -LiteralPath $info -Raw) -notmatch 'Debian' -or (Hash $efi) -ne (Hash (Join-Path $source 'EFI\BOOT\BOOTX64.EFI'))){throw 'This nonempty partition is not the recognized Debian installer. Its files were preserved.'}
    $script:ReplaceInstaller=$true
    $oldBytes=[long]((Get-ChildItem -LiteralPath $root -Recurse -Force -File -ErrorAction SilentlyContinue|Measure-Object Length -Sum).Sum)
   }
   if(($v.SizeRemaining+$oldBytes) -lt $required){throw 'The selected partition has insufficient space (8 GB or larger recommended).'}
  }else{
   if($disk.Size -lt $required){throw 'This USB drive is too small.'}
   Status 'Preparing the confirmed USB drive...'
   $disk=Assert-Identity
   $disk | Clear-Disk -RemoveData -RemoveOEM -Confirm:$false
   Initialize-Disk -Number $disk.Number -PartitionStyle MBR | Out-Null
   $part=New-Partition -DiskNumber $disk.Number -Size ([Math]::Min([long](30GB),[long]($disk.Size-8MB))) -AssignDriveLetter -IsActive
   $part | Format-Volume -FileSystem FAT32 -NewFileSystemLabel MIPSDVR -Confirm:$false | Out-Null
   # The object returned before formatting can still have a blank/NUL letter.
   # Re-read the exact partition and verify its current letter/volume mapping.
   $state=$null
   for($attempt=0;$attempt -lt 20;$attempt++){
    try{$state=Get-UsbPartitionState $disk.Number $part.PartitionNumber;break}catch{if($attempt -eq 19){throw};Start-Sleep -Milliseconds 250}
   }
   $root=$state.Root
  }
  [void](Assert-Identity)
  if($j.PartitionMode){$current=Assert-UsbSelectedPartition $j}else{$current=Get-UsbPartitionState $disk.Number $part.PartitionNumber}
  if($current.Root -cne $root){throw 'The USB drive letter changed before copying. Refresh the destination list.'}
 }
 if($script:ReplaceInstaller){
  # Remove only the previous installer payload, inside the verified partition.
  # Other ISO files are overwritten in place; no sibling partition is accessed.
  $oldPayload=[IO.Path]::GetFullPath((Join-Path $root 'opente3'))
  $expectedRoot=[IO.Path]::GetFullPath($root).TrimEnd('\')+'\'
  if(-not $oldPayload.StartsWith($expectedRoot,[StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetFileName($oldPayload) -ne 'opente3'){throw 'Invalid previous payload path'}
  if(Test-Path -LiteralPath $oldPayload){Remove-Item -LiteralPath $oldPayload -Recurse -Force}
 }
 Status 'Copying UEFI bootloader...';Copy-Tree $source $root
 Status 'Copying the current MIPSdvr build...';$media=Join-Path $root 'opentivo';Copy-Tree $j.Payload $media
 Copy-Tree (Join-Path $j.Installer 'live') $media
 Status 'Preparing TiVo Premiere image files...'
 [IO.File]::Copy($preparedImage,(Join-Path $media 'premiere.vhd.gz'),$script:ReplaceInstaller)
 if((Hash $preparedImage) -cne (Hash (Join-Path $media 'premiere.vhd.gz'))){throw 'The TiVo image copy failed verification.'}
 # Keep the factory runtime checks unchanged; only the user-supplied disk's
 # checksum and size vary. Live boot and deployment read this same manifest.
 $imageManifest=Get-Content -LiteralPath (Join-Path $media 'data-manifest.json') -Raw | ConvertFrom-Json
 $imageManifest=Set-PremiereImageManifest $imageManifest $j.ImageValidation
 [IO.File]::WriteAllText((Join-Path $media 'data-manifest.json'),($imageManifest|ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
 $imageManifestHash=Hash (Join-Path $media 'data-manifest.json')
 $mediaSums=@(Get-Content -LiteralPath (Join-Path $media 'SHA256SUMS') | ForEach-Object {
  if($_ -match '^[a-f0-9]{64}  data-manifest\.json$'){$imageManifestHash+'  data-manifest.json'}else{$_}
 })
 if(@($mediaSums | Where-Object {$_ -match '^[a-f0-9]{64}  data-manifest\.json$'}).Count -ne 1){throw 'The installer lacks its image manifest checksum.'}
 [IO.File]::WriteAllLines((Join-Path $media 'SHA256SUMS'),[string[]]$mediaSums,[Text.UTF8Encoding]::new($false))
 # Existing deployment scripts use the /opente3 media path.
 Rename-Item -LiteralPath $media -NewName opente3;$media=Join-Path $root opente3
 Status 'Installing the MIPSdvr live installer boot entry...'
 $initrd=Join-Path $root 'live\initrd-opentivo.img'
 if(Test-Path -LiteralPath $initrd){(Get-Item -LiteralPath $initrd -Force).IsReadOnly=$false}
 [IO.File]::Copy((Join-Path $source 'live\initrd.img'),$initrd,$script:ReplaceInstaller)
 (Get-Item -LiteralPath $initrd -Force).IsReadOnly=$false
 $hook=[Text.Encoding]::UTF8.GetBytes([IO.File]::ReadAllText((Join-Path $j.Installer 'live-bottom-hook')).Replace("`r`n","`n"))
 $liveStart=[Text.Encoding]::UTF8.GetBytes([IO.File]::ReadAllText((Join-Path $j.Installer 'live-start.sh')).Replace("`r`n","`n"))
 # Debian's run_scripts only sources scripts/live-bottom/ORDER, and the ISO's
 # initrd has no live-bottom directory. The kernel does not create missing
 # parents, so add the directory, the hook and an ORDER file that runs it.
 $order=[Text.Encoding]::ASCII.GetBytes("/scripts/live-bottom/99opentivo `"`$@`"`n[ -e /conf/param.conf ] && . /conf/param.conf`n")
 $memory=[Text.Encoding]::UTF8.GetBytes([IO.File]::ReadAllText((Join-Path $j.Installer 'live-memory')).Replace("`r`n","`n"))
 $extra=(Cpio 'usr/lib/live/boot/9999-opentivo-memory' $memory 33188)+(Cpio 'scripts/live-bottom' ([byte[]]@()) 16877)+(Cpio 'scripts/live-bottom/99opentivo' $hook 33261)+(Cpio 'scripts/live-bottom/opentivo-live-start.sh' $liveStart 33261)+(Cpio 'scripts/live-bottom/ORDER' $order 33188)+(Cpio 'TRAILER!!!' ([byte[]]@()) 0)
 $dest=[IO.File]::Open($initrd,[IO.FileMode]::Append)
 try {$gz=[IO.Compression.GZipStream]::new($dest,[IO.Compression.CompressionLevel]::Optimal,$true);try{$gz.Write($extra,0,$extra.Length)}finally{$gz.Dispose()}}finally{$dest.Dispose()}
 $grub=Join-Path $root 'boot\grub\grub.cfg';[IO.File]::Copy($grub,$grub+'.debian-original',$script:ReplaceInstaller)
 $menu=@'
set default=0
set timeout=5
set color_normal=white/black
set color_highlight=black/white
menuentry "Install MIPSdvr" {
 linux /live/vmlinuz boot=live components toram=filesystem.squashfs username=tivo hostname=mipsdvr-installer quiet loglevel=0 systemd.show_status=false vt.global_cursor_default=0 logo.nologo plymouth.enable=0 @MEDIA_ID@ ---
 initrd /live/initrd-opentivo.img
}
menuentry "Install MIPSdvr (if the screen stays black)" {
 linux /live/vmlinuz boot=live components toram=filesystem.squashfs username=tivo hostname=mipsdvr-installer nomodeset plymouth.enable=0 @MEDIA_ID@ ---
 initrd /live/initrd-opentivo.img
}
menuentry "Restart" { reboot }
menuentry "Shut down" { halt }
'@
 if(-not $StageOnly){
  $letter=$root.Substring(0,1)
  $serial=(Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($letter):'").VolumeSerialNumber
  if($serial -notmatch '^[0-9A-Fa-f]{8}$'){throw 'Unable to identify the installer filesystem. No boot entry was installed.'}
  $uuid=$serial.Substring(0,4)+'-'+$serial.Substring(4,4)
  $menu=$menu.Replace('@MEDIA_ID@',"opentivo.media_uuid=$uuid")
 }else{$menu=$menu.Replace('@MEDIA_ID@','')}
 [IO.File]::WriteAllText($grub,$menu,[Text.UTF8Encoding]::new($false))
 Status 'Verifying the installer files...'
 if([IO.File]::ReadAllText($grub) -cne $menu){throw 'The installer boot entry did not read back correctly.'}
 # Verify the actual appended initramfs member, including the standalone
 # launcher. A valid payload alone does not prove the boot helper was stored.
 Assert-BootHelpers $initrd (Get-Item -LiteralPath (Join-Path $source 'live\initrd.img')).Length $extra
 foreach($line in Get-Content -LiteralPath (Join-Path $j.Payload SHA256SUMS)){
  if($line -match '^([a-f0-9]{64})  (.+)$'){
   $expected=$matches[1];$rel=$matches[2]
   if($rel -ceq 'data-manifest.json'){$expected=$imageManifestHash}
   if((Hash (Join-Path $media $rel)) -ne $expected){throw 'USB payload verification failed'}
  }
 }
 foreach($f in @('EFI\BOOT\BOOTX64.EFI','EFI\BOOT\grubx64.efi','live\filesystem.squashfs','live\vmlinuz')) {
  if(Test-Path -LiteralPath (Join-Path $source $f)){if((Hash (Join-Path $source $f)) -ne (Hash (Join-Path $root $f))){throw "USB verification failed: $f"}}
 }
 Status 'Installer USB ready.'
 @{Success=$true;Message='Installer ready';Root=$root;PartitionMode=[bool]$j.PartitionMode;PhysicalBootTested=$false}|ConvertTo-Json|Set-Content -LiteralPath $j.Result -Encoding UTF8
} catch {
 Status ('Failed: '+$_.Exception.Message)
 @{Success=$false;Message=$_.Exception.Message}|ConvertTo-Json|Set-Content -LiteralPath $j.Result -Encoding UTF8
 exit 1
} finally {
 if($mounted){Dismount-DiskImage -ImagePath $j.Iso | Out-Null}
 if($preparedImage -and (Test-Path -LiteralPath $preparedImage)){Remove-Item -LiteralPath $preparedImage -Force}
}
