"""Read references to selected firmware strings in a project analysis copy."""
import argparse
import json
from pathlib import Path
import struct

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('database',type=Path)
    cli.add_argument('needles',nargs='+')
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    import idapro,ida_auto,ida_funcs,idautils,idc
    if idapro.open_database(str(args.database.resolve()),False):raise RuntimeError('Cannot open analysis copy')
    try:
        ida_auto.enable_auto(False)
        data=args.database.read_bytes()
        header=struct.unpack_from('>HHIIIIIHHHHHH',data,16)
        segments=[struct.unpack_from('>8I',data,header[4]+i*header[8]) for i in range(header[9])]
        result={}
        for needle in args.needles:
            hits=[];at=0
            while (at:=data.find(needle.encode()+b'\0',at))>=0:
                for kind,offset,base,_,size,_,_,_ in segments:
                    if kind==1 and offset<=at<offset+size:
                        address=base+at-offset
                        pending=[(address,0)];seen=set();refs=[]
                        while pending and len(seen)<150:
                            target,depth=pending.pop()
                            if target in seen:continue
                            seen.add(target)
                            for ref in idautils.XrefsTo(target):
                                fn=ida_funcs.get_func(ref.frm)
                                refs.append({'from':hex(ref.frm),'name':idc.get_name(ref.frm),
                                    'function':hex(fn.start_ea) if fn else None,
                                    'function_size':fn.end_ea-fn.start_ea if fn else None,'depth':depth})
                                if not fn and depth<3:pending.append((ref.frm,depth+1))
                        hits.append({'address':hex(address),'refs':refs})
                at+=len(needle)+1
            result[needle]=hits
        args.output.write_text(json.dumps(result,indent=2))
        print(json.dumps(result))
    finally:idapro.close_database(False)

if __name__=='__main__':main()
