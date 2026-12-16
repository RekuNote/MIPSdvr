"""One active application within the firmware SDL viewer."""
from pathlib import Path
import json
import time


class Surfaces:
    def __init__(self,data,report=print,mute=False):
        from youtube_app import Surface
        from netflix_app import surface
        from android_surface import Surface as AndroidSurface
        self.surfaces=[]
        try:
            self.surfaces.append(Surface(data,report,mute))
            self.surfaces.append(surface(data,report,mute))
            self.surfaces.append(AndroidSurface(data,report,mute))
            report('OPENTE3_APP_SURFACES '+','.join(type(item).__module__ for item in self.surfaces))
        except BaseException:
            for item in self.surfaces:item.close()
            raise
        self.selected=None;self.generation=0;self.selected_generation=None

    @property
    def active(self):return any(item.active for item in self.surfaces)

    def __getattr__(self,key):
        selected=self.selected
        if selected is None:
            if key in ('pixels','size'):return None
            raise AttributeError(key)
        return getattr(selected,key)

    def update(self):
        changed=False
        for item in self.surfaces:
            if item.launch_due():
                for other in self.surfaces:
                    if other is not item and other.active:other.stop()
            changed=item.update() or changed
        selected=next((item for item in self.surfaces if item.active),None)
        selected_generation=(id(selected),selected.generation) if selected else None
        if selected_generation!=self.selected_generation:
            self.selected=selected;self.selected_generation=selected_generation;self.generation+=1;changed=True
        return changed

    def button(self,key):return self.selected.button(key) if self.selected else False

    def text_entry_active(self):
        selected=self.selected
        if selected and selected.application=='android':return True
        if not selected or selected.application!='netflix':return False
        try:
            state=json.loads((selected.folder/'keyboard-focus.json').read_text())
            return state.get('generation')!=str(selected.generation) or state.get('editing') is not False
        except (OSError,ValueError,AttributeError):return True

    def keypress(self,key):
        """Let SDL text input type into Netflix without firing TiVo shortcuts."""
        if self.selected and self.selected.application=='android':
            if 32<=key<127:return True
            if key in (8,9):return self.selected.send({'action':'button','key':'BACKSPACE' if key==8 else 'TAB'})
            return False
        if not self.selected or self.selected.application!='netflix':return False
        if 32<=key<127:return True
        name={8:'Backspace',9:'Tab'}.get(key)
        if name is None:return False
        import json
        try:
            self.selected.process.stdin.write(json.dumps({'action':'key','key':name}).encode()+b'\n')
            self.selected.process.stdin.flush();return True
        except (OSError,BrokenPipeError):self.selected.stop();return True

    def text(self,value):
        if self.selected and self.selected.application=='android':return self.selected.text(value)
        if not self.selected or self.selected.application!='netflix' or not isinstance(value,str) or len(value)>256:return False
        import json
        try:
            self.selected.process.stdin.write(json.dumps({'action':'text','text':value}).encode()+b'\n')
            self.selected.process.stdin.flush();return True
        except (OSError,BrokenPipeError):self.selected.stop();return False

    def native_buttons(self):return [button for item in self.surfaces for button in item.native_buttons()]
    def close(self):
        for item in self.surfaces:item.close()
