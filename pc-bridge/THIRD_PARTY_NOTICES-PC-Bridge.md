# Third-Party Notices | Frame PC Bridge (`Frame-PC-Bridge.exe`)

`Frame-PC-Bridge.exe` is part of the `FrameGyroSteer v1.1.0` Windows companion package by ALXGtech. It ships as a single portable executable with zero bundled third-party binaries. Optional kernel drivers are downloaded from their official upstream releases only when you click **Prepare PC (1-Click)** and are verified by pinned SHA-256 before installation.

## Runtime Platform
- **Microsoft .NET Framework 4.8** (Windows built-in runtime; compiled via `Framework64\v4.0.30319\csc.exe`, x64). Uses standard Win32 `SendInput`, DirectInput 8 (`dinput8.dll`), Windows Forms, and ServiceController APIs.

## Optional Upstream Drivers (Downloaded Only On Demand)
- **ViGEmBus (`1.22.0`)** - Virtual Gamepad Emulation Bus Driver by Nefarius Software Solutions e.U.
  - License: BSD 3-Clause License
  - Upstream: https://github.com/nefarius/ViGEmBus
- **vJoy (`2.2.2.0`)** - Virtual Joystick Driver for Windows (BrunnerInnovation fork of Shaul Eizikovich's vJoy).
  - License: MIT / vJoy permissive license (loaded dynamically via `vJoyInterface.dll` when installed)
  - Upstream: https://github.com/BrunnerInnovation/vJoy

## License
`Frame-PC-Bridge.exe` source files under `pc-bridge/` in `FrameGyroSteer-v1.1.0-source.zip` are licensed under the repository [LICENSE.md](../LICENSE.md).
