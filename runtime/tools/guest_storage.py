"""Read the disk driver and its dependencies from the matching Debian initrd."""
import gzip


def storage_modules(path, network=False):
    archive = gzip.decompress(path.read_bytes())
    entries = {}
    offset = 0
    while archive[offset:offset + 6] in (b"070701", b"070702"):
        fields = [int(archive[i:i + 8], 16) for i in range(offset + 6, offset + 110, 8)]
        size, name_size = fields[6], fields[11]
        name_start = offset + 110
        name = archive[name_start:name_start + name_size - 1].decode().removeprefix("./")
        data = (name_start + name_size + 3) & ~3
        if data + size > len(archive):
            raise ValueError("truncated Debian initrd entry")
        entries[name] = (data, size)
        if name == "TRAILER!!!":
            break
        offset = (data + size + 3) & ~3

    def contents(name):
        offset, size = entries[name]
        return archive[offset:offset + size]

    manifests = [name for name in entries if name.startswith("lib/modules/") and name.endswith("/modules.dep")]
    if len(manifests) != 1:
        raise ValueError("expected one kernel module dependency manifest in the Debian initrd")
    manifest = manifests[0]
    base = manifest.removesuffix("modules.dep")
    dependencies = {}
    for line in contents(manifest).decode().splitlines():
        module, _, uses = line.partition(":")
        dependencies[module] = uses.split()

    selected = {}

    def add(name):
        if name in selected:
            return
        for dependency in dependencies[name]:
            add(dependency)
        selected[name] = contents(base + name)

    add("kernel/drivers/ata/ata_piix.ko")
    if network:
        add("kernel/drivers/net/ethernet/amd/pcnet32.ko")
    return [(name.rsplit("/", 1)[-1], data) for name, data in selected.items()]

