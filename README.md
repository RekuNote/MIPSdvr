# MIPSdvr

**Latest public release: 0.1.5 · Release 55**

Turn an ordinary x86-64 PC into a DVR appliance, using the original TiVo Premiere software and your Jellyfin servers for television, guide data and media.

This is an unofficial fan project, unaffiliated with TiVo. It installs on a compatible PC, not a TiVo box, and does not reactivate an original TiVo or provide a replacement subscription service for one.

## How it works

The original MIPS `tivoapp` executable and supporting firmware processes run through a process-level instruction translation layer on Debian. Project-written adapters connect them to the PC's display, audio, network, storage and input devices. You supply the supported Premiere VHD; the tool reads it without changing it.

Jellyfin supplies the content:

| Screen or feature | Content source |
| --- | --- |
| Live TV, Guide and mini guide | Jellyfin Live TV channels and programme listings |
| Browse TV & Movies / On Demand | Movies and series available to your selected Jellyfin accounts and libraries |
| My Shows | Native DVR recordings, explicitly completed local Jellyfin downloads and bookmarks you choose to add |
| Music & Photos | Jellyfin music/photos and enabled PC shares |
| My Shows → Devices | Recordings on your other MIPSdvr boxes and videos shared by your PCs |

The appliance boots into the original television interface. Jellyfin remains necessary for incoming live streams, recording those streams, new guide data and remote On Demand playback. Completed recordings and downloaded copies are stored locally. Plex support is planned alongside existing Jellyfin support.

## What you need

| Component | Requirements |
| --- | --- |
| Installation PC | Windows 10 or 11, x64, to run the Media Creation Tool. Administrator access is needed when writing installation media. |
| Appliance PC | A compatible amd64/x86-64 computer with UEFI boot, a display, networking and storage. The release targets at least 8 GB RAM and 32 GB storage; recordings and downloads need additional space. |
| Original image | A supported TiVo Premiere **20.7.4d.RC15 VHD** that you supply. Arbitrary TiVo images are not interchangeable. |
| Debian installer | **Debian Live 13.8.0 LXDE amd64**. Choose an existing ISO or let the MCT download it. Allow about 4 GB of free space for the download. |
| Installer USB | At least 8 GB, with enough capacity for the selected ISO and installation files. |
| Jellyfin | A reachable server and account with access to the libraries and Live TV sources you want to use. Multiple servers are supported. |
| Optional controls | A supported USB IR receiver, a Mac's built-in IR receiver with an Apple Remote, a keyboard, or the paired Desktop remote. |
| Optional companion | A Windows x64 PC on the same local network. The generated Desktop executable includes its .NET runtime. |

Internet access is needed to download Debian and installation packages. Jellyfin Live TV must already have channels and guide data configured, whether supplied by a tuner or an IPTV playlist and programme guide.

Hardware and provider compatibility vary. Being able to boot Debian does not certify every graphics adapter, receiver, power-management mode or stream format. Booting the USB installer is a useful first compatibility check.

## Screenshots
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/34ce59c6-e8c4-4091-930e-029191a74931" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/2dcacc37-b590-4916-a668-682109363bbb" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/325654eb-5bf4-4db8-a208-414d5044e8e2" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/791822a8-26c8-4971-9e14-2bb356c01b82" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/acac5297-92ac-4c26-a130-e6585f562651" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/6481f474-3f14-4a0e-9bf5-1f720bf45237" />


## Media Creation Tool

`MIPSdvr Media Creation Tool.exe` is a self-contained Windows application. It creates installation media, can prepare a signed software-update package, and generates your personal Desktop companion.

### Install MIPSdvr

Use MCT build 55 to create installation media. Recreate an older installer USB with the current MCT to include the offline setup and package-download fixes.

