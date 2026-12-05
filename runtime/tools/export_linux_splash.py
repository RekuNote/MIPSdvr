"""Export the original SD scanout from a completed Linux splash probe."""
from pathlib import Path
import json,struct,sys
from capture_nexus_surface import surfaces

def main():
    folder=Path(sys.argv[1]);report=json.loads((folder/'latest-linux-result.json').read_text())
    if report.get('firmware_fatal'):raise SystemExit('Firmware reported a fatal error; no splash preview exported')
    data=(folder/'latest-nexus-heap.bin').read_bytes()
    display_surface=struct.unpack_from('>I',data,86028+164+148)[0]
    item=next((s for s in surfaces(data) if s['id']==display_surface),None)
    if not item or (item['format'],item['width'],item['height'])!=(10,720,480):
        raise SystemExit('The completed probe has no original 720x480 SD scanout')
    from PIL import Image
    pixels=data[item['pixels']:item['pixels']+item['pitch']*item['height']]
    image=Image.frombytes('RGBA',(720,480),pixels,'raw','ARGB',item['pitch'],1)
    output=folder/'original-translated-splash.png';image.save(output)
    print('Original firmware scanout:',output)

if __name__=='__main__':main()
