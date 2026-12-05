"""Replace named files in a newc initramfs, preserving all other entries."""
import argparse
import gzip
from pathlib import Path
import stat


def repack(source, destination, replacements, additions=None):
    if source.resolve() == destination.resolve() or destination.exists():
        raise ValueError('Use a new output archive')
    data = gzip.decompress(source.read_bytes())
    additions = additions or {}
    at, found, directories = 0, set(), set()
    with gzip.open(destination, 'wb', compresslevel=1) as output:
        while True:
            if data[at:at+6] != b'070701':
                raise ValueError('Invalid newc header')
            fields = [int(data[p:p+8],16) for p in range(at+6,at+110,8)]
            size, name_size = fields[6], fields[11]
            if not name_size or data[at+110+name_size-1] != 0:
                raise ValueError('Invalid newc name')
            name = data[at+110:at+110+name_size-1].decode('ascii')
            if stat.S_ISDIR(fields[1]):
                directories.add(Path(name))
            start = (at+110+name_size+3)&~3
            end = (start+size+3)&~3
            if end > len(data): raise ValueError('Truncated newc file')
            if name in additions:
                raise ValueError(f'Added file already exists: {name}')
            if name == 'TRAILER!!!' and additions:
                from build_loader_initramfs import Initramfs
                packer = Initramfs(output)
                packer.directories = directories
                for added, body in additions.items():
                    packer.file(Path(added), body)
            if name in replacements:
                body = replacements[name]
                fields[6] = len(body)
                header = b'070701'+''.join(f'{v:08x}' for v in fields).encode()
                output.write(header+data[at+110:start])
                output.write(body+b'\0'*(-len(body)%4))
                found.add(name)
            else:
                output.write(data[at:end])
            at = end
            if name == 'TRAILER!!!': break
    if found != replacements.keys():
        destination.unlink()
        raise ValueError(f'Missing archive entries: {replacements.keys()-found}')
    from malta_initrd import pad_boot_image
    pad_boot_image(destination)


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path)
    cli.add_argument('destination',type=Path)
    cli.add_argument('--replace',nargs=2,action='append',default=[],metavar=('GUEST_PATH','HOST_PATH'))
    cli.add_argument('--add',nargs=2,action='append',default=[],metavar=('GUEST_PATH','HOST_PATH'))
    args=cli.parse_args()
    repack(args.source,args.destination,{name:Path(path).read_bytes() for name,path in args.replace},
           {name:Path(path).read_bytes() for name,path in args.add})
