$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\installer\UsbSafety.ps1')
$script:checks=0;$script:diskWrites=0;$script:metadataReads=0
function Check($Condition,[string]$Message){if(-not $Condition){throw $Message};$script:checks++}
function Reject([scriptblock]$Code,[string]$Message){$rejected=$false;try{& $Code | Out-Null}catch{$rejected=$true};Check $rejected $Message}
# Every storage command used by the helpers is shadowed. The real Storage module
# is never queried; accidental mutation or mounting is an immediate test failure.
function Get-Disk {param($Number,$ErrorAction) $script:metadataReads++;if($null -eq $Number){throw 'Unscoped disk enumeration'};return $script:disk}
function Get-Partition {
 param($DiskNumber,$PartitionNumber,$DriveLetter,$ErrorAction)
 $script:metadataReads++
 if($DriveLetter){
  if([string]$DriveLetter -eq 'E'){
   if($script:wrongMapping){return [pscustomobject]@{DiskNumber=8;PartitionNumber=2}}
   return $script:part
  }
  return [pscustomobject]@{DiskNumber=$script:sourceDisk;PartitionNumber=$script:sourcePartition}
 }
 if($null -eq $DiskNumber){throw 'Unscoped partition enumeration'}
 return $script:part
}
function Get-Volume {param([Parameter(ValueFromPipeline=$true)]$Partition) process{$script:metadataReads++;return $script:volume}}
foreach($name in @('Clear-Disk','Initialize-Disk','New-Partition','Format-Volume','Mount-DiskImage','Dismount-DiskImage','Add-PartitionAccessPath')){
 Set-Item -Path "function:$name" -Value {$script:diskWrites++;throw 'A storage mutation or mount was attempted by a metadata test'}
}
function Reset-Fixture {
 $script:disk=[pscustomobject]@{Number=7;BusType='USB';IsBoot=$false;IsSystem=$false;IsOffline=$false;IsReadOnly=$false;UniqueId='synthetic-usb';SerialNumber='test-serial';Size=16GB;PartitionStyle='MBR'}
 $script:part=[pscustomobject]@{DiskNumber=7;PartitionNumber=2;IsBoot=$false;IsSystem=$false;Size=8GB;Guid='{test-guid}';DriveLetter='E'}
 $script:volume=[pscustomobject]@{DriveLetter='E';FileSystem='FAT32';FileSystemLabel='MIPSDVR';SizeRemaining=7GB;UniqueId='{test-volume}'}
 $script:job=[pscustomobject]@{PartitionMode=$false;Target=[pscustomobject]@{DiskNumber=7;PartitionNumber=0;UniqueId='synthetic-usb';Serial='test-serial';Size=16GB;Letter='';VolumeId=''}}
 $script:wrongMapping=$false;$script:sourceDisk=0;$script:sourcePartition=1
}
Reset-Fixture
Check ((Assert-UsbTargetSafety $job @('C:\fixture\source.iso')).Number -eq 7) 'Exact whole-drive identity rejected'
$script:disk.PartitionStyle='RAW'
Check ((Assert-UsbTargetSafety $job @('C:\fixture\source.iso')).Number -eq 7) 'Unpartitioned USB target rejected'
$diskCases=@(
 {$script:disk.Number=8},{$script:disk.BusType='SATA'},{$script:disk.IsBoot=$true},{$script:disk.IsSystem=$true},
 {$script:disk.IsOffline=$true},{$script:disk.IsReadOnly=$true},{$script:disk.UniqueId='changed'},{$script:disk.SerialNumber='changed'},
 {$script:disk.Size=8GB},{$script:part.IsBoot=$true},{$script:part.IsSystem=$true},
 {$script:job.Target.DiskNumber=-1},{$script:job.Target.Size=0},{$script:job.Target.UniqueId=''},
 {$script:job.Target.PartitionNumber=2},{$script:job.PartitionMode='false'},{$script:job.Target.Letter='E'},
 {$script:sourceDisk=7}
)
foreach($case in $diskCases){Reset-Fixture;& $case;Reject {Assert-UsbTargetSafety $job @('C:\fixture\source.iso')} ('Unsafe whole-drive target accepted: '+$case)}
function Partition-Fixture {
 Reset-Fixture;$script:job.PartitionMode=$true;$script:job.Target.PartitionNumber=2;$script:job.Target.Size=8GB;$script:job.Target.Letter='E';$script:job.Target.VolumeId='{test-volume}'
}
Partition-Fixture
Check ((Assert-UsbSelectedPartition $job).Root -ceq 'E:\') 'Exact partition identity rejected'
$partitionCases=@(
 {$script:part.DiskNumber=8},{$script:part.PartitionNumber=3},{$script:volume.UniqueId='{changed}'},{$script:part.Size=7GB},
 {$script:part.IsBoot=$true},{$script:part.IsSystem=$true},{$script:part.DriveLetter=''},{$script:part.DriveLetter=[char]0},
 {$script:part.DriveLetter='E:'},{$script:part.DriveLetter='F'},{$script:volume.DriveLetter='F'},
 {$script:volume.FileSystem='NTFS'},{$script:wrongMapping=$true},{$script:volume=$null}
)
foreach($case in $partitionCases){Partition-Fixture;& $case;Reject {Assert-UsbSelectedPartition $job} ('Unsafe partition accepted: '+$case)}
Partition-Fixture;$script:sourceDisk=7;$script:sourcePartition=2
Reject {Assert-UsbTargetSafety $job @('C:\fixture\source.iso')} 'Input-file partition accepted'
Partition-Fixture;$script:sourceDisk=7;$script:sourcePartition=1
Check ((Assert-UsbTargetSafety $job @('C:\fixture\source.iso')).Number -eq 7) 'Sibling partition was incorrectly targeted'

Check ((Get-UsbDriveRoot 'e') -ceq 'E:\') 'Letter root construction failed'
foreach($letter in @('',[string][char]0,'E:','E:\','1','EE')){Reject {Get-UsbDriveRoot $letter} 'Invalid letter accepted'}
Check ((Get-UsbCopyTarget 'F:\' 'F:\EFI\BOOT\BOOTX64.EFI' 'E:\') -ceq 'E:\EFI\BOOT\BOOTX64.EFI') 'ISO root relative path failed'
Check ((Get-UsbCopyTarget 'C:\fixture\payload' 'C:\fixture\payload\a\b' 'E:\opentivo') -ceq 'E:\opentivo\a\b') 'Nested payload relative path failed'
foreach($file in @('F:\..\outside','G:\EFI\BOOT\BOOTX64.EFI','F:\file:stream')){Reject {Get-UsbCopyTarget 'F:\' $file 'E:\'} 'Unsafe source path accepted'}
foreach($root in @(':\','E:','relative','\\server\share','\\?\E:\')){Reject {Get-UsbCopyTarget 'F:\' 'F:\file' $root} 'Invalid destination root accepted'}

# The original code interpolated the pre-format DriveLetter. A missing letter
# reproduces the reported .NET Framework path-format exception; the new
# code obtains the letter from fresh partition metadata instead.
$originalPath=':\EFI\BOOT'
$originalFailure=''
try{[void][IO.Directory]::CreateDirectory($originalPath)}catch{$originalFailure=$_.Exception.Message}
Check ($originalFailure -like '*given path*format is not supported*') 'Original missing-letter path-format failure did not reproduce'
Reset-Fixture
$preFormat=[pscustomobject]@{DiskNumber=7;PartitionNumber=2;DriveLetter=''}
Check ((Get-UsbPartitionState $preFormat.DiskNumber $preFormat.PartitionNumber).Root -ceq 'E:\') 'Fresh formatted partition metadata was not used'

# Exercise the actual copying function only against disposable regular files.
$tokens=$null;$errors=$null
$installer=Join-Path $PSScriptRoot '..\installer\Create-Usb.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($installer,[ref]$tokens,[ref]$errors)
Check ($errors.Count -eq 0) 'Installer syntax errors'
$copy=$ast.Find({param($n)$n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Copy-Tree'},$true)
. ([scriptblock]::Create($copy.Extent.Text))
$fixture=Join-Path $PSScriptRoot ('usb-copy-fixture-'+[guid]::NewGuid().ToString('N'))
$fixture=[IO.Path]::GetFullPath($fixture)
Check ($fixture.StartsWith([IO.Path]::GetFullPath($PSScriptRoot)+'\',[StringComparison]::OrdinalIgnoreCase)) 'Unsafe fixture directory'
try {
 $src=Join-Path $fixture 'source';$dst=Join-Path $fixture 'destination'
 [void][IO.Directory]::CreateDirectory((Join-Path $src 'EFI\BOOT'))
 [IO.File]::WriteAllText((Join-Path $src 'EFI\BOOT\BOOTX64.EFI'),'synthetic EFI bytes')
 $script:ReplaceInstaller=$false;$StageOnly='';$ResumeStage=$false
 Copy-Tree $src $dst
 Check ([IO.File]::ReadAllText((Join-Path $dst 'EFI\BOOT\BOOTX64.EFI')) -ceq 'synthetic EFI bytes') 'Disposable copy content mismatch'
 Reject {Copy-Tree $src $dst} 'Existing destination overwritten without permission'
} finally {if([IO.Directory]::Exists($fixture)){[IO.Directory]::Delete($fixture,$true)}}
Check ($script:diskWrites -eq 0) 'Storage operation attempted'
@{status='PASS';checks=$script:checks;synthetic_metadata_reads=$script:metadataReads;physical_disk_enumerations=0;disk_writes=$script:diskWrites;mounts=0}|ConvertTo-Json -Compress
