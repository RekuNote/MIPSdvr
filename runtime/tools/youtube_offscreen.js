/* Presentation adapter for the supplied YouTube TV package. No mapped window,
 * desktop menu or external browser: only bitmap frames to MIPSdvr's renderer. */
'use strict';
// Runs in the existing YouTube renderer, with no Node/account API access.
async function remoteAction(request) {
  if (!request || typeof request!=='object' || Array.isArray(request))return false;
  const video=document.querySelector('video');
  const play=()=>{const result=video.play();if(result&&result.catch)result.catch(()=>{});};
  if (request.action==='play' || request.action==='toggle' || request.action==='slow') {
    if (!video) return false;
    if (request.action==='toggle') {if(video.paused)play();else video.pause();}
    else {video.playbackRate=request.action==='slow'?0.5:1;if(video.paused)play();}
    return true;
  }
  const visible=element=>{
    if (!element || element.disabled || element.getAttribute('aria-disabled')==='true')return false;
    if (element.closest('[hidden],[inert],[aria-hidden="true"],.zylon-hidden'))return false;
    const box=element.getBoundingClientRect(),style=getComputedStyle(element);
    return box.width>0 && box.height>0 && !(box.right<=0||box.bottom<=0||box.left>=1280||box.top>=720) &&
      style.display!=='none' && style.visibility!=='hidden' && style.visibility!=='collapse' && style.opacity!=='0';
  };
  // YouTube TV's controls use custom elements as well as standard buttons.
  // A bounded semantic scan avoids depending on minified component internals.
  const buttons=()=>Array.from(document.querySelectorAll('button,[role="button"],[role="menuitem"],yt-button-container[aria-label],ytlr-button[aria-label],.yt-button-container,.ytlr-button')).slice(0,512).filter(visible);
  const labels=element=>[element.getAttribute('aria-label'),element.getAttribute('title'),element.textContent]
    .filter(value=>typeof value==='string').map(value=>value.replace(/\s+/g,' ').trim().slice(0,200));
  const click=pattern=>{const element=buttons().find(b=>labels(b).some(value=>pattern.test(value)) &&
    (!['like','dislike'].includes(request.action) || !(labels(b).some(value=>/\bcomments?\b/i.test(value)) ||
      b.closest('ytd-comment-renderer,ytd-comment-thread-renderer,ytlr-comment-renderer,ytlr-comment-thread-renderer,[data-comment-id]'))));
    if(!element)return false;element.click();return true;};
  const selectorClick=selector=>{const element=document.querySelector(selector);if(!visible(element))return false;element.click();return true;};
  if (request.action==='advance' && (selectorClick('.ytp-ad-skip-button,.ytp-ad-skip-button-modern,.ytp-skip-ad-button') || click(/^skip (?:ad|ads|advertisement)$/i)))return true;
  if (request.action==='seek' || request.action==='advance') {
    if (!video || !Number.isFinite(request.seconds) || Math.abs(request.seconds)>60)return false;
    if(request.action==='advance'){
      // Preserve R56's duration-first fallback even before Skip Ad is offered.
      const lo=video.seekable.length?video.seekable.start(0):0;
      const hi=Number.isFinite(video.duration)?video.duration:video.seekable.length?video.seekable.end(video.seekable.length-1):video.currentTime;
      video.currentTime=Math.max(lo,Math.min(hi,video.currentTime+request.seconds));return true;
    }
    if(!Number.isFinite(video.currentTime))return false;
    const target=video.currentTime+request.seconds,ranges=video.seekable;
    let nearest=null,distance=Infinity;
    if(ranges.length){
      for(let index=0;index<Math.min(ranges.length,64);index++){
        const lo=Math.max(0,ranges.start(index)),end=ranges.end(index);
        const hi=Number.isFinite(video.duration)?Math.min(end,video.duration):end;
        if(!Number.isFinite(lo)||!Number.isFinite(hi)||hi<lo)continue;
        const value=Math.max(lo,Math.min(hi,target)),gap=Math.abs(value-target);
        if(gap<distance || gap===distance && request.seconds>0){nearest=value;distance=gap;}
      }
    }else if(Number.isFinite(video.duration)&&video.duration>=0){nearest=Math.max(0,Math.min(video.duration,target));}
    if(nearest===null)return false;
    video.currentTime=nearest;return true;
  }
  const patterns={like:/^(?:(?:i )?like(?: this(?: video)?)?|liked|unlike(?: this(?: video)?)?|remove like)(?:$|,| along with )/i,
    dislike:/^(?:(?:i )?dislike(?: this(?: video)?)?|disliked|remove dislike)(?:$|,| along with )/i,
    subtitles:/^(?:subtitles(?:\/cc)?|closed captions|captions)(?:\b|$)/i,
    description:/^(?:description|about this video|show (?:video )?description|show more)$/i,
    comments:/^(?:show |view )?comments(?:\b|$)/i};
  const pattern=patterns[request.action];if(!pattern)return false;
  if(!video)return false;
  const source=video.currentSrc;
  const sameVideo=()=>document.querySelector('video')===video && video.currentSrc===source;
  if (request.action==='subtitles' && selectorClick('.ytp-subtitles-button'))return true;
  if (click(pattern))return true;
  // Reveal only the page's own controls; never navigate to a different video.
  document.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:640,clientY:360}));
  await new Promise(resolve=>setTimeout(resolve,100));
  if(!sameVideo())return false;
  if (click(pattern))return true;
  if (request.action!=='subtitles' && click(/^more(?: options)?$/i)) {
    await new Promise(resolve=>setTimeout(resolve,100));if(!sameVideo())return false;if(click(pattern))return true;
  }
  if (request.action==='subtitles' && video && video.textTracks.length) {
    const tracks=Array.from(video.textTracks).filter(t=>t.kind==='subtitles'||t.kind==='captions');
    if(tracks.length){const on=tracks.some(t=>t.mode==='showing');for(const track of tracks)track.mode='disabled';if(!on)tracks[0].mode='showing';return true;}
  }
  if (request.action==='description') {
    const description=document.querySelector('#description-inline-expander,#description');
    if(visible(description)){description.scrollIntoView({block:'center'});const more=description.querySelector('button,[role="button"]');if(more&&visible(more))more.click();return true;}
  }
  if (request.action==='comments') {
    const comments=document.querySelector('ytd-comments#comments,#comments');
    if(visible(comments)){comments.scrollIntoView({block:'start'});return true;}
  }
  return false;
}
exports.remoteAction=remoteAction;
let revealSequence=0;
async function dispatchRemoteAction(contents,request){
  const action='('+remoteAction.toString()+')('+JSON.stringify(request)+')';
  if(!['like','dislike','subtitles','description','comments'].includes(request.action))return contents.executeJavaScript(action,true);
  const identity=++revealSequence;
  const hidden=await contents.executeJavaScript(`(()=>{
    globalThis.__opentivoRemoteReveal=null;
    const video=document.querySelector('video'),controls=document.querySelector('ytlr-player-actions-container');
    if(!video || !controls&&!document.querySelector('ytlr-app'))return false;
    if(controls&&!controls.closest('[hidden],[inert],[aria-hidden="true"],.zylon-hidden'))return false;
    globalThis.__opentivoRemoteReveal={identity:${identity},video,source:video.currentSrc};return true;
  })()`,true);
  if(!hidden)return contents.executeJavaScript(action,true);
  // The TV page ignores synthetic document mousemove; use its native Info key.
  contents.focus();
  contents.sendInputEvent({type:'keyDown',keyCode:'I'});
  contents.sendInputEvent({type:'keyUp',keyCode:'I'});
  await new Promise(resolve=>setTimeout(resolve,150));
  return contents.executeJavaScript(`(()=>{
    const pending=globalThis.__opentivoRemoteReveal;
    if(!pending||pending.identity!==${identity})return false;
    globalThis.__opentivoRemoteReveal=null;
    const video=document.querySelector('video');
    if(video!==pending.video||video.currentSrc!==pending.source)return false;
    return ${action};
  })()`,true);
}
exports.dispatchRemoteAction=dispatchRemoteAction;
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
    if (!request || typeof request!=='object' || Array.isArray(request))return;
    const contents=mainWindow.webContents;
    if (request.action==='quit') {electron.app.quit();return;}
    if (request.action==='video' && /^[A-Za-z0-9_-]{11}$/.test(request.id || '')) {
      contents.loadURL('https://www.youtube.com/tv?v='+request.id).catch(()=>{});return;
    }
    if (['play','toggle','slow','seek','advance','like','dislike','subtitles','description','comments'].includes(request.action)) {
      if ((request.action==='seek'||request.action==='advance') && (!Number.isFinite(request.seconds)||Math.abs(request.seconds)>60))return;
      return dispatchRemoteAction(contents,request).catch(()=>{});
    }
    if (request.action==='stop') {
      contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(v)v.pause();})()`).catch(()=>{});
      contents.sendInputEvent({type:'keyDown',keyCode:'Escape'});
      contents.sendInputEvent({type:'keyUp',keyCode:'Escape'});return;
    }
    if (request.action==='pause') {
      contents.executeJavaScript(`(()=>{const v=document.querySelector('video');if(v)v.pause();})()`).catch(()=>{});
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
