param([string]$SourceImage)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../installer/PremiereImage.ps1')
$work=Join-Path ([IO.Path]::GetTempPath()) ('premiere-image-test-'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
$files=@()
function Assert($condition,[string]$message){if(-not $condition){throw $message};Write-Output ('PASS '+$message)}
function Reject([scriptblock]$Action,[string]$Message){try{& $Action}catch{Write-Output ('PASS '+$Message);return};throw ('Not rejected: '+$Message)}
try {
 if($SourceImage){$source=[IO.Path]::GetFullPath($SourceImage)}else{
  $source=Join-Path $work 'owner.vhd';$files+=$source
  $bytes=[byte[]]::new(2MB);$bytes[0]=0x79;$bytes[1000]=0x35
  [IO.File]::WriteAllBytes($source,$bytes)
 }
 $size=(Get-Item -LiteralPath $source).Length
 $sha=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
 $firmware='4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482'
 $receipt=[pscustomobject]@{schema=1;source_sha256=$sha;source_bytes=$size;tivoapp_sha256=$firmware}
 Assert-PremiereImageReceipt $source $receipt $firmware
 $archive=Join-Path $work 'owner.vhd.gz';$files+=$archive
 Write-PremiereImageArchive $source $archive $receipt
 $input=[IO.File]::OpenRead($archive);$gzip=[IO.Compression.GZipStream]::new($input,[IO.Compression.CompressionMode]::Decompress);$hash=[Security.Cryptography.SHA256]::Create()
 try {$actual=[BitConverter]::ToString($hash.ComputeHash($gzip)).Replace('-','').ToLowerInvariant()}finally{$gzip.Dispose();$input.Dispose();$hash.Dispose()}
 Assert ($actual -ceq $sha) 'The compressed copy preserves the complete owner image'
 Assert ((Get-Item -LiteralPath $archive).Length -lt $size) 'Capacity can use compressed size for a mostly empty fixed VHD'
 Assert ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant() -ceq $sha) 'The source image is unchanged'
 $manifest=[pscustomobject]@{'runtime.ext4'=[pscustomobject]@{sha256='factory';source_bytes=4294967296};'premiere.vhd'=[pscustomobject]@{file='premiere.vhd.gz';sha256='canonical';source_bytes=123}}
 $manifest=Set-PremiereImageManifest $manifest $receipt
 Assert ($manifest.'premiere.vhd'.sha256 -ceq $sha -and $manifest.'premiere.vhd'.source_bytes -eq $size) 'Live boot and deployment receive the actual owner checksum and size'
 Assert ($manifest.'runtime.ext4'.sha256 -ceq 'factory') 'The factory runtime identity is preserved'
 Reject {Assert-PremiereImageReceipt $source $null $firmware} 'An unvalidated image is refused'
 Reject {Assert-PremiereImageReceipt $source $receipt ('0'*64)} 'A different firmware identity is refused'
 $bad=Join-Path $work 'changed.gz';$files+=$bad
 $receipt.source_sha256='0'*64
 Reject {Write-PremiereImageArchive $source $bad $receipt} 'A source changed since validation is refused'
 Assert (-not (Test-Path -LiteralPath $bad)) 'A failed copy leaves no partial archive'
 $receipt.source_sha256=$sha
 Reject {Write-PremiereImageArchive $source $archive $receipt} 'An existing archive is never overwritten'
 Assert ((Get-Item -LiteralPath $archive).Length -gt 0) 'An existing archive survives a rejected overwrite'
} finally {
 foreach($file in $files){if(Test-Path -LiteralPath $file){Remove-Item -LiteralPath $file -Force}}
 [IO.Directory]::Delete($work,$false)
}
