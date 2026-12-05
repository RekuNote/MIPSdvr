"""Bounded installer networking, independent of GTK and the firmware UI."""
import email.utils
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import time

MIRROR_HOST='deb.debian.org'
DEFAULT_BUDGET=25.0
SYSTEM_DNS_BUDGET=8.0

def nmcli_fields(line):
    fields=[];value=[];escaped=False
    for char in line:
        if escaped:value.append(char);escaped=False
        elif char=='\\':escaped=True
        elif char==':':fields.append(''.join(value));value=[]
        else:value.append(char)
    if escaped:value.append('\\')
    fields.append(''.join(value));return fields

def _remaining(deadline,limit):
    left=deadline-time.monotonic()
    if left<=0:raise TimeoutError('Network check deadline reached')
    return min(left,limit)

def _dns_query(server,deadline):
    query_id=int.from_bytes(os.urandom(2),'big')
    name=b''.join(bytes([len(part)])+part.encode('ascii') for part in MIRROR_HOST.split('.'))
    query=struct.pack('>6H',query_id,0x0100,1,0,0,0)+name+b'\0'+struct.pack('>2H',1,1)
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.settimeout(_remaining(deadline,1.5));sock.connect((server,53));sock.send(query);data=sock.recv(4096)
    if len(data)<12:return []
    rid,flags,questions,answers,_,_=struct.unpack_from('>6H',data)
    if rid!=query_id or not flags&0x8000 or flags&0xf or questions>32 or answers>128:return []
    def skip(position):
        for _ in range(128):
            if position>=len(data):raise ValueError('Truncated DNS name')
            count=data[position]
            if not count:return position+1
            if count&0xc0==0xc0:
                if position+2>len(data):raise ValueError('Truncated DNS pointer')
                return position+2
            if count>63 or position+count+1>len(data):raise ValueError('Invalid DNS name')
            position+=count+1
        raise ValueError('Invalid DNS name length')
    position=12
    for _ in range(questions):position=skip(position)+4
    result=[]
    for _ in range(answers):
        position=skip(position)
        if position+10>len(data):raise ValueError('Truncated DNS answer')
        kind,cls,_,length=struct.unpack_from('>HHIH',data,position);position+=10
        if position+length>len(data):raise ValueError('Truncated DNS record')
        if kind==1 and cls==1 and length==4:result.append(str(ipaddress.IPv4Address(data[position:position+4])))
        position+=length
    return result

