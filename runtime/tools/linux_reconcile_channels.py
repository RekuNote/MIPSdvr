"""Leave channel "received" state to the viewer.

The original Settings > Channels > Channel List stores the viewer's choices as
per-channel overrides in UclDb (UclChannelBodyAnnex, RECEIVED = bit 2). A
channel without an override follows its NPK bits, and MIPSdvr's channels are
created RECEIVED, so new channels appear in the Guide without any help.

Earlier MIPSdvr runs cleared RECEIVED automatically (stale and unhealthy
channels) through TvNpkChannelSetBits, which hid channels the viewer never
chose to hide. Those overrides are removed once, before boot, by
repair_linux_channel_duplicates.reset_automatic_hides. This step now changes
nothing; it remains so the guest start-up script keeps its shape.
"""
import json
from linux_guest import execute,DATA


def prepare(data,entries):
    script=data/'jellyfin/reconcile-channels.tcl'
    script.write_text('puts "OPENTE3_CHANNEL_RECONCILE_DONE received=0"\nexit\n')
    return script

if __name__=='__main__':
    path=prepare(DATA,json.loads((DATA/'jellyfin/import-channels.json').read_text()))
    print(execute(path,120)[-1500:])
