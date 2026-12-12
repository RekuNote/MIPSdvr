'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {EventEmitter}=require('node:events');
const {spawnSync}=require('node:child_process');
const {remoteAction}=require('../tools/youtube_offscreen.js');
let video,buttons=[],selected={},controlsRevealed=0;
global.getComputedStyle=b=>({display:b.hidden?'none':'block',visibility:'visible'});
global.MouseEvent=class {constructor(type){this.type=type;}};
global.document={querySelector(selector){if(selector==='video')return video;return selected[selector]||null;},
  querySelectorAll(){return buttons;},dispatchEvent(){controlsRevealed++;}};
function button(text,extra={}) {return {textContent:text,clicks:0,disabled:false,attrs:{},
  getAttribute(key){return key==='aria-label'?text:this.attrs[key]??null;},getBoundingClientRect(){return {width:40,height:30};},
  closest(){return null;},click(){this.clicks++;},...extra};}
function reset(){buttons=[];selected={};video={paused:true,playbackRate:1,currentTime:50,duration:100,
  seekable:{length:1,start:()=>10,end:()=>100},textTracks:[],plays:0,pauses:0,
  play(){this.plays++;this.paused=false;return Promise.resolve();},pause(){this.pauses++;this.paused=true;}};}

// Install the actual Electron adapter and feed it NDJSON emitted by the real
// Python Surface. Electron, the page and stdin are local fixture objects only.
function bridge({inputEvent=()=>{}}={}) {
  const project=path.resolve(__dirname,'..');
  const fixture=spawnSync(process.env.OPENTE3_TEST_PYTHON||'python',['test/test_youtube_remote.py','--bridge-fixture'],{cwd:project,encoding:'utf8'});
  assert.equal(fixture.status,0,'Python Surface fixture failed: '+fixture.stderr);
  const requests=JSON.parse(fixture.stdout),input=new EventEmitter(),events=[],evaluations=[];
  const page=vm.createContext({document:global.document,getComputedStyle:global.getComputedStyle,MouseEvent:global.MouseEvent,setTimeout});
  class Socket extends EventEmitter {}
  class Window extends EventEmitter {
    constructor(){super();this.webContents=new EventEmitter();
      for(const name of ['setAudioMuted','setWindowOpenHandler','setFrameRate','startPainting','focus'])this.webContents[name]=()=>{};
      this.webContents.sendInputEvent=event=>{events.push(event);inputEvent(event);};
      this.webContents.executeJavaScript=(source,gesture)=>{
        assert.equal(gesture,true,'remote controls retain the renderer user gesture');
        const result=Promise.resolve(vm.runInContext(source,page));
        evaluations.push(result);return result;
      };
    }
    isDestroyed(){return false;}
  }
  const electron={app:{setPath(){},commandLine:{appendSwitch(){}},quit(){}},Menu:{setApplicationMenu(){}},
    globalShortcut:{},shell:{},dialog:{},BrowserWindow:Window};
  const context={exports:{},console,Buffer,process:{env:{OPENTIVO_YOUTUBE_FRAME_FD:'9',OPENTIVO_YOUTUBE_PROFILE:'/synthetic-profile'},hrtime:process.hrtime},
    setInterval(){return 1;},clearInterval(){},setTimeout,require(name){return {'electron':electron,'node:net':{Socket},'node:readline':{createInterface(){return input;}}}[name]||require(name);}};
  const source=path.join(project,'tools/youtube_offscreen.js');
  vm.runInNewContext(fs.readFileSync(source,'utf8'),context,{filename:source});
  context.exports.install();new context.exports.Window({});
  async function line(value){const before=evaluations.length;await Promise.all(input.listeners('line').map(callback=>callback(value)));return Promise.all(evaluations.slice(before));}
  return {events,evaluations,line,press(key){assert.ok(requests[key],key+' missing in Surface protocol');return line(JSON.stringify(requests[key]));}};
}
async function advanceFallbackRegression(){
  const adapter=bridge();reset();video.currentTime=2;video.duration=30;
  video.seekable={length:1,start:()=>0,end:()=>5};
  await adapter.press('ADVANCE');
  assert.equal(video.currentTime,30,'R56 ADVANCE without a Skip Ad button uses finite duration, even beyond the current seekable end');
}
async function classControlsRegression(){
  const adapter=bridge(),originalQuery=global.document.querySelectorAll;
  try{
    for(const [key,className,aria,text] of [['INFO','yt-button-container','Open video details','Description'],
      ['SUBTITLE','ytlr-button','Subtitle options','Subtitles/CC'],['TEXT','ytlr-button','Open discussion','Comments']]){
      reset();const control=button(aria,{tagName:'DIV',className,textContent:text});
      // A DIV with neither button role nor custom tag is found only by class.
      global.document.querySelectorAll=selector=>selector.split(',').includes('.'+className)?[control]:[];
      await adapter.press(key);assert.equal(control.clicks,1,key+' finds the class-only TV control via visible text when aria differs');
    }
  }finally{global.document.querySelectorAll=originalQuery;}
}
async function trustedRevealRegression(){
  for(const [key,label] of [['INFO','Description'],['SUBTITLE','Captions'],['TEXT','Comments']]){
    reset();let hidden=true;
    const container={closest(){return hidden?this:null;}};
    selected['ytlr-player-actions-container']=container;
    const control=button(label,{tagName:'YT-BUTTON-CONTAINER',closest(){return hidden?container:null;}});buttons=[control];
    const adapter=bridge({inputEvent(event){if(event.type==='keyDown'&&event.keyCode==='I')hidden=false;}});
    await adapter.press(key);assert.equal(control.clicks,1,key+' reveals the actual hidden TV ancestor using trusted Info input before clicking');
    assert.deepEqual(adapter.events.map(event=>({...event})),[{type:'keyDown',keyCode:'I'},{type:'keyUp',keyCode:'I'}]);
    await adapter.press(key);assert.equal(control.clicks,2);assert.equal(adapter.events.length,2,'already-visible controls do not receive another Info key');
  }
  reset();let hidden=true;
  const container={closest(){return hidden?this:null;}};selected['ytlr-player-actions-container']=container;
  const control=button('Description',{closest(){return hidden?container:null;}});buttons=[control];
  const adapter=bridge({inputEvent(event){if(event.type==='keyDown'){hidden=false;video={...video,currentSrc:'replacement-video'};}}});
  await adapter.press('INFO');assert.equal(control.clicks,0,'a replacement video cancels the deferred semantic action');
}
async function main(){
  await advanceFallbackRegression();
  await classControlsRegression();
  await trustedRevealRegression();
  reset();await remoteAction({action:'slow'});assert.equal(video.playbackRate,.5);assert.equal(video.paused,false);assert.equal(video.plays,1);
  await remoteAction({action:'toggle'});assert.equal(video.paused,true);assert.equal(video.playbackRate,.5);
  await remoteAction({action:'toggle'});assert.equal(video.paused,false);assert.equal(video.playbackRate,.5,'PAUSE toggle preserves the selected slow rate');
  reset();await remoteAction({action:'play'});assert.equal(video.paused,false);assert.equal(video.plays,1);
  await remoteAction({action:'play'});assert.equal(video.plays,1,'PLAY never toggles or restarts already-playing media');
  await remoteAction({action:'toggle'});assert.equal(video.paused,true);
  await remoteAction({action:'toggle'});assert.equal(video.paused,false);
  await remoteAction({action:'slow'});assert.equal(video.playbackRate,.5);
  await remoteAction({action:'play'});assert.equal(video.playbackRate,1);
  await remoteAction({action:'seek',seconds:-60});assert.equal(video.currentTime,10);
  await remoteAction({action:'seek',seconds:60});assert.equal(video.currentTime,70);
  await remoteAction({action:'seek',seconds:60});assert.equal(video.currentTime,100);
  assert.equal(await remoteAction({action:'seek',seconds:NaN}),false);
  reset();video.duration=1000;video.seekable={length:1,start:()=>100,end:()=>200};video.currentTime=195;
  await remoteAction({action:'seek',seconds:10});assert.equal(video.currentTime,200,'seekable end also bounds finite-duration DVR streams');
  video.duration=Infinity;video.currentTime=105;await remoteAction({action:'seek',seconds:-10});assert.equal(video.currentTime,100,'live window lower bound');
  video.seekable={length:2,start:i=>[0,40][i],end:i=>[20,80][i]};video.currentTime=15;
  await remoteAction({action:'seek',seconds:15});assert.equal(video.currentTime,40,'forward seek through a gap selects a seekable range');
  video.seekable={length:0};video.duration=NaN;
  assert.equal(await remoteAction({action:'seek',seconds:10}),false,'unknown live bounds are not guessed');
  video.duration=100;video.currentTime=95;await remoteAction({action:'seek',seconds:10});assert.equal(video.currentTime,100,'VOD without reported ranges retains duration clamp');
  reset();const skip=button('Skip ad');buttons=[skip];await remoteAction({action:'advance',seconds:30});
  assert.equal(skip.clicks,1);assert.equal(video.currentTime,50,'visible native Skip Ad is respected');
  buttons=[];await remoteAction({action:'advance',seconds:30});assert.equal(video.currentTime,80,'existing +30s fallback retained');
  for(const [action,label] of [['like','Like this video'],['dislike','Dislike this video'],['subtitles','Subtitles/CC'],['description','Description'],['comments','Comments 20']]){
    reset();const disabled=button(label,{disabled:true}),hidden=button(label,{hidden:true}),offscreen=button(label,{getBoundingClientRect(){return {width:40,height:30,left:1300};}}),valid=button(label);
    buttons=[disabled,hidden,offscreen,valid];assert.equal(await remoteAction({action}),true);assert.equal(valid.clicks,1);assert.equal(disabled.clicks,0);assert.equal(hidden.clicks,0);assert.equal(offscreen.clicks,0);
  }
  reset();const commentLike=button('Like this comment'),like=button('Like this video'),dislike=button('Dislike this video');
  buttons=[commentLike,dislike,like];await remoteAction({action:'like'});assert.equal(like.clicks,1);assert.equal(commentLike.clicks,0);assert.equal(dislike.clicks,0);
  reset();const combined=button('Like or dislike this video'),nestedComment=button('Like',{closest(selector){return selector.includes('comment-renderer')?{}:null;}}),validLike=button('Like this video along with 12 other people');
  buttons=[combined,nestedComment,validLike];await remoteAction({action:'like'});assert.equal(combined.clicks,0);assert.equal(nestedComment.clicks,0);assert.equal(validLike.clicks,1);
  await remoteAction({action:'like'});assert.equal(validLike.clicks,2,'second deliberate thumbs press retains native toggle semantics');
  reset();const unlike=button('Unlike'),removeDislike=button('Remove dislike');buttons=[unlike,removeDislike];
  await remoteAction({action:'like'});await remoteAction({action:'dislike'});assert.equal(unlike.clicks,1);assert.equal(removeDislike.clicks,1,'selected rating labels can still be toggled off');
  reset();const a={kind:'captions',mode:'disabled'},b={kind:'subtitles',mode:'disabled'};video.textTracks=[a,b];
  assert.equal(await remoteAction({action:'subtitles'}),true);assert.equal(a.mode,'showing');
  await remoteAction({action:'subtitles'});assert.equal(a.mode,'disabled');assert.equal(b.mode,'disabled');
  reset();let scrolled=0;selected['ytd-comments#comments,#comments']=button('comments',{scrollIntoView(){scrolled++;}});
  assert.equal(await remoteAction({action:'comments'}),true);assert.equal(scrolled,1);
  reset();const desc=button('Description',{scrollIntoView(){scrolled++;},querySelector(){return null;}});
  selected['#description-inline-expander,#description']=desc;assert.equal(await remoteAction({action:'description'}),true);
  reset();const more=button('More',{click(){buttons=[button('Comments')];}});buttons=[more];
  assert.equal(await remoteAction({action:'comments'}),true,'native More menu can reveal comments');
  reset();assert.equal(await remoteAction({action:'comments'}),false,'missing/disabled comments are not invented');
  reset();const staleLike=button('Like this video');buttons=[staleLike];video=null;
  assert.equal(await remoteAction({action:'like'}),false);assert.equal(staleLike.clicks,0,'no video means no rating action');
  reset();const nextVideoLike=button('Like this video'),dispatch=global.document.dispatchEvent;
  global.document.dispatchEvent=()=>{video={...video,currentSrc:'next-video'};buttons=[nextVideoLike];};
  assert.equal(await remoteAction({action:'like'}),false);assert.equal(nextVideoLike.clicks,0,'delayed control discovery cannot rate a replacement video');
  global.document.dispatchEvent=dispatch;
  const adapter=bridge();reset();
  await adapter.press('PLAY');await adapter.press('PLAY');assert.equal(video.plays,1);assert.equal(video.paused,false);
  await adapter.press('PAUSE');assert.equal(video.paused,true);await adapter.press('PAUSE');assert.equal(video.paused,false);
  await adapter.press('SLOW');assert.equal(video.playbackRate,.5);await adapter.press('PLAY');assert.equal(video.playbackRate,1);assert.equal(video.pauses,1);
  video.currentTime=95;await adapter.press('FORWARD');assert.equal(video.currentTime,100);
  video.currentTime=12;await adapter.press('REVERSE');assert.equal(video.currentTime,10);
  reset();const nativeSkip=button('Skip ad');buttons=[nativeSkip];await adapter.press('ADVANCE');assert.equal(nativeSkip.clicks,1);assert.equal(video.currentTime,50);
  buttons=[];await adapter.press('ADVANCE');assert.equal(video.currentTime,80);
  for(const [key,label] of [['THUMBSUP','Like this video'],['THUMBSDOWN','Dislike this video'],['SUBTITLE','Captions'],['INFO','Description'],['TEXT','Comments']]){
    reset();const target=button(label);buttons=[target];await adapter.press(key);assert.equal(target.clicks,1,key+' crosses Surface/NDJSON/renderer bridge');
  }
  await adapter.press('UP');assert.deepEqual(adapter.events.map(event=>({...event})),[{type:'keyDown',keyCode:'Up'},{type:'keyUp',keyCode:'Up'}]);
  const before=adapter.evaluations.length;
  for(const line of ['null','[]','1','"text"','{',JSON.stringify({action:'seek',seconds:61}),JSON.stringify({action:'seek',seconds:'10'}),JSON.stringify({action:'unknown'}),' '.repeat(513)])await adapter.line(line);
  assert.equal(adapter.evaluations.length,before,'malformed/unknown/out-of-range control input never reaches the renderer');
  console.log('YouTube remote: Surface NDJSON/Electron bridge, playback, seek windows, ad skip, video ratings, captions, description and comments PASS');
}
const run=process.argv.includes('--trusted-reveal-only')?async()=>{await trustedRevealRegression();console.log('YouTube source24: trusted Info key reveals hidden native Description/Caption/Comments controls, avoids repeat reveal and guards video identity PASS');}:
  process.argv.includes('--source23-only')?async()=>{await advanceFallbackRegression();await classControlsRegression();console.log('YouTube source23: actual Surface NDJSON bridge preserves R56 ADVANCE fallback and finds class-only Caption/Description/Comments controls PASS');}:
  process.argv.includes('--advance-fallback-only')?async()=>{await advanceFallbackRegression();console.log('YouTube ADVANCE: actual Surface NDJSON bridge preserves R56 duration-first no-button fallback PASS');}:main;
run().catch(error=>{console.error(error);process.exitCode=1;});
