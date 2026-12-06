# Lenovo Smart Clock gen 1 (CD-24501F, "cube"): manual steps

These are the same steps `lck setup` runs, in the same order. Each step says what to do and **how to check it
worked**: don't go on until the check passes. The guided tool does all of this for you; use this page if you'd
rather do it by hand, or if you're an AI agent following along.

> [!CAUTION]
> This unlocks verified boot and rewrites partitions. **You need a full backup taken before unlocking**
> (step 2): unlocking wipes the clock's user data, and step 5 rebuilds it from that backup. A clock that was
> unlocked without a backup isn't supported.

**Conventions:**
- Commands run on a Linux computer, in a terminal, from this repo's folder. `adb` and `fastboot` are Google's
  [platform-tools](https://developer.android.com/tools/releases/platform-tools). Third-party tools are pinned in
  [`manifest.json`](../../manifest.json).
- **Power:** the clock runs on its round barrel plug, not USB. With USB alone the chip stays off.
- **Cable:** USB **A-to-A**, straight-through (no chip in the middle), into the clock's USB port. USB 2 or 3; the
  clock uses the USB 2 data pins. Its USB 3 pins carry a low-voltage UART instead (see
  [the guide](../../docs/GUIDE.md#the-usb-cable)).
- **Modes.** The screen stays **dark** in all of them. Unplug the barrel power, hold the button(s), plug the power
  in. Find the mode from the USB device list (`lsusb`):
  - **fastboot:** hold **VOLUME UP**, keep holding about 10 seconds (it passes through BROM at 3 to 5). `0bb4:0c01`.
  - **BROM:** hold **VOLUME UP**, about 5 seconds, with mtkclient already waiting (it keeps the clock there).
    `0e8d:0003`. Both volume buttons also work. VOLUME DOWN alone gives the preloader, `0e8d:2000`, which
    mtkclient handles badly on this clock: unplug and try again. A clock left held by an earlier mtkclient session
    shows `0e8d:2001`: unplug its power before the next session, or it reads 0 bytes.
  - One mtkclient command per BROM power-cycle. Several commands go in one with `mtk.py multi "a;b"`.
  - The clock never shows up as adb on USB: under Android its port is host-only. adb runs over Wi-Fi.
- **LK's fastboot hangs** on the `getvar` queries the stock `fastboot` client sends before a flash. Flash with
  `fbmulti.py`, and start it first, then enter fastboot: it waits up to 5 minutes for the clock.
- **Never write** the preloader, `lk_*`, `tee_*`, `oem_bootloader_*`, `seccfg`, `proinfo`, `nvram`, `kb`,
  `dkb` or the GPT. `oem_bootloader` is LK's device-tree table: anything else there hangs the clock in the
  preloader.

## 1. `prerequisites`: this computer and the tools

- About **20 GB free**, `e2fsprogs` (`debugfs`, `e2fsck`), `img2simg` (`android-sdk-libsparse-utils` on Debian and
  Ubuntu, `android-tools` on Arch and Fedora), `zstd` and libusb-1.0.
- USB access without root: [docs/LINUX.md](../../docs/LINUX.md), step 3.
- Download and check: platform-tools, [uv](https://github.com/astral-sh/uv), mtkclient, the AVB unlock zip,
  `at_auth_unlock.py`, `fbmulti.py`, Simple Keyboard, Magisk and Kiosk Satellite. (By hand on Linux,
  `img2simg` plus S7ruc7ureV01d's `sparsesplit.py` make equivalent sparse pieces to `lck.sparse.write_pieces`.)
- mtkclient runs with `uv run --python 3.12 --with pyusb --with pycryptodome --with pycryptodomex --with colorama
  --with pyserial --with keystone-engine --with capstone --with unicorn python mtk.py ...` (its own
  `requirements.txt` pulls in a GUI you don't need).

**Check:** `debugfs -V`, `img2simg` (prints usage), `zstd -V`, `adb version`.

## 2. `backup`: the whole clock, before unlocking

In BROM, from a new folder, in one session:

```bash
python mtk.py multi "rf full_user.bin;r preloader boot1.bin --parttype boot1;r preloader boot2.bin --parttype boot2"
```

The whole user area (every partition, **userdata included**) takes about 35 minutes. Then:

```bash
head -c 17408 full_user.bin > gpt.bin
sha256sum full_user.bin > SHA256SUMS
zstd -T0 -10 --long=27 full_user.bin -o full_user.bin.zst && zstd -t --long=27 full_user.bin.zst
sha256sum full_user.bin.zst gpt.bin boot1.bin boot2.bin >> SHA256SUMS
rm full_user.bin
```

`lck backup` does the same at any time, for example before trying something new.

**Check:** `gpt.bin` holds 29 partitions ending in `userdata`; `zstd -t` passes. **Keep the backup private.**
It holds the clock's own keys and your Wi-Fi password.

## 3. `unlock`: bootloader and verified boot

In fastboot:

```bash
fastboot flashing unlock
python at_auth_unlock.py -v cube_unlock_credentials_v2.zip     # from Cube-AVB-factory-Unlock.zip
```

**Check:** `fastboot getvar unlocked` is `yes`; `getvar at-vboot-state` shows `avb-locked: 0`
(`bootloader-locked: 1` stays, that's normal). Unlocking wiped userdata.

## 4. `images`: the stock slot set

Split the backup into partitions with its own partition table. Pick the stock slot whose build matches the
backup's userdata: `ro.build.id` from each slot's system (`debugfs -R "cat /system/build.prop" system_a.bin`),
and the fingerprint in userdata's `/system/packages.xml` (after `e2fsck -fy` on a copy). On the first clock that
was slot B, `OIMK.211005.001`.

From that slot: `boot`, `vendor`, `vbmeta`, `system`, `oem`. Keep the stock `boot` as `boot-stock.img`: it's the
undo for step 9. Make sparse pieces of the big ones:

```bash
python -c "from lck.sparse import write_pieces; write_pieces('system_b.bin', 'system_chunk', 94371840)"
python -c "from lck.sparse import write_pieces; write_pieces('oem_b.bin', 'oem_chunk', 94371840)"
```

**Check:** each piece's sparse header declares no more than its partition's size
(`python -m lck.sparse gpt.txt system_a system_chunk.*`, with mtkclient's `printgpt` output).

## 5. `userdata`: switch on adb over Wi-Fi, offline

**First, before the backup (step 2), the clock must be booted and connected to a Wi-Fi that works now** (the Google
Home app sets that up): once Android runs, the clock's USB is host-only, so after the flash the only way in is
Wi-Fi, and the only network it knows is the one in its user data. A network it saved once isn't enough. `lck`
asks this as a YES/NO in step 1; NO means the name and password are typed in, and added to the user data here.
As a check: `debugfs -R "cat /misc/wifi/WifiConfigStore.xml" userdata_copy.img | grep -c '<Network>'` (after
`e2fsck -fy` on a copy) must be 1 or more. If it's 0, either set the clock up with the Google Home app and back it
up again, or add a WPA2 network to the copy: `lck.userdata.add_wifi(img, name, password)` writes one entry in the
shape Android Things 8.1 uses (owner 1000:1000, mode 0600, label `wifi_data_file`). **Untested on a clock:** the
tool's own way of adding it, found needed in e2e run 5. If a typed network was wrong, the clock starts but has no
IP address: rebuild this step's image from the backup with the right details and flash only `userdata` again
(`lck` offers this at the address question: type wifi).


```bash
cp --sparse=always userdata.bin userdata_things.img
e2fsck -fy userdata_things.img                     # replays the journal; exit code 1 is fine
python -m lck.userdata userdata_things.img ~/.android/adbkey.pub
truncate -s $((1310294*4096)) userdata_things.img  # whole blocks only
e2fsck -fn userdata_things.img
python -c "from lck.sparse import write_pieces; write_pieces('userdata_things.img', 'userdata_chunk', 94371840)"
```

This switches on adb over Wi-Fi with your computer's key, and switches off RescueParty. The clock reconnects to
the Wi-Fi saved in the backup; if that network is gone, it has no network and no adb.

**Check:** `e2fsck -fn` is clean. `userdata_things.img` holds your Wi-Fi password: don't share it.

## 6. `misc`: boot slot A, block updates

```bash
python -m lck.misc misc.bin misc.img
```

Slot A gets priority 15 with 3 tries, slot B stays the fallback, and the update channel becomes `none-channel`,
so Google can't install an update over slot B.

**Check:** it prints `slot A Slot(priority=15, tries=3, successful=False)` and `channel none-channel`.

## 7. `flash`: slot A, userdata, misc

Start this, **then** put the clock in fastboot:

```bash
python fbmulti.py boot.img=boot_a vendor.img=vendor_a vbmeta.img=vbmeta_a \
  system_chunk.0=system_a system_chunk.1=system_a system_chunk.2=system_a system_chunk.3=system_a system_chunk.4=system_a \
  oem_chunk.0=oem_a oem_chunk.1=oem_a oem_chunk.2=oem_a \
  userdata_chunk.0=userdata userdata_chunk.1=userdata \
  misc.img=misc
```

`misc` goes last: if anything before it fails, the clock still starts slot B.

**Check:** `ALL DONE`, about 4 minutes. Then unplug and replug the power with no buttons held. The first start
takes a few minutes.

## 8. `connect`: adb over Wi-Fi

Find the clock's address in your router's list of devices (it may show as "Android"), then
`adb connect <clock-ip>:5555`. On the clock itself: swipe up from the bottom, the gear (Settings), About device,
IP address. Always pass `-s <clock-ip>:5555`, so nothing else connected is touched.

**Check:**
- `adb -s <clock-ip>:5555 shell getprop ro.product.device` → `mt8167s_som`
- `... getprop ro.boot.slot_suffix` → `_a`
- `... update_engine_client --show_channel` → `none-channel`

## 9. `root`: Magisk

Root comes before switching Google off: keeping Cast off needs it (step 13). Most people expect root anyway. The clock has no userdebug build, so the Smart Display's `adb root` route doesn't exist
here, and **`adb disable-verity` would likely stop it starting** (LK refuses a vbmeta with verity flags set).
Magisk patches only `boot_a`; system and verity stay untouched.

1. Patch the stock boot image (`boot-stock.img` from step 4) **on the clock**, as the Magisk app does: push
   Magisk v31.1's `assets/boot_patch.sh`, `assets/util_functions.sh` and its `lib/armeabi-v7a/` binaries
   (`libmagiskboot.so` as `magiskboot`, and so on, plus an empty `stub.apk`) to `/data/local/tmp/lck-magisk`,
   then run `KEEPVERITY=true KEEPFORCEENCRYPT=true LEGACYSAR=true sh boot_patch.sh boot.img` there and pull
   `new-boot.img`. `LEGACYSAR` matters: LK always passes `skip_initramfs`, and Magisk's kernel patch turns it into
   `want_initramfs` so its ramdisk loads.
2. Flash only `boot_a`: start `python fbmulti.py new-boot.img=boot_a`, then enter fastboot. Power-cycle.
3. `adb install Magisk-v31.1.apk`. If Cast's setup screen ("Link Account" or "Updating 0%") keeps covering
   other apps, take it away first: `adb shell pm disable-user --user 0 com.google.android.apps.mediashell`, then
   `adb shell am force-stop com.google.android.apps.mediashell` (step 13 disables it for good anyway). Open Magisk. It shows **Requires Additional Setup**: tap OK; the clock
   restarts. Until then `magiskd` rejects every `su`.
4. Run `adb shell su -c id` once (it's rejected and logged), then in Magisk's **Superuser** tab tap **+**, tick
   **Shell**, and tap the back arrow (top left): Shell is then listed with its switch on. Avoid the Modules tab's file picker: it has no way out on the clock's screen (`adb shell input keyevent
   KEYCODE_BACK` twice gets out). Close the "patch" popup: boot is already patched.

**Check:** `adb shell magisk -v` prints `31.1:MAGISK:R`; `adb shell su -c id` prints `uid=0(root)`;
`pidof com.google.android.things.sparrow.oem` prints a number.

## 10. `volume-keys`: the volume buttons

The buttons are GPIOs, not key events: **VOLUME UP is GPIO 429** and **VOLUME DOWN is GPIO 576** (the PMIC's key
pin), both `1` while pressed; the mic switch is GPIO 410. Android Things' `sparrow.oem` exports them and hands them
to a Google listener that doesn't run on the converted clock, so the buttons did nothing (`getevent` shows no key
for either). The Smart Display tool's helper, **VolKeys** (`assets/volkeys/VolKeys.java`, built into
`assets/volkeys/ks-volkeys.jar` by `scripts/build-volkeys.sh`), watches the two pins and injects volume keys
through InputManager: 5% a press, repeating while held. The display starts it from `/system`; here it's a
**Magisk module** whose `service.sh` Magisk runs as root at every start, so the stock system image isn't touched.

By hand, to try it once (Ctrl-C stops it):

```bash
adb push assets/volkeys/ks-volkeys.jar /data/local/tmp/ks-volkeys.jar
adb shell "su -c 'CLASSPATH=/data/local/tmp/ks-volkeys.jar app_process /system/bin ks.VolKeys /sys/class/gpio/gpio429/value /sys/class/gpio/gpio576/value'"
```

The tool installs `/data/adb/modules/lck-volkeys` (`module.prop`, `service.sh`, `ks-volkeys.jar`; the script is in
`lck/volkeys.py`), starts it, and asks you to press each button. Undo: remove **Volume buttons (lck)** in the
Magisk app's Modules tab, then restart.

**Check:** `adb shell ps -A -o ARGS | grep ks.VolKeys` lists it, and each press moves
`adb shell settings get system volume_music_speaker` by 5. Tested on a clock: up, down, and held.

## 11. `timezone`: the clock's time zone

The clock keeps the zone it had under Google's setup (`persist.sys.timezone`). To change it, as root, then restart:

```bash
adb shell "su -c 'setprop persist.sys.timezone America/Edmonton'"
```

Pick a name from the IANA database (the tool checks it against `assets/tzdata/tzdata`). The dashboards' browser
has its own older rules: see [TIMEZONES.md](../../docs/TIMEZONES.md).

**Check, after a restart:** `adb shell getprop persist.sys.timezone` prints the zone.

## 12. `tzdata`: current time zone data

The clock's time zone data is a 2021 edition. The tool brings the current IANA data, built in Android 8's format
(`assets/tzdata/tzdata`, made by `spikes/tzdata/build_tzdata.py`), and installs it as a **Magisk module**, so the
stock system image isn't touched: Magisk mounts the file over `/system/usr/share/zoneinfo/tzdata` at every start.
The file must carry the `system_file` label, or apps can't read it.

```bash
adb push assets/tzdata/tzdata /data/local/tmp/lck-tzdata
printf 'id=lck-tzdata\nname=Time zone data (lck)\nversion=2026f\nversionCode=1\nauthor=lck\ndescription=Current IANA time zone data\n' > module.prop
adb push module.prop /data/local/tmp/lck-tzdata.prop
adb shell "su -c 'mkdir -p /data/adb/modules/lck-tzdata/system/usr/share/zoneinfo && cp /data/local/tmp/lck-tzdata /data/adb/modules/lck-tzdata/system/usr/share/zoneinfo/tzdata && cp /data/local/tmp/lck-tzdata.prop /data/adb/modules/lck-tzdata/module.prop && chmod 644 /data/adb/modules/lck-tzdata/system/usr/share/zoneinfo/tzdata /data/adb/modules/lck-tzdata/module.prop && chcon -R u:object_r:system_file:s0 /data/adb/modules/lck-tzdata/system && rm /data/local/tmp/lck-tzdata /data/local/tmp/lck-tzdata.prop'"
adb reboot
```

Undo: remove **Time zone data (lck)** in the Magisk app's Modules tab, or delete `/data/adb/modules/lck-tzdata`,
then restart.

**Check, after the restart:** `adb shell head -c 12 /system/usr/share/zoneinfo/tzdata` prints `tzdata2026f`.
**Not yet tried on a clock:** the same file worked on the Smart Display (Android Things 8.1, like the clock),
written straight over `/system` there.

## 13. `degoogle`: Cast, Assistant, check-ins

Cast (`mediashell`) and Assistant core are **persistent** apps: `disable-user` alone doesn't stop them, Android
starts them again at boot, and Cast grew to about 594 MB of the clock's 1 GB, starving WebView until Kiosk
Satellite was killed. **Uninstalling Cast for user 0 doesn't last:** it answers `Success`, but in e2e runs 2 and 3
Cast was back for user 0 after the next restart, whether or not it was disabled first and with or without a
restart between. What lasts, with root (step 9): a Magisk boot script that mounts an empty folder over Cast's app
folder before Android looks there. Note the quotes: `su -c` must get the whole command as one argument, or only
its first part runs as root.

```bash
cat > hide-cast.sh <<'EOS'
#!/system/bin/sh
# lck: hide Cast from Android. Undo: delete this file and /data/adb/empty-cast, then restart.
mkdir -p /data/adb/empty-cast
mount -o bind /data/adb/empty-cast /oem/app/com.google.android.apps.mediashell
EOS
adb push hide-cast.sh /data/local/tmp/
adb shell "su -c 'mkdir -p /data/adb/post-fs-data.d /data/adb/empty-cast && cp /data/local/tmp/hide-cast.sh /data/adb/post-fs-data.d/ && chmod 755 /data/adb/post-fs-data.d/hide-cast.sh && rm /data/local/tmp/hide-cast.sh'"
for p in com.google.assistant.launcher com.google.assistant.core com.google.android.things.checkin \
         com.google.android.things.customcheckin com.google.android.apps.mediashell; do
  adb shell pm disable-user --user 0 $p
done
adb reboot
```

Undo Cast: delete `/data/adb/post-fs-data.d/hide-cast.sh` and `/data/adb/empty-cast`, restart, then
`adb shell pm enable com.google.android.apps.mediashell`.

Until Kiosk Satellite is installed (step 15), the screen stays blank or shows four dots: Assistant's home screen
is off. Swiping up still opens the settings.

**Never disable** `com.google.android.things.sparrow.oem`: on the clock it drives the light sensor and volume keys.

**Check, after the restart:** `adb shell pm list packages com.google.android.apps.mediashell` prints nothing;
`adb shell pidof com.google.android.things.sparrow.oem` prints a number.

## 14. `keyboard`: an on-screen keyboard

The clock's Android Things has **no input method at all**, so text fields on the screen can't be typed into.
Install [Simple Keyboard](https://github.com/rkkr/simple-keyboard) (release 149, pinned in the manifest):

```bash
adb install -r simple-keyboard-149.apk
adb shell ime enable rkr.simplekeyboard.inputmethod/.latin.LatinIME
adb shell ime set rkr.simplekeyboard.inputmethod/.latin.LatinIME
```

**Check:** `adb shell settings get secure default_input_method` prints
`rkr.simplekeyboard.inputmethod/.latin.LatinIME`.

## 15. `kiosk-install`: Kiosk Satellite

Download the newest `*armeabi-v7a.apk` from Kiosk Satellite's releases. Check its digest (release API) and its
signing certificate `2a77134ce11f65ba9d08bed669fdcb742a25633c5665a6135aeca30040b068fc`
(`apksigner verify --print-certs`). Then `adb install -r -g kiosk-satellite-VERSION.armeabi-v7a.apk`.

**Check:** `adb shell pm path me.jxl.kiosk_satellite` prints a `package:` line.

## 16. `kiosk-grants`: permissions and device owner

```bash
adb shell appops set me.jxl.kiosk_satellite REQUEST_INSTALL_PACKAGES allow
adb shell appops set me.jxl.kiosk_satellite WRITE_SETTINGS allow
adb shell appops set me.jxl.kiosk_satellite SYSTEM_ALERT_WINDOW allow
adb shell appops set me.jxl.kiosk_satellite GET_USAGE_STATS allow
adb shell dumpsys deviceidle whitelist +me.jxl.kiosk_satellite
adb shell cmd notification allow_listener me.jxl.kiosk_satellite/.MediaSessionListener
adb shell dpm set-active-admin me.jxl.kiosk_satellite/.KioskAdminReceiver
adb shell dpm set-device-owner me.jxl.kiosk_satellite/.KioskAdminReceiver
```

**Check:** `adb shell dumpsys device_policy` shows Kiosk Satellite under `Device Owner`.

## 17. `kiosk-settings`: setup wizard and settings

1. Go through Kiosk Satellite's setup wizard on the clock or at `http://<clock-ip>:2324`, and press **Finish**.
2. Turn on "Act as the home screen" (`home.enabled`). Without it, Android falls back to the Things launcher.
3. Turn on Kiosk Satellite's **forced landscape** override if it comes up sideways on the clock's portrait panel.
4. Set the mic gain (Screen & Audio → Microphone settings, or `audio.mic_gain_db`) to **+24 dB**. The tool
   does this itself, through Kiosk Satellite's remote admin. The clock's mic chip (a TI ADC on I2C bus 1, address
   0x1b) runs at 0 dB, and Google's own sound processing is gone, so at the default (+8 dB) the wake word only
   worked from about a foot away.

**Never edit the app's settings file directly**, and never `pm clear` it.

**Check:** `adb shell cmd package resolve-activity --brief -a android.intent.action.MAIN -c
android.intent.category.HOME` ends with `me.jxl.kiosk_satellite/...`; Kiosk Satellite's Microphone settings
show +24 dB; the light sensor changes brightness and the
volume keys change the volume (Lenovo's Things app handles both).

## 18. `casting-helper`: Casting Helper plugin

[Casting Helper](https://github.com/TRusselo/kiosk-satellite-casting-helper) is a Kiosk Satellite plugin that
lets phones and computers cast video and music to the clock.

**GitHub first:** signed in as below, `setPluginsEnabled`, `previewPluginRepository` with
`https://github.com/TRusselo/kiosk-satellite-casting-helper`, `installPluginRepository` (trusted) with the
preview's `previewId`, then `enablePlugin`, as in step 19. Kiosk Satellite takes the newest release and checks it
for updates later. A copy already installed from the repository and switched on is left alone.

**Fallback, if that fails:** the self-hosted
[ZIP](https://gitlab.tiered.top/api/v4/projects/3/packages/generic/casting-helper/latest/casting-helper.zip),
which the tool downloads with its other tools. A ZIP install gets no update checks. If that download fails, the
fallback is skipped without a word.

Kiosk Satellite installs a plugin only through its remote API, signed in. With root, the tool reads the secret
Kiosk Satellite signs its logins with (`flutter.ks.secret.remote_auth` in
`/data/data/me.jxl.kiosk_satellite/shared_prefs/FlutterSharedPreferences.xml`), signs a 10-minute token, and
calls the remote API on `http://<clock-ip>:2324/api/commands/`; the fallback calls `setPluginsEnabled`,
`installPlugin` (trusted) and `enablePlugin`.
No admin password is asked. If the install fails, the tool says so in one line and setup goes on: install the ZIP
by hand in **Plugin Manager > Install from ZIP**.

**Check:** Plugin Manager lists Casting Helper, switched on; a phone's cast button shows the clock.

## 19. `clock-touch`: Lenovo Clock Touch plugin

[Lenovo Clock Touch](https://github.com/TRusselo/lenovo-clock-touch) is a Kiosk Satellite plugin that turns taps,
slams, shakes and positions (face down, left side, right side) read from the clock's accelerometer into Kiosk
Satellite gesture triggers, and can turn the screen when the clock is stood on its side.

1. Allow Kiosk Satellite in Magisk, for good: the plugin's root helper runs `su` from Kiosk Satellite. The tool
   reads Kiosk Satellite's uid (`stat -c %u /data/data/me.jxl.kiosk_satellite`, as root) and writes the row
   Magisk's Superuser tab would: `magisk --sqlite "INSERT OR REPLACE INTO policies
   (uid,policy,until,logging,notification) VALUES(<uid>,2,0,1,1)"`. By hand: Magisk, Superuser, + (add), Kiosk
   Satellite.
2. Install it from its repository, signed in to the remote API as in step 18, the same calls as Casting Helper's: `setPluginsEnabled`,
   `previewPluginRepository` with `https://github.com/TRusselo/lenovo-clock-touch`, `installPluginRepository`
   (trusted) with the preview's `previewId`, then `enablePlugin`. Kiosk Satellite downloads the repository's
   newest release and checks its SHA-256 itself, so nothing is downloaded on the computer. Only a repository
   install gets Kiosk Satellite's update checks: a ZIP install never does.

If either fails, the tool says so in one line and setup goes on. By hand: open
<https://kiosksatellite.com/redirect/plugin/?repository=TRusselo/lenovo-clock-touch> and choose **Trust and
install**.

**Check:** `magisk --sqlite "SELECT policy FROM policies WHERE uid=<uid>"` (as root) says `policy=2`; Plugin
Manager lists Lenovo Clock Touch, switched on, and its settings page shows taps in the Tap Tester.

## 20. `verify`: final check

**Check:** slot `_a`, channel `none-channel`, Kiosk Satellite is device owner, Cast isn't running and Lenovo's
Things app is.

## Change the Wi-Fi

`lck wifi` puts a converted clock on another network, or gives it a new password, without setting up again
([guide](../../docs/GUIDE.md#changing-the-clocks-wi-fi)).

- **Clock on Wi-Fi:** by hand, in `adb shell` (no root): `am startservice -n
  com.google.wifisetup/.WifiSetupService -a WifiSetupService.Connect -e ssid 'NAME' -e passphrase 'PASSWORD'`.
  A wrong password fails after about 30 seconds and the clock goes back to its old network by itself.
  **Check:** `logcat -d -s WifiSetupService:I` says `connecting to NAME succeeded`, and `dumpsys wifi` shows
  `mWifiInfo SSID: NAME`.
- **Clock off Wi-Fi:** in BROM, read `userdata` (about 20 minutes at 4 MB/s); `e2fsck -fy`; replace
  `/misc/wifi/WifiConfigStore.xml` with only the new network (owner 1000:1000, mode 0600, label
  `u:object_r:wifi_data_file:s0`); `e2fsck -fn`; flash it back as sparse pieces in fastboot (about 20 seconds).
  Only the new network is kept: with two saved networks in range, the clock may join either.
  **Check:** after a restart, `dumpsys wifi` shows `mWifiInfo SSID: NAME`.
- **A fixed address** (asked after the password, in setup too; Enter keeps it automatic): the network's
  `<IpConfiguration>` gets `IpAssignment` `STATIC`, `LinkAddress`, `LinkPrefixLength`, `GatewayAddress` and a
  `DNSServers` string array. Over USB it goes into the user data with the network. Over Wi-Fi, Google's service
  only does DHCP, so it joins first, then root rewrites `/data/misc/wifi/WifiConfigStore.xml` (owner 1000:1000,
  mode 0600, `restorecon`) and the clock restarts on the fixed address.
  **Check:** `ip -4 addr show wlan0` shows the address.

## Restore

**Never factory reset the clock to go back.** A reset while it's online unlinks it from your Google account on
Google's side, and no restore can undo that: the clock then sits on Google's setup screen, and Cast's setup keeps
opening over other apps. Use `lck restore`. To get the stock clock face back after a reset, set the clock up again
in the Google Home app.

- **A backup, back on its own clock:** `lck restore backup/clock.zip`. It reads the clock's partition table in
  BROM first and stops unless the disk GUID and layout match the backup. Then, in BROM again, it writes `boot`,
  `vbmeta`, `vendor`, `system` and `oem` on both slots, `misc`, `frp`, `metadata` and `userdata`. It never writes
  the bootloader chain or the clock's keys and calibration. The bootloader stays unlocked.
- **Back to the converted clock before root:** flash `boot-stock.img` to `boot_a` with `fbmulti.py`.
- **Back to whatever is on slot B (Alpine, for example):** `python fbmulti.py cmd:set_active:b`, then enter
  fastboot.
