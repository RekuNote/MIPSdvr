"""Compact translation diagnostics without dumping catalog or private URLs."""
import json,re
from pathlib import Path
data=Path('/mnt/d/OpenTE3-Translation');session=data/'linuxfs/sessions'/json.loads((data/'viewer-session.json').read_text())['session_id']
print('Session',session.name)
with (session/'firmware.log').open(errors='replace') as source:
    ready=[line.strip() for line in source if 'TOTAL for ' in line]
for line in ready[-8:]:print(line[:180])
for name in ('process.log','firmware.log'):
    selected=[]
    with (session/name).open(errors='replace') as source:
        for line in source:
            if any(v in line for v in ('OPENTE3_LOCAL_SERVICE','OPENTE3_CHANNEL_IMPORT','Invalid local guide',
                'GUIDE_POLICY','Tmk Fatal','Encore: FATAL','Query UI Timeout','C501','ServiceState','NO_VALID_TICKET',
                'NATIVE_TUNE_STAGE','NATIVE_TUNE_ABI','JELLYFIN_NATIVE_TUNE','MEDIA_PLAY_REQUEST','HPK_DECODER_LEASE','HPK_DECODER_CONFIG')):
                selected.append(line.strip()[:350])
    for line in selected[-15:]:print(line)
rows=[]
with (data/'mind-trace.jsonl').open(errors='replace') as source:
    for line in source:
        try:row=json.loads(line);body=row.get('body',{});kind=body.get('type')
        except (ValueError,AttributeError):continue
        if 'headers' not in row:continue
        if row.get('direction')=='request':
            rows.append((row.get('connection'),row['headers'].get('RpcId'),kind,
                {k:v for k,v in body.items() if k in ('collectionId','contentId','offerId','encodingType','format','name')}))
        elif kind=='error':rows.append(('ERROR',row['headers'].get('RpcId'),body.get('code'),body.get('text')))
for row in rows[-20:]:print(row)
