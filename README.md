# MIPSdvr

**Latest public release · 0.2.1 · Build 64 · Live TV audio**

Turn an ordinary x86-64 PC into a DVR appliance, using the original TiVo Premiere software, a local channel service or your Jellyfin servers for television, guide data and media.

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

The appliance boots into the original television interface. You can use the built-in Local Channels setup without an existing Jellyfin server; it installs its own local service for your streams and guide sources. External Jellyfin servers supply their configured channels and On Demand libraries. Completed recordings and downloaded copies are stored locally. Optional Plex and Emby adapters are available behind the experimental setting described below.

## What you need

The development version also includes [OpenTiVo Web](docs/opentivo-web.md), a
mobile-friendly LAN companion with four-digit pairing on the DVR screen.
This is a source update; the existing Release 61 downloads are unchanged.

| Component | Requirements |
| --- | --- |
| Installation PC | Windows 10 or 11, x64, to run the Media Creation Tool. Administrator access is needed when writing installation media. |
| Appliance PC | A compatible amd64/x86-64 computer with UEFI boot, a display, networking and storage. The release targets at least 8 GB RAM and 32 GB storage; recordings and downloads need additional space. |
| Original image | A supported TiVo Premiere **20.7.4d.RC15 VHD** that you supply. Arbitrary TiVo images are not interchangeable. |
| Debian installer | **Debian Live 13.8.0 LXDE amd64**. Choose an existing ISO or let the MCT download it. Allow about 4 GB of free space for the download. |
| Installer USB | At least 8 GB, with enough capacity for the selected ISO and installation files. |
| Content sources | Use Local Channels for your own playlists, streams and guide sources, or connect a reachable Jellyfin server/account. Multiple external servers are supported. |
| Optional controls | A supported USB IR receiver, a Mac's built-in IR receiver with an Apple Remote, a keyboard, or the paired Desktop remote. |
| Optional companion | A Windows x64 PC on the same local network. The generated Desktop executable includes its .NET runtime. |

Internet access is needed to download Debian and installation packages. Local Channels accepts your playlist or stream URLs and EPG sources. If you use an external Jellyfin server for Live TV, configure its channels and guide data there first.

No personal configuration, channels, playlists or external server accounts are preinstalled. Add your own sources during setup; a software update preserves the existing installation's configuration.

Hardware and provider compatibility vary. Being able to boot Debian does not certify every graphics adapter, receiver, power-management mode or stream format. Booting the USB installer is a useful first compatibility check.

## Screenshots

### Wine Red with Home & Live (UK)

**Home**

![Wine Red UK Home screen](docs/screenshots/wine-red-uk-home.png)

**My Shows**

![Wine Red My Shows screen](docs/screenshots/wine-red-uk-my-shows.png)

**Miniguide**

![Wine Red UK miniguide](docs/screenshots/wine-red-uk-miniguide.png)

### Additional screens

<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/34ce59c6-e8c4-4091-930e-029191a74931" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/2dcacc37-b590-4916-a668-682109363bbb" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/325654eb-5bf4-4db8-a208-414d5044e8e2" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/791822a8-26c8-4971-9e14-2bb356c01b82" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/acac5297-92ac-4c26-a130-e6585f562651" />
<img width="1920" height="1080" alt="image" src="https://github.com/user-attachments/assets/6481f474-3f14-4a0e-9bf5-1f720bf45237" />


## Media Creation Tool

`MIPSdvr Media Creation Tool.exe` is a self-contained Windows application. It creates installation media, can prepare a signed software-update package, and generates your personal Desktop companion.

### Install MIPSdvr

Use MCT build 62 to create installation media. Recreate an older installer USB with the current MCT to include the latest installer and software fixes.

Build 57 also fixes the USB selector display and checks refreshed partition metadata and drive letters before copying installation files.

1. Open the Media Creation Tool and select your supported Premiere VHD in the opening dialog. The main interface appears after validation and uses the original TiVo assets extracted from that image.
2. Choose your Debian ISO, or select **Download** beside it. Pick a destination for the ISO; progress and **Cancel** are available during the download. The file is selected only after its SHA-256 matches Debian's published checksum.
3. Select the intended USB destination and review its displayed identity and capacity. Whole-drive creation erases the selected USB drive.
4. Choose **Create Installer USB**, then boot the appliance PC using the USB drive's UEFI entry.
5. Follow the installer to connect to the network and install MIPSdvr. A fresh installation uses the selected target disk, so back up its contents first.
6. Remove the installer USB when prompted and restart. MIPSdvr starts automatically.
7. On first boot, choose **Add Jellyfin Now** to connect a server, or **Add Local Channels** to set up the on-device service and enter your playlist/stream and EPG URLs.
8. Afterwards, use the project's settings submenu to manage Jellyfin servers, Local Channels and optional Torrents services.

