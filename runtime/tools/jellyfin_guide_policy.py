"""Prepare bounded local guide capabilities after checking Jellyfin permission.

Original TvSpigotControlDef names/IDs were recovered from tivoapp; IDA traced
ControlSet 0x2729d44, BoolSet 0x2729c0c and ControlBox 0x27296dc. The native
parser probe verifies enabled controls and that unrelated playback stays off.
"""
import struct,time,os,tempfile

# Revalidate every ten minutes. A failed request cannot keep an old local
# capability grant alive indefinitely; the switcher also enforces this age.
REFRESH_SECONDS=600
MAX_POLICY_AGE=1200

class PermissionDenied(ValueError):pass

def atomic_policy(path,body):
    """Readers reopen a complete file; never expose a partially written set."""
    fd,name=tempfile.mkstemp(prefix='.guide-policy-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(body);stream.flush();os.fsync(stream.fileno())
        os.chmod(name,0o644)
        os.replace(name,path)
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass

# 522 FTrickPlayAllowed (tivoapp control table 0x2d3370c, default off): without
# it TvUiCap logs "Trick Play Functionality is disabled because for service
# restrictions" and FF/REW bonk even when the IP provider reports trick caps.
# 1502 FChannelBannerNormal (control table 0x2d332e4): TvBannerBaseWidget's
# constructor (IDA 0x1565cc8) puts the banner in boat-anchor mode when it is
# off, so the Live TV, mini guide and On Demand title bar reads "TiVo Service
# Unavailable" instead of the programme title.
# 510 FShowcasesAllowed (control table 0x2d3364c): the original local
# NetworkShowcasesContext::Enter (0x19bb044) checks this before reading its MFS
# catalogue. Without it, entering Showcases opens the inactive-service modal
# instead of the original catalogue/empty view. Remote app provisioning and
# provider availability remain separate from this local UI capability.
# 514 FThumbRatingAllowed (original control table 0x2d3368c) gates the
# firmware's own TvBannerBaseWidget::OnThumbs (0x15626d4). Its native remote
# handler (0x155e9e4) already routes THUMBSUP/DOWN with the banner hidden.
# 115 FThumbRatingFeature is its original feature control at 0x2d33698.
# Grant the local rating capability with the other checked local-service
# controls; native +/-1..3 adjustment, feedback and database writes stay original.
CONTROLS={112:'FGridGuideFeature',115:'FThumbRatingFeature',116:'FGuideOptionsFeature',
          510:'FShowcasesAllowed',513:'FGuideAllowed',514:'FThumbRatingAllowed',522:'FTrickPlayAllowed',1502:'FChannelBannerNormal',
          1504:'FHideInactiveServiceWarning'}

# Integer controls stay empty. Adding 4500 (service message level) with this
# encoding made SiHost drop the whole control set on 2026-11-26: every bool,
# including 513 FGuideAllowed, read false and Guide opened the "Please activate
# service" boat anchor. The banner text only uses 4500 in boat-anchor mode,
# which 1502 above keeps off.
S32_CONTROLS={}

RECORDING_CONTROLS={133:'FNowPlayingFeature',134:'FSingleExplicitFeature',
                    507:'FManualRecordingAllowed',515:'FLiveTVRecordingAllowed',516:'FNewRecordingsAllowed',
                    # scheduler "Not allowed to schedule this explicit, refused control: 2504"
                    # 2500-2539: scheduler/recorder "allowed" controls per program
                    # source (DoSpigotCheck 0x1dd6458 reads 2501/2504-2506;
                    # TvProgramSourcePolicy::FAllowedToRecord 0x1ea86e4 reads the
                    # source's control, else cancel reason 38).
                    **{control:'SchedulerControl%d'%control for control in range(2500,2540)}}

def control_set(recording=False):
    ids=sorted({**CONTROLS,**(RECORDING_CONTROLS if recording else {})})
    # All three sections must exist. Native GetS32Value/GetStringValue assume
    # non-null sets once a control set is present, even for an unknown ID.
    return (bytes((0,7,0,0))+struct.pack('>H',len(ids))+
            b''.join(struct.pack('>HH',value,1) for value in ids)+bytes([255])*((len(ids)+7)//8)+
            s32_set()+bytes(4)) # S32Set, then an empty StringSet: version, box version, U16 count

def s32_set():
    # TvSpigotS32Set(Unpacker) 0x2729ac8: version, ControlBox (box version 0:
    # U16 count, U16 id/flag pairs), then one big-endian int per control.
    ids=sorted(S32_CONTROLS)
    return (bytes((0,0))+struct.pack('>H',len(ids))+b''.join(struct.pack('>HH',i,1) for i in ids)+
            b''.join(struct.pack('>i',S32_CONTROLS[i]) for i in ids))

def prepare_policy(source,path):
    policy=source.client.get('Users/'+source.client.user_id).get('Policy',{})
    if policy.get('IsDisabled') or not policy.get('EnableLiveTvAccess'):
        raise PermissionDenied('The selected Jellyfin user cannot access Live TV')
    recording=bool(policy.get('EnableLiveTvManagement')) and os.environ.get('OPENTE3_ENABLE_DVR_UI')=='1'
    if recording:
        # Check the configured user's real DVR service before advertising it.
        try:source.client.get('LiveTv/Timers/Defaults')
        except (OSError,ValueError):recording=False
    try:
        from setup_linux_translation import data_root
        # Native tuner DVR (experimental): the firmware's own recorder records
        # the stream inputs, independent of Jellyfin's DVR (TvVideoUtils::
        # FRecordingDisabled 0x16442fc reads 134 and 516).
        if (data_root()/'native-tuners').is_file():recording=True
    except (ImportError,OSError):pass
    controls=control_set(recording)
    # The legacy wire header counts UTC days. Cover the precise freshness
    # window across midnight; the switcher separately checks file age in seconds.
    expires=int((time.time()+MAX_POLICY_AGE)//86400)+1
    atomic_policy(path,struct.pack('>4I',0x4f544750,1,expires,len(controls))+controls)
    return dict(expires_utc_day=expires,controls=list({**CONTROLS,**(RECORDING_CONTROLS if recording else {})}.values()),native_status='INSECURE')
