"""Installation controller for the original Premiere SD screens.

The firmware owns all pixels, lists, keyboard, progress icons and navigation.
This process exposes bounded loopback state and calls the existing installer
backend only after a current, explicit disk confirmation.
"""
import configparser
import html
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import textwrap
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from wifi_setup import connect_wifi as join_wifi, failure_message as wifi_failure_message

REGIONS = ['United States', 'Canada', 'United Kingdom', 'Australia', 'Other / Rest of World']
ZONES = dict(zip(REGIONS, ['America/Los_Angeles', 'America/Toronto', 'Europe/London', 'Australia/Sydney', 'Etc/UTC']))
INSTALL_STEPS = [(0,'Validate installation payload'),
                 (6,'Provision target filesystems'),
                 (9,'Deploy Linux base'),
                 (69,'Configure MIPSdvr runtime'),
                 (91,'Finalize boot environment')]
UPDATE_STEPS = [(0,'Validate update payload'),
                (15,'Mount installed filesystems'),
                (20,'Deploy MIPSdvr payload'),
                (55,'Configure MIPSdvr runtime'),
                (86,'Finalize boot environment')]


def clean(value, limit=500):
    return ' '.join(str(value).split())[:limit]


def display_task(value):
    # Package diagnostics stay verbatim in the private log. The setup UI uses
    # the product's terminology even when a package reports its distro name.
    value=re.sub(r'calamares-settings-debian','live installer settings',str(value),flags=re.I)
    return clean(re.sub(r'debian','Linux base',value,flags=re.I))


class SetupCancelled(Exception):pass
class SetupTimeout(TimeoutError):pass


class SetupJob:
    """One bounded setup attempt. Cancellation never authorizes disk writes."""
    def __init__(self,generation,timeout):
        self.generation=generation;self.started=time.monotonic()
        self.deadline=self.started+timeout;self.cancel=threading.Event();self.finished=threading.Event()

    def check(self):
        if self.cancel.is_set():raise SetupCancelled()
        if time.monotonic()>=self.deadline:raise SetupTimeout()

    def run(self,command,timeout,**options):
        self.check();deadline=min(self.deadline,time.monotonic()+timeout)
        if options.pop('capture_output',False):options.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        process=subprocess.Popen(command,**options)
        try:
            while True:
                self.check()
                remaining=deadline-time.monotonic()
                if remaining<=0:raise SetupTimeout()
                try:
                    out,err=process.communicate(timeout=min(.2,remaining))
                    self.check()
                    return subprocess.CompletedProcess(command,process.returncode,out,err)
                except subprocess.TimeoutExpired:continue
        finally:
            if process.poll() is None:
                try:process.terminate()
                except ProcessLookupError:pass
                try:process.communicate(timeout=.5)
                except subprocess.TimeoutExpired:
                    try:process.kill()
                    except ProcessLookupError:pass
                    try:process.communicate(timeout=.5)
                    except subprocess.TimeoutExpired:pass


