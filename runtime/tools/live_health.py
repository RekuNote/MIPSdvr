"""Small, private availability ledger; contains IDs and status only."""
import json,os,stat,tempfile,threading,time,uuid
from pathlib import Path
_lock=threading.Lock()

def folder():
 from setup_linux_translation import data_root
 return data_root()

def read(*,strict=False):
 try:
  result=json.loads((folder()/'live-channel-health.json').read_text())
  if not isinstance(result,dict):raise ValueError('Invalid channel availability ledger')
  return result
 except FileNotFoundError:return {}
 except (OSError,ValueError):
  if strict:raise
  return {}

def mark(identity,available,reason):
 identity=uuid.UUID(identity).hex
 if reason not in ('transport','timeout','upstream','probe'):reason='upstream'
 with _lock:
  import fcntl
  root=folder();owner=None
  if os.geteuid()==0:
   from linux_host import runtime_account
   account=runtime_account();owner=(account.pw_uid,account.pw_gid)
  fd=os.open(root/'live-channel-health.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
  with os.fdopen(fd,'a') as lock:
   info=os.fstat(lock.fileno())
   if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Invalid availability lock')
   if owner is not None:os.fchown(lock.fileno(),*owner)
   fcntl.flock(lock,fcntl.LOCK_EX)
   # A permission or corrupt-file error is not an empty lineup. Refuse the
   # update rather than erase other probes' results with a one-channel file.
   records=read(strict=True);records[identity]={'available':bool(available),'checked_at':time.time(),'reason':reason}
   path=root/'live-channel-health.json';descriptor,name=tempfile.mkstemp(prefix='.live-health-',dir=root)
   temporary=Path(name)
   try:
    with os.fdopen(descriptor,'w') as output:
     if owner is not None:os.fchown(output.fileno(),*owner)
     json.dump(records,output,indent=2);output.flush();os.fsync(output.fileno())
    temporary.replace(path)
   finally:temporary.unlink(missing_ok=True)

def unavailable(identity):
 return read().get(uuid.UUID(identity).hex,{}).get('available') is False


def next_probe(inventory,states,now,turn=0):
 """Choose one due channel without starving untested or stale healthy rows.

 Untested channels get half the turns while every populated class receives
 service within four attempts. This changes no probe rate or concurrency.
 """
 groups={0:[],1:[],2:[]}
 for identity in inventory:
  state=states.get(identity,{})
  checked=state.get('checked_at',0)
  if not isinstance(checked,(int,float)):checked=0
  available=state.get('available')
  group=0 if available is False else 2 if available is True else 1
  interval=600 if group==0 else 900
  if group==1 or now-checked>=interval:
   groups[group].append((checked,identity))
 # Untested channels get half the turns: after a lineup change every identity
 # is new, and a large failed pool used to delay Hide Unavailable by hours.
 order=(1,0,1,2)
 for step in range(len(order)):
  position=(turn+step)%len(order);due=groups[order[position]]
  if due:return min(due)[1],(position+1)%len(order)
 return None,turn
