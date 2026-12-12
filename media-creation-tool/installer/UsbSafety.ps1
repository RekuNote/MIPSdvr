# Metadata and path checks only. Dot-sourcing this file never enumerates or writes a disk.
function Get-UsbDriveRoot($Letter) {
 $text=[string]$Letter
 if($text -notmatch '^[A-Za-z]$'){throw 'The USB partition has no valid drive letter. Reconnect the drive and refresh the destination list.'}
 return $text.ToUpperInvariant()+':\'
}
function Get-UsbLocalRoot([string]$Path) {
 if($Path -notmatch '^[A-Za-z]:\\' -or $Path.IndexOf([char]0) -ge 0){throw 'Invalid local installer path. An absolute drive path is required.'}
 return [IO.Path]::GetFullPath($Path).TrimEnd('\')+'\'
}
function Get-UsbCopyTarget([string]$Source,[string]$File,[string]$Destination) {
 $sourceRoot=Get-UsbLocalRoot $Source
 $destinationRoot=Get-UsbLocalRoot $Destination
 if($File -match '(^|[\\/])\.\.?([\\/]|$)'){throw 'Invalid copy source path.'}
 $filePath=[IO.Path]::GetFullPath($File)
 if(-not $filePath.StartsWith($sourceRoot,[StringComparison]::OrdinalIgnoreCase)){throw 'The copy source is outside the selected installer directory.'}
 $relative=$filePath.Substring($sourceRoot.Length)
 if(-not $relative -or $relative.Contains(':') -or $relative -match '(^|[\\/])\.\.?([\\/]|$)'){throw 'Invalid relative installer path.'}
 $target=[IO.Path]::GetFullPath([IO.Path]::Combine($destinationRoot,$relative))
 if(-not $target.StartsWith($destinationRoot,[StringComparison]::OrdinalIgnoreCase)){throw 'The copy destination is outside the selected USB partition.'}
 return $target
}
function Assert-UsbTargetRecord($Job) {
 $t=$Job.Target
 $number=0;$partition=0;$size=0L
 if($Job.PartitionMode -isnot [bool] -or $null -eq $t -or
    -not [int]::TryParse([string]$t.DiskNumber,[ref]$number) -or $number -lt 0 -or
    -not [int]::TryParse([string]$t.PartitionNumber,[ref]$partition) -or
    -not [long]::TryParse([string]$t.Size,[ref]$size) -or $size -le 0 -or
    [string]::IsNullOrWhiteSpace([string]$t.UniqueId) -or [string]$t.UniqueId -match '[\x00-\x1f]'){
  throw 'Invalid USB destination record. Refresh the destination list.'
 }
 if($Job.PartitionMode){
  if($partition -le 0 -or [string]::IsNullOrWhiteSpace([string]$t.VolumeId)){throw 'Invalid USB partition record. Refresh the destination list.'}
  [void](Get-UsbDriveRoot $t.Letter)
 }elseif($partition -ne 0 -or [string]$t.Letter -or [string]$t.VolumeId){throw 'Invalid whole-drive destination record. Refresh the destination list.'}
}
function Assert-UsbDiskIdentity($Job) {
 Assert-UsbTargetRecord $Job
 $disks=@(Get-Disk -Number $Job.Target.DiskNumber -ErrorAction Stop)
 if($disks.Count -ne 1){throw 'The selected USB drive is no longer present. Refresh the destination list.'}
 $d=$disks[0]
 if($d.Number -ne $Job.Target.DiskNumber -or $d.BusType -ne 'USB' -or $d.IsBoot -or $d.IsSystem -or
    $d.IsOffline -or $d.IsReadOnly -or -not $d.UniqueId -or
    [string]$d.UniqueId -cne [string]$Job.Target.UniqueId -or [string]$d.SerialNumber -cne [string]$Job.Target.Serial -or
    (-not $Job.PartitionMode -and [long]$d.Size -ne [long]$Job.Target.Size)){
  throw 'USB drive identity changed or drive is protected. Refresh the destination list.'
 }
 return $d
}
function Assert-UsbTargetSafety($Job,[string[]]$InputPaths) {
 $d=Assert-UsbDiskIdentity $Job
 $parts=@();if($d.PartitionStyle -ne 'RAW'){$parts=@(Get-Partition -DiskNumber $d.Number -ErrorAction Stop)}
 foreach($p in $parts){
  if($p.IsBoot -or $p.IsSystem){throw 'The selected disk contains a boot or system partition. Its data was preserved.'}
 }
 foreach($path in $InputPaths){
  $full=[IO.Path]::GetFullPath($path)
  if($full -match '^([A-Za-z]):\\'){
   foreach($p in @(Get-Partition -DriveLetter $matches[1] -ErrorAction Stop)){
    if($p.DiskNumber -eq $d.Number -and (-not $Job.PartitionMode -or $p.PartitionNumber -eq $Job.Target.PartitionNumber)){
     throw 'The selected USB target contains an input file or this running tool. Its data was preserved.'
    }
   }
  }
 }
 return $d
}
function Get-UsbPartitionState([int]$DiskNumber,[int]$PartitionNumber) {
 $parts=@(Get-Partition -DiskNumber $DiskNumber -PartitionNumber $PartitionNumber -ErrorAction Stop)
 if($parts.Count -ne 1){throw 'The selected USB partition is no longer present.'}
 $p=$parts[0]
 if($p.DiskNumber -ne $DiskNumber -or $p.PartitionNumber -ne $PartitionNumber -or $p.IsBoot -or $p.IsSystem){throw 'USB partition identity changed or is protected.'}
 $root=Get-UsbDriveRoot $p.DriveLetter
 $mapped=@(Get-Partition -DriveLetter $p.DriveLetter -ErrorAction Stop)
 if($mapped.Count -ne 1 -or $mapped[0].DiskNumber -ne $DiskNumber -or $mapped[0].PartitionNumber -ne $PartitionNumber){throw 'The USB drive letter now belongs to another partition.'}
 $volumes=@($p | Get-Volume -ErrorAction Stop)
 if($volumes.Count -ne 1 -or $volumes[0].FileSystem -ne 'FAT32' -or
    [string]$volumes[0].DriveLetter -ine [string]$p.DriveLetter){throw 'The USB partition is not a ready, writable FAT32 installer volume.'}
 return [pscustomobject]@{Partition=$p;Volume=$volumes[0];Root=$root}
}
function Assert-UsbSelectedPartition($Job) {
 $state=Get-UsbPartitionState $Job.Target.DiskNumber $Job.Target.PartitionNumber
 if([string]$state.Volume.UniqueId -cne [string]$Job.Target.VolumeId -or
    [long]$state.Partition.Size -ne [long]$Job.Target.Size -or
    [string]$state.Partition.DriveLetter -ine [string]$Job.Target.Letter){throw 'The selected FAT32 partition identity changed. Refresh the destination list.'}
 return $state
}