def _atomic_text(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.opentivo-network-new')
    with temporary.open('w') as stream:
        stream.write(value);stream.flush();os.fsync(stream.fileno())
    temporary.chmod(0o644);os.replace(temporary,path)

def _persist_profile_dns(servers,deadline,logs):
    # The installed system copies these connection profiles, not the live
    # session's global dns=none override. Modify stored profiles only; never
    # reactivate a device or expose credentials from its connection settings.
    profile_deadline=min(deadline-2,time.monotonic()+4)
    try:
        result=subprocess.run(['nmcli','-t','-f','UUID,TYPE','connection','show','--active'],
                              stdin=subprocess.DEVNULL,capture_output=True,text=True,
                              timeout=_remaining(profile_deadline,2))
        if result.returncode:raise OSError('Active connection query failed')
        seen=set();saved=False
        for line in result.stdout.splitlines():
            fields=nmcli_fields(line)
            if len(fields)!=2:continue
            identity,kind=fields
            if (kind not in ('ethernet','wifi','802-3-ethernet','802-11-wireless') or
                    not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',identity)):
                continue
            identity=identity.lower()
            if identity in seen:continue
            seen.add(identity)
            changed=subprocess.run(['nmcli','--wait','2','connection','modify','uuid',identity,
                                    'ipv4.dns',','.join(servers),'ipv4.ignore-auto-dns','yes'],
                                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                   timeout=_remaining(profile_deadline,2))
            if changed.returncode:raise OSError('Connection DNS persistence failed')
            saved=True
        if saved:logs.append('Saved responding DNS servers to active network profiles')
    except (OSError,subprocess.SubprocessError):logs.append('Could not save network profile DNS settings')

def _direct_addresses(deadline,logs,configure):
    router=[]
    try:
        result=subprocess.run(['nmcli','-t','-g','IP4.DNS','device','show'],capture_output=True,text=True,
                              timeout=_remaining(deadline,4))
        for line in result.stdout.splitlines():
            for value in line.split('|'):
                try:router.append(str(ipaddress.IPv4Address(value.strip())))
                except ValueError:pass
    except (OSError,subprocess.SubprocessError):logs.append('Router DNS information unavailable')
    addresses=[];working=[]
    for server in dict.fromkeys([*router,'1.1.1.1','8.8.8.8','9.9.9.9']):
        try:found=_dns_query(server,deadline)
        except (OSError,ValueError):continue
        if found:
            working.append(server);addresses.extend(found)
            if len(working)>=2:break
    if working and configure:
        _remaining(deadline,1)
        try:
            _atomic_text(Path('/etc/NetworkManager/conf.d/90-opentivo-dns.conf'),'[main]\ndns=none\n')
            _atomic_text(Path('/etc/resolv.conf'),''.join('nameserver '+value+'\n' for value in working))
            subprocess.run(['nmcli','general','reload','conf'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           timeout=_remaining(deadline,3))
            logs.append('Configured responding DNS servers')
        except (OSError,subprocess.SubprocessError):logs.append('Could not persist DNS configuration')
        _persist_profile_dns(working,deadline,logs)
    return [(socket.AF_INET,value) for value in dict.fromkeys(addresses)]

def _probe_worker(mode,budget,configure):
    deadline=time.monotonic()+budget;logs=[]
    if mode=='system':
        try:
            records=socket.getaddrinfo(MIRROR_HOST,80,type=socket.SOCK_STREAM)
            addresses=list(dict.fromkeys((family,address[0]) for family,_,_,_,address in records))
            ipv4=[item for item in addresses if item[0]==socket.AF_INET]
            ipv6=[item for item in addresses if item[0]==socket.AF_INET6]
            # Give each address family a chance before trying a second address
            # from either one. A broken IPv4 route must not starve working IPv6.
            addresses=[]
            for index in range(max(len(ipv4),len(ipv6))):
                if index<len(ipv4):addresses.append(ipv4[index])
                if index<len(ipv6):addresses.append(ipv6[index])
        except OSError:return dict(ok=False,reason='dns',server_time=None,logs=['System DNS lookup failed'])
    else:addresses=_direct_addresses(deadline,logs,configure)
    if not addresses:return dict(ok=False,reason='dns',server_time=None,logs=logs)
    reason='connect'
    for index,(family,address) in enumerate(addresses):
        connection=None
        try:
            remaining=_remaining(deadline,5*2)
            attempt_budget=min(5,remaining/min(2,len(addresses)-index))
            connection=http.client.HTTPConnection(address,80,timeout=attempt_budget)
            connection.request('HEAD','/debian/README',headers={'Host':MIRROR_HOST,'User-Agent':'MIPSdvr-installer'})
            response=connection.getresponse()
            if response.status==200:
                stamp=None
                try:
                    value=response.getheader('Date')
                    if value:stamp=email.utils.parsedate_to_datetime(value).timestamp()
                except (ValueError,TypeError,OverflowError):pass
                return dict(ok=True,reason='',server_time=stamp,logs=logs)
            reason='http '+str(response.status)
        except (socket.timeout,TimeoutError):reason='timeout'
        except (OSError,http.client.HTTPException):reason='timeout' if time.monotonic()>=deadline else 'connect'
        finally:
            if connection:connection.close()
    return dict(ok=False,reason=reason,server_time=None,logs=logs)

def _stop(process):
    if process.poll() is None:
        try:
            if os.name=='posix':os.killpg(process.pid,signal.SIGKILL)
            else:process.kill()
        except ProcessLookupError:pass
    try:process.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill();process.wait(timeout=1)

def _worker_command():return [sys.executable,str(Path(__file__).resolve()),'--worker']

def _run_worker(mode,deadline,cancel,configure,log):
    budget=deadline-time.monotonic()
    if budget<=0:return False,'timeout',None
    if cancel is not None and cancel.is_set():return False,'cancelled',None
    process=subprocess.Popen(_worker_command(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                             text=True,start_new_session=os.name=='posix')
    request=json.dumps(dict(mode=mode,budget=budget,configure=configure))
    first=True
    try:
        while True:
            if cancel is not None and cancel.is_set():return False,'cancelled',None
            left=deadline-time.monotonic()
            if left<=0:return False,'timeout',None
            try:
                output,_=process.communicate(input=request if first else None,timeout=min(.1,left))
                break
            except subprocess.TimeoutExpired:first=False
        if process.returncode or len(output)>16384:return False,'probe',None
        try:value=json.loads(output)
        except (ValueError,TypeError):return False,'probe',None
        if not isinstance(value,dict) or type(value.get('ok')) is not bool:return False,'probe',None
        messages=value.get('logs',[])
        if not isinstance(messages,list):messages=[]
        for message in messages[:24]:
            try:log(str(message)[:256])
            except Exception:pass
        stamp=value.get('server_time')
        if type(stamp) not in (int,float) or not math.isfinite(stamp):stamp=None
        return value['ok'],str(value.get('reason','connect'))[:48],stamp
    finally:_stop(process)

def probe_internet(log=lambda _:None,fix_dns=False,*,deadline=None,cancel=None):
    """Bound DNS and HTTP together, including a resolver stuck inside libc.

    The child is owned by this check and is reaped on timeout/cancellation.
    A short system-DNS attempt leaves time for direct DNS repair when enabled.
    """
    deadline=time.monotonic()+DEFAULT_BUDGET if deadline is None else deadline
    first_deadline=min(deadline,time.monotonic()+SYSTEM_DNS_BUDGET) if fix_dns else deadline
    try:result=_run_worker('system',first_deadline,cancel,False,log)
    except OSError:return False,'probe',None
    if result[0] or result[1]=='cancelled' or not fix_dns:return result
    if time.monotonic()>=deadline:return False,'timeout',None
    try:return _run_worker('direct',deadline,cancel,True,log)
    except OSError:return False,'probe',None

def main():
    if sys.argv[1:]!=['--worker']:raise SystemExit('Internal network helper')
    request=json.loads(sys.stdin.read(2048))
    if request.get('mode') not in ('system','direct'):raise ValueError('Invalid probe mode')
    budget=max(.01,min(float(request['budget']),DEFAULT_BUDGET))
    try:result=_probe_worker(request['mode'],budget,bool(request.get('configure')))
    except Exception as error:result=dict(ok=False,reason='connect',server_time=None,logs=['Network helper: '+type(error).__name__])
    print(json.dumps(result),flush=True)

if __name__=='__main__':main()
