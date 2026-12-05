"""Extract video timing records from the matching Premiere Nexus driver."""
import hashlib
import struct


def video_timings(path):
    data = path.read_bytes()
    expected = "815088e1897c2a5a4f9f79ef2d60d55f09c0675abb2f2c2ccf19cc241f7b73ad"
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Nexus timing offsets are verified only for the Premiere BCM7405 module")
    table = bytearray(256 * 0x34)
    for entry in range(113):
        index, mode = struct.unpack_from(">II", data, 0x31d89c + entry * 8)
        if index >= 0x71 or mode >= 256:
            continue
        timing = struct.unpack_from(">18I", data, 0x325270 + index * 72)
        # Field selection in the driver's NEXUS_VideoFormat_GetInfo.
        columns = [*timing[1:10], timing[11], timing[15], timing[13] & 0xff000000, timing[14]]
        struct.pack_into(">13I", table, mode * 0x34, *columns)
    return bytes(table)
