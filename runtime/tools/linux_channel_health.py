"""Expose stream availability through the firmware's actual channel bits."""
import json,os,time,logging,sys
from pathlib import Path
from setup_linux_translation import data_root
from live_health import read

class HideReconciler:
 """Coalesce status changes and periodically notice manual Channel List edits."""
 def __init__(self):
  self.session=None;self.offset=0;self.tail=b'';self.ready=False
  self.revision=None;self.request=None;self.next_period=0;self.next_change=0;self.retry_after=0
 def firmware_ready(self,session):
  if self.session!=session:
   self.__init__();self.session=session
  if self.ready:return True
  marker=b'TOTAL for uilauncher';path=session/'firmware.log'
  with path.open('rb') as log:
   if path.stat().st_size<self.offset:self.offset=0;self.tail=b''
   log.seek(self.offset);body=log.read(256*1024);self.offset=log.tell()
  self.ready=marker in self.tail+body;self.tail=(self.tail+body)[-len(marker):]
  return self.ready
 def reconcile(self,data,apply,now=None):
  explicit_clock=now is not None
  now=time.monotonic() if now is None else now
  request=data/'unavailable-hides-request'
  try:stamp=request.stat().st_mtime_ns
  except FileNotFoundError:stamp=None
  revision=[]
  for name in ('live-channel-health.json','live-guide-empty.json','jellyfin/jellyfin-channel-map.tsv'):
   try:info=(data/name).stat();revision.append((info.st_mtime_ns,info.st_size))
   except FileNotFoundError:revision.append(None)
  revision=tuple(revision);explicit=stamp is not None and stamp!=self.request
  if not explicit and (now<self.retry_after or not
      (now>=self.next_period or revision!=self.revision and now>=self.next_change)):return False
  self.request=stamp;self.revision=revision
  try:apply(data)
  except Exception:
   finished=now if explicit_clock else time.monotonic()
   self.retry_after=finished+30;self.next_period=finished+30;self.next_change=finished+5
   raise
  finished=now if explicit_clock else time.monotonic()
  self.next_period=finished+30;self.next_change=finished+5
  self.retry_after=0
  if stamp is not None:
   try:
    if request.stat().st_mtime_ns==stamp:request.unlink()
   except FileNotFoundError:pass
  return True


_hides=HideReconciler()

def reconcile_received(data):
 from tvlist_channel_visibility import apply_live as apply_imported_visibility
 from unavailable_hides import apply_live
 apply_imported_visibility(data)
 apply_live(data)

def update(records,applied):
 data=data_root();view=json.loads((data/'viewer-session.json').read_text())
 if not view.get('running'):return applied
 session=data/'linuxfs/sessions'/view['session_id']
 if not (session/'etc/opente3-jellyfin-channel-map.tsv').is_file():return applied
 from live_selection import publish
 publish(data,view['session_id'])
 mapping={line.split()[2]:tuple(map(int,line.split()[:2])) for line in (session/'etc/opente3-jellyfin-channel-map.tsv').read_text().splitlines()}
 ready=_hides.firmware_ready(session)
 if ready:
  from video_quality import sync
  sync(data,session,mapping,applied)
 # Publish opaque channel numbers only, for the original Guide paint adapter.
 # Dimmed: unavailable streams, and channels Jellyfin has no listings for
 # at present (guide_bridge.publish_unlisted). Display only.
 dimmed={i for i,status in records.items() if status.get('available') is False}
 from guide_availability import read as guide_availability
 empty=guide_availability(data)
 if empty is not None:dimmed.update(empty['identities'])
 hidden=''.join(f'{mapping[i][0]}\t{mapping[i][1]}\n' for i in sorted(dimmed,key=lambda i:mapping.get(i,(0,0))) if i in mapping)
 target=session/'etc/opente3-unavailable-channels.tsv'
 if not target.exists() or target.read_text()!=hidden:
  pending=target.with_suffix('.pending');pending.write_text(hidden);pending.chmod(0o644);pending.replace(target)
 # Availability is presentation only (the list above). RECEIVED belongs to
 # the viewer: Settings > Channels > Channel List clears it to hide a
 # channel. This helper used to force RECEIVED back on whenever a stream's
 # health changed, undoing the viewer's choice. The opt-in hide policy below
 # changes only owned bits, retaining manual hides and manual-show latches.
 # Status revisions coalesce for five seconds; a thirty-second pass catches
 # manual edits and expired metadata. Empty plans make no native Tcl request.
 if ready:
  _hides.reconcile(data,reconcile_received)
 return applied

def main():
 applied={};last_error=None
 logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s')
 lease=sys.argv[1] if len(sys.argv)>1 else None
 while True:
  try:
   if lease:
    current=json.loads((data_root()/'viewer-session.json').read_text())
    if not current.get('running') or current.get('session_id')!=lease:return
   before=len(applied);applied=update(read(),applied)
   if len(applied)>before:logging.info('OPENTE3_CHANNEL_AVAILABILITY_APPLIED count=%s',len(applied)-before)
   last_error=None
  except Exception as error:
   category=type(error).__name__
   if category!=last_error:logging.info('OPENTE3_CHANNEL_AVAILABILITY_WAIT category=%s',category)
   last_error=category
  time.sleep(.5)

if __name__=='__main__':main()
