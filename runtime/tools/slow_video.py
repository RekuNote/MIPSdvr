"""Decoder choices for two-core machines."""
import os

LOW_END=(os.cpu_count() or 1)<=2
RESERVE=1.0


def half_rate(trick,interval,number):
    """Show every second picture of 50/60 Hz video.

    Converting and uploading all of them left 30-40 uneven pictures a second
    and starved the menus and sound; 25 or 30 even ones fit.
    """
    return bool(LOW_END and not trick and interval and interval<1/31 and number%2)


def audio_lead(speed,trick):
    """Send sound this much earlier, to match SERVER_BUFFER_MS in firmware_sdl."""
    return .12 if LOW_END and speed==1 and not trick else 0


def reserve(live,speed,trick):
    """Seconds of live sound and video to hold before playing.

    Playing each packet on arrival turned every late one into a gap.
    """
    return RESERVE if LOW_END and live and speed==1 and not trick else 0
