# OpenTiVo

**Initial release:** OpenTiVo Desktop **0.2.3** · Media Creation Tool **release 25** (`0.1.4+e8bd11c77dd8`)

> **OpenTiVo does not install on TiVo boxes.**
> It turns an ordinary modern **64-bit (amd64/x86-64) computer**, such as an old laptop or a small PC, into a makeshift TiVo. Your TV channels, recordings, movies and shows come from **Jellyfin**.

OpenTiVo is an unofficial fan project and isn't affiliated with TiVo.

---

## What it is

OpenTiVo runs the **original TiVo Premiere software and interface** on a normal PC. You get the real TiVo experience: TiVo Central, My Shows, the guide, the mini guide, the info banner, the sounds and the remote. Behind the scenes, OpenTiVo supplies it with content from your Jellyfin server:

| On the TiVo | Comes from |
|---|---|
| **Live TV & Guide** | Jellyfin Live TV channels and their programme listings (EPG) |
| **On Demand** | Jellyfin movies and TV shows |
| **My Shows** | Your DVR recordings |
| **Music & Photos** | Jellyfin music/photos, plus folders shared from your Windows PCs |
| **My Shows → Devices** | Videos shared from your Windows PCs |

The computer boots straight into the TiVo interface and behaves like a set-top box, including going into standby.

## How it works (briefly)

- The original TiVo software runs on the PC through a **translation layer**, so it thinks it's running on its own hardware.
- **Adapters** connect it to the PC's real hardware: screen, sound, network, Wi-Fi, storage and USB IR receivers.
- **Bridges** connect it to Jellyfin, so channels, listings, recordings and your library appear in the TiVo's own menus.
- A **companion service** lets the OpenTiVo Desktop app on your Windows PC browse, control and share with it over your home network.

---

## What you need

- **A 64-bit (amd64) computer** to become your OpenTiVo, connected to a TV or with its own screen.
  - Wi-Fi or Ethernet.
  - A fresh install sets the computer up as an OpenTiVo, so **back up anything on it first**.
- **A USB stick** for the installer.
- **A Jellyfin server** on your network.
  - Add your movies and TV libraries for On Demand.
  - Set up Live TV (tuner or M3U playlist plus an XMLTV guide) for Live TV and the Guide.
  - **The server must be running whenever you use OpenTiVo.** Set it to start with Windows; Jellyfin's tray app has a Startup apps entry.
- **A Windows PC** to run the Media Creation Tool and, optionally, OpenTiVo Desktop.
- **Optional:** a supported **USB IR receiver** (for example a Windows Media Center/eHome receiver) to use a real remote.

---

## Media Creation Tool (release 25)

`OpenTiVo Media Creation Tool.exe` builds the OpenTiVo USB installer and software updates. It's a single self-contained Windows program.

### Installing OpenTiVo

1. Run **OpenTiVo Media Creation Tool.exe** on your Windows PC.
2. Choose your USB stick and let it write the installer.
3. Boot the target computer from the USB stick.
4. Follow the installer:
   - connect to the internet (Wi-Fi or Ethernet);
   - install OpenTiVo onto the computer.
5. Remove the USB stick and restart. The computer boots into OpenTiVo, then into TiVo Central.
6. In **Settings → OpenTiVo settings**, use **Add Jellyfin Server** to connect your Jellyfin server.

### Updating

- Newer Media Creation Tool releases can produce a **verified USB software update**. Insert it into your OpenTiVo, and the TiVo checks the update and asks you to confirm it.
- **Update mode** keeps your settings, recordings and data.

### Self-check

The tool can check its own bundled files before you use it (`--verify-bundle`). Release 25 passes 153/153.

---

## Using OpenTiVo

### Remote control

- **USB IR receiver:** set it up in **Settings → Remote Control Setup → IR Remote Setup**, and press each button when asked.
  - Most remote types work, including TiVo-style remotes.
  - Holding a button repeats it. Remotes that resend their signal rapidly no longer cause double presses.
- **Keyboard:** **Keyboard Binding Setup** lets you assign keys. Keyboard and IR bindings are kept separately, so setting up one never removes the other.
- **OpenTiVo Desktop** also includes an on-screen remote.