1. Open the Media Creation Tool and select your supported Premiere VHD in the opening dialog. The main interface appears after validation and uses the original TiVo assets extracted from that image.
2. Choose your Debian ISO, or select **Download** beside it. Pick a destination for the ISO; progress and **Cancel** are available during the download. The file is selected only after its SHA-256 matches Debian's published checksum.
3. Select the intended USB destination and review its displayed identity and capacity. Whole-drive creation erases the selected USB drive.
4. Choose **Create Installer USB**, then boot the appliance PC using the USB drive's UEFI entry.
5. Follow the installer to connect to the network and install MIPSdvr. A fresh installation uses the selected target disk, so back up its contents first.
6. Remove the installer USB when prompted and restart. MIPSdvr starts automatically.
7. Open **Settings**, open the project's settings submenu, then choose **Manage Jellyfin Servers** to configure your server accounts and content sources.

The VHD selected at startup is reused throughout the main interface and Desktop generation. You are not asked to choose it again there.

The optional ISO download uses the supported release at the supplied Debian mirror. Existing destination files are not overwritten; cancelled or failed downloads remove their own partial file. If Debian's moving download directory no longer contains that release, choose a local supported ISO instead. The downloader does not silently substitute a different Debian version. It verifies the published checksum over HTTPS; PGP signature verification is not implemented.

### Keyboard controls during USB setup

Use the arrow keys to move through the original SD setup menus and on-screen keyboard. **Enter/OK** selects the highlighted item or character. When a letter such as **A** is highlighted, Enter types that letter; select the on-screen **Continue** button to finish the field. You can also type directly with the physical keyboard, use **Backspace** to delete, and **Escape** to return to the previous setup step.

Keyboard navigation, text entry and setup updates remain available while the PC is waiting to connect to Wi-Fi. Build 49 and above preserves the installer's internal connection when disconnected from a network, preventing the reproduced freeze after about a minute. Internet access is still needed to download installation packages and finish installation. This fix does not increase the stated hardware requirements.

Build 51 also corrects a post-install startup race that could leave **Almost there** displayed while menu sounds continued. The display handoff retains completed original menu frames until their firmware process is identified, including on slower systems.

Build 52 fixes first boot without a configured Jellyfin server, which could stay on **Almost there** while menu sounds repeated. On Wi-Fi systems the firmware's wireless setup now has its supporting service during setup, and the original **Add Jellyfin Server** screen opens automatically.

Build 53 fixes new installations staying on **Almost there**: the original setup screen now opens within about 30 seconds. It also makes the native TiVo-disk DVR the default, keeps the Guide and Settings at full HD after 1080i output changes, and plays Blu-ray images from slow servers.

Build 54 puts **Download** under **Get this show**, directly below **Watch now**, and names each download option by its version (for example "Download 1080p / TS / 3.5 GB"). It also lets On Demand series such as **Adventure Time** get a working OnePass, keeps channel logos when a logo download fails, hides channels with dead streams sooner, and fixes a restart loop that could follow a firmware reboot.

Build 54 also starts the installer on computers with 4 GB of memory by running it from the USB drive, shows progress while it prepares, and adds a boot entry for computers whose screen stays black. New installations include a faster driver for many Broadcom Wi-Fi adapters and keep the clock correct. Build 54 also removes an SSH key that earlier releases added to every installation; update existing systems to remove it.

Build 55 adds multi-room viewing between MIPSdvr boxes, plays more film formats and DVD images, continues a film by itself after its server breaks off, and fixes rewind, fast-forward and the closed captions button in films. It also runs much better on older two-core computers.

New installations start with SSH off. To use it, set `ssh = true` under `[remote]` in `~/.config/opente3/settings.ini` and restart. Existing systems keep their setting.

### USB partition mode

**Options → Use an existing USB partition** targets an eligible empty FAT32 volume or replaces a recognized Linux installer. Other partitions are preserved; this mode does not shrink, repartition or format the drive. Some computers boot only the first USB partition, so hardware support still matters. Whole-drive mode is the straightforward installation path.

### Software-update support

The MCT can prepare a verified USB software update. The appliance checks the update and asks for confirmation before installation. Update mode preserves settings, recordings and data. Release 48 is the initial public release; this capability is included for maintenance and subsequent compatible software packages.

### Generate MIPSdvr Desktop