class Controller:
    def __init__(self, media, data, backend=None, preview=False,completion=None):
        if backend is None:
            import install_system as backend
        self.backend = backend
        self.media = Path(media).resolve()
        self.data = Path(data).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.preview = preview
        self.completion=completion;self.restart_ready=False
        self.log_path = Path('/tmp/opentivo-install.log') if os.name=='posix' else self.data/'opentivo-install.log'
        self.lock = threading.RLock()
        self.generation=0;self.job=None;self.operation_locks={}
        self.timeouts={'drive-scan':20,'drive-check':30,'wifi-scan':65,'wifi-connect':70,'internet':30}
        self.revision = 0
        self.phase = ''
        self.kind = 'list'
        self.title = ''
        self.rows = []
        self.value = ''
        self.editable = self.secret = False
        self.inputs = []
        self.country = REGIONS[0]
        self.zone = ZONES[self.country]
        self.name = 'My MIPSdvr'
        self.disk = self.existing = None
        self.disk_validated=False
        self.mode = 'install'
        self.busy = self.installing = self.failed = self.complete = False
        self.percent = 0.0
        self.task = ''
        self.steps = []
        self.confirmation = None
        self.keyboard_done = None
        self.keyboard_back = None
        (self.data/'first-run-active').touch()
        self.country_page()

    def show(self, phase, title, rows):
        with self.lock:
            self.cancel_setup();self.generation+=1;self.confirmation=None
            self.phase, self.kind, self.title = phase, 'list', title
            self.rows = rows
            self.steps=[];self.task='';self.percent=0
            self.value='';self.keyboard_done=self.keyboard_back=None
            self.editable = self.secret = False
            self.inputs.clear()
            self.revision += 1
            self.input_marker()

    def input_marker(self):
        p = self.data/'first-run-input.json'
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self.data,prefix='.first-run-input-',delete=False) as stream:
                temporary=Path(stream.name)
                json.dump(dict(active=True,phase=self.phase,kind=self.kind,revision=self.revision,
                               editable=self.editable,password=self.secret),stream)
            temporary.chmod(0o644);temporary.replace(p)
        except OSError:self.log('Input marker write failed')
        finally:
            if temporary:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass

    def input(self, phase, title, value, done, back, secret=False):
        with self.lock:
            self.cancel_setup();self.generation+=1;self.confirmation=None
            self.phase, self.kind, self.title = phase, 'input', title
            self.rows=[];self.steps=[];self.task='';self.percent=0
            self.value, self.editable, self.secret = value, True, secret
            self.keyboard_done, self.keyboard_back = done, back
            self.inputs.clear()
            self.revision += 1
            self.input_marker()

    def country_page(self, returning=False):
        def select(country):
            self.country, self.zone = country, ZONES[country]
            self.options_page() if returning else self.drive_page()
        self.show('country', 'Choose Your Country', [(r, lambda r=r: select(r)) for r in REGIONS])

    def drive_page(self):
        with self.lock:
            self.disk=self.existing=None;self.disk_validated=False;self.mode='install'
        self.show('drives', 'Select Installation Drive', [('Looking for installation drives...', None),('Back',self.country_page)])
        def done(disks):
            rows = [(f'{d["model"]} — {d["size"]/1e9:.0f} GB ({d["path"]})', lambda d=d: self.choose_drive(d)) for d in disks]
            if not rows: rows = [('No eligible installation drive found', None)]
            self.show('drives', 'Select Installation Drive', rows+[('Search Again', self.drive_page), ('Back', self.country_page)])
        self.setup('drive-scan',lambda job:self.backend.disks(),done,self.country_page,operation='disk-io',
                   error=lambda error:self.show('drive-error','Drive Search Did Not Finish',[
                       ('Search Again',self.drive_page),('Back',self.country_page)]))

    def choose_drive(self, disk):
        selected=dict(disk)
        with self.lock:self.disk=selected;self.existing=None;self.disk_validated=False
        self.show('drive-check','Check Installation Drive',[('Checking the selected drive...',None),('Back',self.drive_page)])
        def done(existing):
            self.existing=dict(existing) if existing else None;self.disk_validated=True
            if self.existing:
                def choose(mode):self.mode=mode;self.options_page()
                self.show('existing', 'MIPSdvr Already Installed', [
                    ('Back — keep this drive unchanged', self.drive_page),
                    ('Update — keep recordings and settings', lambda: choose('update')),
                    ('Erase and reinstall — delete all data', lambda: choose('install'))])
            else:self.mode='install';self.options_page()
        self.setup('drive-check',lambda job:self.backend.existing_install(selected['path']),done,self.drive_page,
                   operation='disk-io',error=lambda error:self.show('drive-error','Drive Check Did Not Finish',[
                       ('Return to Drive Selection',self.drive_page),('Back',self.country_page)]))

    def options_page(self):
        self.show('options', 'Set Up Your MIPSdvr', [
            ('Country: '+self.country, lambda: self.country_page(True)),
            ('Time Zone: '+self.zone, self.timezone_input),
            ('Device Name: '+self.name, self.name_input),
            ('Continue', self.network_page), ('Back', self.drive_page)])

    def timezone_input(self):
        def done(value):
            value=value.strip()
            if (not re.fullmatch(r'[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*',value)
                    or '..' in value.split('/') or not (Path('/usr/share/zoneinfo')/value).is_file()):
                self.title='Enter a Valid Time Zone';self.revision+=1;self.input_marker();return
            self.zone=value;self.options_page()
        self.input('timezone', 'Time Zone', self.zone, done, self.options_page)

    def name_input(self):
        def done(value):
            value=clean(value,32)
            if not value:self.title='Enter a Device Name';self.revision+=1;self.input_marker();return
            self.name=value;self.options_page()
        self.input('name', 'Device Name', self.name, done, self.options_page)

    def network_page(self):
        self.show('network', 'Connect to the Internet', [
            ('Use wired (Ethernet) connection', self.test_network),
            ('Connect to Wi-Fi', self.wifi_page),
            ('Help with network setup', self.network_help),
            ('Back', self.options_page)])

    def network_help(self):
        self.show('network-help', 'Network Setup Help', [
            ('Plug in Ethernet, or choose a Wi-Fi network', None),
            ('Your network settings are copied to the installed system', None),
            ('Back', self.network_page)])

    def background(self, action):
        def work():
            try:action()
            except Exception as error:
                self.log('Controller error: '+type(error).__name__)
                self.show('controller-error', 'Unable to Continue', [
                    ('Please go back and try again', None), ('Back', self.network_page if self.disk else self.country_page)])
        threading.Thread(target=work,daemon=True).start()

    def cancel_setup(self):
        if self.job:self.job.cancel.set();self.job=None
        self.busy=False

    def setup(self,name,action,done,back,operation=None,error=None):
        """Run external setup work without holding the native HTTP state lock.

        The watcher owns the absolute UI deadline even if a backend/DNS call
        ignores cancellation. Its late result can never replace a later page.
        """
        with self.lock:
            self.cancel_setup();job=SetupJob(self.generation,self.timeouts[name])
            job.name=name;job.done=done;job.back=back;job.error=error;job.task=self.task
            self.job=job;self.busy=True
            operation_lock=self.operation_locks.setdefault(operation or name,threading.Lock())
        def finish(result=None,failure=None):
            with self.lock:
                if (self.job is not job or job.generation!=self.generation
                        or (job.cancel.is_set() and not isinstance(failure,SetupCancelled))):return
                if time.monotonic()>=job.deadline:failure=SetupTimeout()
                self.job=None;self.busy=False;job.cancel.set()
                try:
                    if failure:
                        self.log('Setup '+name+' failed: '+type(failure).__name__)
                        if job.error:job.error(failure)
                        else:self.show('controller-error','Unable to Continue',[
                            ('Please go back and try again',None),('Back',back)])
                    else:job.done(result)
                except Exception as callback_error:
                    self.log('Setup completion failed: '+type(callback_error).__name__)
                    self.show('controller-error','Unable to Continue',[('Back',back)])
        def work():
            acquired=False
            try:
                while not acquired:
                    job.check();acquired=operation_lock.acquire(timeout=.1)
                job.check();result=action(job);job.check()
            except SetupCancelled as failure:finish(failure=failure)
            except Exception as failure:finish(failure=failure)
            else:finish(result=result)
            finally:
                if acquired:operation_lock.release()
                job.finished.set()
        def watch():
            heartbeat=job.started
            while True:
                job.cancel.wait(.1)
                now=time.monotonic()
                with self.lock:
                    if self.job is not job or job.generation!=self.generation:return
                    if job.cancel.is_set():finish(failure=SetupCancelled());return
                    if now>=job.deadline:finish(failure=SetupTimeout());return
                    if self.kind=='progress' and now-heartbeat>=1:
                        self.task=job.task+' ('+str(int(now-job.started))+' seconds)'
                        self.revision+=1;self.input_marker();heartbeat=now
        threading.Thread(target=work,daemon=True).start()
        threading.Thread(target=watch,daemon=True).start()

    def progress_page(self,title,steps,task,phase=None,percent=0):
        with self.lock:
            self.cancel_setup();self.generation+=1;self.confirmation=None
            if phase is not None:self.phase=phase
            self.kind='progress';self.title=title;self.steps=steps;self.task=task
            self.rows=[]
            self.percent=percent;self.failed=False;self.complete=False
            self.value='';self.keyboard_done=self.keyboard_back=None
            self.editable=self.secret=False;self.inputs.clear();self.revision+=1;self.input_marker()

    def network_error(self,error=None):
        self.show('network-error','Internet Connection Timed Out' if isinstance(error,SetupTimeout) else 'Internet Connection Error',[
            ('The internet check did not finish' if error else 'The internet connection did not respond',None),
            ('Try Again',self.test_network),('Change Network Settings',self.network_page)])

    def test_network(self,wifi=False):
        steps=[(0,'Join wireless network'),(50,'Check internet access')] if wifi else [(0,'Check internet access')]
        self.progress_page('Test Internet Connection',steps,'Checking internet access...',
                           phase='checking-network',percent=50 if wifi else 0)
        def test(job):
            # Reuse the existing, hardened HTTP/DNS probe. It creates no GTK
            # window; no GTK UI or fallback renderer is launched.
            from network_probe import probe_internet
            return probe_internet(fix_dns=True,deadline=job.deadline,cancel=job.cancel)
        def done(result):
            if result[0]:self.confirm_page()
            else:self.network_error()
        self.setup('internet',test,done,self.network_page,error=self.network_error)

    def wifi_page(self):
        self.show('wifi','Choose a Wi-Fi Network',[('Searching for Wi-Fi networks...',None),('Back',self.network_page)])
        def scan(job):
            from network_probe import nmcli_fields
            job.run(['nmcli','radio','wifi','on'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
            result=job.run(['nmcli','-t','-e','yes','-f','IN-USE,SSID,SIGNAL,SECURITY','device','wifi','list','--rescan','yes'],capture_output=True,text=True,timeout=45)
            if result.returncode:raise RuntimeError('Wireless search failed')
            networks={}
            for line in result.stdout.splitlines():
                fields=nmcli_fields(line)
                if len(fields)<4 or not fields[1]:continue
                signal=int(fields[2]) if fields[2].isdigit() else 0
                security=fields[3]
                network=dict(ssid=fields[1],signal=signal,security=security,
                             secure=any(kind in security.upper() for kind in ('WPA','WEP','802.1X')),
                             active=fields[0]=='*')
                if signal>networks.get(fields[1],{}).get('signal',-1):networks[fields[1]]=network
            return networks
        def done(networks):
            rows=[]
            for network in sorted(networks.values(),key=lambda n:(-n['signal'],n['ssid'].lower())):
                label=network['ssid']+(' — connected' if network['active'] else ' — secured' if network['secure'] else ' — open')
                rows.append((label,lambda n=network:self.select_wifi(n)))
            if not rows:rows=[('No Wi-Fi networks found',None)]
            self.show('wifi','Choose a Wi-Fi Network',rows+[('Search Again',self.wifi_page),('Other Network...',self.hidden_wifi),('Back',self.network_page)])
        self.setup('wifi-scan',scan,done,self.network_page,operation='network-manager',
                   error=lambda error:self.show('wifi-error','Wi-Fi Search Did Not Finish',[
                       ('Search Again',self.wifi_page),('Back',self.network_page)]))

    def hidden_wifi(self):
        def done(value):
            value=value.strip()
            if not value or len(value.encode('utf-8'))>32:
                self.title='Enter a Valid Wi-Fi Network Name';self.revision+=1;self.input_marker();return
            self.wifi_password(value,True)
        self.input('ssid','Hidden Wi-Fi Network','',done,self.wifi_page)

    def select_wifi(self,network):
        if network['active']:self.test_network(wifi=True)
        elif network['secure']:self.wifi_password(network['ssid'],False,network.get('security'))
        else:self.connect_wifi(network['ssid'],'',False,network.get('security'))

    def wifi_password(self,ssid,hidden,security=None):
        def done(value):
            if not value and not (hidden and security is None):
                self.title='Enter the Wi-Fi Password';self.revision+=1;self.input_marker();return
            self.connect_wifi(ssid,value,hidden,security)
        self.input('wifi-password','Wi-Fi Password','',done,self.wifi_page,True)

    def connect_wifi(self,ssid,password,hidden,security=None):
        self.progress_page('Connecting to Wi-Fi',[(0,'Join wireless network'),(50,'Check internet access')],
                           'Joining wireless network...',phase='connecting-wifi')
        def connect(job):
            return join_wifi(job,ssid,password,hidden,security)
        def failed(error=None,detail=''):
            if detail:self.log('Wi-Fi connection failed: '+detail)
            message=wifi_failure_message(detail) if detail else ('The wireless connection did not finish' if error else 'Check the Wi-Fi password and signal')
            rows=[(part,None) for part in textwrap.wrap(message,width=58)]
            rows += [('Try Again',lambda:self.wifi_password(ssid,hidden,security)),('Choose Another Network',self.wifi_page)]
            self.show('wifi-error','Wireless Connection Timed Out' if isinstance(error,SetupTimeout) else 'Wireless Network Problem',rows)
        self.setup('wifi-connect',connect,lambda result:self.test_network(wifi=True) if result.connected else failed(detail=result.detail),
                   self.network_page,operation='network-manager',error=failed)

    def confirm_page(self):
        with self.lock:
            if not self.disk:return self.drive_page()
            if not self.disk_validated:return
            if self.mode=='update':
                rows=[('Recordings, channels and settings will be kept',None),
                      ('Back — make no changes',self.network_page),('Update MIPSdvr',self.begin)]
                title='Ready to Update MIPSdvr?'
            else:
                rows=[('WARNING: all data on the selected drive will be deleted',None),
                      ('Back — keep all data',self.network_page),('Erase Selected Drive and Install',self.begin)]
                title='Ready to Install MIPSdvr?'
            rows.insert(0,(f'{self.disk["model"]} — {self.disk["size"]/1e9:.0f} GB ({self.disk["path"]})',None))
            self.show('confirm',title,rows)
            self.confirmation=(self.revision,dict(self.disk),self.mode,
                               dict(self.existing) if self.existing else None,self.country,self.zone,self.name)

    def begin(self):
        # A stale queued selection cannot authorize erasing a later disk.
        with self.lock:
            if self.installing or self.phase!='confirm' or not self.confirmation or not self.disk_validated:return
            revision,disk,mode,existing,country,zone,name=self.confirmation
            if (revision!=self.revision or disk!=self.disk or mode!=self.mode or existing!=self.existing
                    or (country,zone,name)!=(self.country,self.zone,self.name)):return
            self.confirmation=None;self.installing=True
            self.progress_page('Updating MIPSdvr' if mode=='update' else 'Installing MIPSdvr',
                               UPDATE_STEPS if mode=='update' else INSTALL_STEPS,
                               'Checking installation files...',phase='installing')
            install_generation=self.generation
        def work():
            try:
                if self.preview:raise RuntimeError('Installation is disabled in preview mode')
                def progress(message,percent):
                    with self.lock:
                        if not self.installing or self.generation!=install_generation:return
                        if message:
                            self.task=display_task(message)
                        if percent is not None:self.percent=max(self.percent,min(99.9,float(percent)))
                        self.revision+=1;self.input_marker()
                if mode=='update':self.backend.update(self.media,disk,existing,progress,self.log,country=country)
                else:
                    hostname=re.sub('[^a-z0-9-]','-',name.lower()).strip('-')[:63] or 'opentivo'
                    self.backend.install(self.media,disk,country,zone,hostname,progress,self.log,device_name=name)
                with self.lock:
                    self.percent=100;self.complete=True;self.installing=False;self.revision+=1;self.input_marker()
                if self.completion:self.completion(self)
                else:self.completion_page('Unplug the USB drive, then plug it back in',ready=True)
            except Exception as error:
                self.log('Installation failed: '+str(error))
                # Error filenames are literal diagnostics, not branded labels.
                details=[(line,None) for line in textwrap.wrap(clean(html.unescape(str(error)),1200),width=52)[:8]]
                with self.lock:
                    self.installing=False;self.failed=True
                    if self.complete:
                        # A committed drive must never offer erasing again
                        # merely because releasing its installer USB failed.
                        self.show('complete','MIPSdvr Is Installed',details+[
                            ('Shut down before unplugging the USB',None),
                            ('Then remove the USB and start MIPSdvr',None),('Shut Down',self.shutdown)])
                        return
                    self.show('install-error','Installation Failed',details+[('Retry from Drive Selection',self.drive_page)])
        self.background(work)

    def restart(self):
        if self.complete and self.restart_ready and not self.preview:subprocess.Popen(['systemctl','reboot'])

    def shutdown(self):
        if self.complete and not self.preview:subprocess.Popen(['systemctl','poweroff'])

    def completion_page(self,message,ready=False):
        with self.lock:
            self.restart_ready=ready
            rows=[(message,None),('Restart to start the installed MIPSdvr',self.restart)] if ready else [(message,None),('Waiting for USB removal and reconnection...',None)]
            self.show('complete','MIPSdvr Is Updated' if self.mode=='update' else 'MIPSdvr Is Installed',rows)

    def log(self,line):
        try:
            with self.log_path.open('a') as log:log.write(str(line)+'\n')
        except OSError:
            pass  # A diagnostic write failure must not strand the native UI.

    def back(self,revision=None):
        with self.lock:
            if revision is not None and revision!=self.revision:return False
            if self.installing or self.complete or self.phase=='complete':return False
            if self.job:
                callback=self.job.back;self.cancel_setup();callback();return True
            if self.kind=='input' and self.keyboard_back:self.keyboard_back();return True
            routes={'country':self.country_page,'drives':self.country_page,'existing':self.drive_page,
                    'drive-check':self.drive_page,'options':self.drive_page,'network':self.options_page,
                    'network-help':self.network_page,'wifi':self.network_page,'confirm':self.network_page,
                    'install-error':self.drive_page}
            routes.get(self.phase,self.network_page)();return True

    def submit(self,value,revision=None):
        with self.lock:
            if revision is not None and revision!=self.revision:return False
            if self.kind!='input' or not self.keyboard_done:return False
            self.keyboard_done(value[:1024]);return True

    def queue_text(self,value,revision=None):
        with self.lock:
            if revision is not None and revision!=self.revision:return False
            if not self.editable or self.kind!='input' or len(self.inputs)>=128:return False
            self.inputs.append(value[:1024]);return True

    def screen_kind(self):
        with self.lock:return self.kind

    def list_action(self,text):
        try:mode,revision,index,action=text.split('\t');mode,revision,index=map(int,(mode,revision,index))
        except (ValueError,TypeError):return 'stay'
        with self.lock:
            if self.kind!='list' or mode!=2 or revision!=self.revision:return 'stay'
            if action=='back':self.back()
            elif action=='select' and 0<=index<len(self.rows):
                callback=self.rows[index][1]
                if callback:callback()
        return 'stay'

    def wire(self):
        with self.lock:
            inputs=''.join(self.inputs);self.inputs.clear()
            return f'{self.revision}\t{self.phase}\t{clean(self.title)}\t{clean(self.value) if not self.secret else ""}\t{int(self.editable)}\t{int(self.secret)}\t{inputs}\n'

    def list_wire(self):
        with self.lock:
            return f'{self.revision}\twifi\t{clean(self.title)}\n'+''.join('0\t'+clean(label,160)+'\n' for label,_ in self.rows[:200])

    def progress_wire(self):
        with self.lock:
            current=max((i for i,(start,_) in enumerate(self.steps) if self.percent>=start),default=0)
            if self.complete:current=len(self.steps)
            names=[name for _,name in self.steps[:5]]
            names+=['']*(5-len(names))
            return f'{self.revision}\t{clean(self.title)}\t{self.percent:.1f}\t{current}\t{display_task(self.task)}\t{int(self.failed)}\n'+''.join(clean(name)+'\n' for name in names)

    def serve(self):
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,value):
                data=value.encode();self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/wire':self.reply(owner.wire())
                elif self.path=='/live/screen':self.reply(owner.screen_kind())
                elif self.path=='/live/progress':self.reply(owner.progress_wire())
                elif self.path=='/control/opente3/list-mode':self.reply('wifi')
                elif self.path=='/control/opente3/list-wire':self.reply(owner.list_wire())
                else:self.send_error(404)
            def do_POST(self):
                try:
                    n=int(self.headers.get('Content-Length','0'))
                    if not 0<=n<=4096:raise ValueError()
                    self.connection.settimeout(2)
                    body=self.rfile.read(n)
                    if len(body)!=n:raise ValueError()
                    text=body.decode()
                    if self.path=='/control/opente3/list-action':return self.reply(owner.list_action(text))
                    revision=None
                    if self.path in ('/submit','/text','/back'):
                        value=self.headers.get('X-OpenTiVo-Revision')
                        if value is None:
                            if self.path!='/back':raise ValueError()
                        elif not re.fullmatch(r'[0-9]{1,18}',value):raise ValueError()
                        else:revision=int(value)
                    if self.path=='/submit':accepted=owner.submit(text,revision)
                    elif self.path=='/back':accepted=owner.back(revision)
                    elif self.path=='/entered':(owner.data/'first-run-rendered').touch()
                    elif self.path=='/text':accepted=owner.queue_text(text,revision)
                    else:return self.send_error(404)
                    if self.path in ('/submit','/text','/back') and not accepted:return self.send_error(409)
                    self.reply('{}')
                except (ValueError,UnicodeDecodeError,TimeoutError):self.send_error(400)
        servers=[]
        for port in (11417,11408):
            server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True
            threading.Thread(target=server.serve_forever,daemon=True).start();servers.append(server)
        return servers