### Live TV and the Guide

- Channels and listings come from Jellyfin Live TV.
- **OK/Select** opens the **mini guide** on the channel you're watching. During My Shows recordings and On Demand titles, it opens on the last channel you picked.
- **Hide Unavailable Channels** (Settings → Channels) hides channels whose streams don't work or that have no listings. If your Jellyfin server is offline, your channels are not all hidden.

### On Demand

- Your Jellyfin movies and shows.
- Titles that Jellyfin's metadata providers couldn't identify (stray uploads, unmatched files) are hidden.

### My Shows

- **My Shows** holds your DVR recordings.
- **Devices** lists your shared Windows PCs. Open one to browse its videos and choose **Transfer** to copy one into My Shows.

### Music & Photos

- Jellyfin music and photos, plus PC folders shared from OpenTiVo Desktop, listed under each PC's own name.
- Music plays in the original TiVo music player, which is a full-screen black page by design. Press **Info** to show the track banner.

### Other

- **Standby:** puts the computer to sleep. The TiVo button wakes it.
- **Settings:** Discovery bar, external USB storage, system lights, network, and the remote setup above.
- **Network:** if the computer has had no internet for 10 minutes, OpenTiVo's **Connect to the Internet** page opens by itself so you can pick a network.

---

## OpenTiVo Desktop (0.2.3)

`OpenTiVo Desktop 0.2.3.exe` is a single Windows program, with nothing to install. Run it on a PC on the same network as your OpenTiVo.

### Getting started

1. Open OpenTiVo Desktop. It searches your local network for TiVo and OpenTiVo devices.
2. Choose your OpenTiVo from the device list (bottom left) and **pair** it when asked.

### Tabs

- **Now Playing**
  - **My Shows** and **What to Watch Now** (On Demand), each with a large preview banner.
  - The banner shows **what the TiVo is playing right now**, with its artwork. If nothing is playing it says "Nothing playing".
  - Click a title to preview it instead. Click **Now Playing** again to go back to what the TiVo is playing.
  - Buttons:
    - **Play on TiVo:** starts the selected recording, title or channel on the TiVo.
    - **Stream on this PC:** watches it on your computer.
    - **Transfer to this PC:** downloads it.
    - **Details:** extra actions such as Watchlist, WishList and Download to TiVo.
- **TV Guide:** your channel listings. **Play on TiVo** switches the TiVo to that channel.
- **PC Media Library:** share folders on this PC (movies, TV shows, music, photos) with your OpenTiVo.
  1. Add your folders.
  2. Click **Share with selected OpenTiVo**.
  3. Your PC then appears under its real name in the TiVo's **Music & Photos** and **My Shows → Devices**.
  - Turning a folder off or removing it stops sharing it.
  - Keep OpenTiVo Desktop running while you're using what you've shared.
- **Settings & Messages:** messages and software updates from your OpenTiVo.
- **Remote Control:** an on-screen TiVo remote. Keyboard shortcuts work while this tab is open.
- **Apps / Manage:** launch apps such as YouTube on the TiVo, and manage saved devices.

### Artwork

Thumbnails use the **same 4:3 artwork the TiVo shows**. For live TV, if a programme has no artwork, OpenTiVo uses, in order:
1. a snapshot of the TiVo's picture, if that channel is the one playing;
2. the channel's logo;
3. a card showing the channel number and name.

---

## Known limitations & additional info (initial release)

- **Jellyfin must be running** for Live TV, the Guide and On Demand.
- Titles from a slow or remote extra Jellyfin server may fail to start.
- **Play on TiVo** can take several seconds. The TiVo may briefly open My Shows first.
- Live **channel changes from the Desktop app** use the TiVo's own number keys, so the TiVo shows Live TV first.
- **PCs only appear on the TiVo while OpenTiVo Desktop is running** on them.
- If your router is slow to give the computer a network address after a restart, OpenTiVo waits and connects once it does. In the meantime, Live TV and On Demand are unavailable.
- OpenTiVo was built with **AI assistance**. That's not how I usually work, so I want to be upfront about it. Test it yourself, and report anything that doesn't behave as described.
