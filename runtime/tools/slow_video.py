"""Decoder choices for two-core machines."""
from host_performance import low_end

RESERVE=1.0
LIVE_CUSHION_MAX=5.0  # about one live HLS segment plus its fetch


def half_rate(trick,interval,number):
    """Show every second picture of 50/60 Hz video.

    Converting and uploading all of them left 30-40 uneven pictures a second
    and starved the menus and sound; 25 or 30 even ones fit.
    """
    return bool(low_end() and not trick and interval and interval<1/31 and number%2)


def audio_lead(speed,trick):
    """Send sound this much earlier, to match SERVER_BUFFER_MS in firmware_sdl."""
    return .12 if low_end() and speed==1 and not trick else 0


def reserve(live,speed,trick):
    """Seconds of live sound and video to hold before playing.

    Playing each packet on arrival turned every late one into a gap.
    """
    return RESERVE if low_end() and live and speed==1 and not trick else 0


def recovery(speed,trick):
    """Seconds to hold normal-speed playback back after it ran out of input.

    Every machine needs this. At the live point a resync otherwise restarts
    with nothing buffered, so each later late packet stalls sound and
    picture again until the viewer pauses to build a buffer by hand. Live TV
    reaches the decoder as ordinary DVR playback of the live buffer, so this
    does not depend on a live hand-off; only input that ran dry is late.
    Channel changes keep their normal start; only a stall adds the delay.
    """
    return RESERVE if speed==1 and not trick else 0
