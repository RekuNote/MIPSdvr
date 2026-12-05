"""Bounded, URL-redacted media diagnostic excerpts for the active UI."""
import json,re
from pathlib import Path
DATA=Path('/mnt/d/OpenTE3-Translation')
session=DATA/'linuxfs/sessions'/json.loads((DATA/'viewer-session.json').read_text())['session_id']
matches=[]
with (session/'firmware.log').open(errors='replace') as source:
    for line in source:
        if any(v in line.lower() for v in ('ipstream','uvamedia','ffmpeg','ipasset','mediacontrol','playuri','tune','demux','protocol')):
            clean=re.sub(r'(?:https?|ipasset)://\S+','<transport URL>',line.strip())
            clean=re.sub(r'(?i)(token|api_key|password|authorization)\s*[:=]\s*\S+',r'\1=<redacted>',clean)
            matches.append(clean[:300])
for line in matches[-32:]:print(line)