The VHD selected at startup is reused throughout the main interface and Desktop generation. You are not asked to choose it again there.

The optional ISO download uses the supported release at the supplied Debian mirror. Existing destination files are not overwritten; cancelled or failed downloads remove their own partial file. If Debian's moving download directory no longer contains that release, choose a local supported ISO instead. The downloader does not silently substitute a different Debian version. It verifies the published checksum over HTTPS; PGP signature verification is not implemented.

### Keyboard controls during USB setup

Use the arrow keys to move through the original SD setup menus and on-screen keyboard. **Enter/OK** selects the highlighted item or character. When a letter such as **A** is highlighted, Enter types that letter; select the on-screen **Continue** button to finish the field. You can also type directly with the physical keyboard, use **Backspace** to delete, and **Escape** to return to the previous setup step.

Keyboard navigation, text entry and setup updates remain available while the PC is waiting to connect to Wi-Fi. Build 49 and above preserves the installer's internal connection when disconnected from a network, preventing the reproduced freeze after about a minute. Internet access is still needed to download installation packages and finish installation. This fix does not increase the stated hardware requirements.

Build 51 also corrects a post-install startup race that could leave **Almost there** displayed while menu sounds continued. The display handoff retains completed original menu frames until their firmware process is identified, including on slower systems.

Build 52 fixes first boot without a configured Jellyfin server, which could stay on **Almost there** while menu sounds repeated. On Wi-Fi systems the firmware's wireless setup now has its supporting service during setup, and the original **Add Jellyfin Server** screen opens automatically.

Build 53 fixes new installations staying on **Almost there**: the original setup screen now opens within about 30 seconds. It also makes the native TiVo-disk DVR the default, keeps the Guide and Settings at full HD after 1080i output changes, and plays Blu-ray images from slow servers.

Build 54 puts **Download** under **Get this show**, directly below **Watch now**, and names each download option by its version (for example "Download 1080p / TS / 3.5 GB"). It also lets On Demand series such as **Adventure Time** get a working OnePass, keeps channel logos when a logo download fails, hides channels with dead streams sooner, and fixes a restart loop that could follow a firmware reboot.

Build 54 also starts the installer on computers with 4 GB of memory by running it from the USB drive, shows progress while it prepares, and adds a boot entry for computers whose screen stays black. New installations include a faster driver for many Broadcom Wi-Fi adapters and keep the clock correct.

Build 55 adds multi-room viewing between MIPSdvr boxes, plays more film formats and DVD images, continues a film by itself after its server breaks off, and fixes rewind, fast-forward and the closed captions button in films. It also runs much better on older two-core computers.

Build 56 adds configurable torrent search and downloads in the original menus and Desktop companion, a first-boot choice between an external Jellyfin server and Local Channels, a limited preview of custom channel numbers, and saved playback positions for supported On Demand and downloaded items. It corrects paused seeking and rewind landing, clears recovered signal warnings, and uses **Series Link+** and **Series Link** wording when the country is set to United Kingdom.

Build 57 adds independent **Wine Red / Blue** theme and **Home & Live (UK) / TiVo Central (US)** layout preferences, using the original menus, fonts and navigation. The UK Home layout includes separate Catch Up views. Finished torrent downloads refresh into native My Shows automatically, with Resume and Info, improved channel-logo fit and corrected YouTube registration and TiVo-button return to Home. Local Channels gains portable **.TVLIST** import/export, and Desktop **0.2.4** adds **Run in Tray** and **Start on Boot** settings. Search prioritizes title relevance and handles delayed results, series bookmarks retain their native confirmation, and initial Live TV selection uses the lowest visible displayed channel number.

Build 59 fixes large **.TVLIST** imports with channel artwork by keeping the artwork rollback plan only once in the import journal. Desktop **0.2.6** reports a safe, useful import error when the DVR rejects a list. This recovery release restores the complete graphics/transport adapter and fixes fresh-install database initialization and a startup connection race. Releases 57 and 58 have been withdrawn; recreate their installer USBs with the current MCT. Genuine SD screens retain their native SD canvas.

Build 60 repairs stale WiFi update offers and keeps native Home/My Shows navigation intact while an update is downloading. It corrects native service message fragmentation and startup permissions on older installations, rejects stale decoder status during fullscreen/miniplayer handoffs, and supplies genuine programme identities for native fullscreen thumbs ratings. HDMI audio can recover a lost audio handshake with a connected TV without changing its video mode or volume. Wine Red uses the original regional white outline rating icons from your VHD; Blue retains its existing icons. Desktop remains **0.2.6**.


