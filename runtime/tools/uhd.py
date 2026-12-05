"""4K Support (Experimental): Settings > MIPSdvr, stored as [display] uhd."""
import time

HD=(1920,1080)
UHD=(3840,2160)
_cache=[0.0,False]


def enabled(config=None):
    if config is None:
        from debian_config import read_settings
        config=read_settings()
    return config.getboolean('display','uhd',fallback=False)


def set_enabled(value):
    from debian_config import read_settings,save_settings
    config=read_settings()
    if not config.has_section('display'):config.add_section('display')
    config.set('display','uhd','true' if value else 'false')
    save_settings(config);_cache[0]=0.0
    return True


def video_limit():
    """Largest decoded picture handed to the presenter (re-read every few seconds)."""
    now=time.monotonic()
    if now-_cache[0]>5:
        try:_cache[1]=enabled()
        except (OSError,ValueError):_cache[1]=False
        _cache[0]=now
    return UHD if _cache[1] else HD
