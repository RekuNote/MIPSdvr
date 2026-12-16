"""Read-only factory/public-state checks for an assembled release payload."""
import argparse,configparser,hashlib,json,re,tarfile
from pathlib import Path,PurePosixPath
from factory_seed import validate_factory_seed

PRIVATE_PARTS={'.git','.ssh','private','sessions','recordings','credentials','android-data'}
PRIVATE_NAMES={'authorized_keys','id_rsa','id_ed25519','host.json','registry.json','watchlist.json',
 'clients.json','tokens.json','credentials.json','sources.json','channels.json','settings.json',
 'machine-id','wpa_supplicant.conf','release-signing.pem','release-signing-candidate.pem'}

def audit(directory):
    directory=Path(directory);factory=validate_factory_seed(directory)
    expected={}
    for line in (directory/'SHA256SUMS').read_text().splitlines():
        digest,name=line.split('  ',1)
        if not re.fullmatch('[a-f0-9]{64}',digest) or name in expected or '..' in PurePosixPath(name).parts:raise ValueError('Invalid checksum inventory')
        expected[name]=digest
    actual={p.relative_to(directory).as_posix():p for p in directory.rglob('*') if p.is_file() and p.name!='SHA256SUMS'}
    if set(expected)!=set(actual):raise ValueError('Unlisted or missing payload files')
    for name,path in actual.items():
        if path.is_symlink() or any(part in PRIVATE_PARTS for part in PurePosixPath(name).parts) or path.name in PRIVATE_NAMES:raise ValueError('Private payload path: '+name)
        with path.open('rb') as stream:found=hashlib.file_digest(stream,'sha256').hexdigest()
        if found!=expected[name]:raise ValueError('Payload checksum mismatch: '+name)
    inspected=0;settings=0
    with tarfile.open(directory/'application.tar.gz') as archive:
        seen=set()
        for entry in archive:
            name=entry.name.rstrip('/');path=PurePosixPath(name)
            if name in seen:raise ValueError('Duplicate application member')
            seen.add(name)
            if path.is_absolute() or '..' in path.parts or any(part in PRIVATE_PARTS for part in path.parts) or path.name in PRIVATE_NAMES:
                raise ValueError('Private application path: '+name)
            if entry.isdir():continue
            if not entry.isfile() or entry.size>256*1024*1024:raise ValueError('Unsafe application member')
            if path.suffix.lower() in ('.tvlist','.m3u','.m3u8','.apk','.sqlite','.sqlite3','.db','.log','.vhd','.img'):
                raise ValueError('Runtime state cannot be in application code: '+name)
            if path.suffix in ('.py','.sh','.ini','.json','.pem','.js','.tcl','.cs'):
                body=archive.extractfile(entry).read()
                if re.search(br'-----BEGIN(?: RSA)? PRIVATE KEY-----\s+[A-Za-z0-9+/=]{20,}\s',body):raise ValueError('Private signing material in '+name)
                if path.name=='settings.ini':
                    config=configparser.ConfigParser(interpolation=None);config.read_string(body.decode('utf-8-sig'))
                    for section in config.sections():
                        for key,value in config.items(section):
                            if value.strip() and any(word in key.lower() for word in ('password','token','server','url','ssid','username','api_key')):
                                raise ValueError('Nonempty owner setting: '+section+'.'+key)
                    settings+=1
                inspected+=1
    return {'passed':True,'factory_seed':factory,'payload_files':len(actual),'application_members':len(seen),
        'text_inputs_checked':inspected,'clean_default_configs':settings,'personal_settings_included':False,
        'channels_or_playlists_included':False,'private_credentials_included':False,'developer_git_metadata_included':False}

if __name__=='__main__':
    cli=argparse.ArgumentParser();cli.add_argument('directory',type=Path);args=cli.parse_args()
    print(json.dumps(audit(args.directory),indent=2))