Build 62 is the Christmas update. It keeps Finished torrent rows stable while they are indexed, keeps My Shows navigation responsive, improves startup and stream recovery, and adds guided FLIRC button programming with the official utility. The installer and updater exclude personal settings, channels, playlists and credentials.

Build 63 makes the public installer self-contained with the documented tivo/alpine account default and makes removal of an obsolete network watchdog unit non-fatal during upgrades.

Build 64 fixes choppy or missing audio when Live TV starts. The decoder looks past the initial video frames to find the audio track and gives the stream a short time to buffer before playback starts.

Build 61 accepts supported user-owned Premiere VHDs by validating the firmware and required original resources instead of requiring one whole-disk checksum. Fixed and dynamic containers, alternate firmware banks and a donor drive’s geometry have been checked; a complete installation from an independent personal backup still needs testing. See [user-image validation](docs/user-premiere-images.md).

Desktop **0.2.7** adds **Open on DVR**, **Uninstall** and an Android-style **About** page for installed Android TV apps, including permissions, force stop, defaults and storage/cache controls. YouTube has a persistent **Hide / Show** option. Drop an APK onto Desktop to review its name, package identifier, version, supported artwork and compatibility before explicitly confirming Install. Android TV support is optional and downloads its prerequisites and selected image during setup; no installed APKs, Android accounts or Android user data are bundled.

Saved streaming series in the TiVo's My Shows now use original programme/episode actions rather than a recording-folder view. Build 61 also includes the tested HLS feeder recovery, VOD fullscreen return, current Now Playing information and YouTube menu/launch repairs. Losing Wi-Fi no longer forces the custom setup page over an active session.

Custom channel numbers work with the complete release adapter. Native search prepares playback details when a result is opened, avoiding search timeouts. Torrent downloads can use the selected release's magnet link when its torrent file is unavailable, and Desktop reports the reason when a download cannot start.

Factory releases include no personal settings, channels, playlists, accounts or credentials. Development recovery material and signing keys belong in a separate private backup; see [recovery instructions](docs/recovery.md).

### USB partition mode

**Options → Use an existing USB partition** targets an eligible empty FAT32 volume or replaces a recognized Linux installer. Other partitions are preserved; this mode does not shrink, repartition or format the drive. Some computers boot only the first USB partition, so hardware support still matters. Whole-drive mode is the straightforward installation path.

### Software-update support

The MCT can prepare a verified USB software update. The appliance checks the update and asks for confirmation before installation. Update mode preserves settings, recordings and data. Release 48 is the initial public release; this capability is included for maintenance and subsequent compatible software packages.

The appliance also checks the project's latest GitHub release in the background. A newer compatible version appears on Home/TiVo Central as a **WiFi Update**, using the same update entry, confirmation and progress screens as USB updates. Checking does not download the MCT or interrupt playback. After you confirm, it downloads the current release's MCT, verifies the signed software package and installs the update while preserving your settings and recordings. USB updates remain available when an internet connection is unavailable.

### Generate MIPSdvr Desktop

After selecting the VHD, open **Desktop companion → Save Desktop...**. No ISO, USB drive, administrator elevation or developer SDK is needed for this step.

The personal executable receives its original logo and related assets from your VHD. It uses the established Helvetica Neue Roman/Bold font pair; Desktop fonts are not taken from the VHD. The MCT uses Helvetica Neue Light. The bundled Desktop template contains no TiVo logo or firmware, and a ready-made personalized Desktop executable is not distributed separately.

The MCT also offers a `--verify-bundle` self-check. That verifies bundled files; it does not write a USB drive or prove a complete installation on your hardware.

## Live TV and guide

Channels and listings come from Jellyfin Live TV and appear in the original full Guide, mini guide and programme banner.

- Channel numbers stay stable when the imported lineup changes.
- At startup, the initial live channel and Guide anchor use the lowest visible displayed number, including active custom numbers. Opening the Guide afterwards does not repeatedly retune playback.
- Programme titles, descriptions, channel logos and supplied episode information populate the original interface. Missing or conflicting provider metadata can still leave gaps.
- Provider access and current guide information are checked in the background at ten-minute intervals. This does not guarantee that every upstream playlist or missing programme listing can be refreshed successfully.
- A provider outage retains its last complete guide cache while other providers can continue refreshing.
- **OK/Select** opens the mini guide during supported playback. For recordings and On Demand, it uses the last selected live channel.
- The mini guide uses the original recording indicator for a programme that is recording.
- Guide genre filters show their matching channels; an empty filter displays the native no-matching-channels message.

