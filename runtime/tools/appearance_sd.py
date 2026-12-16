"""Session-only Wine Red resources for original SiHost widgets.

The native SD menus, HD Guide and player/banner share these Cylon resources.
Only checked colour contracts and explicitly named PNGs change. All canvas
sizes, coordinates and fonts remain firmware-owned. The original transport
glyph silhouettes receive the user's red outline treatment in place.
The user's smaller replay timebox corners, flush replay surround and removed
miniplayer rim are finite alpha-mask exceptions; video stays rectangular. Theme
selection belongs to the caller.
"""
import io
from pathlib import Path

from parse_brf import parse

ROOT=Path('tvres/cablecardatsc2_TiVo/enUS')
INFO_PURPLE=(48,37,47)       # Rivo fullscreen.css #player-bar-base.
PLAYBACK_PLUM=(92,85,96)    # User's playback reference surround.
PLAYBACK_RED=(236,28,36)
SIGNAL_OSD_BACKGROUND=(46,35,46)  # User's exact #2E232E signal notification.
TIMEBOX_SIZE=(231,38)
TIMEBOX_RADIUS=8
REPLAY_BASE_HEIGHT=36
REPLAY_BASE_RADIUS=8
TIMEBOX_ASSETS=set()
CONTROL_GLYPH_ASSETS=set()

# SiDefaultsDocument::Populate (0x024b2e24) reads the table at 0x02b73be4.
# IDA-traced GetTitleColor reads member148 (contract11); GetForegroundOnFocus
# reads member172 (contract17). Dark Wine selections require light focus text.
COLOURS={
    'silicon/lib/silicon/SiDefaults.brf':{
        10:(0xff166bbf,0xffad7895),11:(0xff40beff,0xffebebeb),17:(0xff000000,0xffebebeb)},
    'atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf':{
        # DrawNotificationTextAtArea0x15d6b6c fills with skin+56 (contract10)
        # and draws native text with skin+60 (contract11). Keep that backing
        # dark; the selected-cell foreground below is a separate contract.
        # DisplayGridCell0x15d0d18 reads skin+72 for the selected row/cell;
        # table0x2a3be40 binds that member to contract14 (native black).
        10:(0xff010101,0xff30252f),14:(0xff000000,0xffebebeb),15:(0xff001326,0xff000000),
        18:(0xff40beff,0xffad7895),19:(0xff40beff,0xffad7895),
        25:(0xff40beff,0xffebebeb),27:(0xff40beff,0xffad7895),
        34:(0xff5c6c7c,0xff9d7e8c),35:(0xff5c6c7c,0xff9d7e8c),
        36:(0xff091d34,0xff30252f),37:(0xff213243,0xff30252f),38:(0xff091d34,0xff30252f)},
    'atlas_video/lib/mwcontrols/TvBannerHdSkinStandard.brf':{
        # The authored Header bitmap owns the purple programme panel. The
        # following Up Next strip keeps the native translucent black backing.
        11:(0xff40beff,0xff9f7b93)},
    # TvReplayHdBaseDocument::Populate 0x160249c: table0x2a3a8c0,
    # contracts39/40 -> members172/176. PaintComponent0x159a650 reads
    # member172 for the native time text; member176 is the green bar colour.
    'atlas_video/lib/mwcontrols/TvReplayHd.brf':{
        39:(0xffd0d0d0,0xffebebeb),40:(0xff008518,0xffec1c24)},
    # Original SD trickplay declares the same green/foreground pair.
    'soma_uicommon/lib/somaalpha/TvTrickplayBar.brf':{
        4:(0xff008518,0xffec1c24),5:(0xffd0d0d0,0xffebebeb)},
    # Original Populate0x23bb124 binds contract7 to document+0x84;
    # Initialize0x238945c passes it to SiComponent::SetBackground0x2489794.
    # Contract8/SetOpaque is already true and remains untouched.
    'soma_uicommon/lib/somaalpha/TvFrameDialog.brf':{7:(0x00000000,0xff000000)},
    'atlas_video/lib/mwcontrols/TvHdGridGuideGutsBase.brf':{25:(0xff40beff,0xffebebeb)},
    'atlas_video/ui/Guide/TvGuideHdTivoGuts.brf':{25:(0xff40beff,0xffebebeb)},
}


