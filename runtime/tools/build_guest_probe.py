"""Build a development Tcl load probe for the original firmware ABI."""
import argparse,subprocess
from pathlib import Path
cli=argparse.ArgumentParser(description=__doc__)
cli.add_argument('zig',type=Path);cli.add_argument('source',type=Path);cli.add_argument('output',type=Path)
args=cli.parse_args();zig=args.zig.resolve(strict=True)
command=[str(zig),'cc','-target','mips-linux-gnu.2.17','-march=mips32','-O2','-fPIC','-shared','-nostdlib','-Wl,--hash-style=sysv']
command+=['-Wl,--version-script='+str(Path(__file__).resolve().parents[1]/'native/probe_exports.map')]
for header in ('mips-linux-gnueabihf','generic-glibc','mips-linux-any','any-linux-any'):
 command+=['-isystem',str(zig.parent/'lib/libc/include'/header)]
subprocess.run(command+[str(args.source),'-o',str(args.output)],check=True)
