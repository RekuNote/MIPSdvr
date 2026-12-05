"""Desktop connection and startup settings for the installed client."""
import json
import threading
import tkinter as tk
from tkinter import ttk,messagebox
from urllib.error import HTTPError,URLError
from urllib.parse import urlsplit
from urllib.request import Request,urlopen
from debian_config import read_settings,save_settings
from jellyfin_catalog import Jellyfin


def authenticate(server,username,password,token='',user_id=''):
    server=server.strip().rstrip('/')
    parsed=urlsplit(server)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError('Enter the Jellyfin server URL, including http:// or https:// and its base path if used.')
    if username:
        request=Request(server+'/Users/AuthenticateByName',method='POST',
            data=json.dumps({'Username':username,'Pw':password}).encode(),headers={
                'Content-Type':'application/json',
                'Authorization':__import__('app_identity').authorization()})
        try:
            with urlopen(request,timeout=15) as response:result=json.load(response)
        except HTTPError as exc:raise ValueError(f'Jellyfin login failed (HTTP {exc.code}). Check the server, username and password.') from None
        except (URLError,TimeoutError):raise ValueError('Cannot connect to that Jellyfin server.') from None
        token,user_id=result['AccessToken'],result['User']['Id']
    if not token:raise ValueError('Enter an account and password, or an access token/API key.')
    client=Jellyfin(server,token,user_id or None)
    user=client.get('Users/'+client.user_id)
    if user.get('Policy',{}).get('IsDisabled'):raise ValueError('This Jellyfin account is disabled.')
    if not user.get('Policy',{}).get('EnableLiveTvAccess'):
        raise ValueError('Enable Live TV access for this Jellyfin user to use the OpenTiVo guide.')
    return server,token,client.user_id,user.get('Name','Connected user')


def main():
    config=read_settings()
    window=tk.Tk();window.title('OpenTiVo settings');window.geometry('640x490')
    frame=ttk.Frame(window,padding=18);frame.pack(fill='both',expand=True)
    fields={}
    for row,(key,label,hidden) in enumerate([('server','Jellyfin server URL',False),('username','Username (account login)',False),
        ('password','Password (used only to connect)',True),('access_token','Access token / API key (alternative)',True),('user_id','User ID (required with an API key)',False)]):
        ttk.Label(frame,text=label).grid(row=row*2,column=0,sticky='w',pady=(4,0))
        fields[key]=tk.StringVar(value=config.get('jellyfin',key,fallback='') if key not in ('username','password') else '')
        ttk.Entry(frame,textvariable=fields[key],show='*' if hidden else '').grid(row=row*2+1,column=0,sticky='ew')
    frame.columnconfigure(0,weight=1)
    autoboot=tk.BooleanVar(value=config.getboolean('startup','autoboot',fallback=False))
    fullscreen=tk.BooleanVar(value=config.getboolean('startup','fullscreen',fallback=True))
    from vod_autoplay import enabled as autoplay_enabled
    autoplay=tk.BooleanVar(value=autoplay_enabled(config))
    ttk.Checkbutton(frame,text='Start OpenTiVo automatically on boot',variable=autoboot).grid(row=10,column=0,sticky='w',pady=(14,0))
    ttk.Checkbutton(frame,text='Autoplay the next On Demand episode',variable=autoplay).grid(row=11,column=0,sticky='w')
    status=tk.StringVar(value='Use the server’s LAN address when Jellyfin runs on another computer.')
    ttk.Label(frame,textvariable=status,wraplength=600).grid(row=12,column=0,sticky='w',pady=10)
    def save():
        if not config.has_section('startup'):config.add_section('startup')
        if not config.has_section('jellyfin'):config.add_section('jellyfin')
        for key in ('server','access_token','user_id'):config.set('jellyfin',key,fields[key].get().strip())
        config.set('startup','autoboot',str(autoboot.get()).lower())
        config.set('startup','fullscreen','true')
        if not config.has_section('playback'):config.add_section('playback')
        config.set('playback','autoplay_next_episode',str(autoplay.get()).lower())
        save_settings(config);status.set('Saved. Startup changes apply next boot. Restart OpenTiVo to use a changed server.')
    def connect():
        values={k:v.get() for k,v in fields.items()};status.set('Connecting…')
        def work():
            try:
                result=authenticate(values['server'],values['username'],values['password'],values['access_token'],values['user_id'])
            except Exception as exc:
                message=str(exc) if isinstance(exc,ValueError) else 'Could not connect to Jellyfin.'
                window.after(0,lambda:status.set(message));return
            def done():
                for key,value in zip(('server','access_token','user_id'),result[:3]):fields[key].set(value)
                fields['password'].set('');save();status.set('Connected as '+result[3]+'. Connection saved; the password was not stored.')
            window.after(0,done)
        threading.Thread(target=work,daemon=True).start()
    buttons=ttk.Frame(frame);buttons.grid(row=13,column=0,sticky='e')
    ttk.Button(buttons,text='Connect to Jellyfin',command=connect).pack(side='left',padx=6)
    ttk.Button(buttons,text='Save settings',command=save).pack(side='left')
    window.mainloop()


if __name__=='__main__':main()
