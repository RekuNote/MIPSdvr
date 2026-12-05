"""Opaque X11 cover below the fullscreen viewer, without taking input focus."""
import ctypes as c
import ctypes.util
import time

class Attributes(c.Structure):
    _fields_=[('background_pixmap',c.c_ulong),('background_pixel',c.c_ulong),('border_pixmap',c.c_ulong),('border_pixel',c.c_ulong),('bit_gravity',c.c_int),('win_gravity',c.c_int),('backing_store',c.c_int),('backing_planes',c.c_ulong),('backing_pixel',c.c_ulong),('save_under',c.c_int),('event_mask',c.c_long),('do_not_propagate_mask',c.c_long),('override_redirect',c.c_int),('colormap',c.c_ulong),('cursor',c.c_ulong)]

class WMInfo(c.Structure):
    _fields_=[('version',c.c_uint8*3),('subsystem',c.c_int),('info',c.c_uint8*64)]

class ErrorEvent(c.Structure):
    _fields_=[('type',c.c_int),('display',c.c_void_p),('resourceid',c.c_ulong),('serial',c.c_ulong),('error_code',c.c_ubyte),('request_code',c.c_ubyte),('minor_code',c.c_ubyte)]

class Backdrop:
    def __init__(self,sdl,window):
        sdl.SDL_GetVersion.argtypes=[c.c_void_p]
        sdl.SDL_GetWindowWMInfo.argtypes=[c.c_void_p,c.c_void_p];sdl.SDL_GetWindowWMInfo.restype=c.c_int
        info=WMInfo();sdl.SDL_GetVersion(c.byref(info))
        if not sdl.SDL_GetWindowWMInfo(window,c.byref(info)) or info.subsystem!=2:raise OSError('The desktop cover requires the X11 SDL backend')
        self.sdl=sdl;self.sdl_window=window
        self.primary=c.c_ulong.from_buffer(info,8+c.sizeof(c.c_void_p)).value
        self.x=c.CDLL(ctypes.util.find_library('X11'));x=self.x
        signatures={
            'XOpenDisplay':(c.c_void_p,[c.c_char_p]),'XDefaultScreen':(c.c_int,[c.c_void_p]),
            'XRootWindow':(c.c_ulong,[c.c_void_p,c.c_int]),
            'XDisplayWidth':(c.c_int,[c.c_void_p,c.c_int]),'XDisplayHeight':(c.c_int,[c.c_void_p,c.c_int]),
            'XCreateSimpleWindow':(c.c_ulong,[c.c_void_p,c.c_ulong,c.c_int,c.c_int,c.c_uint,c.c_uint,c.c_uint,c.c_ulong,c.c_ulong]),
            'XChangeWindowAttributes':(c.c_int,[c.c_void_p,c.c_ulong,c.c_ulong,c.POINTER(Attributes)]),
            'XStoreName':(c.c_int,[c.c_void_p,c.c_ulong,c.c_char_p]),
            'XQueryTree':(c.c_int,[c.c_void_p,c.c_ulong,c.POINTER(c.c_ulong),c.POINTER(c.c_ulong),c.POINTER(c.c_void_p),c.POINTER(c.c_uint)]),
            'XRestackWindows':(c.c_int,[c.c_void_p,c.POINTER(c.c_ulong),c.c_int]),
            'XGetGeometry':(c.c_int,[c.c_void_p,c.c_ulong,c.POINTER(c.c_ulong),c.POINTER(c.c_int),c.POINTER(c.c_int),c.POINTER(c.c_uint),c.POINTER(c.c_uint),c.POINTER(c.c_uint),c.POINTER(c.c_uint)]),
            'XMoveResizeWindow':(c.c_int,[c.c_void_p,c.c_ulong,c.c_int,c.c_int,c.c_uint,c.c_uint]),
            'XMapWindow':(c.c_int,[c.c_void_p,c.c_ulong]),'XUnmapWindow':(c.c_int,[c.c_void_p,c.c_ulong]),
            'XDestroyWindow':(c.c_int,[c.c_void_p,c.c_ulong]),'XFlush':(c.c_int,[c.c_void_p]),
            'XCloseDisplay':(c.c_int,[c.c_void_p]),'XFree':(c.c_int,[c.c_void_p])}
        for name,(result,args) in signatures.items():getattr(x,name).restype=result;getattr(x,name).argtypes=args
        self.display=x.XOpenDisplay(None)
        if not self.display:raise OSError('Cannot open the desktop X display')
        callback=c.CFUNCTYPE(c.c_int,c.c_void_p,c.POINTER(ErrorEvent))
        x.XSetErrorHandler.argtypes=[c.c_void_p];x.XSetErrorHandler.restype=c.c_void_p
        self.previous_error_handler=None
        def handle_error(display,event):
            # A window manager can remove a frame between two hierarchy reads.
            # Limit recovery to this cover's private X connection.
            if display==self.display and event.contents.error_code in (3,8):return 0
            if self.previous_error_handler:return callback(self.previous_error_handler)(display,event)
            return 0
        self.error_callback=callback(handle_error)
        self.previous_error_handler=x.XSetErrorHandler(c.cast(self.error_callback,c.c_void_p))
        screen=x.XDefaultScreen(self.display);self.root=x.XRootWindow(self.display,screen)
        self.window=x.XCreateSimpleWindow(self.display,self.root,0,0,x.XDisplayWidth(self.display,screen),x.XDisplayHeight(self.display,screen),0,0,0)
        attributes=Attributes(override_redirect=1);x.XChangeWindowAttributes(self.display,self.window,1<<9,c.byref(attributes))
        x.XStoreName(self.display,self.window,b'MIPSdvr background')
        fixes=c.CDLL(ctypes.util.find_library('Xfixes'));fixes.XFixesHideCursor.argtypes=[c.c_void_p,c.c_ulong];fixes.XFixesHideCursor(self.display,self.window)
        self.visible=False;self.next_sync=0
    def ancestor(self):
        window=self.primary
        for _ in range(12):
            root=c.c_ulong();parent=c.c_ulong();children=c.c_void_p();count=c.c_uint()
            if not self.x.XQueryTree(self.display,window,c.byref(root),c.byref(parent),c.byref(children),c.byref(count)):break
            if children:self.x.XFree(children)
            if parent.value==self.root:return window
            if not parent.value:break
            window=parent.value
        return self.primary
    def update(self,visible):
        if visible and not self.visible:self.x.XMapWindow(self.display,self.window);self.next_sync=0
        elif not visible and self.visible:self.x.XUnmapWindow(self.display,self.window);self.x.XFlush(self.display)
        self.visible=visible
        info=WMInfo();self.sdl.SDL_GetVersion(c.byref(info))
        if self.sdl.SDL_GetWindowWMInfo(self.sdl_window,c.byref(info)):
            self.primary=c.c_ulong.from_buffer(info,8+c.sizeof(c.c_void_p)).value
        if not visible or time.monotonic()<self.next_sync:return
        root=c.c_ulong();x=c.c_int();y=c.c_int();w=c.c_uint();h=c.c_uint();border=c.c_uint();depth=c.c_uint()
        if self.x.XGetGeometry(self.display,self.root,c.byref(root),c.byref(x),c.byref(y),c.byref(w),c.byref(h),c.byref(border),c.byref(depth)):
            self.x.XMoveResizeWindow(self.display,self.window,0,0,w.value,h.value)
        windows=(c.c_ulong*2)(self.ancestor(),self.window);self.x.XRestackWindows(self.display,windows,2)
        self.x.XFlush(self.display);self.next_sync=time.monotonic()+.25
    def close(self):
        self.x.XDestroyWindow(self.display,self.window);self.x.XCloseDisplay(self.display)
        self.x.XSetErrorHandler(self.previous_error_handler)
