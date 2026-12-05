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

    def accept(self,pixels,size,owner,owners,boundary):
        if self.released:return True
        eligible=(owner in owners.silicon and boundary==1 if self.first_run else
                  owner in owners.hd and size==(1280,720))
        if eligible and visible(pixels):
            self.released=True
            return True
        self.held+=1
        return False
