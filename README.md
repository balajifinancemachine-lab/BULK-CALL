# ADB Device Alert & Bulk Call Console

Native **Rust (`eframe`/`egui`)** Android device inspection and call console using bundled `tools\scrcpy\adb.exe` (or `adb` on `PATH`).

## Build & Run
```powershell
cargo test --release
cargo build --release
.\target\release\bulk_call_manager.exe
```

## Features
- Async ADB device discovery with battery level readout
- Validated single-number dialer and call control actions
- Timestamped activity log and light/dark theme toggle
