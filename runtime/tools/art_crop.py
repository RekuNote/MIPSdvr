"""Whole-image framing with soft backfill; optional cached text crops."""
import csv,difflib,io,os,re,shutil,subprocess,statistics,time
from PIL import Image,ImageChops,ImageFilter,ImageOps
from art_crop_ocr import enabled,boxes as cached_boxes,version as crop_version
from artwork_pixels import rgb as decode_rgb
from host_performance import low_end

# Retained for provider candidate limits; no machine opts into cropping.
LOW_END=low_end()  # Older callers may import this startup snapshot.
VERSION='whole43-v5'
PREVIOUS_VERSION='whole43-v4'

def profile_version(title=None):return crop_version(VERSION,title)

def fit_with_blur(image,size=(480,360)):
    """Keep the complete foreground; blur only a small background sample.

    This runs inside the existing cached artwork fetch, without OCR or a new
    worker. At most120x90 pixels are blurred for a normal480x360 thumbnail.
    """
    foreground=ImageOps.contain(image,size,method=Image.Resampling.LANCZOS)
    if foreground.size==size:return foreground
    small=(max(1,(size[0]+3)//4),max(1,(size[1]+3)//4))
    backdrop=ImageOps.fit(image,small,method=Image.Resampling.BILINEAR)
    backdrop=backdrop.filter(ImageFilter.GaussianBlur(4.5))
    result=backdrop.resize(size,Image.Resampling.BILINEAR)
    result.paste(foreground,((size[0]-foreground.width)//2,(size[1]-foreground.height)//2))
    return result

def text_boxes(image,title=None,*,focus_title=False,content=None):
    """Return ready coordinates immediately; OCR only runs in its worker."""
    return cached_boxes(image,title,content=content,recognize=_recognize_text_boxes)

def _recognize_text_boxes(image,title=None,*,focus_title=False,run=None,deadline=None,cancelled=None):
    """OCR coordinates in source pixels; no images leave this computer."""
    if not shutil.which('tesseract'):return []
    sample=image.copy();sample.thumbnail((1000,1000))
    sx=image.width/sample.width;sy=image.height/sample.height
    expected=re.findall(r'[a-z0-9]+',(title or '').casefold())
    deadline=min(deadline,time.monotonic()+2) if deadline is not None else time.monotonic()+2
    cancelled=cancelled or (lambda:False)
    def recognize(pixels,psm=11):
        blob=io.BytesIO();pixels.save(blob,'PNG',compress_level=1)
        timeout=min(2.5,max(.01,deadline-time.monotonic())) if deadline else 2.5
        process=(run or subprocess.run)(['tesseract','stdin','stdout','--psm',str(psm),'-l','eng','tsv'],
            input=blob.getvalue(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            timeout=timeout,env={**os.environ,'OMP_THREAD_LIMIT':'1'},check=True)
        words=[]
        # Tesseract TSV text contains literal quote characters, not CSV
        # quoting. Treating them as quotes can swallow subsequent word rows.
        for row in csv.DictReader(io.StringIO(process.stdout.decode('utf-8')),delimiter='\t',quoting=csv.QUOTE_NONE):
            confidence=float(row['conf'])
            word=re.sub('[^a-z0-9]','',row['text'].casefold())
            if int(row['level'])!=5 or confidence<25 or not word:continue
            x,y,w,h=(int(row[k]) for k in ('left','top','width','height'))
            if h<max(8,sample.height*.012):continue
            words.append((word,confidence,h,(x*sx,y*sy,(x+w)*sx,(y+h)*sy)))
        if not expected:
            return [box for word,confidence,h,box in words if confidence>=60 and h>=sample.height*.022]
        def matching(token):
            matches=[]
            for at in range(len(words)):
                # Stylised titles may be split into adjacent OCR words.
                for end in range(at+1,min(len(words),at+3)+1):
                    span=words[at:end]
                    observed=''.join(row[0] for row in span)
                    exact=observed==token
                    # A large stylised word may have one or two OCR glyph
                    # errors. Require near-full length and a strong match;
                    # a partial word such as SUPER for SUPERBAD is rejected.
                    fuzzy=(len(token)>=7 and abs(len(observed)-len(token))<=1
                           and min(row[1] for row in span)>=30
                           and max(row[2] for row in span)>=sample.height*.03
                           and difflib.SequenceMatcher(None,observed,token).ratio()>=.8)
                    if not exact and not fuzzy:continue
                    box=(min(row[3][0] for row in span),min(row[3][1] for row in span),
                         max(row[3][2] for row in span),max(row[3][3] for row in span))
                    heights=[row[2] for row in span]
                    if box[3]-box[1]>max(heights)*sy*2:continue
                    if len(token)<3 and min(row[1] for row in span)<70:continue
                    matches.append((sum(row[1]*row[2] for row in span),box))
            return matches
        whole=matching(''.join(expected))
        if whole:return [max(whole,key=lambda pair:pair[0])[1]]
        protected=[]
        for token in expected:
            matches=matching(token)
            if not matches:return []  # A partial title must never approve a crop.
            protected.append(max(matches,key=lambda pair:pair[0])[1])
        return protected
    # White title lettering on detailed posters often fails ordinary OCR.
    # Isolate light/dark lettering before giving up and fitting the original.
    gray=ImageOps.grayscale(sample)
    def opened(pixels):return pixels.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(3))
    for variant in range(3):
        if cancelled() or time.monotonic()>=deadline:return []
        pixels=sample if variant==0 else opened(gray.point(lambda value:0 if (value>=200 if variant==1 else value<=60) else 255))
        # A two-line logo can be a single block (Breaking Bad's chemical
        # symbols, for example). Sparse OCR alone misses its first line.
        for psm in ((11,6) if focus_title else (11,)):
            if cancelled() or time.monotonic()>=deadline:return []
            try:
                boxes=recognize(pixels,psm)
                if boxes:return boxes
            except (OSError,ValueError,KeyError,subprocess.SubprocessError):continue
    return []

def quiet_border_bounds(image):
    """Retain the complete contrasting artwork while trimming quiet margins.

    This fallback is limited to a consistently colored outer border with a
    substantial quiet margin on every side. Detailed/full-frame artwork keeps
    the complete fitted source when its title cannot be recognized.
    """
    w,h=image.size
    if min(w,h)<100:return None
    sample=image.convert('RGB');sample.thumbnail((960,960));sw,sh=sample.size
    border=[sample.getpixel((x,y)) for x,y in
            ([(x,0) for x in range(0,sw,max(1,sw//100))]+
             [(x,sh-1) for x in range(0,sw,max(1,sw//100))]+
             [(0,y) for y in range(0,sh,max(1,sh//100))]+
             [(sw-1,y) for y in range(0,sh,max(1,sh//100))])]
    background=tuple(int(statistics.median(pixel[c] for pixel in border)) for c in range(3))
    deviations=sorted(max(abs(pixel[c]-background[c]) for c in range(3)) for pixel in border)
    noise=deviations[int(len(deviations)*.95)]
    if noise>36:return None
    difference=ImageChops.difference(sample,Image.new('RGB',sample.size,background)).convert('L')
    threshold=max(32,noise+8)
    bounds=difference.point(lambda value:255 if value>=threshold else 0).getbbox()
    if not bounds:return None
    left,top,right,bottom=bounds
    if min(left/sw,top/sh,(sw-right)/sw,(sh-bottom)/sh)<.06:return None
    return (left*w/sw,top*h/sh,right*w/sw,bottom*h/sh)

def framing(size,boxes,*,focus_title=False):
    """Return a safe crop, or None when all source pixels must be retained."""
    w,h=size;cw=min(w,h*4/3);ch=cw*3/4
    if not boxes:return None  # unknown lettering must not be chopped blindly
    left=min(b[0] for b in boxes);top=min(b[1] for b in boxes)
    right=max(b[2] for b in boxes);bottom=max(b[3] for b in boxes)
    if focus_title:
        # Browse cards need lettering readable across a room. Keep some
        # surrounding artwork, limit zoom, and retain every matched word.
        cw=min(cw,max(cw*.55,(right-left)*1.18,(bottom-top)*4/3*1.18))
        ch=cw*3/4
    mx=cw*.035;my=ch*.035
    if right-left+2*mx>cw or bottom-top+2*my>ch:return None
    # Keep as much of the composition as possible: start at image centre,
    # then move only as far as needed to retain every protected title box.
    anchor_x=(left+right-cw)/2 if focus_title else (w-cw)/2
    anchor_y=(top+bottom-ch)/2 if focus_title else (h-ch)/2
    x=max(max(0,right+mx-cw),min(min(w-cw,left-mx),anchor_x)) if cw<w else 0
    y=max(max(0,bottom+my-ch),min(min(h-ch,top-my),anchor_y)) if ch<h else 0
    # An edge title can leave less than the preferred margin. Keep the crop
    # inside the real image rather than introducing blank pixels outside it.
    x=max(0,min(w-cw,x));y=max(0,min(h-ch,y))
    if left<x or right>x+cw or top<y or bottom>y+ch:return None
    return (round(x),round(y),round(x+cw),round(y+ch))

def _crop_4x3(data,title=None,*,focus_title=False):
    cropping=enabled()
    image=decode_rgb(data,draft=not cropping)
    quality=(False,-1.0,0.0)
    if not cropping:
        result=fit_with_blur(image)
    elif image.width*3==image.height*4 and not focus_title:
        result=image.resize((480,360),Image.Resampling.LANCZOS)
    else:
        boxes=text_boxes(image,title,focus_title=focus_title,content=data)
        title_boxes=boxes
        if not boxes and focus_title:
            bounds=quiet_border_bounds(image)
            if bounds:boxes=[bounds]
        box=framing(image.size,boxes,focus_title=focus_title)
        if title_boxes and box:
            left=min(b[0] for b in title_boxes);right=max(b[2] for b in title_boxes)
            top=min(b[1] for b in title_boxes);bottom=max(b[3] for b in title_boxes)
            # A centered original title allows a natural crop of surrounding
            # artwork; edge logos force portrait crops down to feet/credits.
            quality=(True,-abs((top+bottom)/(2*image.height)-.5),(right-left)/(box[2]-box[0]))
        if box:result=image.crop(box).resize((480,360),Image.Resampling.LANCZOS)
        else:
            # Fitting the original is preferable to removing an unrecognised
            # stylised logo or a title wider than the 4:3 crop can contain.
            result=fit_with_blur(image)
    out=io.BytesIO();result.save(out,'JPEG',quality=90);return out.getvalue(),quality

def crop_4x3(data,title=None,*,focus_title=False):
    return _crop_4x3(data,title,focus_title=focus_title)[0]

def ranked_browse_crop(data,title=None):
    """Original pixels plus a bounded title/composition rank for provider picks."""
    return _crop_4x3(data,title,focus_title=True)
