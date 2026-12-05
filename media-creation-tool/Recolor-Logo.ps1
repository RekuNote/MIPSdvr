param([string]$Source='C:\Users\USER\Downloads\tivo_png.png')
Add-Type -AssemblyName PresentationCore
$decoder=[Windows.Media.Imaging.BitmapDecoder]::Create([uri]$Source,[Windows.Media.Imaging.BitmapCreateOptions]::PreservePixelFormat,[Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
$image=[Windows.Media.Imaging.FormatConvertedBitmap]::new($decoder.Frames[0],[Windows.Media.PixelFormats]::Bgra32,$null,0)
$stride=$image.PixelWidth*4;$pixels=[byte[]]::new($stride*$image.PixelHeight);$image.CopyPixels($pixels,$stride,0)
for($i=0;$i -lt $pixels.Length;$i+=4){
 $luminance=[int](0.114*$pixels[$i]+0.587*$pixels[$i+1]+0.299*$pixels[$i+2])
 $alpha=[byte](([int]$pixels[$i+3])*(255-$luminance)/255)
 $pixels[$i]=244;$pixels[$i+1]=242;$pixels[$i+2]=237;$pixels[$i+3]=$alpha
}
$result=[Windows.Media.Imaging.BitmapSource]::Create($image.PixelWidth,$image.PixelHeight,96,96,[Windows.Media.PixelFormats]::Bgra32,$null,$pixels,$stride)
foreach($destination in @("$PSScriptRoot\assets\tivo-white.png","$PSScriptRoot\installer\live\tivo-white.png")){
 $encoder=[Windows.Media.Imaging.PngBitmapEncoder]::new();$encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($result));$f=[IO.File]::Create($destination);try{$encoder.Save($f)}finally{$f.Dispose()}
}
Write-Output 'Recoloured the supplied logo; black artwork is off-white and the background is transparent.'
