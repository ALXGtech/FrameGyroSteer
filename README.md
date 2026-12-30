# FrameGyroSteer by ALXGtech

[Русский](README.ru.md) · [License](LICENSE.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Contributing](CONTRIBUTING.md)

![FrameGyroSteer: steer and fly with a tilt of your wrist. Flat or VR. On Steam Frame or streamed from PC.](images/banner-en.png)

**If you can steer with a stick, you can steer by tilting your wrist.** FrameGyroSteer maps the tilt of your Steam Frame controllers to gamepad sticks, native Frame VR controller sticks, or six independent Virtual Joy axes (`Joy_X..Joy_Rz`). The game receives standard stick or joystick input, so you do not need a separate gyro mod for each game.

In a racing game, choose how far you tilt your wrist for a full turn and how gently the wheel responds near center. In a flight or space sim, mix stick axes and up to six independent Virtual Joy axes across both hands. FrameGyroSteer is free and runs on the headset, whether you play flat or in VR, locally on Steam Frame or streamed from a Windows PC.

![FrameGyroSteer v1.1.0 dashboard showing PC Streaming with VR and JOY axes and online PC Bridge](images/guide-v110-ui-overview.png)

*FrameGyroSteer v1.1.0 dashboard: assign Roll, Pitch, and Yaw for each hand via the 1-click Axis Routing popover (`PAD` / `VR` / `JOY`), tune response curves live, and monitor PC Bridge status directly from the top bar.*

