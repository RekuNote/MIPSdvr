"""Keep boot-map space after this Malta kernel's compressed initramfs.

With the current QEMU/kernel pair, some otherwise valid image lengths leave
too little low RAM after the initrd and panic before decompression. A length
of 128 KiB * N + 1 reproduces the verified successful placement. Gzip permits
zero padding; the firmware archive's decompressed contents do not change.
"""
from pathlib import Path


def pad_boot_image(path):
    path=Path(path)
    length=path.stat().st_size
    padded=((length-1+131071)//131072)*131072+1
    if padded>length:
        with path.open('ab') as output: output.write(bytes(padded-length))
    return padded
