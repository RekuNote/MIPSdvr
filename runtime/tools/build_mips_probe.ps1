param([Parameter(Mandatory=$true)][string]$Source,[Parameter(Mandatory=$true)][string]$Output)
$zigRoot = (Resolve-Path "$PSScriptRoot/../research/brf/boot/zig-x86_64-windows-0.14.1").Path
$compileArgs = @('cc','-target','mips-linux-gnu.2.17','-march=mips32','-O2','-shared','-fPIC','-nostdlib','-o',$Output,$Source)
foreach ($headerDir in @('mips-linux-gnueabihf','generic-glibc','mips-linux-any','any-linux-any')) { $compileArgs += @('-isystem',"$zigRoot/lib/libc/include/$headerDir") }
& "$zigRoot/zig.exe" @compileArgs
if($LASTEXITCODE -ne 0){throw 'MIPS probe compilation failed'}