With the country set to United Kingdom, numeric menu and Guide dates use zero-padded **DD.MM** formatting, such as **09.12** for 9 December.

Local Channels source lists can be exported and imported as **.TVLIST** files. They carry dynamic playlist/stream and EPG sources, authored playlists, channel logos and optional custom channel numbers. Programme listings refresh from their sources rather than travelling as a stale guide snapshot. Existing source identities are preserved when matching imported entries. Custom numbers retain the installation's normal activation checks.

### Pause, rewind and fast-forward

Native Live TV buffering supports pause/resume, rewind, multiple forward-scan speeds and frame advance. Rewind is limited to material accumulated on that tuner since tuning. Forward scan stops at the live edge; it cannot skip beyond incoming television.

Changing channel starts a new channel buffer. Seeking can briefly expose an incomplete picture until a suitable keyframe arrives. A running buffer is not a substitute for scheduling a recording you want to retain.

Native HLS playback retries a failed segment opening once before moving on. This can recover a transient failure without dropping that segment's pictures; it does not remove pauses caused by an upstream timeout or guarantee uninterrupted playback.

### Channel selection and availability

Use the original **Channel List** settings to make personal channel selections. **Hide Unavailable Channels** can automatically hide channels with unusable streams or inadequate current listings, including channels showing only **To be announced**. A future programme alone does not make a channel currently available. Manual choices are respected, and automatically hidden channels return only after fresh recovery evidence. An incomplete guide refresh or Jellyfin outage should not cause the whole lineup to be hidden.

**Custom Channel Numbers** is available with the supported release adapter. Choose your own numbers in Settings; activation follows a normal runtime restart and checks the fresh native channel identities before applying them. Desktop uses the DVR's active numbers, including while saved changes are pending. Channel identities, recording schedules and OnePass matches are retained. A Virgin Media or other provider's numbering is not supplied as a preset.

## Native DVR and My Shows

The original TiVo scheduler and recorder manage local DVR recordings. Supported flows include recording a guide item, creating OnePass selections, creating auto-recording WishLists, viewing recordings in My Shows, and playing saved material with pause, rewind and fast-forward.

The **My Shows** remote button and the default **M** keyboard shortcut open My Shows directly.

Scheduling and matching depend on the guide data supplied by Jellyfin. Missing episode identifiers, incorrect times and ambiguous titles can affect repeat handling and recording results. Native DVR remains experimental: long-running workloads, precise recording endpoints and compatibility across providers are not fully certified.

### Recording and folder information

My Shows uses programme metadata from the guide and, where available, your Jellyfin server's metadata providers. A programme can receive show-level artwork and details even when it is not in that server's library; a correct external match is not guaranteed.

| Selection | Information shown when available |
| --- | --- |
| A recording or completed download | Artwork, description, duration, age rating, season/episode information and the recorded or associated channel logo |
| A series folder | Series artwork, genres, episode count and known HD episode total; bookmarked On Demand folders show the number available |
| A folder row | Its title followed by the item count in square brackets, including `[1]` |

Recording folders and bookmarked series use their available show artwork in the native preview. A bookmarked On Demand folder shows **X available** below its thumbnail. When a folder includes recordings and available On Demand episodes, its summary identifies both counts, with an HD total when known. When no verified count is available, **Availability pending** is shown while the source is incomplete or unavailable; an unfinished request is not reported as zero available.

Release years are hidden by default and can be enabled in My Shows Options. Artwork fits the whole image over a cached blurred background, preserving its aspect ratio. **Appearance → Text-aware thumbnail cropping** is an optional setting, off by default. When enabled, it tries to keep detected lettering inside a 4:3 crop and retains the whole image when a safe crop cannot be established. Discovery uses the original portrait layout, with the title beside the artwork, when no wide image or usable crop is available. Ratings, episode numbers, HD totals and channel logos require the corresponding source information; they are not invented when absent.

Filename-derived titles and episode labels are cleaned for display while retaining available season and episode information.

The original firmware's `Manual:` prefix for manual or live-buffer saves is hidden in displayed recording titles. Stored metadata and recording behavior are unchanged.

My Shows includes **All**, **Kids**, **TV Series**, **Sports**, **Movies**, **Suggestions**, **Going Away Soon**, **Video Providers**, **Devices** and **Partially Watched**, with visibility controlled by the original settings and supplied genre information. Going Away Soon and Devices appear when relevant content or devices are present. Supported filters also include completed downloads and explicit bookmarks; provider and device views retain their original inventory.

## On Demand: Browse TV & Movies