[Watch a drive with motion controls](https://www.youtube.com/watch?v=TSsdyM_nV_k) · The video shows an earlier dashboard.

## Install, open the dashboard, remove

Download `FrameGyroSteer-v1.1.0-SteamFrame.zip` from the [latest GitHub release](https://github.com/ALXGtech/FrameGyroSteer/releases/latest). For **Virtual Joy (`vJoy`) axes during PC Streaming**, also download the optional `Frame-PC-Bridge-v1.1.0-Windows.zip` on your Windows PC.

1. **Install on Steam Frame:** Leave Steam and SteamVR running. Extract the entire `FrameGyroSteer-v1.1.0-SteamFrame.zip` on Steam Frame. Open a terminal in the extracted folder and run `sh Install.sh` as your normal user. `pending: install` means the request is saved. Continue your session.
2. **Open:** After the next normal headset boot, run `sh Install.sh status` from the extracted folder. When it shows `effective: installed (verified)` with no pending request, open **FrameGyroSteer** in the SteamVR dashboard.
3. **Remove:** Choose **Remove FrameGyroSteer** or run `sh "$HOME/.local/share/FrameGyroSteer/Remove.sh"` and confirm with `REMOVE`. With `pending: uninstall` the current installation remains usable. Removal takes effect on the next normal headset boot; expect `effective: no RC5 receipt` with no pending request. Your profiles in `~/Documents/FrameGyroSteer` are kept.

[Installation, upgrade, and troubleshooting](INSTALL.md)

## Quick start: take your first turn

Choose a racing game that steers with the left stick.

1. With the gyro off and the dashboard closed, steer with the physical left stick. If the car does not turn, check the game's stick binding before setting up tilt.
2. On Frame, open FrameGyroSteer in the SteamVR dashboard. [Choose the mode for your game](#choose-where-the-game-runs), then open the profile selector and pick `Base Steering` from the template library. If your library does not have it, [set up axes with the 1-click popover](#updated-interface-and-working-with-axes).
3. Switch to `GYRO ON`. Hold the controller comfortably, squeeze and hold Grip, then tilt your wrist sideways. Watch `Left X` on the graph: a larger tilt makes a sharper turn. Release Grip and squeeze again to set a new center.
4. **Close the Steam dashboard** and try the same gesture in the game. While the quick menu or overlay is open, you can see the tilt on the graph, but the game does not receive it.

## Gyro controls in games

FrameGyroSteer (FGS) always runs on the headset, even when the game runs on a PC. Click a preview to open the full-size clip.

| Preview | Game and controls |
|---|---|
| [<img src="images/nfs-setup.webp" width="220" alt="Steering axis in the FGS panel">](images/nfs-setup.webp) | **Need for Speed Underground 1: setup**<br>Android/Quest VR port, standalone on Steam Frame via OpenXR. No PC.<br>Tilt your wrist and watch the steering axis in the panel. |
| [<img src="images/nfs-showcase.webp" width="220" alt="Steering on the track">](images/nfs-showcase.webp) | **Need for Speed Underground 1: driving**<br>Android/Quest VR port, standalone on Steam Frame via OpenXR. No PC.<br>Close the dashboard and use the same tilt to steer on the track. |
| [<img src="images/aircar-flight.webp" width="220" alt="Banking over the city">](images/aircar-flight.webp) | **Aircar**<br>VR, running locally on Steam Frame.<br>Watch the skyline tilt as the aircraft banks. |
| [<img src="images/beamng-flat.webp" width="220" alt="Flat-screen drive">](images/beamng-flat.webp) | **BeamNG.drive: flat screen**<br>The game streams from PC to Steam Frame.<br>Tilt your wrist instead of moving the left stick to steer. |
| [<img src="images/beamng-vr.webp" width="220" alt="Wheel turning in the VR cockpit">](images/beamng-vr.webp) | **BeamNG.drive: VR**<br>The game streams from PC to Steam Frame.<br>Watch the axis in FGS, then the wheel in the cockpit as the controller tilts. |
| [<img src="images/cmr2-quest.webp" width="220" alt="Steering on a rally stage">](images/cmr2-quest.webp) | **Colin McRae Rally 2.0**<br>The Quest Android port runs standalone on Steam Frame.<br>Tilt the controller to correct your line on a rally stage. |
| [<img src="images/mafia-standalone.webp" width="220" alt="Turning on a city street">](images/mafia-standalone.webp) | **Mafia**<br>The PC VR mod runs locally on Steam Frame through Proton.<br>Watch the car take a corner on a city street. |

## Choose where the game runs

The panel runs on Steam Frame in all three top modes. Choose by where the game runs and what input it expects.

| Game and input | Setup |
|---|---|
| Local game with gamepad or Virtual Joy input | Choose `Standalone Gamepad`. Stick axes drive a virtual gamepad (`PAD` tag); Virtual Joy axes (`JOY` tag) expose a standalone Linux `/dev/uinput` joystick (`FGS Virtual Stick`) with no PC needed. |
| Local game with VR-controller stick input | Keep the game's VR-controller bindings. Choose `Standalone Frame Controller` (`VR` tag) to drive Frame controller sticks by tilting your hands. |
| Flat or VR game streamed from PC | Start the usual Steam stream and choose `PC Streaming`. Stick axes (`VR` tag) travel natively over VRLink with **no Windows app required**. To also send Virtual Joy axes (`JOY` tag) to Windows `vJoy`, run the optional `Frame-PC-Bridge.exe` on your PC. |

Choose the destination first, then switch to `GYRO ON` to enable output.

[<img src="images/guide-modes.png" width="650" alt="Standalone Gamepad selected beside Standalone Frame Controller and PC Streaming; gyro output is on.">](images/guide-modes.png)

### Non-Steam standalone VR games and pure Virtual Joy

Launch your VR or Linux game on Steam Frame as usual, including from the desktop or a script. In FGS, choose **Standalone Frame Controller** (or **Standalone Gamepad** when only `JOY` axes are assigned), tick **Non-Steam Force On** next to the gyro switch, then turn on **GYRO ON** and use your configured Grip or bumper activation.

![Standalone Frame Controller selected, Non-Steam Force On checked, and GYRO ON](images/non-steam-force-on.png)

This mode shares **Last used** with **PC Streaming**. Edits carry over. Choose **Save template** to keep a named copy. Untick the box to restore automatic game profiles.

Tested in **Descent 1 & 2 VR** launched outside Steam. With the box unchecked, tilting did not steer the ship. With it checked, tilt steering worked.

![Descent comparison: Force On off, then checked, then the ship steers left and right](images/descent-force-on.webp)

- **Standalone Gamepad (stick axes):** creating a virtual gamepad outside a Steam game is not supported yet; pure `JOY` Virtual Stick profiles do support **Non-Steam Force On**.
- **PC Streaming:** does not need this option. With **GYRO ON**, it sends gyro input during streaming regardless of the game.

## Updated interface and working with axes

Version `1.1.0` replaces the old static axis button grid with compact **Axis Routing** selectors on both hand cards and a **1-click output popover**.

### 1. Output tags (`PAD`, `VR`, `JOY`)

Every assigned axis displays a color-coded destination badge so you can verify routing at a glance:
- **`PAD` (blue):** virtual gamepad stick/trigger axis in `Standalone Gamepad` mode (`Left Stick LX/LY`, `Right Stick RX/RY`, shared `LT/RT`).
- **`VR` (blue):** native Frame VR controller stick/trigger axis in `Standalone Frame Controller` and `PC Streaming` (via VRLink, zero Windows software required).
- **`JOY` (green):** independent bipolar Virtual Joy axis (`Joy X`, `Joy Y`, `Joy Z`, `Joy Rx`, `Joy Ry`, `Joy Rz`, range `-100..+100%`). Works standalone via Linux `/dev/uinput` (`FGS Virtual Stick`) or in `PC Streaming` via `Frame-PC-Bridge.exe` -> Windows `vJoy`.

### 2. Assigning, inverting, and clearing axes (1-click popover)

Each hand card (`Left Hand` and `Right Hand`) lists three wrist motions under **Axis Routing**:
- **Roll** (tilting wrist sideways like turning a wheel or rolling a wing)
- **Pitch** (tipping controller nose up or down)
- **Yaw** (turning controller left or right horizontally)

1. Click the dropdown button under **Roll**, **Pitch**, or **Yaw** to open the **Output Popover**.
2. Pick **Off (Unassigned)** to clear the motion, a compatible **Stick** axis (`PAD` / `VR`), or any free **Virtual Joy (`JOY`)** axis (`Joy X..Joy Rz`).
3. To reverse direction for any assigned motion, press **Invert** directly above that axis selector.
4. You can assign the same output axis on **both hands** for hand-over-hand steering (last-press handoff smoothly carries the live angle). Assigning the same output axis twice on the **same hand** is prevented automatically.

[<img src="images/guide-v110-axis-popover.png" width="680" alt="Left Hand Axis Routing and open 1-click Yaw Output popover showing Off, VR stick triggers, Joy X through Joy Rz, and Scan LAN.">](images/guide-v110-axis-popover.png)

### 3. Multi-axis Virtual Joy (up to 6 live curves)

You can mix stick axes and Virtual Joy axes in the same profile, or map all six motions across both hands to `Joy X..Joy Rz` for 6DOF space and flight sims:
- Use the **View** row (`Viewing` highlighted blue for stick axes, green for `JOY` axes) to choose which curves appear in the central grid (1 to 6 plots dynamically resize to fit).
- Use the **Edit** row (gold border) to select one or more axes to tune together with **Linear / Wide / Aggressive / Relaxed**, **Round corners**, **Range**, **Deadzone**, **Anti-deadzone**, and **Smoothing**.
- Press **Apply** to copy the reference axis curve onto all other selected `Edit` axes.

[<img src="images/guide-v110-virtual-joy-6axes.png" width="680" alt="Six simultaneous Virtual Joy curves (Joy X through Joy Rz) active across both hands with live tilt angles and output readouts.">](images/guide-v110-virtual-joy-6axes.png)

### 4. PC Streaming with Virtual Joy (`Frame-PC-Bridge.exe`)

Stick axes (`VR` tag) work over Steam Link / VRLink with no PC setup. When a `PC Streaming` profile includes at least one `JOY` axis (`Joy X..Joy Rz`), the top header shows the **`PC Bridge`** status button (`PC Bridge: Online | vJoy #1 | Scan`) and the popover footer exposes **`Scan LAN`**.

1. On your Windows PC, download and extract `Frame-PC-Bridge-v1.1.0-Windows.zip`, then launch **`Frame-PC-Bridge.exe`** (single portable executable, no installer).
2. If any checklist dot is amber or red, click **`Prepare PC (1-Click)`** (one UAC prompt). Before modifying anything, it saves a restore snapshot in `%LOCALAPPDATA%\FrameUniversalCockpit\`, opens inbound Windows Firewall `UDP 39721` (Private), installs missing pinned official `ViGEmBus` / `vJoy` drivers if needed, and configures the default **1-slot vJoy (`Slot #1` at DirectInput `DI[0]`)** so games reading joystick `#0` always see the active device.
3. Click **`Verify All`** (no UAC) to confirm `UDP: PASS | ViGEmBus: PASS | vJoy #1 (1-slot): PASS | DI[0] OK`.
4. On Steam Frame in `PC Streaming` mode, click **`PC Bridge`** in the header (or **`Scan LAN`** inside the axis popover). Once it reads `PC Bridge: Online`, close the dashboard and bind `Joy X..Joy Rz` in your PC game.
5. Need to undo everything on Windows later? Click **`Restore Original State`** to roll back firewall rules, bridge-created vJoy slots, and bridge-installed drivers cleanly from the snapshot. *(If you simultaneously run a second bridge client with its own vJoy device, tick `Dual vJoy slots` and run `Prepare PC` again.)*

[<img src="images/guide-v110-pc-bridge.png" width="520" alt="Frame PC Bridge Windows window showing Ready status, 1-Slot Default vJoy Slot #1 at DI[0], and Verify All PASS.">](images/guide-v110-pc-bridge.png)

## Set up steering and flight controls

FrameGyroSteer includes three starting templates: `Base Steering` (either hand to `LX` at ±90°), `Base Flying` (left-hand roll/pitch to `LX/LY` at ±60°), and `Base Space Flight` (adds right-hand roll/pitch on `RX/RY` at ±60°). Each uses Grip Hold, a linear curve, and 10% anti-deadzone.

1. Open FGS and switch `GYRO OFF` -> `GYRO ON`.
2. Choose **Activation** per hand (`Grip Hold`, `Grip Toggle`, `LB/RB Hold`, or `LB/RB Toggle`).
3. Choose **Neutral Position**: **`On Activation`** sets your current wrist pose as zero on each press; **`Fixed`** uses a repeatable calibrated pose via **`Set (2s)`**.
4. **Close the SteamVR overlay** before testing in the game. While the dashboard has focus, watch the live curves and `Live output` bars on each hand card.

[<img src="images/guide-center.png" width="460" alt="On Activation and Fixed: Set first; the Calibrate (2 s) prompt requests a neutral pose that has not yet been saved.">](images/guide-center.png)

### Game layouts and templates

Open the profile name in the top row. **Game layouts** save automatically. In **LIBRARY**, check the destination under `Clone settings` before pressing `Clone`. Use `+ New template` to save a named copy or `Overwrite` (with `Before` / `After` diff) to update an existing template.

[<img src="images/guide-library.png" width="680" alt="Rally Practice marked Active and named as the clone destination, beside the three base templates.">](images/guide-library.png)

## If the game does not respond

Check detection first. In the top example, `Left controller lost` and `Not Detected` mean there is no input angle. Below, `LX, LY: Live tilt` and `Active` show a live hand.

[<img src="images/guide-status.png" width="400" alt="Two demo states: missing left controller with centered pad above; active left hand with the pad displaced right below.">](images/guide-status.png)

1. **No graph movement:** check `GYRO ON`, the hand's assigned axis (`Roll`/`Pitch`/`Yaw`), `View`, and activation button. If `Fixed: Set first` appears, calibrate. Check `STATUS` and wake the controller if missing.
2. **Graph moves, game does not:** close the dashboard. For stick axes, test the physical stick with `GYRO OFF` first. For `JOY` axes in `PC Streaming`, confirm `PC Bridge: Online` in FGS and `DI[0] OK` in `Frame-PC-Bridge.exe` (`Verify All`), and check that both devices are on the same Private LAN.
3. **Wrong center or direction:** release and re-engage in a neutral pose (or recalibrate `Fixed`), and toggle **Invert** above the axis selector.
4. **Diagnostics:** `v1.1.0` logs lightweight steering state transitions (`steer_acquired`, `steer_dropped`, `steer_dt_hitch`, `steer_suspended`, `steer_resumed`) in `journalctl --user -b -u framegyrosteer.service` when troubleshooting dropouts.

## Tuning by feel: examples from saved profiles

If the graph responds immediately but the car ignores small turns, start with `Linear` and raise `Anti-deadzone` gradually until small corrections keep you on line. `Deadzone` (in degrees) does the opposite and ignores small wrist jitter near center.

| Saved LX settings | What they do |
|---|---|
| [GRIP: Combat Racing](images/grip.png): `Wide`, **32.4%** anti-deadzone | Strong initial signal to overcome the game's internal stick deadzone. |
| Colin McRae Rally 2.0, standalone Quest port: `Linear`, **13.5%** | Even linear response right past the initial deadzone step. |
| [Mafia VR](images/mafia.png): `Wide`, **10%**, range **±107°** | Either hand steers shared `LX` with extra wrist travel for wide turns. |
| EVERSPACE 2, `es2` template: `Relaxed`, **0%** | Soft center for fine aim; half wrist range outputs about 30% deflection. |

### Tested games and known limits

| Game runs on | Game | Tested input |
|---|---|---|
| Frame | BeamNG.drive (flat); GRIP (PCVR build) | Gamepad steering |
| Frame | Colin McRae Rally 2.0 (Quest VR port); Descent 1 & 2 VR | Android/OpenXR & Non-Steam Force On |
| Frame | Mafia 1 with ALXGtech VR mod; ARK-ADE | Standalone OpenXR / OpenVR |
| Frame | Aircar | Two-stick flight |
| PC stream | Assetto Corsa VR; BeamNG.drive (flat and VR); EVERSPACE 2 | VRLink sticks |
| Frame & PC | Virtual Joy driver & transport | Linux `/dev/uinput` evdev (`FGS Virtual Stick`) & Windows `vJoy` LAN bridge (`Frame-PC-Bridge.exe`) |

**Known limits:** Standalone ARM/OpenVR `Walk` binding in Half-Life: Alyx remains unconfirmed; games that read only digital D-pad by default (such as Super Hexagon) need a Steam Input remap; full 3D position-tracked virtual cockpits are outside FGS scope.

[Early steering demo (older panel)](https://www.youtube.com/watch?v=TSsdyM_nV_k) · [Devlog: four stick axes](https://t.me/ganjjgames/4/6554) · [YouTube EN](https://www.youtube.com/@GanJJGames) · [YouTube RU](https://www.youtube.com/@AlexGoncharovYT) · [ALXGtech](https://github.com/ALXGtech/)
