"""Retire installer-media APT entries and retain usable Debian network sources."""
import argparse
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

MEDIA_ROOTS = ('/run/live/medium', '/lib/live/mount/medium', '/run/opentivo-media', '/cdrom')
NETWORK_SOURCES = '''Types: deb
URIs: https://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: https://security.debian.org/debian-security
Suites: trixie-security
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
'''

def _media_uri(uri):
    if uri.lower().startswith('cdrom:'):
        return True
    parsed = urlsplit(uri)
    if parsed.scheme.lower() != 'file' or parsed.netloc not in ('', 'localhost'):
        return False
    path = posixpath.normpath(unquote(parsed.path))
    return any(path == root or path.startswith(root + '/') for root in MEDIA_ROOTS)

def _paragraphs(text):
    return re.split(r'(\r?\n[ \t]*\r?\n)', text)

def _fields(paragraph):
    fields = {}
    current = None
    for line in paragraph.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if line[0].isspace() and current:
            fields[current] += ' ' + line.strip()
        else:
            key, separator, value = line.partition(':')
            current = key.lower() if separator else None
            if current:
                fields[current] = value.strip()
    return fields

def _set_field(paragraph, name, value):
    result = []
    replacing = found = False
    for line in paragraph.splitlines(keepends=True):
        if line.lstrip().startswith('#'):
            result.append(line)
            continue
        if line[:1].isspace() and replacing:
            continue
        replacing = line.partition(':')[0].lower() == name.lower()
        if replacing:
            if not found:
                result.append(name + ': ' + value + '\n')
                found = True
        else:
            result.append(line)
    if not found:
        if result and not result[-1].endswith('\n'):
            result[-1] += '\n'
        result.append(name + ': ' + value + '\n')
    return ''.join(result)

def disable_installation_media(text, deb822=False):
    """Leave custom mirrors/local repositories and already disabled entries alone."""
    if not deb822:
        result = []
        for line in text.splitlines(keepends=True):
            match = re.match(r'^\s*deb(?:-src)?\s+(?:\[[^\]]+\]\s+)?(\S+)', line)
            if match and _media_uri(match[1]):
                result.append('# Disabled installer media by MIPSdvr: ' + line)
            else:
                result.append(line)
        return ''.join(result)
    paragraphs = _paragraphs(text)
    for index, paragraph in enumerate(paragraphs):
        fields = _fields(paragraph)
        if fields.get('enabled', 'yes').lower() == 'no':
            continue
        uris = fields.get('uris', '').split()
        remaining = [uri for uri in uris if not _media_uri(uri)]
        if len(remaining) == len(uris):
            continue
        if remaining:
            paragraphs[index] = _set_field(paragraph, 'URIs', ' '.join(remaining))
        else:
            paragraphs[index] = _set_field(paragraph, 'Enabled', 'no')
    return ''.join(paragraphs)

def has_binary_network_source(text, deb822=False):
    if not deb822:
        return any(re.match(r'^deb\s+(?:\[[^\]]+\]\s+)?https?://', line.strip())
                   for line in text.splitlines())
    for paragraph in _paragraphs(text):
        fields = _fields(paragraph)
        if fields.get('enabled', 'yes').lower() == 'no':
            continue
        if ('deb' in fields.get('types', '').split() and
                any(uri.startswith(('http://', 'https://')) for uri in fields.get('uris', '').split())):
            return True
    return False

def _within(root, path):
    if not path.resolve().is_relative_to(root):
        raise RuntimeError('Package source path escapes the selected system')
    return path

def ensure_sources(root=Path('/')):
    root = Path(root).resolve()
    apt = _within(root, root / 'etc/apt')
    sourceparts = _within(root, apt / 'sources.list.d')
    sourceparts.mkdir(parents=True, exist_ok=True)
    paths = [apt / 'sources.list', *sorted(sourceparts.glob('*.list')),
             *sorted(sourceparts.glob('*.sources'))]
    for path in paths:
        _within(root, path)
        _within(root, path.with_name(path.name + '.mipsdvr-backup'))
    changed = []
    online = False
    for path in paths:
        if not path.is_file():
            continue
        original = path.read_text()
        corrected = disable_installation_media(original, path.suffix == '.sources')
        if corrected != original:
            backup = path.with_name(path.name + '.mipsdvr-backup')
            if not backup.exists():
                backup.write_text(original)
                backup.chmod(path.stat().st_mode & 0o777)
            path.write_text(corrected)
            changed.append(path.relative_to(root).as_posix())
        online |= has_binary_network_source(corrected, path.suffix == '.sources')
    added = None
    if not online:
        release = {}
        for line in _within(root, root / 'etc/os-release').read_text().splitlines():
            key, separator, value = line.partition('=')
            if separator:
                release[key] = value.strip('"')
        if release.get('ID') != 'debian' or release.get('VERSION_CODENAME') != 'trixie':
            raise RuntimeError('Automatic repository recovery is limited to the bundled Debian 13 installation')
        # Use an unused name; never overwrite a user's disabled/custom source.
        path = sourceparts / 'mipsdvr.sources'
        number = 1
        while path.exists() or path.is_symlink():
            path = sourceparts / f'mipsdvr-recovery-{number}.sources'
            number += 1
        path.write_text(NETWORK_SOURCES)
        added = path.relative_to(root).as_posix()
    return {'disabled_media_files': changed, 'added_network_source': added}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('/'))
    result = ensure_sources(parser.parse_args().root)
    if result['disabled_media_files']:
        print('MIPSdvr: disabled installer-media package sources; originals retained as .mipsdvr-backup.')
    if result['added_network_source']:
        print('MIPSdvr: enabled Debian 13 network repositories for required packages.')

if __name__ == '__main__':
    main()
