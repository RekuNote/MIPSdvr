"""Theme only the original firmware startup artwork's cool background."""
from pathlib import Path

def load(path,theme=None):
    from PIL import Image,ImageChops
    path=Path(path)
    if path.name=='AlmostThere.png' and path.parent.name=='boot':
        original=path.parent.parent/'linuxfs/firmware/platform/splashscreens/enUS/AlmostThere.png'
        if original.is_file():path=original
    with Image.open(path) as source:image=source.convert('RGBA')
    if theme is None:
        from appearance import resolve
        theme=resolve()['theme']
    if theme!='wine_red':return image
    hue,saturation,brightness=image.convert('RGB').convert('HSV').split()
    # Preserve lettering, neutral greys, logo highlights and alpha. Feather
    # the colour/brightness boundaries so the original gradients stay smooth.
    cool=hue.point(lambda v:255 if 115<=v<=190 else 0)
    colour=saturation.point(lambda v:max(0,min(255,(v-54)*8)))
    dark=brightness.point(lambda v:max(0,min(255,(168-v)*255//40)))
    mask=ImageChops.multiply(ImageChops.multiply(cool,colour),dark)
    wine=Image.merge('HSV',(Image.new('L',image.size,241),
                      saturation.point(lambda v:round(v*.70)),brightness)).convert('RGBA')
    result=Image.composite(wine,image,mask);result.putalpha(image.getchannel('A'))
    return warm_logo(image,result)


# The original 720x480 AlmostThere art: the TiVo silhouette stands above the
# horizon line (measured x314-402, y142-287); the lettering is below it.
LOGO_BOX=(300,130,418,292)


def warm_logo(original,themed):
    """Give the cool grey silhouette Home's warm Wine Red tint.

    Same formula as appearance_branding.warm. Each pixel is blended by its
    own brightness, so antialiased edges fade into the Wine background.
    """
    if original.size!=(720,480):return themed
    left,top,right,bottom=LOGO_BOX
    source=original.load();target=themed.load()
    for y in range(top,bottom):
        for x in range(left,right):
            r,g,b,a=source[x,y]
            weight=max(0.,min(1.,(max(r,g,b)-24)/60))
            if not weight:continue
            luminance=(r*299+g*587+b*114)/1000
            warm=(min(255,luminance*1.04),min(255,luminance*.99),min(255,luminance*.94))
            current=target[x,y]
            target[x,y]=(*(round(c+(w-c)*weight) for c,w in zip(current[:3],warm)),current[3])
    return themed
