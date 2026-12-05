"""Start the existing Debian WSL host with a temporary bounded allocation.

No distribution installation, shutdown, or changes to other projects. Restore
the exact .wslconfig bytes after startup, including when startup fails.
"""
import json,subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def decoded(data):return data.decode('utf-16le' if b'\0' in data[:100] else 'utf-8',errors='replace')

def main():
    config=Path.home()/'.wslconfig'
    original=config.read_bytes() if config.exists() else None
    if original is not None:
        # Preserve existing user preferences; this helper is intentionally
        # limited to a machine with no custom global WSL configuration.
        raise SystemExit('Existing .wslconfig preserved; inspect its resource settings before continuing')
    inventory=subprocess.run(['wsl.exe','--list','--running','--quiet'],capture_output=True,check=True)
    if decoded(inventory.stdout).replace('\0','').strip():
        raise SystemExit('An existing WSL instance is running; its configuration was not changed')
    content=b'[wsl2]\nmemory=2GB\nprocessors=2\nswap=0\n'
    directory=ROOT/'research/usermode';directory.mkdir(parents=True,exist_ok=True)
    (directory/'temporary-wsl-config.txt').write_bytes(content)
    try:
        config.write_bytes(content)
        result=subprocess.run(['wsl.exe','-d','Debian','--exec','/bin/sh','-c',
            'uname -m; id; command -v qemu-mips; command -v qemu-mips-static; command -v qemu-img; command -v gcc; command -v cmake; df -h / /mnt/c; cat /etc/os-release'],
            capture_output=True,timeout=50)
        text=decoded(result.stdout)+decoded(result.stderr)
        (directory/'wsl-startup.log').write_text(text,encoding='utf-8')
        print(text)
        if result.returncode==0:
            # Keep only this task's host active after restoring the startup
            # configuration. No other distribution is restarted or stopped.
            keeper=subprocess.Popen(['wsl.exe','-d','Debian','--exec','/bin/sleep','1800'],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            (directory/'wsl-keepalive.json').write_text(json.dumps({'pid':keeper.pid,'distribution':'Debian','seconds':1800}))
        return result.returncode
    finally:
        if config.exists() and config.read_bytes()==content:config.unlink()

if __name__=='__main__':raise SystemExit(main())
