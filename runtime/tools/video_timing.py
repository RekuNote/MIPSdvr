"""Bounded decoded-PTS cadence and prepared-presentation data, without AV IO."""
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
import math
from statistics import median


@dataclass(frozen=True)
class PreparedPicture:
    width: int
    height: int
    pixels: bytes
    pts90k: int | None


class FrameCadence:
    """Fit cumulative PTS instead of taking the median of quantized deltas.

    Millisecond timestamps alternate 33/34ms at NTSC rates. Their median is
    33ms, which falsely reports 30.303fps. A bounded slope fit uses the full
    timestamp span and averages out quantization without changing AV pacing.
    """
    COMMON=((24000,1001),(24,1),(25,1),(30000,1001),(30,1),(50,1),(60000,1001),(60,1))

    def __init__(self):self.previous=None;self.deltas=deque(maxlen=120)

    def observe(self,stamp,fallback):
        if stamp is None:self.previous=None;return fallback
        try:stamp=float(stamp)
        except (TypeError,ValueError,OverflowError):self.previous=None;return fallback
        if not math.isfinite(stamp):self.previous=None;self.deltas.clear();return fallback
        if self.previous is not None:
            step=stamp-self.previous
            if 0<step<.25:self.deltas.append(step)
            else:self.deltas.clear()
        self.previous=stamp
        count=len(self.deltas)
        if count<12:return fallback
        middle=median(self.deltas)
        if max(self.deltas)-min(self.deltas)>max(.00101,middle*.1)+1e-8:return fallback
        # Fit relative times, avoiding cancellation for large absolute PTS.
        stamp=0.;weighted=0.;centre=count/2
        for index,delta in enumerate(self.deltas,1):
            stamp+=delta;weighted+=(index-centre)*stamp
        variance=(count+1)*count*(count+2)/12
        step=weighted/variance
        if not 0<step<.25:return fallback
        closest=min(self.COMMON,key=lambda rate:abs(step-rate[1]/rate[0])/(rate[1]/rate[0]))
        if count>=48 and abs(step-closest[1]/closest[0])/(closest[1]/closest[0])<.0003:return closest
        rate=Fraction(1/step).limit_denominator(1001)
        return rate.numerator,rate.denominator