# Original production popup documents: nested font/background fields, not UI layout.
# Each pin is (contract, plugin type, payload offset, expected ARGB, Wine ARGB).
MODAL_COLOURS={
    # OsdMsgHd owns WatchLive's native V53 notification, not the separate
    # "channel temporarily unavailable" action dialog. Preserve its font,
    # animation, strings and nine-slice layout; change only these ARGB words.
    'atlas_video/lib/mwcontrols/OsdMsgHd.brf':((3,91,13,0xffebebeb,0xffffffff),(2,34,-4,0xff132435,0xff2e232e)),
    'atlas_uicommon/ui/LocksLimitsHd/TvAtlasLocksLimitsPasswordHd.brf':((113,128,557,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/LocksLimitsHd/TvAtlasLocksLimitsPasswordOverLiveHd.brf':((113,128,557,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/LocksLimitsHd/TvAtlasLocksLimitsResetPinOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/Schedule/TvConflictHdOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/Schedule/TvSchedulerConfirmedHdOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/Schedule/TvSchedulerErrorHdOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/ScheduleIt/TvAtlasScheduleItExtendLiveHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_uicommon/ui/Standby/TvUserInitiatedStandbyHdOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/Guide/TvCategoryOptionsOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(1,34,577,0xff000d1a,0xff000000),(13,91,9,0xff40beff,0xffad7895),),
    'atlas_video/ui/Guide/TvGuideChannelFilter.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/Guide/TvGuideChannelOptionsHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/Guide/TvGuideHdOptionsOverlay.brf':((12,91,11,0xff40beff,0xffebebeb),(1,34,577,0xff000d1a,0xff000000),(13,91,9,0xff40beff,0xffad7895),),
    'atlas_video/ui/Guide/TvProgramFilterOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvNetworkUnavailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvTeletextUnavailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoAllowCloudRecording.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoAlternateAudioHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoAppTemporarilyUnavailableOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoChannelNotSubscribedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoInitiateRecordingScheduledHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoInitiateRecordingUnscheduledHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoRTTCheckFailedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoStopRecordingHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoTunersCurrentlyInUseHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVideoTuningConflictHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVodTemporarilyUnavailableOverlay.brf':((12,91,11,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/VideoController/TvVodTransitionErrorOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvAudioDescriptionConfirmOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoChannelTemporarilyUnavailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoFindingTunerOverlayHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoHdmiNotPermittedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoHostDisconnectedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoHostHandlingMaxStreamsHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoLiveTvStreamConnectionInterruptedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoLostInternetConnection.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoNetworkInterfaceDisconnectedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoNoFreeTunerHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoNoLiveTvStreamHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoResourceUnavailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoRTTCheckVerifyHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoTunerRevokedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchLiveHd/TvVideoTunerTimeOutHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvCopyProtectionChallengeHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,577,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoCantWatchHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoDeleteRecordingHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoDownloadTooSlowHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoDownloadWarningHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoMrsLowBandwidthHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoNoLongerAvailableOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoNoLongerSubscriberOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoPlaybackInterruptedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoRecordingNoAccurateTimeHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoRecordingUnavailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoResourceRevokedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoShowNotAvailableHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchRecordingHd/TvVideoTransferInterruptedHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchUri/TvWatchUriError.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchVod/TvVideoGracefulEndingOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchVod/TvVideoPauseTimeOutOverlay.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchVod/TvVideoVodNoFreeTunerHd.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_video/ui/WatchVod/TvVideoVodUnavailable.brf':((12,91,10,0xff40beff,0xffebebeb),(13,91,9,0xff40beff,0xffad7895),(1,34,578,0xff000d1a,0xff000000),),
    'atlas_uicommon/lib/atlasalpha/TvAtlasPopup.brf':((0,128,-4,0xff000d1a,0xff000000),),
    'atlas_uicommon/lib/atlasalpha/TvAtlasPleaseWait.brf':((6,34,438,0xff000d1a,0xff000000),),
}


def rewrite_colours(original,contracts):
    """Patch fixed ARGB words only, preserving every other serialized byte."""
    rows=parse(original)['records'];by_contract={row['contract_index']:row for row in rows if row['contract_index'] is not None}
    result=bytearray(original)
    for contract,(expected,replacement) in contracts.items():
        row=by_contract.get(contract)
        if not row or row['type_id']!=3 or row['value']!='0x'+format(expected,'08x'):
            raise ValueError('Unrecognized native theme colour contract')
        # Type3 has exactly four big-endian ARGB bytes, following its variable
        # length tag/contract/type header. Never search/replace arbitrary words.
        end=row['offset']+row['size'];start=end-4
        if bytes(result[start:end])!=expected.to_bytes(4,'big'):
            raise ValueError('Unexpected native colour payload')
        result[start:end]=replacement.to_bytes(4,'big')
    return bytes(result)


def rewrite_modal_colours(original,pins):
    """Checked nested ARGB fields only; keep native fonts, strings and actions."""
    rows={r['contract_index']:r for r in parse(original)['records'] if r['contract_index'] is not None}
    result=bytearray(original)
    for contract,type_id,offset,expected,replacement in pins:
        row=rows.get(contract)
        if not row or row['type_id']!=type_id or not isinstance(row['value'],dict):
            raise ValueError('Unrecognized native popup contract')
        value=row['value'];payload=bytes.fromhex(value['payload_hex'])
        if offset<0:offset+=len(payload)
        if offset<0 or payload[offset:offset+4]!=expected.to_bytes(4,'big'):
            raise ValueError('Unrecognized native popup colour')
        start=value['payload_offset']+offset
        result[start:start+4]=replacement.to_bytes(4,'big')
    return bytes(result)


def modal_frame_texture(original,size,edges,colour_key=False):
    """Flat two-pixel plum border on the original opaque black silhouette."""
    from PIL import Image,ImageFilter
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=size:raise ValueError('Unrecognized native popup frame')
        image=source.convert('RGBA')
    if colour_key:
        # This legacy SD family uses an explicit magenta transparency key.
        # Keep the same cutout as PNG alpha rather than repainting it black.
        image.putdata([(r,g,b,0 if (r,g,b)==(255,0,255) else a) for r,g,b,a in image.getdata()])
    width,height=size;alpha=image.getchannel('A')
    # Extend adjoining tiles before erosion so their joins never acquire a
    # vertical/horizontal seam. Only the original outside edges are exposed.
    pad=Image.new('L',(width+2,height+2));pad.paste(alpha,(1,1))
    pad.paste(alpha.crop((0,0,width,1)),(1,0));pad.paste(alpha.crop((0,height-1,width,height)),(1,height+1))
    pad.paste(alpha.crop((0,0,1,height)),(0,1));pad.paste(alpha.crop((width-1,0,width,height)),(width+1,1))
    for x,y,sx,sy in ((0,0,0,0),(width+1,0,width-1,0),(0,height+1,0,height-1),(width+1,height+1,width-1,height-1)):
        pad.putpixel((x,y),alpha.getpixel((sx,sy)))
    if 'top' in edges:pad.paste(0,(0,0,width+2,1))
    if 'bottom' in edges:pad.paste(0,(0,height+1,width+2,height+2))
    if 'left' in edges:pad.paste(0,(0,0,1,height+2))
    if 'right' in edges:pad.paste(0,(width+1,0,width+2,height+2))
    inner=pad.filter(ImageFilter.MinFilter(5)).crop((1,1,width+1,height+1));pixels=[]
    for coverage,inside in zip(alpha.getdata(),inner.getdata()):
        edge=max(0,coverage-inside)/coverage if coverage else 0
        pixels.append((*(round(v*edge) for v in (173,120,149)),coverage))
    image.putdata(pixels);out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def recolour_blue(original,branding=()):
    """Pointwise blue-only mapping; tiled backgrounds cannot acquire seams.

    Grey frames, black shadows, white text, cutouts and neutral TiVo silhouettes
    retain their pixels. The narrow full-colour branding region protects bright
    blue logo lettering, while its blue background is still themed. This does
    not operate on decoded video/artwork.
    """
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or not 0<source.width<=4096 or not 0<source.height<=2160:
            raise ValueError('Unexpected native theme texture')
        image=source.convert('RGBA')
    width,height=image.size;pixels=[]
    for index,(red,green,blue,alpha) in enumerate(image.getdata()):
        x,y=index%width,index//width
        protected=(green>=70 and blue>=90 and
                   any(left<=x<right and top<=y<bottom for left,top,right,bottom in branding))
        if protected or not (blue>red+4 and blue>=green):
            pixels.append((red,green,blue,alpha));continue
        # Preserve the original luminance detail and cross-tile continuity;
        # this is not four independently generated radial gradients.
        luminance=(red*299+green*587+blue*114)/1000
        amount=max(0,min(1,(luminance-12)/223))
        # Near-black dithering/shadows must not jump up to the full panel
        # colour simply because one original blue component exceeds four.
        darkness=min(1,luminance/12)
        rgb=tuple(round((a+(b-a)*amount)*darkness) for a,b in zip((23,10,16),(173,120,149)))
        pixels.append((*rgb,alpha))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1)
    return output.getvalue()


def white_new_badge(original):
    """The original NEW uses dark letters on pale fill, unlike the HD badge."""
    from collections import Counter
    from PIL import Image,ImageFilter
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size not in ((37,30),(40,30)):raise ValueError('Unrecognized native NEW badge')
        image=source.convert('RGBA')
    pixels=list(image.getdata());alpha=image.getchannel('A');inner=alpha.filter(ImageFilter.MinFilter(3))
    opaque=[p for p in pixels if p[3]>=220]
    if not opaque:raise ValueError('Missing native NEW lettering')
    light=Counter(p[:3] for p in opaque).most_common(1)[0][0]
    luminance=lambda p:(299*p[0]+587*p[1]+114*p[2])/1000
    high=luminance(light);low=min(map(luminance,opaque));result=[]
    if high-low<80:raise ValueError('Unrecognized native NEW contrast')
    for i,(r,g,b,a) in enumerate(pixels):
        if a<128:result.append((r,g,b,a));continue
        value=round(235*max(0,min(1,(high-luminance((r,g,b)))/(high-low))))
        if inner.getpixel((i%image.width,i//image.width))<max(0,a-40):value=235
        result.append((value,value,value,a))
    image.putdata(result);out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def white_menu_glyph(original):
    """Retain authored arrows/ticks and antialiasing, using white foreground."""
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or not 0<source.width<=80 or not 0<source.height<=64:
            raise ValueError('Unrecognized native menu glyph')
        image=source.convert('RGBA')
    # One original checked-row sprite includes its meaningful green Thumbs
    # indicator beside the tick. Keep that colour while whitening the tick.
    image.putdata([(r,g,b,a) if g>r+10 and g>b+10 or r>g+20 and r>b+20
                   else (255,255,255,a) for r,g,b,a in image.getdata()])
    out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def signal_osd_texture(original,size):
    """Native signal-notification frame, exact plum fill and original alpha."""
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=size:raise ValueError('Unrecognized signal notification frame')
        image=source.convert('RGBA')
    image.putdata([(*SIGNAL_OSD_BACKGROUND,a) for r,g,b,a in image.getdata()])
    out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def sd_background_texture(original):
    """Theme the original 720x480 Settings bitmap, retaining its TiVo shape.

    Its panel is baked into this one native resource. Keep the authored
    bounds (left87, top124, bottom436), replacing the broad silver bevel
    with a one-pixel plum outline and the blue checker with a Wine gradient.
    Native text, controls, screen geometry and alpha are separate/unchanged.
    """
    import math
    from PIL import Image
    from appearance_resources import CENTRE,EDGE,BORDER
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=(720,480):raise ValueError('Unrecognized native SD background')
        image=source.convert('RGBA')
    pixels=[]
    for index,(r,g,b,a) in enumerate(image.getdata()):
        x,y=index%720,index//720
        logo=(78<=x<144 and 35<=y<129 and
              (not (b>r+4 and b>=g) or g>=70 and b>=90))
        if logo:
            light=(r*299+g*587+b*114)/1000
            colour=tuple(min(255,round(light*factor)) for factor in (1.04,.99,.94))
        else:
            amount=max(0,min(1,(math.hypot(x-359.5,y-239.5)/math.hypot(360,240)-.30)/.40))
            background=tuple(round(v+(w-v)*amount) for v,w in zip(CENTRE,EDGE))
            # Signed distance to the original panel's open-right rounded box.
            if x<93 and y<130:distance=math.hypot(x-93,y-130)-6
            elif x<93 and y>430:distance=math.hypot(x-93,y-430)-6
            else:distance=max(87-x,124-y,y-436)
            inside=distance<0
            base=tuple(round(c*(.28 if inside else 1)) for c in background)
            strength=max(max(0,1-abs(distance)),.12*math.exp(-distance*distance/18))
            colour=tuple(round(v+(w-v)*strength) for v,w in zip(base,BORDER))
        pixels.append((*colour,a))
    image.putdata(pixels);out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def hd_menu_background_texture(original,tile):
    """Theme the four original SiHost background tiles in shared coordinates.

    These native 320x720 resources bake the grey checker and panel bevel into
    the image. A blue-only tint leaves both behind. Keep their original
    panel/logo placement and alpha, with a smooth Wine background instead.
    """
    from PIL import Image
    from appearance_resources import CENTRE,EDGE,BORDER
    if tile not in (1,2,3,4):raise ValueError('Unknown native menu background tile')
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=(320,720):raise ValueError('Unrecognized native menu background')
        image=source.convert('RGBA')
    import math
    original_pixels=list(image.getdata());pixels=[]
    for index,(r,g,b,a) in enumerate(original_pixels):
        local_x,y=index%320,index//320;x=(tile-1)*320+local_x
        amount=max(0,min(1,(math.hypot(x-639.5,y-359.5)/math.hypot(640,360)-.30)/.40))
        background=tuple(round(v+(w-v)*amount) for v,w in zip(CENTRE,EDGE))
        # Native panel strokes occupy rows178..180 and644..646.
        if x<136 and y<187:distance=math.hypot(x-136,y-187)-8
        elif x<136 and y>637:distance=math.hypot(x-136,y-637)-8
        else:distance=max(128-x,179-y,y-645)
        base=tuple(round(c*(.28 if distance<0 else 1)) for c in background)
        strength=max(max(0,1-abs(distance)),.12*math.exp(-distance*distance/18))
        colour=tuple(round(v+(w-v)*strength) for v,w in zip(base,BORDER))
        if tile==1 and 150<=x<230 and 100<=y<179:
            # The original TiVo silhouette is baked into tile1. Recover its
            # local coverage above its blue backdrop, retaining the authored
            # antialiasing/shading rather than painting a replacement logo.
            back=(original_pixels[y*320+149][0]+original_pixels[y*320+230][0])/2
            coverage=max(0,min(1,(r-back-3)/(145-back-3)))
            colour=tuple(round(v+(w-v)*coverage) for v,w in zip(colour,(154,148,150)))
        pixels.append((*colour,a))
    image.putdata(pixels);out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def guide_header_texture(original):
    """Continue the HD screen's full-canvas gradient behind Guide details.

    Remove only the measured black video rim, retaining square corners.
    Preserve neutral glyphs and geometry. Sampling
    the upper part of the full 16:9 gradient avoids a separate radial hotspot
    squeezed into the much shorter Guide header.
    """
    import math
    from PIL import Image
    from appearance_resources import CENTRE,EDGE,BORDER,MINIPLAYER_STROKE,miniplayer_line_strength,miniplayer_outline_distance
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=(1280,270):
            raise ValueError('Unrecognized native Guide header')
        image=source.convert('RGBA')
    width,height=image.size;full_height=width*9/16
    radius=math.hypot(width/2,full_height/2);pixels=[]
    for index,(r,g,b,a) in enumerate(image.getdata()):
        x,y=index%width,index//width
        position=math.hypot(x-(width-1)/2,y-(full_height-1)/2)/radius
        amount=max(0,min(1,(position-.30)/.40))
        background=tuple(round(v+(w-v)*amount) for v,w in zip(CENTRE,EDGE))
        colour=(r,g,b)
        if a and r<80 and b>r+4 and b>=g:
            colour=background if max(r,g,b)<=100 else BORDER
        # The original Guide video/footer cutout is (912,0)-(1280,207).
        # Replace its baked bright bevel outside that cutout with the same
        # warm, soft frame glow as HD menus; remove only the black rim below.
        if a and ((886<=x<910 and y<210) or (x>=886 and 210<=y<236)):
            # A fine outer line, twelve pixels clear of the video/footer.
            # Erase the old inner silver bevel instead of recolouring it.
            distance=miniplayer_outline_distance(x,y,898,221)
            gap=910-x if x<910 and y<210 else y-210 if x>=910 else math.hypot(x-910,y-210)
            shadow=.13*math.exp(-max(0,gap)/4)
            base=tuple(round(c*(1-shadow)) for c in background)
            strength=miniplayer_line_strength(distance)
            colour=tuple(round(v+(w-v)*strength) for v,w in zip(base,MINIPLAYER_STROKE))
        # The original video is x912..1279/y0..206. Its black border is
        # x910..911 and y207..208. Existing video presentation follows this
        # enlarged transparent aperture, so the picture fills the rim too.
        if (910<=x<1280 and 0<=y<209 and
            not (912<=x<1280 and y<207) and (r,g,b,a)==(0,0,0,255)):
            colour=(0,0,0);a=0
        pixels.append((*colour,a))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def guide_video_footer_texture(original):
    """Retain native footer content while removing its black top separator."""
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=(368,36):
            raise ValueError('Unrecognized native Guide video footer')
    result=Image.open(io.BytesIO(playback_texture(original,'info'))).convert('RGBA')
    # The first row is a neutral black separator, with no text or glyphs.
    # Clear it so it cannot reintroduce a dark rim over the enlarged video.
    for x in range(result.width):
        r,g,b,a=result.getpixel((x,0))
        if (r,g,b)!=(2,2,2):raise ValueError('Unrecognized native Guide footer rim')
        result.putpixel((x,0),(0,0,0,0))
    output=io.BytesIO();result.save(output,'PNG', compress_level=1);return output.getvalue()


def playback_texture(original,role,cap_side=None):
    """Finite original replay/banner palette; exact size/alpha, no text redraw.

    The replay surround and inset black track are already separate authored
    pixel regions. Timebox edges follow the existing native alpha silhouette.
    """
    from PIL import Image
    if role not in ('info','warm_glyph','hd_badge','guide_line','guide_black','replay_base','timebox','play_red','info_selection'):
        raise ValueError('Unknown native playback texture role')
    if cap_side not in (None,'left','right'):raise ValueError('Unknown native timebox cap')
    if role=='hd_badge':
        from appearance_icons import white_badge
        return white_badge(original)
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or not 0<source.width<=4096 or not 0<source.height<=2160:
            raise ValueError('Unexpected native playback texture')
        image=source.convert('RGBA')
    alpha=image.getchannel('A');width,height=image.size;pixels=[]
    for index,(r,g,b,a) in enumerate(image.getdata()):
        x,y=index%width,index//width
        colour=(r,g,b)
        if role=='info':
            # Header's native bright neutral logo is not part of its blue
            # background. Preserve it for the separate branding adapter.
            if r<80 and b>r+12 and b>=g:colour=INFO_PURPLE
        elif role=='warm_glyph':
            if b>r+12 and b>=g:colour=(235,235,235)
        elif role=='guide_black':colour=(0,0,0)
        elif role=='guide_line':
            if b>r+12 and b>=g:colour=(159,123,147)
        elif role=='replay_base':
            # Source ReplayBase: RGB14 is surround; inset track is RGB0.
            if max(r,g,b)>0:colour=PLAYBACK_PLUM
        elif role=='timebox':
            # Preserve the original bottom corner cutout. The constant native
            # middle strip has no side edge; corners carry its outer edge.
            outer=(cap_side=='left' and (x==0 or alpha.getpixel((x-1,y))<max(0,a-40)) or
                   cap_side=='right' and (x==width-1 or alpha.getpixel((x+1,y))<max(0,a-40)))
            edge=(y>=height-2 or outer)
            colour=(173,120,149) if edge else (0,0,0)
        elif role=='info_selection':
            # This is one complete Info-menu selection sprite, not adjoining
            # left/middle/right caps. Paint both authored outer edges.
            edge=x<2 or x>=width-2 or y<2 or y>=height-2
            colour=PLAYBACK_RED if edge else (103,13,14)
        elif role=='play_red':
            if max(r,g,b)-min(r,g,b)>14:
                # Original glyph/track shading stays; recording/download/speed
                # glyph geometry remains that selected by the native player.
                amount=min(1,max(r,g,b)/180)
                colour=tuple(round(value*amount) for value in PLAYBACK_RED)
            elif r==g==b and r<=16:
                colour=(0,0,0)  # Native transport timebox's RGB14 backing.
        pixels.append((*colour,a))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def timebox_geometry(original,cap_side=None):
    """User-requested smaller bottom corners for the native replay timebox.

    One 720p mask owns every state and its cap/tiling sprites. Only this finite
    family changes alpha; source state glyphs, canvas sizes and locations stay.
    """
    from PIL import Image,ImageDraw
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG':raise ValueError('Unexpected native timebox format')
        image=source.convert('RGBA')
    expected={'left':(27,38),'right':(27,38),'middle':(1,38),None:TIMEBOX_SIZE}
    if cap_side not in expected or image.size!=expected[cap_side]:
        raise ValueError('Unrecognized native timebox canvas')
    width,height=TIMEBOX_SIZE;radius=TIMEBOX_RADIUS;scale=4
    masks=[]
    for inset in (0,1):
        mask=Image.new('L',(width*scale,height*scale))
        # Top edge joins the replay bar; only bottom corners are rounded.
        ImageDraw.Draw(mask).rounded_rectangle(
            (inset*scale,-radius*scale,(width-inset)*scale-1,(height-inset)*scale-1),
            radius=(radius-inset)*scale,fill=255)
        masks.append(mask.resize(TIMEBOX_SIZE,Image.Resampling.LANCZOS))
    if cap_side=='left':box=(0,0,27,height)
    elif cap_side=='right':box=(width-27,0,width,height)
    elif cap_side=='middle':box=(27,0,28,height)
    else:box=(0,0,width,height)
    outer,inner=(mask.crop(box) for mask in masks)
    pixels=[]
    for (r,g,b,a),coverage,inside in zip(image.getdata(),outer.getdata(),inner.getdata()):
        border=max(0,coverage-inside)/coverage if coverage else 0
        colour=tuple(round(value*border) for value in (173,120,149))
        # Background is the native near-black RGB14. Preserve every original
        # state glyph's coloured/white pixels at their existing coordinates.
        if cap_side is None and a and (max(r,g,b)>20 or max(r,g,b)-min(r,g,b)>14):
            colour=(r,g,b)
        pixels.append((*colour,coverage))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def outline_transport_glyph(original):
    """Hollow the original red transport glyph, retaining its exact silhouette.

    A two-pixel inner erosion leaves the native antialiased outer edge in its
    original position; narrow 3D controls use a one-pixel inner stroke. White
    speed/state lettering, background and alpha are
    untouched. This is only used for the finite full-state replay sprites;
    the progress-fill texture remains solid.
    """
    from PIL import Image,ImageFilter
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=TIMEBOX_SIZE:
            raise ValueError('Unrecognized native transport glyph canvas')
        image=source.convert('RGBA')
    mask=Image.new('L',image.size)
    mask.putdata([255 if a and r>g+14 and r>b+14 else 0
                  for r,g,b,a in image.getdata()])
    interior=mask.filter(ImageFilter.MinFilter(5))
    if not interior.getbbox():interior=mask.filter(ImageFilter.MinFilter(3))
    image.putdata([(0,0,0,a) if inside else (r,g,b,a)
                   for (r,g,b,a),inside in zip(image.getdata(),interior.getdata())])
    output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def replay_base_geometry(original):
    """Reference-sized corners, flush with the native timebox at y36.

    TvReplayHd contract31 positions the unchanged timebox at36; ReplayBase's
    authored mask extends39 pixels. Change only the outer caps to an 8px
    rounded rectangle with36 visible rows and three transparent canvas rows.
    The authored inset track and all text/control coordinates stay untouched.
    """
    from PIL import Image,ImageDraw
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size not in ((1166,39),(578,39)):
            raise ValueError('Unrecognized native replay surround canvas')
        image=source.convert('RGBA')
    original_alpha=image.getchannel('A')
    scale=8;width=image.width;height=REPLAY_BASE_HEIGHT
    silhouette=Image.new('L',(width*scale,height*scale))
    ImageDraw.Draw(silhouette).rounded_rectangle(
        (0,0,width*scale-1,height*scale-1),radius=REPLAY_BASE_RADIUS*scale,fill=255)
    alpha=Image.new('L',image.size)
    alpha.paste(silhouette.resize((width,height),Image.Resampling.LANCZOS),(0,0))
    # The native black inset has its own alpha shading. Keep that entire
    # authored interior exactly; neither the track nor its edges are scaled.
    alpha.paste(original_alpha.crop((39,0,width-39,height)),(39,0))
    # 3D's original fully transparent caps contain black RGB. Newly exposed
    # surround pixels need the existing surround colour, not black wedges.
    for x in (*range(39),*range(width-39,width)):
        for y in range(height):
            r,g,b,a=image.getpixel((x,y))
            if r==g==b==0 and alpha.getpixel((x,y))>a:image.putpixel((x,y),(*PLAYBACK_PLUM,a))
    image.putalpha(alpha)
    output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


# These are resource-declared decorative texture paths, not directory-wide
# colour changes. Fonts, programme art, status/remote icons and logos are absent.
ASSETS={
    'silicon/img/Sd/domestic/standard_background_480p.png':('sd_background',((85,70,138,100),)),
    **{f'silicon/img/Hd/domestic/standard_background_720p_{n}.png':
       ('hd_menu_background',()) for n in range(1,5)},
    'atlas_video/img/bannerControlHd/domestic/Header.png':('info',()),
    # Original Please Wait bitmap backdrops; text, clock and alpha remain
    # authored pixels. These session resources are selected only for Wine.
    'atlas_uicommon/img/Hd/domestic/PleaseWait.png':('blue',()),
    'atlas_uicommon/img/Hd/domestic/loading_indicator_background.png':('blue',()),
    'atlas_video/img/Interstitial_PleaseWait_02.png':('blue',()),
    'soma_uicommon/img/Sd/domestic/PleaseWait.png':('blue',()),
    'sw_hostlib/images/domestic/enUS/PleaseWait.png':('blue',()),
    'sw_hostlib/images/domestic/enUS/PleaseWaitTransparent.png':('blue',()),
    'sw_myworld/img/pleasewait_v2026_c.png':('blue',()),
}

MODAL_TEXTURES={}
SIGNAL_OSD_TEXTURES={
    'atlas_uicommon/img/Hd/domestic/osd_hd_part_'+name+'.png':size
    for name,size in (
        ('corner_top_left',(25,32)),('corner_top_right',(25,32)),
        ('corner_bottom_left',(25,30)),('corner_bottom_right',(25,30)),
        ('edge_top',(2,32)),('edge_bottom',(2,30)),
        ('edge_left',(25,2)),('edge_right',(25,2)))
}
for name in SIGNAL_OSD_TEXTURES:ASSETS[name]=('signal_osd',())
for stem,edges in (
    ('Side_Top',('top',)),('Side_Bottom',('bottom',)),('Side_Left',('left',)),('Side_Right',('right',)),
    ('Corner_Top_Left',('top','left')),('Corner_Top_Right',('top','right')),
    ('Corner_Bottom_Left',('bottom','left')),('Corner_Bottom_Right',('bottom','right'))):
    name='atlas_uicommon/img/Hd/domestic/Overlay_OverVideo_'+stem+'.png'
    MODAL_TEXTURES[name]=((40,40),edges);ASSETS[name]=('popup_frame',())
for stem,size,edges in (
    ('TopSlice',(1,11),('top',)),('BtmSlice',(1,11),('bottom',)),
    ('LeftSlice',(11,1),('left',)),('RightSlice',(11,1),('right',)),
    ('UpLftCorner',(11,11),('top','left')),('UpRtCorner',(11,11),('top','right')),
    ('BtmLftCorner',(11,11),('bottom','left')),('BtmRtCorner',(11,11),('bottom','right'))):
    name='atlas_uicommon/img/Sd/domestic/Panel_'+stem+'.png'
    MODAL_TEXTURES[name]=(size,edges);ASSETS[name]=('popup_frame',())
for stem,size,edges in (
    ('TopLft',(90,132),('top','left')),('TopRgt',(80,132),('top','right')),
    ('BotLft',(90,54),('bottom','left')),('BotRgt',(80,54),('bottom','right')),
    ('TopRpt',(1,132),('top',)),('BotRpt',(1,54),('bottom',)),
    ('LftRpt',(90,1),('left',)),('RgtRpt',(80,1),('right',))):
    name='soma_uicommon/img/common/domestic/dlg'+stem+'_standalone2.png'
    MODAL_TEXTURES[name]=(size,edges,True);ASSETS[name]=('popup_frame',())

# Original Guide state glyphs: recolour the blue pixels, retaining their shape,
# alpha, white lettering and meaningful red recording pixels.
for name in ('SeasonPass_icon','seasonpass_wishlist_icon','SingleExplicitRecord_icon_sm',
             'RecordingReminder_icon_sm','catchup_icon','catchup_icon_unavailable',
             'ContinuationArrow_Left_icon','ContinuationArrow_Right_icon'):
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('warm_glyph',())
for name in ('hd_sm_icon','3D_sm_icon'):
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('hd_badge',())
ASSETS['atlas_video/img/GuideHd/domestic/new_sm_icon.png']=('new_badge',())
ASSETS['atlas_video/img/bannerControlHd/domestic/new_icon.png']=('new_badge',())
for name in ('guidegridicon_adt_v2327_c','guidegridicon_dd_v2127_c','guidegridicon_divider_v2027_c'):
    ASSETS['atlas_video/img/'+name+'.png']=('warm_glyph',())
ASSETS['atlas_uicommon/img/Sd/domestic/SingleExplicitRecord_icon_sm.png']=('warm_glyph',())
for name in ('Arrow_Left','Arrow_Right','Arrow_Left_Control','Arrow_Right_Control','Checkmark_icon_sm'):
    ASSETS['atlas_uicommon/img/Hd/domestic/'+name+'.png']=('white_menu_glyph',())
for name in ('ArrowDown-256.9','ArrowLeft-256.9','ArrowRight-256.9','ArrowUp-256.9','SelectIcon_SiList_c'):
    ASSETS['silicon/img/Sd/domestic/'+name+'.png']=('white_menu_glyph',())
for name in ('CheckMarkNoThumb','CheckMarkWThumbs'):
    ASSETS['atlas_uicommon/img/Sd/domestic/'+name+'.png']=('white_menu_glyph',())

for name in ('Left_Cap_s','Middle_s','Right_Cap_s','highlight_blackyellow_leftCap',
             'highlight_blackyellow_middle','highlight_blackyellow_rightCap'):
    ASSETS['silicon/img/Sd/domestic/'+name+'.png']=('selected',())
for name in ('blkleft_v6_240_c','blkcolorscheme_v6_240_c','blkright_v6_240_c'):
    ASSETS['silicon/img/Sd/domestic/'+name+'.png']=('ghost',())
for name in ('Highlight_Text_Left','Highlight_Text_Center','Highlight_Text_Right',
             'Highlight_Double_High_Left','Highlight_Double_High_Middle','Highlight_Double_High_Right'):
    ASSETS['atlas_uicommon/img/Hd/domestic/'+name+'.png']=('selected',())
for name in ('Ghost_Highlight_Text_Left','Ghost_Highlight_Text_Center','Ghost_Highlight_Text_Right'):
    ASSETS['atlas_uicommon/img/Hd/domestic/'+name+'.png']=('ghost',())
for name in ('hotdog_double_leftCap','hotdog_double_middle','hotdog_double_rightCap'):
    ASSETS['soma_uicommon/img/common/domestic/'+name+'.png']=('selected',())
for name in ('selected-pill-left','selected-pill-mid','selected-pill-right',
             'guide_live_highlight_left','guide_live_highlight_center_tile','guide_live_highlight_right'):
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('selected',())
for name in ('guide_live_part_highlight_secondary_split','guide_live_part_highlight_secondary_center_tile',
             'guide_live_part_highlight_secondary_right','guide_live_part_highlight_secondary_unavailable_split',
             'guide_live_part_highlight_secondary_unavailable_center_tile','guide_live_part_highlight_secondary_unavailable_right'):
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('ghost',())
for name in ('GridGuide_Header','GridGuide_Footer','GridGuide_VideoWindow_Footer','Grid_Available','Grid_Past'):
    # Original mini-guide and full Guide share these native skin textures.
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('info',())
ASSETS['atlas_video/img/GuideHd/domestic/GridGuide_Header.png']=('guide_header',())
ASSETS['atlas_video/img/GuideHd/domestic/GridGuide_VideoWindow_Footer.png']=('guide_video_footer',())
ASSETS['atlas_video/img/GuideHd/domestic/GridGuide_Footer.png']=('guide_black',())
for name in ('Grid_Unavailable','TimeBar'):
    ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png']=('blue',())
ASSETS['atlas_video/img/GuideHd/domestic/guide_live_horizontal_lines_tile.png']=('guide_line',())
ASSETS['atlas_video/img/bannerControlHd/domestic/Highlight_Selectable_Vertical.png']=('info_selection',())
for name in ('Selectable_Vertical','Vertical_Spacer'):
    ASSETS['atlas_video/img/bannerControlHd/domestic/'+name+'.png']=('info',())
for name in ('streaming_icon_sm','subtitles_icon','subtitles_unavailable_icon',
             'audio_track_icon','audio_track_unavailable_icon','audio_descriptions_icon',
             'audio_descriptions_unavailable_icon','dolby_available_icon','dolby_unavailable_icon'):
    ASSETS['atlas_video/img/bannerControlHd/domestic/'+name+'.png']=('warm_glyph',())
for name in ('hd_icon','hdtv_show_icon','uhd_icon','uhdtv_show_icon'):
    ASSETS['atlas_video/img/bannerControlHd/domestic/'+name+'.png']=('hd_badge',())
ASSETS['atlas_video/img/guidegridicon_hd_v2127_c.png']=('hd_badge',())
ASSETS['atlas_uicommon/img/vod_program_hd_icon_36x23.png']=('hd_badge',())
for directory in ('replayControlHd','replayControl3d'):
    prefix='atlas_video/img/'+directory+'/domestic/'
    ASSETS[prefix+'ReplayBase.png']=('replay_base',())
    ASSETS[prefix+'TrickPlay_Fill.png']=('play_red',())
    for name in ('trickplay_bottom_left','trickplay_bottom_middle','trickplay_bottom_right'):
        ASSETS[prefix+name+'.png']=('timebox',())
        TIMEBOX_ASSETS.add(prefix+name+'.png')
    for action in ('Play','Pause','PlaySlow','Fwd1','Fwd2','Fwd3','Rev1','Rev2','Rev3'):
        for suffix in ('','_Record','_Download'):
            ASSETS[prefix+action+suffix+'.png']=('play_red',())
            TIMEBOX_ASSETS.add(prefix+action+suffix+'.png')
            CONTROL_GLYPH_ASSETS.add(prefix+action+suffix+'.png')
    for action in ('SingleSpeed_FastForward','SingleSpeed_Rewind','XSecond_Scan'):
        ASSETS[prefix+action+'.png']=('play_red',())
        TIMEBOX_ASSETS.add(prefix+action+'.png')
        CONTROL_GLYPH_ASSETS.add(prefix+action+'.png')


def prepare(session,firmware,overlays=()):
    """Return session bindings, composing any existing overlay at each path."""
    from appearance_resources import transform_image
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays};binds=[]
    output=session/'appearance-sd-wine';output.mkdir(exist_ok=True)
    for name,contracts in COLOURS.items():
        relative=ROOT/name;guest='/'+relative.as_posix();source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        try:rewritten=rewrite_colours(source.read_bytes(),contracts)
        except ValueError:
            print('OPENTE3_APPEARANCE_SD_SKIPPED '+Path(name).name,flush=True);continue
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    for name,pins in MODAL_COLOURS.items():
        relative=ROOT/name;guest='/'+relative.as_posix();source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        try:rewritten=rewrite_modal_colours(source.read_bytes(),pins)
        except ValueError:
            print('OPENTE3_APPEARANCE_SD_SKIPPED '+Path(name).name,flush=True);continue
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    for name,(role,branding) in ASSETS.items():
        relative=ROOT/name;guest='/'+relative.as_posix();source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        original=source.read_bytes()
        if role=='blue':rewritten=recolour_blue(original,branding)
        elif role=='sd_background':rewritten=sd_background_texture(original)
        elif role=='hd_menu_background':rewritten=hd_menu_background_texture(original,int(Path(name).stem[-1]))
        elif role=='popup_frame':rewritten=modal_frame_texture(original,*MODAL_TEXTURES[name])
        elif role=='new_badge':rewritten=white_new_badge(original)
        elif role=='white_menu_glyph':rewritten=white_menu_glyph(original)
        elif role=='signal_osd':rewritten=signal_osd_texture(original,SIGNAL_OSD_TEXTURES[name])
        elif role=='guide_header':rewritten=guide_header_texture(original)
        elif role=='guide_video_footer':rewritten=guide_video_footer_texture(original)
        elif role in ('info','warm_glyph','hd_badge','guide_line','guide_black','replay_base','timebox','play_red','info_selection'):
            side='left' if name.endswith('trickplay_bottom_left.png') else 'right' if name.endswith('trickplay_bottom_right.png') else None
            rewritten=playback_texture(original,role,side)
            if role=='replay_base':rewritten=replay_base_geometry(rewritten)
            if name in TIMEBOX_ASSETS:
                # Geometry starts from original native masks/glyphs; the
                # earlier colour-only timebox role must not bake an old edge
                # into the copied original transport-state glyphs.
                geometry_side=side if side else 'middle' if name.endswith('trickplay_bottom_middle.png') else None
                base=playback_texture(original,'play_red') if role=='play_red' else original
                if name in CONTROL_GLYPH_ASSETS:base=outline_transport_glyph(base)
                rewritten=timebox_geometry(base,geometry_side)
        else:
            # Native separate cap pieces need their outer vertical stroke;
            # the tiled centre must never acquire a vertical seam.
            stem=Path(name).stem.lower()
            side='left' if stem.endswith(('left','leftcap')) or stem.startswith('blkleft_') else 'right' if stem.endswith(('right','rightcap')) or stem.startswith('blkright_') else None
            rewritten=transform_image(original,role,side if role in ('selected','ghost') else None)
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    return binds
