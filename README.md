![Radio-Active — Programming facility for Linux / Android, created by N4ZXI](static/splash.webp)

# Radio-Active for Linux and Android (Beta)

> **Beta software.** Radio-Active is in beta. Only a limited set of radios has been tested so far, and that set is growing. Ready models have a real driver; reference models are listed for future support and cannot be read or written yet. The current beta runs as a Linux web app and as a sideloadable Android APK. The Android USB bridge was tested with a physical TIDRADIO TD-H3 (Unlocked) over a CH340 USB OTG cable.

Radio workbench for programmable radios. A local web app for programming radios from Linux or an Android tablet. It supports the TIDRADIO TD-H3 (stock firmware) with a built-in driver, and on Linux it uses the CHIRP package installed on your system as a real driver engine for the CHIRP-supported clone radios listed below. Plug in the USB programming cable, open the app, and read, edit, write, and verify the radio.

## Download and run

Download the latest release from GitHub:

https://github.com/N4ZXI/radio-active/releases

Extract the archive, then run:

```bash
./run.sh
```

Or clone the repository:

```bash
git clone https://github.com/N4ZXI/radio-active.git
cd radio-active
./run.sh
```

This opens `http://127.0.0.1:8765/` in your browser. Keep the terminal open while you use the app.

On Linux desktops, `./tools/install_desktop_shortcut.sh` creates a desktop shortcut that starts the app and opens it in your browser.

## Android app (APK)

The Android app shows the same web interface in a WebView and runs the Flask server on the tablet at `127.0.0.1` (loopback only). It includes the built-in TD-H3 driver, a bundled copy of the CHIRP core and the AnyTone AT-778UV / AT-778UVII / AT-779UV drivers (`vendor/chirp`), and a native USB-host bridge for the CH340/CH341 programming cable. Other CHIRP-backed models are not bundled on Android, so they are hidden there.

A release-signed build is at `dist/radio-active-0.2.6.apk`. To build from source you need JDK 17 or newer, Android SDK platform 34 with build-tools 34, and Python 3.12.

Debug build (uses the debug key):

```bash
cd android
./gradlew assembleDebug
```

Release build (uses the release key; see **Release signing** below):

```bash
cd android
./gradlew assembleRelease
```

The debug APK is written to `android/app/build/outputs/apk/debug/app-debug.apk` and the release APK to `android/app/build/outputs/apk/release/app-release.apk`. `android/local.properties` must point to your Android SDK (`sdk.dir=...`). The first build downloads Gradle, Chaquopy, and the Python packages, so it needs internet access; later builds use the Gradle cache.

Install it on a tablet with USB debugging enabled:

```bash
adb install -r dist/radio-active-0.2.6.apk
```

Or copy the APK to the tablet and open it to sideload.

To use a TIDRADIO TD-H3 or an AnyTone AT-778UV / AT-778UVII / AT-779UV:

1. Connect the radio with the CH340 programming cable and a USB-C OTG adapter, then switch the radio on.
2. Open **Radio-Active**. If the cable is attached, Android asks for USB access the first time; tap **Allow**.
3. Tap **Continue to Radio-Active**. For an AnyTone, select the AT-778UV, AT-778UVII, or AT-779UV model, then tap **Detect Radio**.

Android notes:

- **Save Config**, **Save Layout**, **Save Model Template**, and CSV exports go to `Downloads/Radio-Active/` on Android 10 and newer, and to the app's Downloads folder on older versions. If the same name exists, Android adds ` (1)` to the new file.
- Local model files you import are kept in the app's private `models` folder and are not overwritten when the app starts or updates. Bundled models are updated with each APK.
- At startup the app checks GitHub Releases for a newer APK. If one is available, it offers to download and install it. Android shows its own install confirmation, and may show a Play Protect prompt or ask for your screen lock. Choose **Later** to keep using the current version. Use `adb install -r` to install an APK by hand.
- Detection and radio read/write stay offline. ZIP, Local FM, and Local Air lookups still need internet access.
- Release builds are signed with the release key; debug builds use the debug key. Android only installs an update signed with the same key as the installed app. Use the release-signed APK for published updates.

