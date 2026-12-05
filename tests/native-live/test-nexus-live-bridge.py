"""Compile the actual bridge and transport metadata with loopback feeders.

Run under Debian. No firmware/runtime connection or UI action is performed.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--native", type=Path, required=True)
parser.add_argument("--cc", default="gcc")
parser.add_argument("--qemu", help="Use a static MIPS o32 binary instead of native ASan/UBSan")
args = parser.parse_args()
fixture = Path(__file__).with_suffix(".c")
with tempfile.TemporaryDirectory(prefix="opente3-live-bridge-") as temporary:
    binary = Path(temporary) / "fixture"
    checks = (["-mips32", "-mabi=32", "-mfp32", "-O2", "-static"] if args.qemu else
              ["-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer"])
    subprocess.run([args.cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                    "-Wno-unused-parameter", *checks, "-pthread", "-I", str(args.native),
                    str(fixture), str(args.native / "nexus_transport.c"), "-ldl", "-o", str(binary)], check=True)
    subprocess.run(([args.qemu] if args.qemu else []) + [str(binary)], check=True, timeout=30)
