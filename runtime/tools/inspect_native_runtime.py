"""Check which native tivoapp libraries are available in an extracted Premiere root."""
import argparse
import json
from collections import deque
from pathlib import Path

from mips_elf import MipsElf


def inspect(root, guest_program, library_path, allow_library=False):
    program = root / guest_program
    image = MipsElf(program.read_bytes())
    interpreter = image.interpreter
    if (not interpreter and not allow_library) or (interpreter and not interpreter.startswith("/")):
        raise ValueError(f"{program} has no absolute PT_INTERP")

    def in_root(path):
        return path.resolve().is_relative_to(root)

    def resolve(dependency, source, dynamic):
        origin = "/" + source.parent.relative_to(root).as_posix().rstrip("/")
        runpath = dynamic["runpath"]
        rpath = [] if runpath else dynamic["rpath"]
        search = rpath + library_path + runpath
        directories = [entry.replace("${ORIGIN}", origin).replace("$ORIGIN", origin)
                       for paths in search for entry in paths.split(":")]
        directories += ["/lib", "/usr/lib"]
        for directory in directories:
            if not directory.startswith("/"):
                continue
            candidate = root / directory.lstrip("/") / dependency
            if candidate.is_file() and in_root(candidate):
                return candidate.relative_to(root)
        return None

    start = program.relative_to(root)
    loader = root / interpreter.lstrip("/") if interpreter else None
    pending = deque([start])
    if loader and loader.is_file() and in_root(loader):
        pending.append(loader.relative_to(root))
    libraries = {}
    missing = {}
    errors = {}
    while pending:
        source = pending.popleft()
        if source.as_posix() in libraries or source.as_posix() in errors:
            continue
        path = root / source
        try:
            dynamic = MipsElf(path.read_bytes()).dynamic()
        except (ValueError, OSError) as exc:
            errors[source.as_posix()] = str(exc)
            continue
        dependencies = {}
        for name in dynamic.get("needed", []):
            destination = resolve(name, path, dynamic)
            dependencies[name] = destination.as_posix() if destination else None
            if destination:
                pending.append(destination)
            else:
                missing.setdefault(name, []).append(source.as_posix())
        libraries[source.as_posix()] = dependencies

    return {
        "program": "/" + start.as_posix(),
        "interpreter": interpreter,
        "library_path": library_path,
        "interpreter_present": bool(interpreter and interpreter.lstrip("/") in libraries),
        "entry": f"{image.entry:#010x}",
        "elf_flags": f"{image.flags:#010x}",
        "objects": libraries,
        "missing": missing,
        "invalid_objects": errors,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--program", type=Path, default=Path("tvbin/tivoapp"), help="path relative to root")
    cli.add_argument("--library-path", default="/lib:/platform/lib",
                     help="guest LD_LIBRARY_PATH (default from the Premiere startup script)")
    cli.add_argument("-o", "--output", type=Path)
    args = cli.parse_args()
    root = args.root.resolve()
    program = (root / args.program).resolve()
    if not program.is_relative_to(root):
        cli.error("--program must resolve within the firmware root")
    result = inspect(root, program.relative_to(root), args.library_path.split(":"))
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    return bool(result["missing"] or result["invalid_objects"] or not result["interpreter_present"])


if __name__ == "__main__":
    raise SystemExit(main())