After selecting the VHD, open **Desktop companion → Save Desktop...**. No ISO, USB drive, administrator elevation or developer SDK is needed for this step.

The personal executable receives its original logo and related assets from your VHD. It uses the established Helvetica Neue Roman/Bold font pair; Desktop fonts are not taken from the VHD. The MCT uses Helvetica Neue Light. The bundled Desktop template contains no TiVo logo or firmware, and a ready-made personalized Desktop executable is not distributed separately.

The MCT also offers a `--verify-bundle` self-check. That verifies bundled files; it does not write a USB drive or prove a complete installation on your hardware.

## Live TV and guide

Channels and listings come from Jellyfin Live TV and appear in the original full Guide, mini guide and programme banner.

- Channel numbers stay stable when the imported lineup changes.
- Programme titles, descriptions, channel logos and supplied episode information populate the original interface. Missing or conflicting provider metadata can still leave gaps.
- Provider access and current guide information are checked in the background at ten-minute intervals. This does not guarantee that every upstream playlist or missing programme listing can be refreshed successfully.
- A provider outage retains its last complete guide cache while other providers can continue refreshing.
- **OK/Select** opens the mini guide during supported playback. For recordings and On Demand, it uses the last selected live channel.
- The mini guide uses the original recording indicator for a programme that is recording.

### Pause, rewind and fast-forward

Native Live TV buffering supports pause/resume, rewind, multiple forward-scan speeds and frame advance. Rewind is limited to material accumulated on that tuner since tuning. Forward scan stops at the live edge; it cannot skip beyond incoming television.

Changing channel starts a new channel buffer. Seeking can briefly expose an incomplete picture until a suitable keyframe arrives. A running buffer is not a substitute for scheduling a recording you want to retain.

### Channel selection and availability

Use the original **Channel List** settings to make personal channel selections. **Hide Unavailable Channels** can automatically hide channels with unusable streams or inadequate current listings, including channels showing only **To be announced**. A future programme alone does not make a channel currently available. Manual choices are respected, and automatically hidden channels return only after fresh recovery evidence. An incomplete guide refresh or Jellyfin outage should not cause the whole lineup to be hidden.

## Native DVR and My Shows

The original TiVo scheduler and recorder manage local DVR recordings. Supported flows include recording a guide item, creating OnePass selections, creating auto-recording WishLists, viewing recordings in My Shows, and playing saved material with pause, rewind and fast-forward.

Scheduling and matching depend on the guide data supplied by Jellyfin. Missing episode identifiers, incorrect times and ambiguous titles can affect repeat handling and recording results. Native DVR remains experimental: long-running workloads, precise recording endpoints and compatibility across providers are not fully certified.

### Recording and folder information

My Shows uses programme metadata from the guide and, where available, your Jellyfin server's metadata providers. A programme can receive show-level artwork and details even when it is not in that server's library; a correct external match is not guaranteed.

| Selection | Information shown when available |
| --- | --- |
| A recording or completed download | Artwork, description, duration, age rating, season/episode information and the recorded or associated channel logo |
| A series folder | Series artwork, genres, episode count and known HD episode total |
| A folder row | Its title followed by the item count in square brackets, including `[1]` |

Release years are hidden by default and can be enabled in My Shows Options. Artwork uses a text-aware 4:3 presentation: it tries to keep the title visible and uses a full-image fit when it cannot establish a safe crop. Ratings, episode numbers, HD totals and channel logos require the corresponding source information; they are not invented when absent.

`Manual:` is the original firmware's label for manual or live-buffer saves. It is not added to ordinary OnePass or WishList titles by the custom code.

My Shows includes **All**, **Kids**, **TV Series**, **Sports**, **Movies**, **Suggestions**, **Going Away Soon**, **Video Providers**, **Devices** and **Partially Watched**, with visibility controlled by the original settings and supplied genre information. Going Away Soon and Devices appear when relevant content or devices are present. Supported filters also include completed downloads and explicit bookmarks; provider and device views retain their original inventory.

## On Demand: Browse TV & Movies

