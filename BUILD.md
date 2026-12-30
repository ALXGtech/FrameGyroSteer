# Building FrameGyroSteer

`SHA256SUMS` is the exact file allowlist and SHA-256 inventory except for itself. `python/` contains the 41 staged modules (including `fgs_pc_bridge.py`, `virtual_joy.py`, the trimmed helpers, and starter templates). No Python compilation is required. The two quick starts describe an existing installation.

## Offline native build (Windows x64)

Extract into a fresh directory. Separately provision Python 3, Arm GNU Toolchain 14.3.Rel1 (AArch64 GNU/Linux, with glibc sysroot), Android NDK r25c, Khronos OpenXR-SDK release-1.1.53 (`75c53b6e853dc12c7b3c771edc9c9c841b15faaa`), and Valve's public headers. Put only `openvr.h` from v1.4.18 (`02bc73b9bcfe9cc2d2802bd5fdc91f724de8ef10`) and `openvr_driver.h` from `0924064316de3effbcd1acf1e309182a2deb1c05` in the Valve include directory. The build script checks both hashes. From the extracted directory, substitute your local paths:

```powershell
python -B build_native.py ARM_ROOT NDK_ROOT OPENXR_SDK/include VALVE_INCLUDE build-1
```

Repeat with a new `build-2`; compare the four printed SHA-256 values by filename. `openxr_layer.c` builds both `libfgs_openxr_host.so` (GNU/Linux) and `libfgs_openxr.so` (Android API 29); `openvr_proxy.cpp` builds `vrclient.so`; `stream_hand_provider.cpp` builds `driver_fgsstream.so`. Use the adjacent driver manifest when preparing a separate runtime package. These production targets use only the disabled macros from `openvr_log.h`; the optional diagnostic implementation and Windows-only lease header are omitted. Nothing is installed or loaded by the recipe.

## Windows PC Bridge build (`Frame-PC-Bridge.exe`)

`pc-bridge/` contains the 10 C# source files for the optional Windows `vJoy` companion executable (`Frame-PC-Bridge.exe`). On Windows 10/11 with .NET Framework 4.x (`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`), build and self-test the x64 binary directly from the extracted source archive:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File pc-bridge/build.ps1
```

This compiles `pc-bridge/dist/Frame-PC-Bridge.exe` (`/platform:x64`, zero external build tools) and runs `--self-test` (41 checks).

## Package contents

See [component notices](THIRD_PARTY_NOTICES.md), [PC Bridge notices](pc-bridge/THIRD_PARTY_NOTICES-PC-Bridge.md), and [release notes](RELEASE-NOTES.md). SDKs and binaries are separate.
