"""Same-token native restart must never witness an older decoder generation."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

from test_video_window import decoder_plane_class

PROJECT=Path(__file__).resolve().parents[1]


class DecoderStatus(unittest.TestCase):
    def test_v1_wire_remains_available_but_v2_only_reports_the_requested_generation(self):
        import struct
        with tempfile.TemporaryDirectory() as folder:
            plane=decoder_plane_class()(Path(folder)/'video.live')
            try:
                owner=SimpleNamespace(token=51714,generation=19,paused=False,presented_frames=70,
                                      input=SimpleNamespace(size=1024))
                plane.owner=owner;plane.frames=70;plane.width=1280;plane.height=720
                plane.fps=(50,1);plane.pts=49972230;plane.audio_pts=49974030
                old=plane.status()
                self.assertEqual(len(old),64)
                self.assertEqual(struct.unpack('>16I',old)[:3],(0x4f545653,1,11))
                def query(generation):return struct.unpack('>20I',plane.status_v2(51714,generation,6))
                current=query(19)
                self.assertEqual(current[:3],(0x4f545653,2,11))
                self.assertEqual(current[16:],(19,51714,19,6))
                stale=query(20)
                self.assertEqual(stale[2],0);self.assertEqual(stale[7:14],(0,)*7)
                owner.generation=20;owner.presented_frames=0
                startup=query(20)
                self.assertEqual(startup[2]&10,0);self.assertEqual(startup[7:10],(0,0,0))
                owner.presented_frames=1;plane.frames=1;plane.pts=53124390
                fresh=query(20)
                self.assertEqual(fresh[2]&10,10);self.assertEqual(fresh[8],53124390)
                self.assertEqual(plane.status()[:8],old[:8])
            finally:plane.close()

    def test_native_status_fence_rejects_old_generation_delayed_datagrams_and_v1(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and os.name=='nt':compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertTrue(compiler)
        fixture=r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "nexus_status.h"
int main(void) {
 struct Opente3StatusLease lease={0};uint32_t status[16]={0};
 uint32_t reply[20]={0x4f545653,2,11,1280,720,50,1,0,49972230,70,0,0,0,51714,0,3,19,51714,19,1};
 opente3_status_bind(&lease,51714,19);
 assert(opente3_status_accept(&lease,reply,20,status) && status[2]==11);
 /* Fresh OPEN reuses the hardware token; old picture may not anchor newSTC. */
 opente3_status_bind(&lease,51714,20);memset(status,0,sizeof status);
 assert(!opente3_status_accept(&lease,reply,20,status) && !status[2]);
 reply[18]=20;reply[19]=lease.fence;
 assert(!opente3_status_accept(&lease,reply,20,status)); /* Old owner generation. */
 reply[16]=20;assert(opente3_status_accept(&lease,reply,20,status));
 /* STOP/START on the same OPEN invalidates every queued old status reply. */
 opente3_status_bind(&lease,0,0);opente3_status_bind(&lease,51714,20);
 assert(!opente3_status_accept(&lease,reply,20,status));
 reply[19]=lease.fence;assert(opente3_status_accept(&lease,reply,20,status));
 reply[1]=1;assert(!opente3_status_accept(&lease,reply,16,status));
 reply[1]=2;assert(!opente3_status_accept(&lease,reply,19,status));
 opente3_status_bind(&lease,0,0);assert(!opente3_status_accept(&lease,reply,20,status));
 lease.fence=UINT32_MAX;opente3_status_bind(&lease,51714,21);assert(lease.fence==1);
 return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nexus-status-') as folder:
            source=Path(folder)/'status.c';source.write_text(fixture)
            target=source.with_suffix('.exe' if os.name=='nt' else '.out')
            environment=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
            flags=['-std=c11','-O1','-Wall','-Wextra','-Werror']
            if os.name!='nt':flags+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
            subprocess.run([compiler,*flags,'-I',str(PROJECT/'native'),str(source),'-o',str(target)],
                           env=environment,check=True,capture_output=True)
            subprocess.run([str(target)],env=environment,check=True,capture_output=True)


if __name__=='__main__':unittest.main(verbosity=2)