On Demand browses the movies and shows available to your configured accounts and selected libraries, rather than adding the entire Jellyfin catalogue to My Shows.

- **Featured** recommends available, unwatched titles using the configured Jellyfin account's actual watch history, genre and director preferences, supplied ratings and some variety. History is refreshed in the background at ten-minute intervals. An account without usable history receives a rating-based selection.
- **Movies**, **TV Shows** and **Top Rated** use Jellyfin's supplied community rating, with a normalized critic score as the fallback. Ratings are compared across the permitted catalogue and servers before choosing the displayed selection; large rating ties no longer fall back to an alphabetical first page. Unrated entries follow rated titles outside Top Rated.
- **Recently Added** keeps date order; **Top Rated** remains a rating-focused selection.
- The original three-column grid has larger titled artwork and a details preview. Title-bearing provider images and 4:3 crops aim to keep lettering legible at television viewing distance.
- Known missing, inaccessible, virtual and unsupported entries are omitted. Empty series are excluded using the available episode counts. Availability can change after browsing.
- Titles without a usable metadata match can be omitted from these browsable selections.
- A slow episode request keeps known cached episodes available while it retries. An unfinished or failed request does not become a confirmed empty series.

For a series with available episodes, **Get this show → Bookmark in My Shows** appears above **Create a OnePass**. This adds only the series you select; it does not import your whole On Demand catalogue into My Shows.

### Playback, information and tracks

Supported On Demand playback uses the original player and programme banner. **Info** opens programme information during supported playback. Audio and subtitle selections are routed to the active renderer where supported by the source.

Playback continues when opening HD menus or the Guide, using the mini player where the original screen provides one.

- With the country set to **United Kingdom**, plain-text subtitles use **Tiresias Screenfont** in bold, loaded from your VHD. Authored subtitle styling, bitmap subtitles and saved track/on-off preferences are preserved.

**Autoplay Next Episode** is available in settings and is off by default. It is intended to continue after natural completion only when an unambiguous next episode is available in the same series, server and selected library.

Autoplay and subtitle behavior across providers still need further on-device validation. Do not assume every subtitle format, provider or source version works identically.

### Download to My Shows

Permitted movie and episode versions can be downloaded locally. Where a title has multiple versions, the selection menu shows known format, resolution, file size, duration and audio details so you can distinguish them. Those labels describe the provider's files; they cannot correct a provider that labels an extra or alternate cut as the main film.

The source must remain available until the download completes. Completed copies retain their own source/playback metadata and can supply a description, duration and Info banner. The device account and source must permit the action; not every item offers download.

### Disc-image sources

There is an experimental Blu-ray ISO path that selects a duration-checked playlist and uses its selected video, audio and PGS tracks. It can read authenticated server byte ranges or a completed local ISO download. DVD sources are unsupported.

Sustained visible film playback, audio, seeking and subtitle changes for disc images have not been demonstrated reliably. Treat this as an experimental path, not a promise of general Blu-ray ISO compatibility.

## Music, photos and PC media

Jellyfin music/photos and enabled Desktop shares appear in the original Music & Photos interface. Shared PCs use their configured names.

Music uses the original TiVo music player, whose full-screen black background is normal. **Info** opens the track banner during supported playback.

Videos shared from a PC appear under **My Shows → Devices**. Browse that PC, then use **Play** to watch a video or **Transfer** to copy a supported video into My Shows. Keep Desktop running on the sharing PC while you use it.

Other MIPSdvr boxes on the same home network appear there too, without any setup. Opening one asks for access, and the question appears on that box's TiVo Central as **Allow (name)?**. Until somebody chooses **Allow** there, only its name and version are visible. After that you can list and play its finished recordings, or transfer them. Access works in one direction, can be changed under **Settings → Remote Control Setup → Multi-Room Access**, and never allows changing or deleting recordings. Both boxes need build 55 or later.

## Applications

