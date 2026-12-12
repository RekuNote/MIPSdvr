/* MIPSdvr adapter around the supplied netflix-linux WindowManager and
 * PlaybackService. MIT upstream copyright is retained in the source archive. */
'use strict';
const electron=require('electron');
const {app,session,components}=electron;
const fs=require('node:fs'),path=require('node:path'),net=require('node:net');
const fd=Number(process.env.OPENTIVO_NETFLIX_FRAME_FD);
if(!Number.isInteger(fd)||fd<3)throw Error('Missing Netflix presentation transport');
const profile=process.env.OPENTIVO_NETFLIX_PROFILE;
if(!profile)throw Error('Missing Netflix private profile');
const keyboardFocus=path.join(profile,'..','keyboard-focus.json');
function publishKeyboardFocus(editing){
  const temporary=keyboardFocus+'.new';
  try{fs.writeFileSync(temporary,JSON.stringify({generation:process.env.OPENTIVO_NETFLIX_INPUT_GENERATION,editing:editing===true}),{mode:0o600});fs.renameSync(temporary,keyboardFocus);}catch{}
}
electron.ipcMain.on('opentivo-text-entry',(event,editing)=>{
  if(typeof editing==='boolean'&&window&&!window.isDestroyed()&&event.sender===window.webContents)publishKeyboardFocus(editing);
});
app.setPath('userData',profile);
app.commandLine.appendSwitch('autoplay-policy','no-user-gesture-required');
app.commandLine.appendSwitch('force-device-scale-factor','1');
const stream=new net.Socket({fd,readable:false,writable:true});
let blocked=false,window=null,waiting=true,pendingURL=null,playback=null;
stream.on('drain',()=>{blocked=false;});
stream.on('error',()=>app.quit());stream.on('close',()=>app.quit());
const originalURL=electron.BrowserWindow.prototype.loadURL;
const loading='data:text/html;charset=utf-8,'+encodeURIComponent('<!doctype html><html><body style="margin:0;background:#071d2a;color:white;font:32px Arial;display:grid;place-items:center;height:100vh"><div>Starting Netflix…</div></body></html>');
class NativeWindow extends electron.BrowserWindow{
  constructor(options){
    super({...options,width:1280,height:720,minWidth:1280,minHeight:720,maxWidth:1280,maxHeight:720,
      frame:false,show:false,skipTaskbar:true,focusable:false,fullscreen:false,
      webPreferences:{...options.webPreferences,preload:path.join(__dirname,'preload.js'),
        offscreen:true,nodeIntegration:false,contextIsolation:true,sandbox:true,backgroundThrottling:false}});
    if(window){this.destroy();return;}window=this;
    this.show=()=>{};this.showInactive=()=>{};this.focus=()=>{};this.minimize=()=>{};
    this.maximize=()=>{};this.setFullScreen=()=>{};
    const contents=this.webContents;
    contents.setAudioMuted(process.env.OPENTIVO_NETFLIX_MUTED==='1');
    contents.setWindowOpenHandler(()=>({action:'deny'}));
    contents.on('will-navigate',(event,url)=>{try{const parsed=new URL(url);if(parsed.protocol!=='https:'||!/(^|\.)netflix\.com$/i.test(parsed.hostname))event.preventDefault();}catch{event.preventDefault();}});
    contents.on('paint',(_event,_dirty,image)=>{
      if(blocked)return;const size=image.getSize();if(size.width!==1280||size.height!==720)return;
      const pixels=image.toBitmap(),header=Buffer.alloc(16);
      header.write('OTNF',0,'ascii');header.writeUInt32LE(1280,4);header.writeUInt32LE(720,8);header.writeUInt32LE(pixels.length,12);
      blocked=!stream.write(Buffer.concat([header,pixels]));
    });
    contents.setFrameRate(60);contents.startPainting();contents.focus();
    contents.on('did-start-navigation',(_event,_url,_inPlace,isMainFrame)=>{if(isMainFrame)publishKeyboardFocus(true);});
    contents.on('did-finish-load',()=>console.log('OPENTIVO_NETFLIX_PAGE_READY'));
    contents.on('did-fail-load',(_event,code)=>console.log('OPENTIVO_NETFLIX_LOAD_FAILED code='+code));
    contents.on('render-process-gone',(_event,details)=>console.log('OPENTIVO_NETFLIX_RENDERER_EXIT reason='+details.reason));
    this.on('closed',()=>app.quit());
  }
  loadURL(url,options){
    if(waiting){pendingURL=url;return originalURL.call(this,loading);}
    return originalURL.call(this,url,options);
  }
}
exports.BrowserWindow=NativeWindow;exports.session=session;
const storeValues={notificationsEnabled:false,autoPauseOnBlur:false,sessionRestoreEnabled:false,
  currentProfile:'default',profiles:{default:{name:'OpenTiVo',url:'https://www.netflix.com/browse',partition:'persist:opentivo-netflix'}}};
