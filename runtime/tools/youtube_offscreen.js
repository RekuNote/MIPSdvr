/* Presentation adapter for the supplied YouTube TV package. No mapped window,
 * desktop menu or external browser: only bitmap frames to MIPSdvr's renderer. */
'use strict';
exports.install = function () {
  const electron = require('electron');
  const net = require('node:net');
  const fs = require('node:fs');
  const readline = require('node:readline');
  const fd = Number(process.env.OPENTIVO_YOUTUBE_FRAME_FD);
  if (!Number.isInteger(fd) || fd < 3) throw Error('Missing MIPSdvr frame transport');
  const stream = new net.Socket({fd, readable:false, writable:true});
  let blocked = false, mainWindow = null, pendingImage = null, sendFrame = null;
  stream.on('drain', () => {
    blocked = false;
    if (pendingImage && sendFrame) {
      const image=pendingImage; pendingImage=null; sendFrame(image);
    }
  });
  stream.on('error', () => { electron.app.quit(); });
  stream.on('close', () => { electron.app.quit(); });
  electron.app.setPath('userData', process.env.OPENTIVO_YOUTUBE_PROFILE);
  electron.app.commandLine.appendSwitch('autoplay-policy','no-user-gesture-required');
  electron.app.commandLine.appendSwitch('force-device-scale-factor','1');
  electron.Menu.setApplicationMenu(null);
  electron.globalShortcut.register = () => false;
  electron.shell.openExternal = async () => {};
  electron.dialog.showErrorBox = (title, message) => {
    console.error('YouTube application error:', title, message); electron.app.quit();
  };
  electron.dialog.showMessageBox = async (...args) => {
    const options = args[args.length-1] || {};
    return {response:Number.isInteger(options.cancelId)?options.cancelId:1, checkboxChecked:false};
  };
  const Original = electron.BrowserWindow;
  class OffscreenWindow extends Original {
    constructor(options) {
      super({...options, width:1280, height:720, minWidth:1280, minHeight:720,
        show:false, frame:false, fullscreen:false, fullscreenable:false,
        skipTaskbar:true, focusable:false,
        webPreferences:{...options.webPreferences, offscreen:true,
          nodeIntegration:false, contextIsolation:true, sandbox:true,
          backgroundThrottling:false}});
      if (mainWindow) { this.destroy(); return; }
      mainWindow=this;
      this.show=()=>{}; this.showInactive=()=>{}; this.focus=()=>{};
      this.maximize=()=>{}; this.setFullScreen=()=>{};
      const contents=this.webContents;
      contents.setAudioMuted(process.env.OPENTIVO_YOUTUBE_MUTED==='1');
      contents.on('did-finish-load',()=>console.log('OPENTIVO_YOUTUBE_PAGE_READY'));
      contents.on('did-fail-load',(_event,code,description)=>console.error('OPENTIVO_YOUTUBE_LOAD_FAILED',code,description));
      contents.on('render-process-gone',(_event,details)=>console.error('OPENTIVO_YOUTUBE_RENDERER_EXIT',details.reason));
      contents.setWindowOpenHandler(()=>({action:'deny'}));
      let paintEvents=0, transportedFrames=0, transportSkips=0, transportDeferred=0;
      const transportTimes=[];
      sendFrame=(image) => {
        const size=image.getSize();
        if (size.width!==1280 || size.height!==720) return;
        const pixels=image.toBitmap(), header=Buffer.alloc(16);
        header.write('OTYT',0,'ascii'); header.writeUInt32LE(size.width,4);
        header.writeUInt32LE(size.height,8); header.writeUInt32LE(pixels.length,12);
        // Two corked writes keep the original wire format without copying
        // a full frame into Buffer.concat. The socket owns these buffers
        // until its write drains; at most one later NativeImage is retained.
        stream.cork();
        stream.write(header);
        blocked=!stream.write(pixels);
        stream.uncork();
        transportedFrames++;
        transportTimes.push(Number(process.hrtime.bigint())/1e6);
        if (transportTimes.length>240) transportTimes.shift();
      };
      contents.on('paint', (_event, _dirty, image) => {
        paintEvents++;
        if (blocked) {
          if (pendingImage) transportSkips++;
          else transportDeferred++;
          pendingImage=image;
        } else sendFrame(image);
      });
      this.on('closed',()=>{pendingImage=null;sendFrame=null;});
      contents.setFrameRate(60); contents.startPainting(); contents.focus();
      const timer=setInterval(()=>{
        if (this.isDestroyed()) return;
        contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(!v)return null;
          const q=v.getVideoPlaybackQuality();return {time:v.currentTime,paused:v.paused,
          ready:v.readyState,width:v.videoWidth,height:v.videoHeight,
          decoded:q.totalVideoFrames,dropped:q.droppedVideoFrames};})()`).then(value=>{
          if (!process.env.OPENTIVO_YOUTUBE_METRICS) return;
          if (value) {
            const gaps=transportTimes.slice(1).map((stamp,index)=>stamp-transportTimes[index]).sort((a,b)=>a-b);
            value={...value, metric_monotonic:Number(process.hrtime.bigint())/1e9,
              paint_events:paintEvents, transported_frames:transportedFrames, transport_skips:transportSkips, transport_deferred:transportDeferred,
              transport_gap_p95_ms:gaps.length?gaps[Math.ceil(gaps.length*.95)-1]:null,
              transport_gap_max_ms:gaps.length?gaps[gaps.length-1]:null};
          }
          const file=process.env.OPENTIVO_YOUTUBE_METRICS;
          fs.writeFileSync(file+'.new',JSON.stringify(value),{mode:0o600});fs.renameSync(file+'.new',file);
        }).catch(()=>{});
      },1000);
      this.on('closed',()=>clearInterval(timer));
      this.on('closed',()=>electron.app.quit());
    }
  }
  exports.Window=OffscreenWindow;
  const input=readline.createInterface({input:process.stdin,terminal:false});
  input.on('close',()=>electron.app.quit());
  input.on('line',line=>{
    if (line.length>512 || !mainWindow || mainWindow.isDestroyed()) return;
    let request;try {request=JSON.parse(line);}catch{return;}
    const contents=mainWindow.webContents;
    if (request.action==='quit') {electron.app.quit();return;}
    if (request.action==='video' && /^[A-Za-z0-9_-]{11}$/.test(request.id || '')) {
      contents.loadURL('https://www.youtube.com/tv?v='+request.id).catch(()=>{});return;
    }
    if (request.action==='seek' && Number.isFinite(request.seconds) && Math.abs(request.seconds)<=60) {
      const seconds=request.seconds;
      contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(!v)return;
        const lo=v.seekable.length?v.seekable.start(0):0;
        const hi=Number.isFinite(v.duration)?v.duration:v.seekable.length?v.seekable.end(v.seekable.length-1):v.currentTime;
        v.currentTime=Math.max(lo,Math.min(hi,v.currentTime+${seconds}));})()`).catch(()=>{});
      return;
    }
    if (request.action==='stop') {
      contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(v)v.pause();})()`).catch(()=>{});
      contents.sendInputEvent({type:'keyDown',keyCode:'Escape'});
      contents.sendInputEvent({type:'keyUp',keyCode:'Escape'});return;
    }
    if (request.action==='play' || request.action==='pause' || request.action==='toggle') {
      const action=request.action;
      contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(v){${
        action==='play'?'v.play()':action==='pause'?'v.pause()':'v.paused?v.play():v.pause()'};}})()`).catch(()=>{});
      return;
    }
    if (request.action==='key' && typeof request.key==='string' && request.key.length<40) {
      contents.focus();
      try {
        contents.sendInputEvent({type:'keyDown',keyCode:request.key});
        contents.sendInputEvent({type:'keyUp',keyCode:request.key});
      } catch(error) { console.error('YouTube input:',error.message); }
    }
  });
};
