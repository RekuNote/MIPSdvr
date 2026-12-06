"""Full-screen text while the live installer prepares, instead of a black screen.

SDL2 and SDL2_ttf are part of the Debian LXDE live image. This uses a plain
window surface: no OpenGL, so it also works with basic graphics. It shows the
text in one file and exits when that file or its parent process goes away."""
import ctypes
import os
from pathlib import Path
import sys
import time

FONTS=('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf')


class Color(ctypes.Structure):_fields_=[(name,ctypes.c_uint8) for name in 'rgba']
class Rect(ctypes.Structure):_fields_=[(name,ctypes.c_int) for name in 'xywh']
class Surface(ctypes.Structure):
    _fields_=[('flags',ctypes.c_uint32),('format',ctypes.c_void_p),('w',ctypes.c_int),('h',ctypes.c_int)]


def main(path):
    sdl=ctypes.CDLL('libSDL2-2.0.so.0');ttf=ctypes.CDLL('libSDL2_ttf-2.0.so.0')
    sdl.SDL_CreateWindow.restype=ctypes.c_void_p
    sdl.SDL_CreateWindow.argtypes=[ctypes.c_char_p]+[ctypes.c_int]*4+[ctypes.c_uint32]
    sdl.SDL_GetWindowSurface.restype=ctypes.POINTER(Surface);sdl.SDL_GetWindowSurface.argtypes=[ctypes.c_void_p]
    sdl.SDL_FillRect.argtypes=[ctypes.POINTER(Surface),ctypes.c_void_p,ctypes.c_uint32]
    sdl.SDL_UpperBlit.argtypes=[ctypes.POINTER(Surface),ctypes.c_void_p,ctypes.POINTER(Surface),ctypes.POINTER(Rect)]
    sdl.SDL_FreeSurface.argtypes=[ctypes.POINTER(Surface)];sdl.SDL_UpdateWindowSurface.argtypes=[ctypes.c_void_p]
    ttf.TTF_OpenFont.restype=ctypes.c_void_p;ttf.TTF_OpenFont.argtypes=[ctypes.c_char_p,ctypes.c_int]
    ttf.TTF_RenderUTF8_Blended.restype=ctypes.POINTER(Surface)
    ttf.TTF_RenderUTF8_Blended.argtypes=[ctypes.c_void_p,ctypes.c_char_p,Color]
    if sdl.SDL_Init(0x20) or ttf.TTF_Init():raise SystemExit(1)
    sdl.SDL_ShowCursor(0)
    window=sdl.SDL_CreateWindow(b'MIPSdvr',0,0,1280,720,0x1001)  # desktop-size full screen
    font=None
    event=ctypes.create_string_buffer(64);shown=None;parent=os.getppid()
    while os.getppid()==parent:
        try:text=Path(path).read_text()
        except OSError:break
        while sdl.SDL_PollEvent(event):shown=None
        if text!=shown:
            screen=sdl.SDL_GetWindowSurface(window)
            if screen:
                shown=text
                if font is None:
                    size=max(16,screen.contents.h//30)
                    font=next((f for f in (ttf.TTF_OpenFont(name.encode(),size) for name in FONTS) if f),0)
                sdl.SDL_FillRect(screen,None,0)
                lines=text.strip().split('\n');y=(screen.contents.h-len(lines)*size*2)//2
                for at,line in enumerate(lines):
                    shade=255 if not at else 170
                    image=ttf.TTF_RenderUTF8_Blended(font,line.encode(),Color(shade,shade,shade,255)) if font and line else None
                    if image:
                        place=Rect((screen.contents.w-image.contents.w)//2,y,0,0)
                        sdl.SDL_UpperBlit(image,None,screen,ctypes.byref(place));sdl.SDL_FreeSurface(image)
                    y+=size*2
                sdl.SDL_UpdateWindowSurface(window)
        time.sleep(.1)
    sdl.SDL_Quit()


if __name__=='__main__':main(sys.argv[1])
