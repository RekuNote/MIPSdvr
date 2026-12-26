"""Bounded local hardware actions for the installed MIPSdvr account."""
import contextlib,fcntl,json,os,pwd,re,socket,socketserver,stat,struct,subprocess,tempfile,threading,time
from pathlib import Path
ROOT=Path('/run/opentivo-hardware')
DATA=Path('/var/lib/opente3')


def atomic(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.new');temporary.write_text(json.dumps(value),encoding='utf-8');temporary.chmod(0o644);temporary.replace(path)


@contextlib.contextmanager
def foreground():
    """The viewer is waiting: this low-priority service starts one helper first."""
    from foreground_priority import low_end
    thread=threading.get_native_id();nice=os.getpriority(os.PRIO_PROCESS,thread);raised=False
    try:
        os.setpriority(os.PRIO_PROCESS,thread,0)
        if low_end():os.sched_setscheduler(thread,os.SCHED_RR,os.sched_param(2));raised=True
    except OSError:pass
    try:yield
    finally:
        try:
            if raised:os.sched_setscheduler(thread,os.SCHED_OTHER,os.sched_param(0))
            os.setpriority(os.PRIO_PROCESS,thread,nice)
        except OSError:pass


def system_leds(root=Path('/sys/class/leds')):
    result=[]
    for path in root.glob('*'):
        name=path.name.lower()
        if not ('power' in name or name.endswith(':status')):continue
        if any(v in name for v in ('input','kbd','keyboard','wifi','phy','wlan','disk','charging','battery','warning')):continue
        if not (path/'brightness').is_file():continue
        result.append(path)
    return result


class Hardware:
    def __init__(self,account):
        self.account=account;self.lock=threading.RLock();self.mounts={};self.selected=None
        try:self.preferences=json.loads((DATA/'hardware-preferences.json').read_text())
        except (OSError,ValueError):self.preferences={}
        if self.preferences.get('lights') is False:self.leds(False)
        try:self.selected=json.loads((DATA/'external-storage.json').read_text()).get('uuid')
        except (OSError,ValueError):pass
    def leds(self,enabled=None):
        paths=system_leds()
        if enabled is not None and type(enabled) is not bool:raise ValueError('Invalid light setting')
        if enabled is not None:
            for path in paths:
                trigger=path/'trigger'
                if trigger.exists():trigger.write_text('none')
                value=(path/'max_brightness').read_text().strip() if enabled else '0'
                (path/'brightness').write_text(value)
            self.preferences['lights']=enabled;atomic(DATA/'hardware-preferences.json',self.preferences)
        return dict(available=bool(paths),enabled=any(int((p/'brightness').read_text())>0 for p in paths))
    def partitions(self):
        output=subprocess.check_output(['lsblk','-J','-p','-b','-o','PATH,TYPE,TRAN,FSTYPE,LABEL,UUID,MAJ:MIN,SIZE,MODEL,MOUNTPOINTS'],text=True,timeout=5)
        result=[]
        def walk(node,usb=False,model='',system=False):
            usb=usb or node.get('tran')=='usb';model=node.get('model') or model
            mounts=[p for p in node.get('mountpoints') or [] if p]
            system=system or any(p in ('/','/boot','/boot/efi') for p in mounts)
            if node.get('type')=='disk':
                def host_volume(n):return any(p in ('/','/boot','/boot/efi') for p in n.get('mountpoints') or []) or any(host_volume(c) for c in n.get('children') or [])
                system=system or host_volume(node)
            if usb and not system and node.get('fstype') in ('vfat','exfat','ext4','ntfs','ntfs3','xfs','btrfs'):
                label=str(node.get('label') or '')
                if not any(v in label.lower() for v in ('opentivo','debian','installer')):
                    row=dict(node);row['model']=str(model).strip();result.append(row)
            for child in node.get('children') or []:walk(child,usb,model,system)
        for node in json.loads(output)['blockdevices']:walk(node)
        return result
    def inspect(self):
        rows=[]
        for row in self.partitions():
            device=Path(row['path'])
            if not device.is_relative_to('/dev') or not stat.S_ISBLK(device.stat().st_mode):continue
            identity=str(row.get('uuid') or '')
            if not identity:continue
            candidates=[Path(p) for p in row.get('mountpoints') or [] if p]
            mount=next((p for p in candidates if p.is_relative_to(ROOT/'media')),candidates[0] if candidates else None)
            if mount is None:
                mount=ROOT/'media'/re.sub('[^a-zA-Z0-9_-]','_',identity)
                mount.mkdir(parents=True,exist_ok=True);mount.chmod(0o755)
                options='ro,nosuid,nodev,noexec'+(',noload' if row['fstype']=='ext4' else ',norecover' if row['fstype'].startswith('ntfs') else '')
                result=subprocess.run(['mount','-o',options,str(device),str(mount)],capture_output=True,timeout=8)
                if result.returncode:continue
                self.mounts[str(device)]=mount
            markers=['live/filesystem.squashfs','opente3/application.tar.gz','opente3/update-release.json','.disk/info']
            if any((mount/name).exists() for name in markers):continue
            rows.append(dict(uuid=identity,device=str(device),mount=str(mount),filesystem=row['fstype'],
                label=row.get('label') or row['model'] or 'USB storage',size=int(row.get('size') or 0)))
        return rows
    def storage(self):
        rows=self.inspect();selected=next((row for row in rows if row['uuid']==self.selected),None)
        if selected:self.activate_storage(selected)
        target=Path(selected['mount'])/'OpenTiVo/MyShows' if selected else None
        available=bool(target and target.is_dir() and not target.is_symlink())
        atomic(ROOT/'storage.json',dict(uuid=self.selected,available=available,path=str(target) if available else None))
        return dict(drives=rows,selected=self.selected,available=available)
    def use_storage(self,identity):
        if identity is None:
            self.selected=None;atomic(DATA/'external-storage.json',dict(uuid=None));self.storage();return True
        row=next((item for item in self.inspect() if item['uuid']==identity),None)
        if not row:raise ValueError('USB storage is no longer available')
        self.activate_storage(row)
        self.selected=identity;atomic(DATA/'external-storage.json',dict(uuid=identity));self.storage();return True
    def activate_storage(self,row):
        mount=Path(row['mount']);options='remount,rw,nosuid,nodev,noexec'
        if row['filesystem'] in ('vfat','exfat','ntfs','ntfs3'):
            options+=f',uid={self.account.pw_uid},gid={self.account.pw_gid},umask=0077'
        mounted=subprocess.check_output(['findmnt','-n','-o','OPTIONS','--target',str(mount)],text=True,timeout=3).strip().split(',')
        if 'ro' in mounted:
            allowed=any(mount.is_relative_to(root) for root in (ROOT/'media',Path('/run/opentivo-update/media')))
            if not allowed:raise ValueError('This USB filesystem is read-only')
            subprocess.run(['mount','-o',options,str(row['device']),str(mount)],check=True,capture_output=True,timeout=8)
        directory=mount
        for name in ('OpenTiVo','MyShows'):
            directory=directory/name
            if directory.is_symlink():raise ValueError('Storage folders must not be links')
            directory.mkdir(mode=0o700,exist_ok=True)
            try:os.chown(directory,self.account.pw_uid,self.account.pw_gid)
            except PermissionError:
                if directory.stat().st_uid!=self.account.pw_uid:raise
    def request(self,data):
        if not isinstance(data,dict):raise ValueError('Invalid hardware request')
        with self.lock:
            action=data.get('action')
            if action=='open-settings-submenu':
                if set(data)!={'action','session_id','parent_id'}:raise ValueError('Invalid Settings navigation request')
                lease,parent=data['session_id'],data['parent_id']
                if not isinstance(lease,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',lease):raise ValueError('Invalid Settings session')
                if not isinstance(parent,str) or not re.fullmatch(r'[0-9]{1,20}',parent):raise ValueError('Invalid Settings parent')
                from jellyfin_server_menu import current_top
                from linux_guest import execute
                try:
                    with tempfile.TemporaryDirectory(prefix='opente3-settings-submenu-') as temporary:
                        path=Path(temporary)/'settings-submenu.tcl'
                        path.write_text('set command [list .type TvFsmHostCommand eType EVENT name TvSettings:Recording name2 {}]\n'
                            'set payload [tvidl listtoserial $command]\n'
                            'tvbus sendandforget TvFsmHostProtocol $payload\n'
                            'puts OPENTE3_SETTINGS_SUBMENU_EVENT_SENT\n'
                            'after 500 {set done 1}\nvwait done\nexit\n')
                        # Storage scans share this lock. Revalidate after any
                        # queueing and immediately before the original event.
                        view=json.loads((DATA/'viewer-session.json').read_text())
                        if not view.get('running') or view.get('session_id')!=lease:raise ValueError('Settings session changed')
                        if current_top(DATA)!=('atlas_settings:TvSettingsSettingsMenu',parent):raise ValueError('Settings parent changed')
                        with foreground():output=execute(path,timeout=15,session_id=lease)
                        if 'OPENTE3_SETTINGS_SUBMENU_EVENT_SENT' not in output.splitlines():raise ValueError('Settings event was not sent')
                except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError):
                    raise ValueError('Unable to open Settings submenu') from None
                return dict(event_sent=True)
            if action=='leds':return self.leds(data.get('enabled'))
            if action=='storage':return self.storage()
            if action=='use-storage':return self.use_storage(data.get('uuid'))
            if action=='receivers':
                from ir_input import receivers
                return receivers()
            if action=='flirc-prepare':
                from flirc_support import prepare
                return prepare()
            raise ValueError('Unsupported hardware action')


def request(action,**values):
    message=json.dumps(dict(action=action,**values)).encode()+b'\n'
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(25);connection.connect(str(ROOT/'control.sock'));connection.sendall(message)
        reply=b''
        while b'\n' not in reply:
            chunk=connection.recv(65536)
            if not chunk or len(reply)>262144:raise ValueError('Invalid hardware response')
            reply+=chunk
        result=json.loads(reply)
        if not result.get('ok'):raise ValueError(result.get('error') or 'Hardware action failed')
        return result.get('value')


def main():
    from linux_host import runtime_account
    account=runtime_account();ROOT.mkdir(mode=0o755,exist_ok=True);ROOT.chmod(0o755)
    (ROOT/'media').mkdir(mode=0o755,exist_ok=True);(ROOT/'media').chmod(0o755)
    lock=(ROOT/'service.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    hardware=Hardware(account)
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            credentials=self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
            uid=struct.unpack('3i',credentials)[1]
            if uid not in (0,account.pw_uid):return
            self.request.settimeout(15);raw=self.rfile.readline(4097)
            if len(raw)>4096:return
            try:value=hardware.request(json.loads(raw));result=dict(ok=True,value=value)
            except (OSError,ValueError,subprocess.SubprocessError) as error:result=dict(ok=False,error=str(error)[:160])
            self.wfile.write(json.dumps(result).encode()+b'\n')
    path=ROOT/'control.sock'
    if path.exists():
        if not stat.S_ISSOCK(path.stat().st_mode):raise ValueError('Unexpected hardware endpoint')
        path.unlink()
    with socketserver.ThreadingUnixStreamServer(str(path),Handler) as server:
        path.chmod(0o600);os.chown(path,account.pw_uid,account.pw_gid)
        from ir_input import InputLoop
        InputLoop(account).start()
        def refresh():
            while True:
                try:
                    with hardware.lock:hardware.storage()
                except (OSError,ValueError,subprocess.SubprocessError):pass
                time.sleep(5)
        threading.Thread(target=refresh,daemon=True).start();server.serve_forever()

if __name__=='__main__':main()
