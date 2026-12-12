/* Remote focus and a TV keyboard for the supplied Netflix browser app.
 * All account entry remains in Netflix's own HTTPS form. */
'use strict';
let keyboard=null,originalInput=null,index=0,shift=false;
const {ipcRenderer}=require('electron');
function publishKeyboardFocus(){
  const node=document.activeElement;
  const editing=Boolean(keyboard||node?.isContentEditable||(node?.matches('input:not([type=submit]):not([type=button]):not([type=checkbox]):not([type=radio]),textarea')&&!node.disabled&&!node.readOnly));
  ipcRenderer.send('opentivo-text-entry',editing);
}
window.addEventListener('focusin',publishKeyboardFocus,true);
window.addEventListener('focusout',()=>queueMicrotask(publishKeyboardFocus),true);
window.addEventListener('DOMContentLoaded',publishKeyboardFocus);
const letters='abcdefghijklmnopqrstuvwxyz0123456789@._-!#$%&*+=?/,:;'.split('').concat(['Shift','Space','Delete','Done']);
function visible(node){const r=node.getBoundingClientRect();return r.width>4&&r.height>4&&r.bottom>0&&r.top<innerHeight&&getComputedStyle(node).visibility!=='hidden';}
function candidates(){return [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,[tabindex],[role=button]')].filter(n=>visible(n)&&!n.disabled&&Number(n.getAttribute('tabindex')||0)>=0);}
function focus(node){if(!node)return;node.focus({preventScroll:true});node.scrollIntoView({block:'nearest',inline:'nearest'});}
function closeKeyboard(){keyboard?.remove();keyboard=null;focus(originalInput);originalInput=null;publishKeyboardFocus();}
function drawKeyboard(){
  if(!keyboard)return;
  keyboard.querySelectorAll('button').forEach((button,n)=>{button.textContent=shift&&letters[n].length===1?letters[n].toUpperCase():letters[n];button.style.background=n===index?'#eef7fc':'#123e55';button.style.color=n===index?'#062335':'white';});
}
function openKeyboard(input){
  originalInput=input;index=0;keyboard=document.createElement('div');keyboard.setAttribute('role','dialog');keyboard.setAttribute('aria-label','Text entry');
  keyboard.style.cssText='position:fixed;z-index:2147483647;left:12%;right:12%;bottom:4%;background:#061d2cf5;border:2px solid #7599ab;border-radius:18px;padding:24px;display:grid;grid-template-columns:repeat(10,1fr);gap:8px;box-shadow:0 0 40px black';
  for(const key of letters){const b=document.createElement('button');b.textContent=key;b.tabIndex=-1;b.style.cssText='font:24px Arial;border:0;border-radius:6px;padding:14px 3px';keyboard.append(b);}
  document.body.append(keyboard);drawKeyboard();publishKeyboardFocus();
}
function typeKey(key){
  if(key==='Shift'){shift=!shift;drawKeyboard();return;}
  if(key==='Done'){closeKeyboard();return;}
  const node=originalInput;if(!node)return;
  const value=key==='Delete'?node.value.slice(0,-1):node.value+(key==='Space'?' ':shift?key.toUpperCase():key);
  const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;
  if(setter)setter.call(node,value);else node.value=value;
  node.dispatchEvent(new Event('input',{bubbles:true}));node.dispatchEvent(new Event('change',{bubbles:true}));
}
window.addEventListener('DOMContentLoaded',()=>{
  const style=document.createElement('style');style.textContent='a:focus-visible,button:focus-visible,[tabindex]:focus-visible{outline:4px solid white!important;outline-offset:5px!important;box-shadow:0 0 12px #70d6ff!important}';document.head.append(style);
  setTimeout(()=>{if(!document.activeElement||document.activeElement===document.body)focus(candidates()[0]);},1000);
});
window.addEventListener('keydown',event=>{
  if(keyboard){
    if(['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Enter','Escape','Backspace'].includes(event.key)){
      event.preventDefault();event.stopImmediatePropagation();
      if(event.key==='Escape'){closeKeyboard();return;}
      if(event.key==='Backspace'){typeKey('Delete');return;}
      if(event.key==='Enter'){typeKey(letters[index]);return;}
      const delta={ArrowUp:-10,ArrowDown:10,ArrowLeft:-1,ArrowRight:1}[event.key];
      index=Math.max(0,Math.min(letters.length-1,index+delta));drawKeyboard();return;
    }
    return;
  }
  if(event.key==='Enter'&&document.activeElement?.matches('input:not([type=submit]):not([type=button]),textarea')){
    event.preventDefault();event.stopImmediatePropagation();openKeyboard(document.activeElement);return;
  }
  if(location.pathname.startsWith('/watch/'))return;
  if(event.key==='Escape'){event.preventDefault();history.back();return;}
  if(!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(event.key))return;
  const rows=candidates();if(!rows.length)return;
  const current=document.activeElement;if(!rows.includes(current)){focus(rows[0]);event.preventDefault();return;}
  const r=current.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
  const direction=event.key.slice(5);let winner=null,best=Infinity;
  for(const row of rows){if(row===current)continue;const a=row.getBoundingClientRect(),dx=a.left+a.width/2-x,dy=a.top+a.height/2-y;
    const forward=direction==='Right'?dx:direction==='Left'?-dx:direction==='Down'?dy:-dy;if(forward<=4)continue;
    const cross=Math.abs(direction==='Right'||direction==='Left'?dy:dx),score=forward+cross*3;
    if(score<best){best=score;winner=row;}}
  if(winner){event.preventDefault();event.stopImmediatePropagation();focus(winner);}
},true);
