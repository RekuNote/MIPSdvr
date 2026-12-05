"""Add Debian network sources when the installer left only offline sources."""
import re
from pathlib import Path

def has_binary_network_source(text,deb822=False):
    if not deb822:
        return any(re.match(r'^deb\s+(?:\[[^\]]+\]\s+)?https?://',line.strip()) for line in text.splitlines())
    for paragraph in re.split(r'\n\s*\n',text):
        fields={}
        for line in paragraph.splitlines():
            key,separator,value=line.partition(':')
            if separator and not line.lstrip().startswith('#'):fields[key.lower()]=value.strip()
        if fields.get('enabled','yes').lower()=='no':continue
        if 'deb' in fields.get('types','').split() and re.search(r'https?://',fields.get('uris','')):return True
    return False

def main():
    apt=Path('/etc/apt');paths=[apt/'sources.list',*(apt/'sources.list.d').glob('*.list'),*(apt/'sources.list.d').glob('*.sources')]
    if any(p.exists() and has_binary_network_source(p.read_text(),p.suffix=='.sources') for p in paths):return
    release={}
    for line in Path('/etc/os-release').read_text().splitlines():
        key,sep,value=line.partition('=')
        if sep:release[key]=value.strip('"')
    if release.get('ID')!='debian' or release.get('VERSION_CODENAME')!='trixie':raise RuntimeError('Automatic repository recovery is limited to the bundled Debian 13 installation')
    path=apt/'sources.list.d/opente3.sources'
    path.write_text('Types: deb\nURIs: https://deb.debian.org/debian\nSuites: trixie trixie-updates\nComponents: main non-free-firmware\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: https://security.debian.org/debian-security\nSuites: trixie-security\nComponents: main non-free-firmware\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n')
    print('Enabled Debian 13 network repositories for MIPSdvr dependencies.')

if __name__=='__main__':main()