On Demand browses the movies and shows available to your configured accounts and selected libraries, rather than adding the entire Jellyfin catalogue to My Shows.

- **Featured** recommends available, unwatched titles using the configured Jellyfin account's actual watch history, genre and director preferences, supplied ratings and some variety. History is refreshed in the background at ten-minute intervals. An account without usable history receives a rating-based selection.
- **Movies**, **TV Shows** and **Top Rated** use Jellyfin's supplied community rating, with a normalized critic score as the fallback. Ratings are compared across the permitted catalogue and servers before choosing the displayed selection; large rating ties no longer fall back to an alphabetical first page. Unrated entries follow rated titles outside Top Rated.
- **Recently Added** keeps date order; **Top Rated** remains a rating-focused selection.
- **Search** puts exact title matches and title prefixes ahead of looser keyword matches, then uses the account's viewing history and supplied ratings. Matching cached titles are ranked across selected sources before results are divided into pages. Known results remain available while slow or offline providers are pending; delayed provider pages can continue adding results instead of an unfinished request becoming a final empty result. Matched letters remain readable on the selected Wine Red result.
- The original three-column grid has larger titled artwork and a details preview. Artwork preserves the whole image unless optional text-aware thumbnail cropping is enabled in Appearance.
- Known missing, inaccessible, virtual and unsupported entries are omitted. Empty series are excluded using the available episode counts. Availability can change after browsing.
- Titles without a usable metadata match can be omitted from these browsable selections.
- A slow episode request keeps known cached episodes available while it retries. An unfinished or failed request does not become a confirmed empty series.

For a series with available episodes, **Get this show → Bookmark in My Shows** appears above **Create a OnePass**. This adds only the series you select; it does not import your whole On Demand catalogue into My Shows.

In **Home & Live (UK)**, the **Catch Up** submenu offers **Search**, **Trending**, **Channels**, **Last 7 Days**, **All**, **Genres** and **Continue Watching**. These use available TV from your media servers. Trending uses supplied ratings and the account's recommendations; Channels and Genres group the actual catalogue metadata. Last 7 Days uses episodes' supplied premiere dates, and Continue Watching uses unfinished episode playback positions. Episode views depend on the episodes currently indexed in the catalogue and can be empty. This does not add a past-broadcast archive to a live channel that has none.

Series with available episodes also offer **Watch now** directly. Supported films, episodes and finished downloads retain their playback position and offer **Resume playing** or **From beginning** when reopened.

### Playback, information and tracks

Supported On Demand playback uses the original player and programme banner. **Info** opens programme information during supported playback. Audio and subtitle selections are routed to the active renderer where supported by the source.

Fullscreen playback controls reveal the original progress bar. While playing, **Play** dismisses a visible bar. When paused, **Play** resumes playback and keeps the bar visible. Normal auto-hide remains available.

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

## Torrents

Enable and configure **Torrents** in Settings, then open it under **Find TV, Movies & Videos**. The optional service uses Jackett, Sonarr, Radarr and Transmission, with a local Jellyfin service for completed media. No torrent indexers are preconfigured; add the sources you want to use. Setup needs internet access and at least 5 GB of free space, with additional space for downloads.

These services install when you enable Torrents on a fresh system. Updates preserve your enabled/disabled preference, indexers, service settings and downloaded media; enabled installations check and repair missing components when the helper starts.

- **Search** finds releases through your configured indexers. Choose a version under **Download**, with size, seeders, leechers and source details available when supplied. Titles and artwork use matched film or series metadata; the original release name remains available in the details.
- **In progress** lists active and queued downloads, with a maximum of four ongoing downloads. **Finished** lists completed items with their available artwork, description, length and size.
- Verified finished films and downloaded episodes managed by Torrents appear automatically in native My Shows, with artwork, metadata, folders, Info and saved Resume position. New completions appear without restarting the interface. This does not add the rest of a Jellyfin library.
- Completed playable items also offer **Watch now → From Downloads** before remote Jellyfin sources. Existing copies and bookmarks are deduplicated in the displayed inventory.
- On Demand Search includes torrents by default. Change **Include Torrents** in its search options to limit results to your media servers. An available torrent is a download option; it is not presented as an already playable stream.

Results and download speeds depend on the configured indexers and available peers. A metadata match or search result does not guarantee that a release can finish downloading or that every file it contains can play.

## Experimental media servers

**Other Media Servers (EXPERIMENTAL)** is off by default. Find it in the project's Settings submenu under **Manage Jellyfin Servers**. Enabling it changes that menu to **Manage Media Servers** and lets you choose **Jellyfin**, **Emby** or **Plex** when adding a connection. Configured providers keep their own names. Turning the option off hides the additional provider settings and stops using those connections without deleting them.

