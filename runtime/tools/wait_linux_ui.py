"""Wait for original HD client initialization before sending test input."""
import json,time
from pathlib import Path
data=Path('/mnt/d/OpenTE3-Translation');deadline=time.monotonic()+110
while time.monotonic()<deadline:
    view=json.loads((data/'viewer-session.json').read_text())
    if not view.get('running'):raise SystemExit('Translation stopped before UI readiness')
    path=data/'linuxfs/sessions'/view['session_id']/'firmware.log'
    if path.exists() and 'TOTAL for tcdui' in path.read_text(errors='replace'):
        print('Original HD client initialized:',view['session_id']);raise SystemExit(0)
    time.sleep(.25)
raise SystemExit('Original HD client did not initialize within this check')
