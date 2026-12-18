# OpenTiVo Web

The development version serves a built-in, responsive companion at
`http://DVR-IP:11440/`. It runs on the existing companion service, without a
separate web server, cloud account or JavaScript CDN.

On the DVR, open **Settings → OpenTiVo → Connect Desktop or OpenTiVo Web**, then
choose **Set up OpenTiVo Web**. Enter its four-digit PIN in the browser. The
screen also shows the local web address. Codes expire after five minutes and
five incorrect attempts cancel the code. Existing six-digit Desktop pairing
continues to work independently.

The portal includes Now Playing, Guide, My Shows, season and episode lists,
On Demand search, Watch on DVR, browser playback and downloads, the on-screen
remote and live DVR display, torrent search/releases/progress/finished files,
Android app management, YouTube Hide/Show, APK drop/upload/review/install,
messages, signed update upload and Local Channels .TVLIST import/export.

Pairing uses a 30-day HttpOnly, SameSite=Strict cookie. The DVR stores its hash;
browser JavaScript receives a CSRF value, not the device credential. State
changes require that value and an allowed same-origin request. Native pairing
controls remain loopback-only and reject browser Origin headers. Static files
are an allowlist; page content uses DOM text rather than provider-supplied HTML.

PC folder sharing, Windows startup/tray integration and Discord's local IPC
remain features of the Desktop application: browsers cannot run its persistent
PC media server or contact Discord's named pipes. The web portal lists existing
shared PCs; those PCs continue serving their own folders through Desktop.

New web sessions do not launch a setup screen automatically. Pairing is opened
by a person using the DVR. Settings and private session files are outside the
application/static source tree and must not be included in factory images.

## Discord artwork and timing

Live TV reports the viewing session's elapsed time. Recordings, VOD and completed
torrents use the current playback position. Paused playback removes Discord's
animated timestamp and shows a static position, because Discord cannot pause an
elapsed-time timestamp. Actual seeks resynchronize the timer.

Channel artwork uses the public registry at
`https://reximemo.net/channellogos/manifest.json`. Only exact, case-sensitive
XMLTV/tvg-id identifiers match. Region/quality suffixes are preserved. Conflicts,
unidentified channels and unavailable crosswalks produce no channel logo; names
and channel numbers are never used as substitutes. On the local engine, the
crosswalk follows the exact Jellyfin item ID to its external tuner ID and cached
XMLTV identifier through read-only metadata. External servers can supply an
explicit identifier; otherwise their logo is omitted.

Provider artwork is limited to public TMDb/TVDb image hosts. No private server
image URL, stream URL, API key, account ID or local path is sent to Discord. When
available, programme art is the large image and the matched channel logo is the
small image. A channel logo is never assigned to the large image. Live guide
items without artwork use the local Jellyfin metadata provider first, with
exact titles and independent synopsis evidence to reject ambiguous remakes.
Successful lookups are cached for six hours; misses retry after five minutes.

## Verification

`runtime/test/test_opentivo_web.py` tests real HTTP pairing, Origin/Host checks,
cookie authentication, CSRF, expiry, logout, image authorization and independent
Desktop pairing. `test_presence_timing.py` and `test_discord_metadata.py` cover
position ownership, native timeline parsing and exact public artwork matching.

The optional `runtime/test/check_web_browser.py` runs Playwright against synthetic
fixtures using an installed Chromium/Edge executable. It tests desktop/mobile
layouts, pairing, season navigation, DVR playback actions, app management and APK
review before installation. It never contacts an actual DVR or installs an app.
