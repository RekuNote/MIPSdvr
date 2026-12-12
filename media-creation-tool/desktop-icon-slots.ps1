param([Parameter(Mandatory=$true)][string]$OutputPath)
$ErrorActionPreference='Stop'
# Empty, project-generated Win32 icon slots. The personal logo is inserted
# from the user's VHD in-place, preserving the .NET single-file offsets.
$sizes=@(16,32,48,256)
$frames=@()
foreach($size in $sizes){
    $stream=[IO.MemoryStream]::new();$writer=[IO.BinaryWriter]::new($stream)
    $pixels=$size*$size*4;$mask=[int]([math]::Ceiling($size/32)*4)*$size
    $writer.Write([uint32]40);$writer.Write([int32]$size);$writer.Write([int32]($size*2))
    $writer.Write([uint16]1);$writer.Write([uint16]32);$writer.Write([uint32]0)
    $writer.Write([uint32]$pixels)
    1..4 | ForEach-Object {$writer.Write([uint32]0)}
    $writer.Write([byte[]]::new($pixels))
    $transparent=[byte[]]::new($mask);for($i=0;$i -lt $mask;$i++){$transparent[$i]=255};$writer.Write($transparent)
    $frames+=,@{Size=$size;Bytes=$stream.ToArray()};$writer.Dispose();$stream.Dispose()
}
$file=[IO.File]::Create([IO.Path]::GetFullPath($OutputPath));$output=[IO.BinaryWriter]::new($file)
try{
    $output.Write([uint16]0);$output.Write([uint16]1);$output.Write([uint16]$frames.Count)
    $offset=6+16*$frames.Count
    foreach($frame in $frames){
        $dimension=if($frame.Size -eq 256){0}else{$frame.Size}
        $output.Write([byte]$dimension);$output.Write([byte]$dimension);$output.Write([byte]0);$output.Write([byte]0)
        $output.Write([uint16]1);$output.Write([uint16]32);$output.Write([uint32]$frame.Bytes.Length);$output.Write([uint32]$offset)
        $offset+=$frame.Bytes.Length
    }
    foreach($frame in $frames){$output.Write([byte[]]$frame.Bytes)}
}finally{$output.Dispose();$file.Dispose()}
