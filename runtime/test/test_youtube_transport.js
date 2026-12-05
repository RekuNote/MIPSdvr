'use strict';
// Exercise the real adapter callbacks with a deliberately blocked socket.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {EventEmitter}=require('node:events');
const path=require('node:path');
async function main() {
  const writes=[],saved={};let interval;
  class Socket extends EventEmitter {
    constructor(){super();Socket.current=this;this.corked=false;}
    cork(){assert.equal(this.corked,false);this.corked=true;}
    uncork(){assert.equal(this.corked,true);this.corked=false;}
    write(data){assert.equal(this.corked,true);writes.push(Buffer.from(data));return data.length===16;}
  }
  class Window extends EventEmitter {
    constructor(){super();this.webContents=new EventEmitter();this.dead=false;
      for(const method of ['setAudioMuted','setWindowOpenHandler','setFrameRate','startPainting','focus'])this.webContents[method]=()=>{};
      this.webContents.executeJavaScript=async()=>({time:1,decoded:4,dropped:0});
    }
    isDestroyed(){return this.dead;}
    destroy(){this.dead=true;this.emit('closed');}
  }
  const electron={app:{setPath(){},commandLine:{appendSwitch(){}},quit(){}},
    Menu:{setApplicationMenu(){}},globalShortcut:{},shell:{},dialog:{},BrowserWindow:Window};
  const context={exports:{},Buffer,Number,Promise,console,process:{env:{OPENTIVO_YOUTUBE_FRAME_FD:'9',
    OPENTIVO_YOUTUBE_PROFILE:'/private-test',OPENTIVO_YOUTUBE_METRICS:'/private-metrics'},hrtime:process.hrtime},
    setInterval(fn){interval=fn;return 1;},clearInterval(){},
    require(name){return {'electron':electron,'node:net':{Socket},'node:fs':{
      writeFileSync(file,data){saved[file]=data;},renameSync(a,b){saved[b]=saved[a];delete saved[a];}},
      'node:readline':{createInterface(){return new EventEmitter();}}}[name]||require(name);}};
  const source=process.argv[2]||path.join(__dirname,'../tools/youtube_offscreen.js');
  vm.runInNewContext(fs.readFileSync(source,'utf8'),context,{filename:source});
  context.exports.install();const window=new context.exports.Window({});const stream=Socket.current;
  const frame=value=>({getSize(){return {width:1280,height:720};},toBitmap(){return Buffer.alloc(1280*720*4,value);}});
  const paint=value=>window.webContents.emit('paint',{},null,frame(value));
  paint(1);assert.equal(writes.length,2);
  paint(2);assert.equal(writes.length,2,'blocked frame must be retained without unbounded socket writes');
  stream.emit('drain');assert.equal(writes.length,4,'deferred picture must be sent immediately on drain');
  paint(3);paint(4);assert.equal(writes.length,4,'only one deferred image is retained');
  stream.emit('drain');assert.equal(writes.length,6);
  for(let at=0;at<writes.length;at+=2){
    const header=writes[at],pixels=writes[at+1];
    assert.equal(header.toString('ascii',0,4),'OTYT');
    assert.equal(header.readUInt32LE(4),1280);assert.equal(header.readUInt32LE(8),720);
    assert.equal(header.readUInt32LE(12),pixels.length);
    assert.equal(pixels[0],[1,2,4][at/2]);assert.equal(pixels[pixels.length-1],pixels[0]);
  }
  interval();await Promise.resolve();await Promise.resolve();
  const metrics=JSON.parse(saved['/private-metrics']);
  assert.equal(metrics.paint_events,4);assert.equal(metrics.transported_frames,3);
  assert.equal(metrics.transport_skips,1);assert.equal(metrics.transport_deferred,2);
  paint(5);window.destroy();stream.emit('drain');assert.equal(writes.length,6,'closing discards the deferred frame');
  console.log('YouTube transport: deferred drain, latest frame, bounded queue, exact wire, metrics and close PASS');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
