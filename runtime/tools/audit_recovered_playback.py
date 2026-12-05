"""Read archived translation evidence without changing firmware state."""
import hashlib,json,re,struct
from pathlib import Path

DATA=Path('/mnt/d/OpenTE3-Translation')
MARKERS=('OPENTE3_HPK_DECODER_LEASE','OPENTE3_HPK_DECODER_CONFIG',
    'OPENTE3_JELLYFIN_NATIVE_TUNE','OPENTE3_JELLYFIN_IP_PLAYER',
    'OPENTE3_PLAYPUMP','OPENTE3_VIDEO_FIRST_FRAME','OPENTE3_DECODER_',
    'OPENTE3_NATIVE_TUNE_STAGE play_returned')

def inspect_session(session):
    report={'session_id':session.name,'result':None,'markers':{},'fatals':[],'c501_errors':0,'frame_events':0}
    if (session/'result.json').is_file():report['result']=json.loads((session/'result.json').read_text())
    for name in ('process.log','firmware.log'):
        path=session/name
        if not path.is_file():continue
        with path.open(errors='replace') as source:
            for line in source:
                for marker in MARKERS:
                    if marker in line:
                        row=report['markers'].setdefault(marker,{'count':0,'samples':[]});row['count']+=1
                        if len(row['samples'])<4:row['samples'].append(line.strip()[:240])
                if 'Tmk Fatal Error:' in line or 'Encore: FATAL:' in line:
                    report['fatals'].append(line.strip()[:240])
                if 'C501' in line or 'Query UI Timeout' in line:report['c501_errors']+=1
    path=session/'frame-events.jsonl'
    if path.is_file():
        with path.open() as source:report['frame_events']=sum(1 for _ in source)
    report['fatals']=list(dict.fromkeys(report['fatals']))[:12]
    return report

def main():
    sessions=DATA/'linuxfs/sessions'
    selected=[p for p in sessions.iterdir() if p.name>='20261123-233000']
    reports=[inspect_session(p) for p in sorted(selected)]
    source=DATA/'linuxfs/firmware/tvbin/tivoapp'
    with source.open('rb') as file:checksum=hashlib.file_digest(file,'sha256').hexdigest()
    plane=DATA/'native-video.live';video={}
    if plane.is_file():
        with plane.open('rb') as source:header=struct.unpack('>4s15I2Q',source.read(80))
        video={'magic':header[0].decode(errors='replace'),'width':header[3],'height':header[4],
            'visible':bool(header[6]),'decoded_frames':header[15],'pts90k':header[16]}
    output={'source_tivoapp_sha256':checksum,'original_unchanged':checksum=='4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482',
        'sessions':reports,'last_video_plane':video,
        'conclusion':'Decoder/video milestone exists; fullscreen, On Demand watch action and sustained performance remain unverified or incomplete.'}
    (DATA/'recovered-playback-audit.json').write_text(json.dumps(output,indent=2))
    print('Original binary unchanged:',output['original_unchanged'])
    for report in reports:
        print(report['session_id'],'result=',report['result'] and report['result'].get('status'),
            'completed_draws=',report['frame_events'],'fatal_messages=',len(report['fatals']),
            'query_or_c501_errors=',report['c501_errors'])
        for name,row in report['markers'].items():
            print(' ',name,'count=',row['count'],*row['samples'][:2],sep=' ')
    print('Last video plane:',video)

if __name__=='__main__':main()
