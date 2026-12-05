"""Hold the boot picture until the original UI completes a visible draw."""


def visible(pixels):
    """Sample original ARGB colour values; transparent clears are not UI."""
    step=max(4,(len(pixels)//4096)//4*4)
    samples=pixels[::step]
    if not samples:return False
    coloured=0
    for offset in range(0,len(pixels)-3,step):
        if pixels[offset] and max(pixels[offset+1:offset+4])>24:
            coloured+=1
    return coloured>=max(8,len(samples)//50)


class StartupFrames:
    def __init__(self,first_run=False):
        self.first_run=first_run;self.released=False;self.held=0
        self.pending={}

    def eligible(self,size,owner,owners,boundary):
        silicon=owner in owners.silicon and boundary==1 and size in ((1280,720),(720,480))
        return silicon if self.first_run else silicon or owner in owners.hd and size==(1280,720)

    def accept(self,pixels,size,owner,owners,boundary,context=None):
        if self.released:return True
        shown=visible(pixels)
        if self.eligible(size,owner,owners,boundary) and shown:
            self.released=True
            self.pending.clear()
            return True
        # A complete draw can arrive before the logger identifies its owner.
        # Keep immutable copies only: the producer may reuse its heap after ACK.
        # At most one HD and one completed SiHost candidate are retained.
        kind='silicon' if boundary==1 and size in ((1280,720),(720,480)) else 'hd' if not self.first_run and size==(1280,720) else None
        if shown and kind:self.pending[kind]=(bytes(pixels),size,owner,boundary,context)
        self.held+=1
        return False

    def retry(self,owners):
        """Release only after actual role discovery, never after a deadline."""
        for kind in ('hd','silicon'):
            candidate=self.pending.get(kind)
            if candidate is not None:
                pixels,size,owner,boundary,context=candidate
                if self.eligible(size,owner,owners,boundary):
                    self.released=True;self.pending.clear()
                    return candidate
        return None
