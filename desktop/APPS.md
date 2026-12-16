# DVR apps

Apps lists the selected paired DVR’s installed applications. Android TV apps
offer **Open on DVR**, **Uninstall**, and **About**. YouTube is part of OpenTiVo;
**Hide** and **Show** control its entries in TiVo Central and My Shows without
removing it or stopping playback.

About includes version and package details, Android permissions, force stop,
defaults, and storage. Clear data and uninstall require confirmation. Clear
cache uses Android’s per-app cache command; it never falls back to clearing
data. Android-managed permissions remain read-only. App controls target only
registered Android TV applications for user 0, through the owned runtime.

Drop one `.apk` file anywhere on Desktop to upload it for review. The confirmation
shows its icon (when supported by the APK inspector), name, package identifier,
version, selected DVR, and compatibility. Uploading does not install it. Install
starts a separate job bound to the reviewed SHA-256, package, and DVR identity.
Cancelling discards the private uploaded copy. Unsupported artwork uses an app
placeholder; APK labels and icons are not proof of publisher identity.

Android functions require the optional Android TV platform (`android_apps`,
`android_runtime`, `android_upload`, and `android_install_jobs`). Appliances
without that platform retain built-in app visibility controls and report
Android installation as unavailable. Desktop app inspection does not start
or restart the TiVo runtime, open Android’s TV surface, or leave a dormant
Android container awake.
