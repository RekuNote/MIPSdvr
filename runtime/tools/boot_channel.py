"""Verify a visible startup tune; selection is native, never typed keys.

live_selection publishes the lowest visible displayed channel before firmware boot.
The native transport selects it and the gateway independently blocks hidden
streams. linux_channel_health owns background safety retunes through TvBus.
"""
import json,time
from setup_linux_translation import data_root
from live_selection import allowed

def main():
    data=data_root()
    while True:
        try:
            view=json.loads((data/'viewer-session.json').read_text())
            session=view['session_id']
            if view.get('running'):
                identity=(data/'jellyfin/live-tune-current').read_text().strip()
                tune_session=(data/'jellyfin/live-tune-session').read_text().strip()
                path=data/'jellyfin/boot-channel-session'
                if tune_session==session and allowed(data,identity) and (not path.exists() or path.read_text().strip()!=session):
                    path.write_text(session+'\n');print('OPENTE3_BOOT_CHANNEL verified_visible=1',flush=True)
        except Exception:pass
        time.sleep(.5)

if __name__=='__main__':main()
