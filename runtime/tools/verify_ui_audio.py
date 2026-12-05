"""Compare captured PCM samples with original firmware sound resources."""
import argparse,array,json,wave
from pathlib import Path

def main():
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('capture',type=Path);args=cli.parse_args()
    with wave.open(str(args.capture),'rb') as source:
        fmt=(source.getframerate(),source.getsampwidth(),source.getnchannels());pcm=source.readframes(source.getnframes())
    root=Path(__file__).resolve().parents[1]/'research/extracted/root/tvres/cablecardatsc2_TiVo/enUS/mediaresources/sound'
    matches=[]
    for path in root.glob('*.pcm'):
        original=path.read_bytes()
        # Raw resources contain no WAV header. Confirm the sound's middle
        # section, avoiding leading/trailing silence and FIFO padding.
        if len(original)<4096:continue
        start=len(original)//2//2*2;sample=original[start:start+2048]
        swapped=bytearray(sample);swapped[0::2],swapped[1::2]=sample[1::2],sample[0::2]
        for order,value in (('little',sample),('big',bytes(swapped))):
            at=pcm.find(value)
            if at>=0:matches.append(dict(resource=path.name,source_byte_order=order,matched_bytes=len(value),capture_offset=at))
        # Two-channel resources are mixed by the original HPK into its mono
        # UI output. Check that operation, including integer truncation.
        values=array.array('h',original[:len(original)//2*2]);values.byteswap()
        if len(values)>=4096:
            for rounding in ('floor','zero'):
                mono=array.array('h',((a+b)//2 if rounding=='floor' else int((a+b)/2) for a,b in zip(values[::2],values[1::2])))
                raw=mono.tobytes();start=len(raw)//2//2*2;needle=raw[start:start+1024];at=pcm.find(needle)
                if at>=0:matches.append(dict(resource=path.name,conversion='stereo-to-mono '+rounding,matched_bytes=len(needle),capture_offset=at))
    values=array.array('h',pcm)
    def statistics(values):
        return dict(zero_crossing_fraction=sum((a<0)!=(b<0) for a,b in zip(values,values[1:]))/max(1,len(values)-1),
            sample_step_rms=(sum((a-b)**2 for a,b in zip(values,values[1:]))/max(1,len(values)-1))**.5)
    expected=statistics(values);values.byteswap()
    report=dict(capture_format=fmt,bytes=len(pcm),original_matches=matches,decoded_statistics=expected,
        incorrectly_swapped_statistics=statistics(values))
    print(json.dumps(report,indent=2));args.capture.with_suffix('.verification.json').write_text(json.dumps(report,indent=2))

if __name__=='__main__':main()