| Application or menu | Availability |
| --- | --- |
| YouTube | Custom full-screen integration with remote navigation and working playback. Occasional display-frame loss remains. |
| Original Netflix client | Not operational with the supplied image; valid device provisioning is absent. |
| Vudu / Opera TV Store | Original launchers may appear when their client files exist; provider playback is unverified. |
| Showcases | The original screen can open, but the bundled catalogue is empty. |

The presence of an original app's files or launcher does not establish that its online service accepts the device. Working third-party service accounts and retired-client compatibility are not included with this release.

## Controls and appliance settings

### Remotes and keyboard

**Remote Control Setup** includes **IR Remote Setup** for learning a supported USB receiver's buttons and **Keyboard Binding Setup** for assigning keys. IR and keyboard bindings are kept separately. Repeat handling is included for supported receivers, but receiver compatibility and wake support vary.

The paired Desktop app supplies an on-screen remote as another input method. A theme picker and an authentic Virgin Media UK remote-buttontip selector are not included in this release.

### Server, display, sound and storage options

| Option | Purpose |
| --- | --- |
| Manage Jellyfin Servers | Add and manage server connections, account access and available content sources. |
| Live TV From | Choose the Live TV source when multiple servers are configured. |
| Hide Unavailable Channels | Apply the channel-availability policy described above. |
| Restart & Refresh Channels | Request an explicit runtime restart and channel refresh. A restart interrupts active playback and splits an in-progress recording. |
| Desktop pairing | Open the device pairing flow for the companion. |
| Autoplay Next Episode | Enable the optional On Demand continuation behavior; default off. |
| Show Battery Percentage | Show battery percentage and level on supported portable PCs, including HD menus and the Guide. The indicator follows modal dimming. |
| 4K Support (Experimental) | Raise the decoder's resolution limit; default off. It does not promise a 4K interface, 4K source compatibility or 60 fps playback. |
| External Storage | Choose storage for **new My Shows downloads**. Existing files stay where they are; this does not migrate all DVR recordings. |
| Reboot to Linux Desktop | Leave appliance use and reboot into the Linux desktop mode. |

Available menu entries depend on the hardware and configuration. Network and Discovery bar settings are also provided.

Successful settings and subtitle selections use the normal selection sound; genuine failures retain error feedback.

Connected, available HDMI/DisplayPort audio takes priority at startup and when outputs change. Other working audio is the fallback. Route changes preserve the existing volume and mute state.

Native standby can request host suspend when power management is supported and sleep is enabled. Waking a suspended PC depends on the PC, receiver and USB wake configuration; a TiVo remote cannot be promised to wake every system.

If internet connectivity is absent for ten minutes, the appliance can open its Connect to the Internet page. This helps reconnect the PC; it cannot fix an unavailable Jellyfin server or upstream channel provider.

## MIPSdvr Desktop 0.2.3

Generate the .exe from the MCT's Desktop companion page, open it on a Windows PC on the same network, select your DVR and pair using the code shown by the appliance. Saved pairing credentials are protected for your Windows account.

| Area | Capabilities |
| --- | --- |
| Now Playing | View current activity and artwork, browse recordings exposed by the device, and preview a selected item. Return to Now Playing to restore the current-item preview. |
| What to Watch Now | Browse available On Demand content, inspect details and select episodes or source versions. |
| Item actions | Device-advertised Play on TiVo, Stream on this PC, Transfer to this PC, Watchlist, WishList and Download to TiVo actions. Not every device or item offers every action. |
| TV Guide | Browse channel listings and send a selected channel to the appliance. |
| PC Media Library | Add, name, scan, enable, disable and remove movie, TV, music and photo folders; share them with the selected DVR. |
| Remote Control | Use the on-screen remote, keyboard shortcuts and Remote Display. |
| Settings & Messages / Manage | Read device messages, manage saved devices and pairing, configure Discord activity and send compatible update packages for confirmation on the appliance. |
| Apps | Launch supported apps such as YouTube on the appliance. |

Play on TiVo may take several seconds and can briefly open My Shows. Desktop live-channel changes use the original number-key tuning path. PC playback depends on the exposed format and installed Windows codecs; some fragmented streams do not support seeking. Native My Shows browsing, streaming and transfer have not all been verified through Desktop, even though native activity reporting has separate device evidence.