Emby uses its own server address and user credentials. Plex uses its server address and a masked access token. Both adapters support video-library browsing, search, metadata, artwork and playback through the existing player. Plex also handles supported external text subtitles and permitted downloads; its initial adapter does not include Live TV, server-side transcoding, multipart films or embedded/bitmap subtitles.

These adapters were checked with representative authenticated HTTP fixtures and real FFmpeg media transport. They have not been checked against external Plex or Emby installations, so server-version and permission differences may need further fixes. Jellyfin and Local Channels remain the default paths.

## Music, photos and PC media

Jellyfin music/photos and enabled Desktop shares appear in the original Music & Photos interface. Shared PCs use their configured names.

Music uses the original TiVo music player, whose full-screen black background is normal. **Info** opens the track banner during supported playback.

Videos shared from a PC appear under **My Shows → Devices**. Browse that PC, then use **Play** to watch a video or **Transfer** to copy a supported video into My Shows. Keep Desktop running on the sharing PC while you use it.

Other MIPSdvr boxes on the same home network appear there too, without any setup. Opening one asks for access, and the question appears on that box's TiVo Central as **Allow (name)?**. Until somebody chooses **Allow** there, only its name and version are visible. After that you can list and play its finished recordings, or transfer them. Access works in one direction, can be changed under **Settings → Remote Control Setup → Multi-Room Access**, and never allows changing or deleting recordings. Both boxes need build 55 or later.

## Applications

| Application or menu | Availability |
| --- | --- |
| YouTube | Custom full-screen integration with remote playback, thumbs, captions, description and comments controls. Occasional display-frame loss remains. |
| Original TiVo apps | Retired app entries are hidden; the custom YouTube app remains visible. |
| Vudu / Opera TV Store | Retired launchers are hidden, even when their original client files exist. |
| Showcases | Hidden because its original catalogue is empty. Local Home Network Apps can still be added through Add an App. |

The presence of an original app's files or launcher does not establish that its online service accepts the device. Working third-party service accounts and retired-client compatibility are not included with this release.

## Controls and appliance settings

### Remotes and keyboard

**Remote Control Setup** includes **IR Remote Setup** for learning a supported USB receiver's buttons and **Keyboard Binding Setup** for assigning keys. IR and keyboard bindings are kept separately. Repeat handling is included for supported receivers, but receiver compatibility and wake support vary.

