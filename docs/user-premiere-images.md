# Premiere images from your own TiVo

MIPSdvr supports the Premiere 20.7.4d.RC15 firmware. A disk backup is specific
to its owner: container identifiers, timestamps and partition geometry can
differ without changing that firmware. Compatibility must therefore be checked
against the extracted firmware and required resources, rather than a published
hash of someone else's entire disk.

Supply a fixed or dynamic `.vhd` containing an Apple partition map and the
supported SquashFS root filesystem. A raw disk image or an mfstools `.bak`
must first be restored or converted into that VHD format; renaming the file
does not convert it. Differencing VHDs require their parent and are not accepted.

The source VHD is opened read-only. Its actual checksum is retained for copy
verification and provenance. The USB media records that image's checksum and
size, so the live and installed runtime verify the user's own image.

Compatibility requires the supported `tvbin/tivoapp` SHA-256
`4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482`
and the required original logo/font resources. Both root banks are checked;
an older or empty first bank does not hide a supported second bank. Different
firmware, damaged filesystems and invalid partition/VHD metadata are rejected.

USB creation compresses and verifies the selected image before changing the
USB target. Capacity is checked against the compressed image. A large fixed
VHD may take longer to read even when most of its disk is empty. The compressed
file must fit FAT32's single-file limit.

Installation retains empty ranges as sparse holes, while verifying every
decompressed byte. A large virtual disk therefore need not allocate its full
size on the installation target when those ranges are empty.

Validation covers fixed and partially allocated dynamic VHDs, alternate and
mixed firmware banks, altered disk identifiers and a donor drive's 1 TB
partition geometry with the root near 500 GB. The donor supplied matching
firmware and its real partition map; recordings were not copied. That fixture
tests validation and reads only. A complete installation from an independent
owner-created backup has not yet been tested.

Regression commands:

```powershell
dotnet run --project media-creation-tool/tests/VhdAssetExtractor.Tests.csproj -c Release
powershell -NoProfile -ExecutionPolicy Bypass -File media-creation-tool/tests/PremiereImage.Tests.ps1
```

```bash
python3 -m unittest discover -s runtime/test -p test_user_vhd.py -v
python3 -m unittest discover -s runtime/test -p test_user_image_deploy.py -v
python3 -m unittest discover -s runtime/test -p test_factory_seed.py -v
```

The live gzip/index test requires `indexed_gzip`, which is included in the
installer's Python runtime. Without that dependency, that one test is skipped.