For live programmes without their own artwork, Desktop can fall back to a picture from the currently playing channel, its channel logo, or a channel name/number card. Availability and a matching current playback state determine which is usable.

Desktop also contains discovery, network remote control and supported TiVoConnect recording operations for compatible original TiVo devices. Recording access requires the device's Media Access Key and certificate trust where applicable. Protected recordings can be unavailable, and transferred `.TiVo` files retain their encryption. This does not install MIPSdvr on those devices or establish compatibility with every TiVo model.

### Remote Display

Choose **Remote Control → Remote Display...** to open the DVR's actual screen in a separate window. Menus, overlays and the currently presented video are captured together.

- Targets **30 fps**, at up to **1280×720**, with about **200 ms** of client buffering.
- Keeps a small bounded queue and drops stale queued frames rather than allowing delay to keep growing after a slowdown.
- Shows the measured presentation rate and PC receipt-to-presentation buffering. Capture, network travel and the original stream's latency are additional.
- Supports the usual remote keyboard commands while focused; **F11** toggles full screen, and **Escape** leaves full screen before acting as Back.
- Carries **picture only**. Opening it does not unmute the appliance or change the TV's playback.
- Supports one active display stream per DVR and requires a connected, running appliance display. Closing the window stops capture.

An actual test showed roughly 30 fps with 245 ms of client buffering. This is an observation from the test setup, not a guaranteed total delay on every network.

### Discord activity

**Manage → Discord activity** controls Rich Presence through the Discord desktop client on the same PC. Sharing is enabled for paired devices by default and can be switched off.

The current programme and active recordings can appear together. Idle, offline, unavailable or unpaired states clear the activity. Descriptions, artwork, server addresses, media URLs and account tokens are not included in the shared activity. Activity display on an actual Discord profile has not yet been verified.

## Validation and known limits

This is a user-test release. The current installer is build 55. The following observations describe their measured scope:

| Check | Result |
| --- | --- |
| Full MCT | The current MCT is checked for bundled-file integrity and signed software-update export. The unchanged VHD-first interface and Desktop generator retain their build 48 verification. |
| Offline USB setup | The original SD Wi-Fi keyboard was tested through repeated setup-page entries and 90 seconds of idle time without an external connection. Text entry and native navigation continued after the network timeout. This was an isolated firmware test; hardware compatibility still varies. |
| Native DVR | Guide recording, OnePass and auto-recording WishList flows, saved playback and native Live TV controls have on-device evidence. All four native inputs started successfully on the test laptop. |
| VOD cadence | Steady 24 and 29.97 fps samples had no additional audio drops in their measured intervals. |
| Live TV cadence | Settled BBC Two samples held its source 50 fps without additional audio drops. This does not certify every channel. |
| YouTube | A 60 fps sample decoded and transferred all 1,200 frames over about 20 seconds; the display path averaged about 59.2 fps and still replaced occasional frames. |
| Remote Display | Actual appliance picture at about 30 fps, with the shorter client buffer described above. |

Some live feeds still return upstream timeouts or HTTP 503 errors. Slow additional servers can fail to start media, and provider metadata may be incomplete or incorrect. The full Debian ISO was not downloaded during the downloader's validation; metadata checks and controlled offline transfer/checksum tests were used.

Other open limits include long-running DVR reliability and recording endpoints, subtitle compatibility across providers, complete autoplay validation, sustained disc-image playback, Desktop's native recording inventory/transfer coverage, and legacy app provisioning.

A configured frame-rate target, decoded-frame count and physical display refresh are different measurements. Playback retains source cadence where possible; 24 fps content is not automatically converted into genuine 30 or 60 fps material.

## Reporting problems

The project was developed with AI assistance. When reporting a problem, include the **MCT build number** (currently **55**), the screen or action, the channel/title and server involved, what happened, and whether it is repeatable. Remove passwords, tokens, pairing credentials and signed media URLs from logs before sharing them.