**FLIRC USB:** first [pair the remote in FLIRC's own app](https://docs.flirc.io/flirc-usb/Graphical%20User%20Interface/Basic%20Pairing/) on a supported computer. The receiver keeps those pairings and presents them as keyboard keys; an unpaired button sends no key. Pair navigation to arrows, Select to Enter, Back to Backspace and Pause to Space. Other useful shortcuts include T (TiVo), M (My Shows), G (Guide), I (Info), L (Live TV) and P (Play). No separate FLIRC driver is needed by the appliance. Both original and second-generation FLIRC USB IDs are detected. Normal keyboard shortcuts and **Keyboard Binding Setup** work until you save receiver-specific assignments through **IR Remote Setup**. That setup takes priority for the selected receiver; it does not program FLIRC's infrared pairings. FLIRC consumer-control media keys are also supported. These paths have automated event tests; a physical FLIRC receiver has not yet been tested for this release.

The paired Desktop app supplies an on-screen remote as another input method. An authentic Virgin Media UK remote-buttontip selector is not included in this release.

New installs and signed updates also install the official `99-flirc.rules` USB permission rule for both FLIRC receiver generations and their HID interfaces. The FLIRC pairing application remains the vendor's separately licensed utility; install it from FLIRC's Debian instructions when you need to change receiver pairings.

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
| Text-aware thumbnail cropping | Optionally crop artwork around detected lettering; default off. Whole-image fitting remains the fallback. |
| External Storage | Choose storage for **new My Shows downloads**. Existing files stay where they are; this does not migrate all DVR recordings. |
| Reboot to Linux Desktop | Leave appliance use and reboot into the Linux desktop mode. |

Appearance preferences select **Wine Red** or **Blue** independently from **Home & Live (UK)** or **TiVo Central (US)**. An unset preference follows the appliance country; United Kingdom defaults to Wine Red and Home & Live. The original screen widgets, firmware fonts and navigation are retained. Wine Red also covers native playback panels, inactive highlights, functional icons, loading indicators and Please Wait backgrounds. In Wine Red, native popups use opaque black panels with thin plum borders and readable headings, retaining the original background dimming. Signal-retry notifications have a dark plum background with white text. Menu arrows and checkmarks are white, retaining their original shapes and meaningful status colours.

Wine Red inactive highlights shorten only at their right edge to meet the adjacent active bar, preserving native layout and text positions. Original SD Settings and video-format menus use a smooth Wine background, thin plum panel border, red selection and light text, retaining the TiVo logo. Discovery cards use dark backgrounds, grey outlines and light grey labels; focused cards and their expanded preview follow the red theme without the old shine. Miniplayer video stays rectangular, with a separate subtly rounded outline and a faint shadow. These paint changes leave Blue unchanged.

Available menu entries depend on the hardware and configuration. Network and Discovery bar settings are also provided.

Successful settings and subtitle selections use the normal selection sound; genuine failures retain error feedback.

Settings labels display literal ampersands correctly, including **Restart & Refresh Channels**.

Connected, available HDMI/DisplayPort audio takes priority at startup and when outputs change. Other working audio is the fallback. Route changes preserve the existing volume and mute state. Supported keyboard and IR volume/mute buttons control the appliance output with native UI feedback sounds.

Native standby can request host suspend when power management is supported and sleep is enabled. Waking a suspended PC depends on the PC, receiver and USB wake configuration; a TiVo remote cannot be promised to wake every system.

If internet connectivity is absent for ten minutes, the appliance can open its Connect to the Internet page. This helps reconnect the PC; it cannot fix an unavailable Jellyfin server or upstream channel provider.

## MIPSdvr Desktop 0.2.4

Generate the .exe from the MCT's Desktop companion page, open it on a Windows PC on the same network, select your DVR and pair using the code shown by the appliance. Saved pairing credentials are protected for your Windows account.

| Area | Capabilities |
| --- | --- |
| Now Playing | View current activity and artwork, browse recordings exposed by the device, and preview a selected item. Return to Now Playing to restore the current-item preview. |
| What to Watch Now | Browse available On Demand content, inspect details and select episodes or source versions. |
| Item actions | Device-advertised Play on TiVo, Stream on this PC, Transfer to this PC, Watchlist, WishList and Download to TiVo actions. Not every device or item offers every action. |
| TV Guide | Browse channel listings and send a selected channel to the appliance. |
| Torrents | Search the selected DVR's configured indexers, choose a release by quality, size and peer counts, pause or resume downloads, cancel partial downloads, delete finished titles, and stream downloaded videos on the PC. |
| PC Media Library | Add, name, scan, enable, disable and remove movie, TV, music and photo folders; share them with the selected DVR. |
| Remote Control | Use the on-screen remote, keyboard shortcuts and Remote Display. |
| Settings & Messages / Manage | Read device messages, manage saved devices and pairing, configure Discord activity and send compatible update packages for confirmation on the appliance. |
| Apps | Launch supported apps such as YouTube on the appliance. |

Play on TiVo may take several seconds and can briefly open My Shows. Desktop live-channel changes use the original number-key tuning path. PC playback depends on the exposed format and installed Windows codecs; some fragmented streams do not support seeking. Native My Shows browsing, streaming and transfer have not all been verified through Desktop, even though native activity reporting has separate device evidence.

Desktop's Torrents page uses the paired DVR's existing service, indexers and storage. It does not configure a separate torrent client on the PC. Finished series let you choose an available downloaded episode; streaming opens a separate player window. Cancelling a download or deleting a finished title asks for confirmation before removing files from the DVR.

For live programmes without their own artwork, Desktop can fall back to a picture from the currently playing channel, its channel logo, or a channel name/number card. Availability and a matching current playback state determine which is usable.

Desktop also contains discovery, network remote control and supported TiVoConnect recording operations for compatible original TiVo devices. Recording access requires the device's Media Access Key and certificate trust where applicable. Protected recordings can be unavailable, and transferred `.TiVo` files retain their encryption. This does not install MIPSdvr on those devices or establish compatibility with every TiVo model.

**Run in Tray** keeps Desktop available in the Windows notification area when its window is minimized or closed. Open it again from the tray icon, or choose **Exit** there to stop it. **Start on Boot** launches Desktop when you sign in to Windows; with Run in Tray enabled, that startup stays in the tray. Both preferences are saved for your Windows account. Desktop and its notification cards follow the selected appliance's Blue or Wine Red appearance. Recording-start cards use an actual decoded channel frame when available; saved-recording and download cards use available artwork. **Notifications** can report newly observed recording starts, saved recordings and completed downloads, without replaying the existing history when Desktop connects.

### Remote Display

Choose **Remote Control → Remote Display...** to open the DVR's actual screen in a separate window. Menus, overlays and the currently presented video are captured together.

- Targets **30 fps**, at up to **1280Ã—720**, with about **200 ms** of client buffering.
- Keeps a small bounded queue and drops stale queued frames rather than allowing delay to keep growing after a slowdown.
- Shows the measured presentation rate and PC receipt-to-presentation buffering. Capture, network travel and the original stream's latency are additional.
- Supports the usual remote keyboard commands while focused; **F11** toggles full screen, and **Escape** leaves full screen before acting as Back.
- Carries **picture only**. Opening it does not unmute the appliance or change the TV's playback.
- Supports one active display stream per DVR and requires a connected, running appliance display. Closing the window stops capture.

An actual test showed roughly 30 fps with 245 ms of client buffering. This is an observation from the test setup, not a guaranteed total delay on every network.

Desktop 0.2.6 shows the complete visible DVR channel list and its active custom numbers. Repeated list refreshes retain artwork and let slow image requests finish. Only one Desktop instance runs at a time. Left-click the tray icon to show or hide the window; right-click for navigation shortcuts or Exit. Generated executable and taskbar icons use the logo extracted from your VHD, with a cooler Wine Red logo tint.

### Discord activity

**Manage → Discord activity** controls Rich Presence through the Discord desktop client on the same PC. Sharing is enabled for paired devices by default and can be switched off.

The current programme and active recordings can appear together. Idle, offline, unavailable or unpaired states clear the activity. Descriptions, artwork, server addresses, media URLs and account tokens are not included in the shared activity. Activity display on an actual Discord profile has not yet been verified.

## Validation and known limits

This is a user-test release. The current installer is build 61. The following observations describe their measured scope:

| Check | Result |
| --- | --- |
| Full MCT | The recovery payload boots the actual native first-run source-choice screen and configured HD Home from a clean factory image in isolated fixtures. Hardware installation still needs wider testing. The generated Desktop and signed software package are checked before publication. |
| Offline USB setup | The original SD Wi-Fi keyboard was tested through repeated setup-page entries and 90 seconds of idle time without an external connection. Text entry and native navigation continued after the network timeout. This was an isolated firmware test; hardware compatibility still varies. |
| Native DVR | Guide recording, OnePass and auto-recording WishList flows, saved playback and native Live TV controls have on-device evidence. All four native inputs started successfully on the test laptop. |
| VOD cadence | Steady 24 and 29.97 fps samples had no additional audio drops in their measured intervals. |
| Live TV cadence | Settled BBC Two samples held its source 50 fps without additional audio drops. This does not certify every channel. |
| YouTube | A 60 fps sample decoded and transferred all 1,200 frames over about 20 seconds; the display path averaged about 59.2 fps and still replaced occasional frames. |
| Remote Display | Actual appliance picture at about 30 fps, with the shorter client buffer described above. |

Some live feeds still return upstream timeouts or HTTP 503 errors, causing pauses or gaps despite the bounded segment retry. The measured samples above do not certify sustained playback on every channel. Slow additional servers can fail to start media, and provider metadata may be incomplete or incorrect. The full Debian ISO was not downloaded during the downloader's validation; metadata checks and controlled offline transfer/checksum tests were used.

Other open limits include long-running DVR reliability and recording endpoints, subtitle compatibility across providers, complete autoplay validation, sustained disc-image playback, Desktop's native recording inventory/transfer coverage, and legacy app provisioning.

A configured frame-rate target, decoded-frame count and physical display refresh are different measurements. Playback retains source cadence where possible; 24 fps content is not automatically converted into genuine 30 or 60 fps material.

## Planned features

These are planned work, not features included in this release. There is no fixed delivery date.

- Broader Plex and Emby compatibility beyond the initial experimental video-library adapters.
- Broader Android TV APK, hardware, input and playback compatibility beyond the optional integration in build 61.
- Smoother first-speed rewind and faster recovery after seeking.
- More consistent artwork and programme details across Guide exploration, downloads and My Shows, plus clearer availability and bookmark labels.
- Further torrent settings and download-management polish, whole-show and season downloads, and more consistent native Settings navigation.
- Further IR receiver compatibility testing, broader hardware and fresh-install validation, and long-running DVR reliability work.

## Reporting problems

The project was developed with AI assistance. When reporting a problem, include the **MCT build number** (currently **58**), the screen or action, the channel/title and server involved, what happened, and whether it is repeatable. Remove passwords, tokens, pairing credentials and signed media URLs from logs before sharing them.

Native error footers direct you to [GitHub issues](https://github.com/RekuNote/MIPSdvr/issues) and retain the actual error code. Include that code when reporting the problem.