### Release signing

Release builds read the signing key from `android/keystore.properties` and the keystore file it names (default `android/keystore/radio-active-release.jks`). Both are gitignored and excluded from source archives made by `tools/package_release.sh`. The properties file has these entries:

```properties
storeFile=keystore/radio-active-release.jks
storePassword=...
keyAlias=radio-active
keyPassword=...
```

`./gradlew assembleRelease` stops with an error if `android/keystore.properties` or the keystore file is missing. Keep the keystore and password safe and use the same key for every release. If you lose the key, users must uninstall the app before they can install a new APK. The local release certificate SHA-256 fingerprint is `6F:C7:F2:13:1D:1B:C6:9F:EF:EB:E0:25:B5:8A:14:8E:E9:94:65:09:6A:97:14:88:23:13:54:BA:E8:60:C3:7F`.

### Automatic updates

Each time `./run.sh` starts, Radio-Active checks GitHub Releases for a newer version. If one exists, it downloads it and updates the app before the server starts. If the computer is offline or the check fails, the current version starts normally. To skip the check, run `RADIO_ACTIVE_NO_UPDATE=1 ./run.sh`. The update check needs internet access only at startup; radio detection, local models, editing, and radio read/write stay offline.

The Android app checks the same GitHub Releases list at startup and offers to download and install a newer APK. It only offers a release that has an `.apk` asset. To publish an Android update, create a GitHub release with a tag in the `vX.Y.Z` or `X.Y.Z` form and attach an APK built with `versionName` `X.Y.Z` and a higher `versionCode` than the installed app:

```bash
cd android
./gradlew assembleRelease -PappVersion=X.Y.Z -PappVersionCode=N
```

Attach the resulting `android/app/build/outputs/apk/release/app-release.apk` to the GitHub release. It must be signed with the same release key as the installed app. The app checks the downloaded APK for the right package name, matching version, and a newer `versionCode` before it opens Android's installer. Android then checks the signing key against the installed app. If the tablet is offline or the check fails, Radio-Active starts normally with no message. For a local update test, `-PupdateApiUrl=http://127.0.0.1:8766/releases.json -PallowLocalUpdateUrl=true` builds a release APK that accepts a loopback HTTP test server; do not use these flags for published builds.

To try the complete interface without a radio connected:

```bash
./run.sh --demo
```

## Requirements

- Linux, or an Android tablet for the APK (see **Android app (APK)** above).
- Python 3.10 or newer with `venv` (on Debian or Ubuntu: `sudo apt install python3 python3-venv`).
- `run.sh` creates `.venv/` and installs Flask, pyserial, and requests from `requirements.txt`.
- CHIRP for CHIRP-backed radios (on Debian or Ubuntu: `sudo apt install chirp`). The built-in TD-H3 driver works without CHIRP. The app also ships a bundled copy of the CHIRP core and the AnyTone AT-778UV / AT-778UVII / AT-779UV drivers in `vendor/chirp`, used on Android and as a fallback on Linux. Other CHIRP-backed model files need the system CHIRP package.
- A USB programming cable and permission to open its serial port (see below).

## USB serial permission on Linux

The programming cable usually appears as `/dev/ttyUSB0` or `/dev/ttyACM0`. Linux normally lets only the `root` user and the `dialout` group open it. The app works with any USB interface cable that Linux exposes as a serial port. Different cables use different USB-to-serial chips (CH340/CH341, PL2303, CP2102, FTDI); the chip is shown on the splash screen as a USB ID such as `USB 1a86:7523`. You need one of these:

Temporary, until the cable is unplugged or the computer restarts:

```bash
sudo chmod 666 /dev/ttyUSB0
```

Permanent rule for the common programming cable chips (recommended). It replaces the old CH340-only rule:

```bash
sudo tee /etc/udev/rules.d/99-radio-active-cables.rules >/dev/null <<'EOF'
# CH340/CH341, PL2303, CP210x and FTDI USB programming cables
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="067b", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", MODE="0666"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Then unplug and re-plug the cable. If the app still shows a permission error, check the device name with `ls -l /dev/ttyUSB*`; the permanent rule covers any port name for these cable chips. If your cable uses a different chip, add a rule with its USB vendor ID (shown on the splash screen or by `lsusb`). The Android app's USB bridge supports CH340/CH341 cables only.

## Using the programmer

1. Connect the radio with the programming cable and switch it on. Use a USB data cable, not a charge-only cable.
2. When the app opens, the splash screen checks the USB serial ports and shows only which radio is detected, if any. It does **not** read the radio memory automatically. From the splash you can:
   - click **Read Radio** to read 199 channel slots, all settings, and 25 FM presets from the connected radio;
   - click **Load Radio Configuration…** to open a saved complete configuration file;
   - click **Load Channel Layout…** to open a portable channel file and fit it to the detected radio;
   - click **Detect Again** after connecting or changing a radio.
3. Edit the channel spreadsheet directly. Use checkboxes and Shift-click for a range, or the **Select** shortcuts.
4. Use **Insert Frequencies** for GMRS, GMRS+ (adds channels 23–30 as simplex channels on the 467 MHz repeater input frequencies), MURS, Ham simplex, NOAA weather, or Local Air near your ZIP code. Inserts fill the first empty slots; if there are not enough empty slots, the app asks before overwriting selected used slots.
5. Use **Bulk edit** to set TX tone, RX tone, power, mode, scan, PTT ID, busy lock, or frequency hop for all selected channels.
6. Click any column header to sort. The search box filters by name, frequency, or tone. Select rows with the checkboxes (Shift-click for a range), then use **Clear** to erase their data or the **Selected rows** buttons in the bulk edit bar: **Insert Blank** adds one blank slot after each selected row, **Copy** copies each selected row directly below itself, **Delete** clears the selected rows and moves all rows below up, and **Move Up** / **Move Down** move selected rows one slot. Inserts and copies that push active channels past slot 199 ask for confirmation first.
7. **Settings** has every decoded radio setting, grouped into Basic Settings, A/B Channel, FM Broadcast, DTMF & Security, and Power-On Message.
8. **FM Radio** finds local FM stations for your ZIP code from the FCC FM Query, then fills up to 25 preset slots. If a radio has only one FM slot, it sets 104.7 MHz Q105. You can also type frequencies by hand or use **Use 104.7 Q105**.
9. **Coverage** shows the radio's receive ranges, transmit ranges, power levels, and broadcast FM band. Receive-only ranges (airband, 175–400 MHz, 521–600 MHz, and broadcast FM) are marked.
10. Click **Write & Verify**. The app saves a pre-write backup, checks that the connected radio is the right type, writes all 8192 bytes in 32-byte blocks, reads the radio back from scratch, and compares every byte. If a byte differs, it shows the first differences and keeps the backup path.
11. Click **Home** to return to the splash screen and detect a different radio.

**Export CSV** downloads the current channel list.

## Saving and loading files

On the Channels tab, use **Save Config** and **Save Layout**. Both download a JSON file to your browser's download folder.

### Complete radio configuration (`tidradio-h3-config`, version 1)

- A complete file for one radio type. It contains the full 8192-byte EEPROM image (base64 with SHA-256), all 199 channel slots, all 80 settings, both VFOs, all FM presets, and the decoded state.
- Load it from the splash with **Load Radio Configuration…**. Loading does not write to the radio. The app shows the file's radio type and checks the detected radio.
- **Write & Verify** writes the complete file to the radio. The radio must identify as the same type that saved the file. If it is a different type (for example a GMRS file on a HAM radio), the app warns you when loading and refuses the write before sending any data.

### Portable channel layout (`tidradio-channel-layout`, version 1)

- Channels only: the cleaned list of active channels. It has no settings, VFOs, FM presets, or EEPROM image, so it can fit another supported radio type.
- Load it from the splash with **Load Channel Layout…**. The app reads the detected radio first, then converts the layout to fit it while keeping that radio's settings, VFOs, and FM presets.
- Conversion places channels in order in slots 1..N, packs them with no gaps, and drops extras beyond the target radio's slot limit. It skips channels whose RX frequency is outside the target receive range.
- For each placed channel it blanks TX outside the target TX range or on airband, forces airband to AM receive-only, changes AM outside airband to NFM, maps unsupported power levels to Low, resets invalid tones and PTT IDs, and cuts long names to the target name length using the supported character set. Skip, busy lock, and frequency hop are kept.
- A report window lists skipped, adapted, and over-limit channels after loading. Click **Write & Verify** to send the converted channels to the radio.

The complete file uses `format: "tidradio-h3-config"`; the portable layout uses `format: "tidradio-channel-layout"`. A file of the wrong type is rejected with a clear message.

## Offline radio detection and local models

Detection does not use the internet. It never downloads radio structures and does not contact any server during detection or read/write. Each detection:

1. Lists the local USB serial ports (`/dev/ttyUSB*`, `/dev/ttyACM*`) with USB VID:PID, description, and product strings.
2. Re-reads the local `models/*.json` files first. Local files override the built-in TD-H3 definitions in `h3.py`.
3. Tries each installed protocol probe on each port: the TD-H3 handshake first, then the installed CHIRP clone driver for each ready CHIRP model. Detection is offline. A selected CHIRP model runs its own driver probe only.

The splash screen shows the local model counts (ready and reference), loaded model files, and every USB serial device found. Use **Save Model Template** to download an editable template with the observed USB details, or **Load Model File…** to add a finished model JSON file to `models/` without using the internet. Then click **Detect Again**.

### Manufacturer and model selection

The splash screen has **Manufacturer** and **Model** drop-down boxes, like CHIRP. The default is **Auto-detect (installed drivers)**. After a successful auto-detect, the boxes show the detected brand and model. Pick a brand and model, then click **Detect Radio** to apply the choice.

- A ready model is probed and checked. Ready models are the three TD-H3 variants and the CHIRP-backed models: TD-H8 (Unlocked, GMRS, HAM), Baofeng UV-5R, BF-F8HP, UV-82, BF-888S, Radioddity DB25-G, TYT TH-UV88, Kenwood TK-270G, Anytone AT-778UV, Anytone AT-778UVII (using the 778UV VOX driver), and Anytone AT-779UV (using the Retevis RT98 driver). If the connected radio answers as a different model, detection says so and Read stays off.
- A reference model (for example Radioddity GD-88) shows **Driver needed**. The app does not send a probe and does not read or write until a protocol driver is installed for it.
- Changing the selection disables **Read Radio** until Detect Radio is run for that selection. The choice is not saved across page reloads.

### Local model file format (`radio-active-model`, version 1)

- `id`: unique lowercase model id. The file is saved as `models/<id>.json`.
- `name` and `variant`: shown in the app and header.
- `brand`: radio brand (optional, used for reference listings).
- `status` and `driver`: a ready model uses `td-h3` (built-in driver) or `chirp` (driver from the installed CHIRP package). A reference-only model uses `"status": "reference"` and `"driver": "reference"`; it is listed offline but cannot be read or written.
- `key`: `h3`, `h3-gmrs`, or `h3-ham` for the `td-h3` driver. For the `chirp` driver, `key` is the CHIRP driver name.
- `chirp_driver`: CHIRP driver name from the installed CHIRP package, for example `Baofeng_UV-5R`. Required when `driver` is `chirp`.
- `match.ident_hex`: radio identification returned by the protocol (8 bytes, 16 hex characters). This is required for the `td-h3` driver. CHIRP drivers identify the radio with their own handshake, so `ident_hex` stays empty for `chirp` models.
- `match.usb_vid` and `match.usb_pid`: optional USB hints only; they do not identify a radio by themselves.
- `memory`: channels, name length, modes, FM presets, power levels, and power watts for the model. Optional (`null`) for a reference entry.
- `protocol_notes`: what protocol driver the radio family needs, for reference entries.

`models/TEMPLATE.json` is a template that is not loaded. Change its format to `radio-active-model`, fill in a unique id, name, variant, and `match.ident_hex`, then load it. A template that is loaded without editing is rejected with instructions.

### Reference model files (driver needed)

The app currently has **16 ready models** and **19 reference models**. Ready models have a real probe, read and write driver. Reference entries appear in the local model list and the splash count, but they are marked **driver needed**. They do not add a probe command, do not enable read/write, and do not pretend to use another radio's protocol.

Reference models still waiting for a driver:

- Radioddity: GD-77, GD-88, RD-5R.
- TYT: MD-380, MD-UV380 (DMR handhelds).
- Anytone: AT-D878UV, AT-D578UV.
- TIDRADIO: TD-H9.
- Stryker: SR-25MC, SR-94HPC, SR-655HPC, SR-955HPC.
- Motorola: GP340, CP200, HT750, XPR 6550.
- Kenwood: TK-880, TM-V71A, NX-1300.

Rebuild these files with `.venv/bin/python tools/build_models.py`. To add a working radio, install or write its protocol driver, then change the model file to that driver and add its identification or matching rule.

### CHIRP driver integration

The app uses the CHIRP package installed on your system (`/usr/lib/python3/dist-packages/chirp` or `/usr/local/lib/python3/dist-packages/chirp`). CHIRP is a separate, mature open-source project (GPL-3.0) with real clone-mode drivers. Radio-Active imports those drivers locally at runtime; no internet access is used. On Linux it uses the CHIRP package installed on your system. On Android, and as a fallback when system CHIRP is missing, it uses the bundled copy in `vendor/chirp` (CHIRP core plus the AnyTone 778UV and AT-779UV drivers).

CHIRP-backed ready models (13 files): TIDRADIO TD-H8 (Unlocked, GMRS, HAM), Baofeng UV-5R, BF-F8HP, UV-82, BF-888S, Radioddity DB25-G, TYT TH-UV88, Kenwood TK-270G, Anytone AT-778UV, Anytone AT-778UVII (CHIRP `AnyTone_778UV_VOX` driver; the AT-778UVII is the VOX-equipped second generation of the AT-778UV), and Anytone AT-779UV (CHIRP `Retevis_RT98` driver, which handles AT-779U/V/W). Read and write convert channels and settings through the CHIRP driver and verify the whole memory image after writing.

Before a download, the bridge runs the CHIRP driver's own serial detection first, as CHIRP does. Some drivers need that step to put the radio into programming mode, and it selects the right variant class (for example AnyTone 778UV or AnyTone 778UV VOX). The serial port opens with the driver's RTS/DTR and flow-control settings, so different USB interface cables are handled the same way as in CHIRP. If the radio answers as a different model than the selected one, detection reports the model that answered.

Install CHIRP on Debian/Ubuntu with `sudo apt install chirp`. If CHIRP is missing, its model files report a model error instead of pretending to work.

**Open-source stock driver exists, but is not integrated yet (8):**

- dmrconfig and qdmr: Radioddity GD-77, RD-5R; TYT MD-380, MD-UV380; Anytone AT-D878UV.
- qdmr only: Anytone AT-D578UV and AT-D578UV II.
- CHIRP lists these, but they are not mapped yet: Kenwood TK-880 (not in installed CHIRP), Kenwood TM-V71A (CHIRP has a live-mode TM-V71 driver; the image bridge does not use live-mode drivers yet).

dmrconfig is BSD-3-Clause. qdmr is GPL-3.0. DMR radios need a different engine (codeplug/codec) than the CHIRP image bridge.

**No public open-source stock driver found (11):**

- TIDRADIO TD-H9 (CHIRP feature request #12216 is open).
- Radioddity GD-88 (CPEditor supports it, but its source is not public; vendor CPS is closed).
- Stryker SR-25MC, SR-94HPC, SR-655HPC, SR-955HPC. The SR-94HPC has only a Windows CPS; its main board is the Apollo II platform.
- Motorola GP340, CP200, HT750, XPR 6550 (separate vendor CPS families).
- Kenwood NX-1300 (CHIRP lists NX-800, not NX-1300).

These 11 need vendor protocol information or a serial capture from the vendor CPS. A firmware replacement project is not a stock protocol driver.

**Important limit:** Radio-Active can enumerate and report any USB serial device, but reading or writing a radio needs its protocol driver. The app ships a built-in driver for stock TIDRADIO TD-H3 firmware and uses installed CHIRP clone drivers for the CHIRP-backed models above. The remaining reference models need a driver port (DMR models via dmrconfig/qdmr) or vendor protocol information. The app tells you when a device is present but no installed driver can talk to it.

## Files and backups

- `backups/latest-read.bin` — last image read from the radio.
- `backups/pre-write-*.bin` and matching `.json` — image and decoded state saved before each write.
- `backups/verified-*.bin` — read-back image from successful writes.
- `backups/latest-pre-write.bin` and `backups/latest-verified.bin` — most recent copies.

Backups are local in this folder. Keep a copy of `backups/latest-read.bin` before experimenting.

## ZIP lookups and network access

Local Air and Local FM need your ZIP code. The app geocodes it with Zippopotam.us, queries FCC FM Query for licensed FM stations, and uses bundled OurAirports data for airports. Results are cached in `cache/`. An internet connection is required for the first lookup of a ZIP code; detection, local model files, channel editing, and radio read/write work offline.

## Hardware notes and limits

- Supported: stock TIDRADIO TD-H3 firmware, identified by model codes `P31183`, `P31184` (GMRS), and `P31185` (HAM). nicFW firmware is not supported.
- Serial protocol: 38400 baud, 8N1, 7-byte handshake `PVOJH\x5c\x14`, 32-byte EEPROM blocks on 32-byte boundaries, additive 8-bit checksum. See `h3.py`.
- Radio memory image is 8192 bytes with 199 channel slots at the stock TD-H3 addresses.
- The app refuses transmits outside the detected variant's TX coverage and refuses TX on airband frequencies. If the radio is a GMRS variant, channels 31–54 are limited to GMRS frequencies by the driver. Follow your local radio regulations; a GMRS license is required for GMRS transmit in the United States.
- Write validation is strict; read-back verification is byte-for-byte. Do not unplug the radio or close the terminal during a write.
- Android uses a built-in USB-host bridge (`UsbSerialBridge.java`) for CH340 (`1a86:7523`) and CH341 (`1a86:5523`) cables. It was tested with a stock TIDRADIO TD-H3 (Unlocked) for detection, full read, and Write & Verify. The APK also bundles the CHIRP driver for the AnyTone AT-778UV, AT-778UVII, and AT-779UV. Other CHIRP-backed models are not in the APK.

## Development

- `h3.py` — serial protocol, EEPROM layout, channel/settings/FM/coverage codec, radio model definitions.
- `app.py` — Flask API, radio manager, detection, backups, save/load endpoints, demo mode.
- `updater.py` — checks GitHub Releases at startup and updates the app before it starts.
- `layout.py` — portable layout cleaning and channel conversion for another supported radio model.
- `chirp_bridge.py` — bridge to the installed CHIRP clone drivers: probe, download/upload image, and convert channels and settings.
- `models.py` — offline local model catalog, validation, and model templates.
- `models/*.json` — local radio model files (ready TD-H3 models and reference entries), checked first on every detection, plus `TEMPLATE.json`.
- `tools/build_models.py` — rebuilds the reference model files.
- `frequencies.py` — GMRS, MURS, Ham, weather, and airport channel libraries.
- `stations.py` — ZIP geocoding, FCC FM lookup/cache, local airports.
- `android_serial.py` — Python wrapper that gives the TD-H3 driver serial access through the Android USB bridge.
- `android_bootstrap.py` — starts the loopback Flask server inside the Android app and sets the local and bundled model folders.
- `android/` — Android project (Chaquopy, WebView, CH340 USB-host bridge, file-save bridge, icon). The Gradle build stages `static/`, `data/`, and `models/` into the APK. The app keeps user models apart from the bundled model copies.
- `static/` — browser interface (plain HTML, CSS, JavaScript).
- `data/us_airports.json` — bundled airport and frequency data from OurAirports (public domain), rebuilt with `tools/build_airports.py`.

Protocol and memory layout were implemented with reference to CHIRP's TD-H3 driver (`tdh8.py`) and the public TD-H3 protocol notes from the nicsure TD-H3-Engineering project. CHIRP-backed models use the CHIRP package installed on your system, or the small bundled CHIRP core and AnyTone drivers in `vendor/chirp` on Android and as a fallback. `tools/build_models.py` rebuilds the local model files.

### Verification status

- Tested on a physical unlocked TD-H3 (`P31183`): read 199 slots (120 active channels), 80 settings, and 9 filled FM presets.
- `Write & Verify` wrote all 8192 bytes on the physical radio and read back with 0 mismatches (about 14 seconds per write).
- A reversible edit added WX1 at empty slot 121, verified it, then restored the original image; a fresh read matched the starting SHA-256 exactly.
- Demo mode was exercised end-to-end in headless Chromium: range selection, bulk tones/power, Weather and Local Air inserts, FCC FM fill, settings edits, coverage, CSV export, and Write & Verify.
- Splash and save/load flows were tested in headless Chromium on the physical radio and in demo mode: startup detection without an automatic read, Read Radio from the splash, Save Config, Save Layout, Home with unsaved-edit guard, load complete config, load portable layout, conversion report, and Write & Verify for a loaded config. The saved config's 8192-byte image matched a fresh live read byte-for-byte. The physical radio was not written during these save/load tests.
- Local model files are checked first on each detection with no internet access. Tests covered catalog loading, template download, import validation, unknown radio IDs, USB serial devices with no protocol answer, and a custom H3-protocol model loaded from a local file.
- CHIRP bridge: 16 ready models load with no catalog problems. Synthetic image round-trips passed for UV-5R, BF-F8HP, UV-82, TH-UV88, AT-778UV, AT-778UVII, AT-779UV and TD-H8 variants (channel, tone, name and power data). UV-5R and AT-778UV settings changes round-trip through the CHIRP driver. DB25-G and Kenwood TK-270G need a real radio image because those CHIRP drivers read band/ident data from the image.
- The Baofeng UV-5R profile (`models/baofeng-uv-5r.json`) uses the installed CHIRP `Baofeng_UV-5R` driver. The Anytone AT-778UVII profile (`models/anytone-at-778uvii.json`) uses the installed CHIRP `AnyTone_778UV_VOX` driver. The AT-778UVII is the VOX-equipped second generation of the AT-778UV.
- The CHIRP-backed models were not tested on physical radios here. The connected `/dev/ttyUSB0` (CH340) did not answer the TD-H3, TD-H8, UV-5R or DB25-G probes during this session. No charged UV-5R or AT-778UVII radio was available for a test. Read and write still need a test with the real radio models.
- Version 0.2.3: the Android APK bundles the CHIRP `Retevis_RT98` driver for the Anytone AT-779UV, and `models/anytone-at-779uv.json` now uses it (AT-779U/V/W). The bundled catalog loads the model as ready, and a synthetic image channel round-trip passed (199 slots, 6-character names, FM/NFM, Low/Mid/High power). Not yet tested on a physical AT-779UV.
- Version 0.2.4: on Android the bundled CHIRP drivers now load by module name. Compiled APK files are zipped, so the old file search found no driver files and the app hid all CHIRP models, including the Anytone AT-778UV, AT-778UVII and AT-779UV. Checked with a simulated bundled load; not yet verified on a physical device.
- Version 0.2.5: Android now ships the bundled CHIRP files as plain assets and copies them to the app files folder before start. The Python code inside the APK zip cannot see files through `os.path`, so the bundled package failed to import and every CHIRP model stayed hidden. Checked with a simulated bundled copy on disk; not yet verified on a physical device.
- Version 0.2.6: Updated the bundled CHIRP AnyTone 778UV driver to the current CHIRP version with serial model detection and fast read errors. Radio-Active now always sends END to leave programming mode when a read, write or detection stops. Added a Cancel button to the busy screen. Not yet tested on a physical AT-778UVII.
- Version 0.2.2 (Linux): CHIRP downloads now run the driver's `detect_from_serial()` step before `sync_in()`. This fixes the Anytone AT-778UV and AT-778UVII selections that never sent the programming-mode command, and the serial port now uses the driver's RTS/DTR/flow-control settings. Checked with a PTY emulator and a test driver; not yet verified on a physical AT-778UV or AT-778UVII.
- The serial protocol was also tested against a PTY TD-H3 emulator.
- Auto-update was tested with a copy of the app at an older version: startup found the newer GitHub release, downloaded it, verified its version and Python files, and replaced the app files.
- The FM single-slot rule (104.7 MHz Q105) is implemented in the API and UI; no one-slot radio was available for a physical test.
- Android APK: the debug build was installed on a Samsung SM-X210 tablet (Android 16) with a stock TIDRADIO TD-H3 (Unlocked, `P31183`) on a CH340 USB OTG cable (`1a86:7523`). The app asked for USB access, auto-detected the radio, and read all 199 channel slots (120 active), 80 settings, and 9 filled FM presets (8192 bytes). **Write & Verify** wrote the full image and verified the read-back with 0 mismatches in about 16–17 seconds; the same flow passed from the on-screen **Write & Verify** button. A reversible test channel (`RA-TEST`, RX 162.400 MHz) in slot 121 survived a fresh read, and restoring the original image produced the exact original SHA-256 (`3d813cdb…`). Earlier test builds were debug-signed; the release APK is now signed with the release key (`6fc7f213…`). Save Config, Save Layout, and CSV export were verified in `Downloads/Radio-Active/` (`/sdcard/Download/Radio-Active/`), with valid JSON/CSV content and MediaStore entries. After the USB and file-save bridge review, the rebuilt APK was installed and tested on the same tablet: detection, full read (199 slots, 120 active), **Write & Verify** (8192 bytes, 0 mismatches in 16.1 s), and all three exports passed. A test local model stayed in the user models folder after an app restart, and old bundled copies were removed from that folder; the test model was removed afterwards. Android auto-update was tested with release-signed builds: a release-signed 0.2.0 base APK installed on the tablet offered a release-signed 0.2.1 test APK (versionCode 3), downloaded it, passed the app-install permission flow and Play Protect verification, and completed the Android install after the on-screen **Update** tap. The app restarted as version 0.2.1; the installed APK matched the test APK's SHA-256 (`bb5ef563…`) and the release certificate (`6fc7f213…`). The restarted app loaded the web UI, detected the TD-H3 on `android-usb`, and logged `No newer APK release found (installed 0.2.1)`. Switching from the debug key to the release key required uninstalling the old app, so its private test data was cleared; exported files in `Downloads/Radio-Active/` remained. The release-signed source build is `dist/radio-active-0.2.1.apk`.

### Checks

```bash
.venv/bin/python -m py_compile app.py updater.py h3.py layout.py models.py chirp_bridge.py frequencies.py stations.py android_bootstrap.py android_serial.py
node --check static/app.js
cd android && ./gradlew assembleDebug
cd android && ./gradlew assembleRelease
```

You can reset the demo at any time by restarting `./run.sh --demo`.