const store={get:(key,fallback)=>key in storeValues?storeValues[key]:fallback,set:(key,value)=>{storeValues[key]=value;},delete:key=>{delete storeValues[key];}};
const logger={info:()=>{},debug:()=>{},warn:()=>{},error:()=>console.log('OPENTIVO_NETFLIX_PROJECT_ERROR')};
const ctx={store,logger,getMainWindow:()=>window,getManager:()=>null,getService:name=>name==='playback'?playback:null};
const input=require('node:readline').createInterface({input:process.stdin,terminal:false});
input.on('close',()=>app.quit());
input.on('line',async line=>{
  if(line.length>1024||!window||window.isDestroyed())return;
  let request;try{request=JSON.parse(line);}catch{return;}
  const contents=window.webContents;
  if(request.action==='quit'){app.quit();return;}
  if(request.action==='text'&&typeof request.text==='string'&&request.text.length<=256){contents.insertText(request.text);return;}
  if(request.action==='seek'&&Number.isFinite(request.seconds)&&Math.abs(request.seconds)<=60){await playback?.seek(request.seconds);return;}
  if(request.action==='play'||request.action==='pause'||request.action==='toggle'){
    const action=request.action;
    contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(v){${action==='play'?'v.play()':action==='pause'?'v.pause()':'v.paused?v.play():v.pause()'};}})()`,true).catch(()=>{});return;
  }
  if(request.action==='stop'){
    contents.executeJavaScript("(()=>{const v=document.querySelector('video');if(v)v.pause();history.back();})()",true).catch(()=>{});return;
  }
  if(request.action==='key'&&typeof request.key==='string'&&request.key.length<40){
    contents.focus();try{contents.sendInputEvent({type:'keyDown',keyCode:request.key});contents.sendInputEvent({type:'keyUp',keyCode:request.key});}catch{}
  }
});
app.whenReady().then(async()=>{
  electron.Menu.setApplicationMenu(null);
  const WindowManager=require('../src/main/managers/WindowManager');
  const PlaybackService=require('../src/main/services/PlaybackService');
  playback=new PlaybackService(ctx);new WindowManager(ctx).createMainWindow();
  try{if(!components)throw Error('Missing Widevine runtime');await components.whenReady();waiting=false;
    console.log('OPENTIVO_NETFLIX_WIDEVINE_READY');
    if(window&&!window.isDestroyed())await originalURL.call(window,pendingURL||'https://www.netflix.com/browse');
  }catch{console.log('OPENTIVO_NETFLIX_WIDEVINE_UNAVAILABLE');waiting=false;
    if(window&&!window.isDestroyed())await originalURL.call(window,'data:text/html;charset=utf-8,'+encodeURIComponent('<body style="background:#071d2a;color:white;font:30px Arial;padding:100px">Netflix could not start. Press TiVo to return.</body>'));
  }
  setInterval(async()=>{
    if(!window||window.isDestroyed()||!process.env.OPENTIVO_NETFLIX_METRICS)return;
    try{
      const value=await window.webContents.executeJavaScript(`(()=>{const v=document.querySelector('video');const q=v?.getVideoPlaybackQuality?.();return {page:location.pathname.startsWith('/watch/')?'watch':location.pathname.includes('login')?'login':location.pathname.startsWith('/browse')?'browse':'other',inputFocused:!!document.activeElement?.matches('input,textarea'),video:v?{time:v.currentTime,paused:v.paused,ready:v.readyState,width:v.videoWidth,height:v.videoHeight,decoded:q?.totalVideoFrames||0,dropped:q?.droppedVideoFrames||0}:null};})()`);
      const file=process.env.OPENTIVO_NETFLIX_METRICS;fs.writeFileSync(file+'.new',JSON.stringify(value),{mode:0o600});fs.renameSync(file+'.new',file);
    }catch{}
  },1000);
});
app.on('window-all-closed',()=>app.quit());
