# MeteoStation

[![Release](https://img.shields.io/github/v/release/vincentlauriat/MeteoStation?label=Release)](https://github.com/vincentlauriat/MeteoStation/releases/latest)
![Platform](https://img.shields.io/badge/platform-macOS%2014%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A macOS app that mirrors a **Bresser Weather Center 7-in-1** console — all station data, live, on your Mac, **fully local**. No cloud, no account, no polling: the station pushes its readings straight to the app every ~5 seconds.

![MeteoStation screenshot](docs/assets/screenshot.png)

## How it works

The Bresser console (WSX3001 generation) can upload readings to a custom weather server in the Weather Underground format. MeteoStation embeds a small HTTP server (Network.framework) that receives those uploads on your LAN — the app *is* the weather server.

```
Bresser 7-in-1 sensors ──RF──▶ Console ──WiFi (WU format, ~5 s)──▶ MeteoStation (your Mac)
```

Away from home? Point the console at a Raspberry Pi running the bundled relay (`Relay/meteorelay.py`) and read it over [Tailscale](https://tailscale.com) — see [remote access](docs/CONFIGURATION.md#remote-access-through-a-relay-raspberry-pi--tailscale).

```
Console ──WiFi──▶ Pi relay (7-day SQLite buffer) ──Tailscale──▶ MeteoStation (anywhere)
```

## Features

| Feature | Status |
|---|---|
| Local HTTP listener (WU format, configurable port, real-time ~5 s updates) | ✅ |
| Outdoor temp/humidity, dew point, feels-like | ✅ |
| Wind compass (direction, speed, gust, Beaufort scale) | ✅ |
| Rain (rate, daily) | ✅ |
| UV index & solar radiation | ✅ |
| Pressure + 24 h graph + trend forecast | ✅ |
| Indoor temp/humidity, comfort smiley | ✅ |
| Moon phase, clock (with seconds), date, sunrise/sunset (local NOAA computation) | ✅ |
| Console-style UI (true 3×3 layout, DSEG 7-segment font, pills, trend arrows) | ✅ |
| Bezel buttons: HISTORY, MAX/MIN (today stats), CHANNEL cycling | ✅ |
| Metric/imperial units | ✅ |
| Auto-updates (Sparkle, signed & notarized) | ✅ |
| 7-day local history (JSON, Application Support) | ✅ |
| Remote access via a Raspberry Pi relay over Tailscale, with history catch-up after sleep | ✅ |

## iPhone / iPhone Duo

An iOS companion (`MeteoStation-iOS` target, iOS 18+) reads the same relay — over Tailscale when away, or directly on the station's LAN. Built for the **iPhone Duo** foldable:

| Posture | Layout |
|---|---|
| Folded (cover screen) | Compact vertical view: clock, outdoor, wind compass, forecast, baro/rain, 24 h pressure, indoor |
| Unfolded (inner screen) | The full 3×3 console with HISTORY / MAX-MIN / CHANNEL, scaled to fit |
| Half-open, portrait (tabletop) | Desk station: big clock, temperature and forecast on the upright half; pressure graph, wind and baro/rain on the flat half; nothing drawn across the fold; screen kept awake |

Posture comes from `UIHingeInteraction` (iOS 27.1+) bridged into SwiftUI; other iPhones/iPads fall back to size-based layouts. The layout can also be forced in Settings. Install from Xcode (scheme `MeteoStation-iOS`, personal team) — not distributed on the App Store.

## Install

Download the latest DMG from the [Releases page](https://github.com/vincentlauriat/MeteoStation/releases/latest), open it and drag **MeteoStation** to Applications. The app is signed with a Developer ID and notarized by Apple. Updates are delivered in-app via Sparkle. **Coming from 1.0.0 or 1.1.0?** Those versions cannot install updates themselves (sandbox configuration bug): download 1.1.1 once by hand; later updates are automatic.

## Configure your station

Full step-by-step guide (with screenshots of the console web UI): **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**.

Short version — the console is configured through its built-in web interface (AP mode):

1. Launch MeteoStation. The status bar shows the address to use, e.g. `192.168.68.44:8642`.
2. On the console, hold **[SENSOR/WI-FI]** for 6 s → it creates a `PWS-XXXXXX` WiFi network.
3. Connect to it and open `http://192.168.1.1`.
4. In the weather-server section, use the **free-URL service slot** (the one pre-filled with `ws.awekas.at`): set the URL to your Mac's `IP:port`, any station ID/key.
5. Apply — the console reconnects to your home WiFi and starts pushing. Readings appear within seconds.

> **Tip:** give your Mac a DHCP reservation on your router. If the Mac's IP changes, the console will silently push into the void.

> **Note:** the mobile app *WSLink* does not work with the WSX3001 console generation — use the AP-mode web UI above. Extra sensor channels (CH1…, soil…) are not transmitted by the console on this upload service; to get them, add an 868 MHz receiver to the relay ([guide](docs/CONFIGURATION.md#extra-thermo-hygro-sensors-ch1ch7-through-an-868-mhz-receiver)).

## Build from source

```bash
xcodegen generate
xcodebuild -scheme MeteoStation -configuration Debug build
```

Requires Xcode 16+ (macOS 14 deployment target) and [xcodegen](https://github.com/yonaskolb/XcodeGen). Sparkle is fetched via SPM on first build.

## Project layout

```
MeteoStation/
├── project.yml              # xcodegen definition (SPM: Sparkle)
├── Scripts/release.sh       # signed + notarized DMG build, Sparkle appcast
├── Relay/                   # Pi relay: meteorelay.py (stdlib HTTP + SQLite), systemd unit, install.sh
├── appcast.xml              # Sparkle update feed
├── MeteoStationiOS/         # iOS app: posture/hinge bridge, compact / console / desk layouts, settings
├── docs/                    # configuration guide, screenshots
└── MeteoStation/
    ├── MeteoStationApp.swift
    ├── Models/              # WeatherReading (WU parsing, unit conversion)
    ├── Services/            # StationListener (HTTP server), RelayClient, HistoryStore
    ├── ViewModels/          # StationViewModel
    ├── Views/               # ConsoleView + console components
    └── Helpers/             # network info, moon phase, formatters
```

## Roadmap

- [x] v1.0.0 — local listener + console UI + Sparkle auto-update
- [x] v1.1.0 — remote access through a Pi relay over Tailscale + iOS / iPhone Duo companion
- [x] v1.1.1 — Sparkle updates install again in the sandboxed app; iOS portrait console
- [ ] Menu bar extra
- [ ] Threshold notifications
- [ ] CSV export

## Credits

Seven-segment rendering uses the [DSEG fonts](https://github.com/keshikan/DSEG) by Keshikan, bundled under the SIL Open Font License (see `MeteoStation/Fonts/DSEG-LICENSE.txt`). Auto-updates powered by [Sparkle](https://sparkle-project.org).

## License

[MIT](LICENSE) — © 2026 Vincent Lauriat.
