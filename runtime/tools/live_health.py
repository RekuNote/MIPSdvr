"""Small, private availability ledger; contains IDs and status only."""
import json,os,threading,time,uuid
from pathlib import Path
_lock=threading.Lock()

def folder():
 from setup_linux_translation import data_root
 return data_root()

def read():
 try:return json.loads((folder()/'live-channel-health.json').read_text())
 except (OSError,ValueError):return {}

def mark(identity,available,reason):
 identity=uuid.UUID(identity).hex
 if reason not in ('transport','timeout','upstream','probe'):reason='upstream'
 with _lock:
  import fcntl
  with (folder()/'live-channel-health.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX)
   records=read();records[identity]={'available':bool(available),'checked_at':time.time(),'reason':reason}
   path=folder()/'live-channel-health.json';temporary=path.with_suffix('.tmp')
   temporary.write_text(json.dumps(records,indent=2));temporary.chmod(0o600);temporary.replace(path)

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
