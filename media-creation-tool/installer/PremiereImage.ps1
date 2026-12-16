# Validation receipts bind the firmware accepted by MCT to this user's bytes.
function Assert-PremiereImageReceipt([string]$Image, $Receipt, [string]$FirmwareSha256) {
 if($null -eq $Receipt -or $Receipt.schema -ne 1 -or
    $Receipt.source_sha256 -cnotmatch '^[a-f0-9]{64}$' -or
    $Receipt.tivoapp_sha256 -cne $FirmwareSha256 -or
    $FirmwareSha256 -cnotmatch '^[a-f0-9]{64}$') {
  throw 'Reopen the image in MCT to validate its Premiere 20.7.4d.RC15 firmware.'
 }
 $info=Get-Item -LiteralPath $Image
 if($info.PSIsContainer -or $Receipt.source_bytes -ne $info.Length -or $info.Length -lt 2048) {
  throw 'The selected TiVo image has changed. Reopen it in MCT.'
 }
}

function Write-PremiereImageArchive([string]$Image,[string]$Destination,$Receipt) {
 $input=$null;$output=$null;$gzip=$null;$digest=$null;$created=$false;$complete=$false
 try {
  $input=[IO.File]::Open($Image,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
  $output=[IO.File]::Open($Destination,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None);$created=$true
  $gzip=[IO.Compression.GZipStream]::new($output,[IO.Compression.CompressionLevel]::Fastest,$true)
  $digest=[Security.Cryptography.IncrementalHash]::CreateHash([Security.Cryptography.HashAlgorithmName]::SHA256)
  $buffer=[byte[]]::new(1MB);$length=[long]0
  while(($count=$input.Read($buffer,0,$buffer.Length)) -gt 0) {
   $length+=$count
   if($length -gt $Receipt.source_bytes){throw 'The selected TiVo image changed while being copied.'}
   $digest.AppendData($buffer,0,$count);$gzip.Write($buffer,0,$count)
  }
  $actual=[BitConverter]::ToString($digest.GetHashAndReset()).Replace('-','').ToLowerInvariant()
  if($length -ne $Receipt.source_bytes -or $actual -cne $Receipt.source_sha256) {
   throw 'The selected TiVo image changed after firmware validation. Reopen it in MCT.'
  }
  $gzip.Dispose();$gzip=$null;$output.Flush();$complete=$true
 } finally {
  if($gzip){$gzip.Dispose()};if($output){$output.Dispose()};if($input){$input.Dispose()};if($digest){$digest.Dispose()}
  if($created -and -not $complete){Remove-Item -LiteralPath $Destination -Force}
 }
}

function Set-PremiereImageManifest($Manifest,$Receipt) {
 if($null -eq $Manifest.'premiere.vhd' -or $Manifest.'premiere.vhd'.file -cne 'premiere.vhd.gz') {
  throw 'The installer image manifest is invalid.'
 }
 $Manifest.'premiere.vhd'.sha256=[string]$Receipt.source_sha256
 $Manifest.'premiere.vhd'.source_bytes=[long]$Receipt.source_bytes
 return $Manifest
}
