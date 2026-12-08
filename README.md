# FrameGyroSteer by ALXGtech

[Русский](README.ru.md) · [License](LICENSE.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Contributing](CONTRIBUTING.md)

![FrameGyroSteer: steer and fly with a tilt of your wrist. Flat or VR. On Steam Frame or streamed from PC.](images/banner-en.png)

**If you can steer with a stick, you can steer by tilting your wrist.** FrameGyroSteer maps the tilt of your Steam Frame controllers to the left and right sticks of a gamepad or to the sticks on the Frame VR controllers. The game receives the same stick input it already uses, so you don't need a separate gyro mod for each game.

In a racing game, choose how far you tilt your wrist for a full turn and how gently the wheel responds near the center. In a flight sim, use one hand for pitch and roll and the other for the second stick. FrameGyroSteer is free and runs on the headset, whether you play flat or in VR, locally or streamed from a PC.

![Aircar dashboard showing tilt input on both sticks](images/aircar-active.png)

*Aircar demo: start with both wrists in a comfortable neutral position. With `GYRO ON`, use each hand's activation button, then tilt the controllers. Rolling the left wrist sideways moves LX; tipping it forward or back moves LY. The same tilts on the right move RX and RY.*

[Watch a drive with motion controls](https://www.youtube.com/watch?v=TSsdyM_nV_k) · The video shows an earlier dashboard.

## Install, open the dashboard, remove

Download `FrameGyroSteer-v1.0.1-SteamFrame.zip` from the [latest GitHub release](https://github.com/ALXGtech/FrameGyroSteer/releases/latest). RC5p2 is for fresh installations only.

1. **Install:** Leave Steam and SteamVR running. Extract the entire `FrameGyroSteer-v1.0.1-SteamFrame.zip` on Steam Frame. Open a terminal in the extracted folder and run `sh Install.sh` as your normal user. `pending: install` means the request is saved. Continue your session.
2. **Open:** After the next normal headset boot, run `sh Install.sh status` from the extracted folder. When it shows `effective: installed (verified)` with no pending request, open **FrameGyroSteer** in the SteamVR dashboard.
3. **Remove:** Choose **Remove FrameGyroSteer** or run `sh "$HOME/.local/share/FrameGyroSteer/Remove.sh"` and confirm with `REMOVE`. With `pending: uninstall` the current installation remains usable. Removal takes effect on the next normal headset boot; expect `effective: no RC5 receipt` with no pending request. Your profiles are kept.

[Installation requirements and troubleshooting](INSTALL.md)

## Quick start: take your first turn

Choose a racing game that steers with the left stick.

1. With the gyro off and the dashboard closed, steer with the physical left stick. If the car doesn't turn, check the game's stick binding before setting up tilt.
2. On Frame, open FrameGyroSteer in the Steam dashboard. [Choose the mode for your game](#choose-where-the-game-runs), then select `Base Steering` in the template library. If your library doesn't have it, [set up steering by hand](#set-up-steering).
3. Switch to `GYRO ON`. Hold the controller comfortably, squeeze and hold Grip, then tilt your wrist sideways. Watch `LX` (left stick, horizontal) on the graph: a larger tilt makes a sharper turn. Release Grip and squeeze again to set a new center.
4. **Close the Steam dashboard** and try the same gesture in the game. While the quick menu or overlay is open, you can see the tilt on the graph, but the game doesn't receive it.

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

The panel runs on Steam Frame in all three modes. For a game running on the headset, choose by the input the game expects. If the PC runs the game and streams it to Frame, choose `PC Streaming`, whether you play on a flat screen or in VR.

| Game and input | Setup |
|---|---|
| Local game with gamepad input | In Steam on Frame, set the controllers to act as a gamepad for the game. Check its Steam Input layout: moving the physical left stick sideways should steer with FGS off. Choose `Standalone Gamepad` in the panel. |
| Local game with VR-controller stick input | Keep the game's VR-controller bindings. Check what each physical stick does with FGS off. Choose `Standalone Frame Controller` to drive those stick axes by tilting your hands. |
| Flat or VR game streamed from PC | Start the usual Steam stream. Check the physical stick's binding in the host game and choose `PC Streaming` on Frame. You don't need to switch to gamepad mode on the headset or install FGS on Windows. |

Choose the destination first, then switch to `GYRO ON` to enable output.

[<img src="images/guide-modes.png" width="650" alt="Standalone Gamepad selected beside Standalone Frame Controller and PC Streaming; gyro output is on.">](images/guide-modes.png)

### Non-Steam standalone VR games

Launch your VR game on Steam Frame as usual, including from the desktop or a script. In FGS, choose **Standalone Frame Controller**, tick **Non-Steam Force On** next to the gyro switch, then turn on **GYRO ON** and use your configured Grip or bumper activation. The game does not need a Steam shortcut, but it needs to read supported Frame controller stick input through the FGS VR layer.

![Standalone Frame Controller selected, Non-Steam Force On checked, and GYRO ON](https://raw.githubusercontent.com/ALXGtech/FrameGyroSteer/v1.0.1/images/non-steam-force-on.png)

This mode shares **Last used** with **PC Streaming**. Edits carry over. Choose **Save template** to keep a named copy. Untick the box to restore automatic game profiles.

Tested in **Descent 1 & 2 VR** launched outside Steam. With the box unchecked, tilting did not steer the ship. With it checked, tilt steering worked.

![Descent comparison: Force On off, then checked, then the ship steers left and right](https://raw.githubusercontent.com/ALXGtech/FrameGyroSteer/v1.0.1/images/descent-force-on.webp)

- **Standalone Gamepad** does not have this option yet. Creating a virtual gamepad outside a Steam game is not supported by this mode.
- **PC Streaming** does not need this option. With **GYRO ON**, it sends gyro input during streaming regardless of the game or its input mode.

## Set up steering

FrameGyroSteer includes three starting templates. `Base Steering` maps either hand to LX at ±90°. `Base Flying` maps left-hand roll and pitch to LX/LY at ±60°. `Base Space Flight` adds right-hand roll and pitch on RX/RY, also at ±60°. Each uses Grip Hold, a linear curve and 10% anti-deadzone. Pick the closest template and adapt it to your game.

1. Open the FGS panel. Press `GYRO OFF` so it reads `GYRO ON`. In `Left Hand`, under `Left Stick`, select `LX (roll)`. A highlighted assignment is already active; pressing it again clears it. For this test, leave other motions unassigned.
2. Choose `Grip Hold` and `Neutral Position` → `On Activation`. Under `Left X`, choose `View` to see the graph and `Edit` to tune the axis. Start with `Linear`, `Range` 90° (full output at ±90°) and `Anti-deadzone` 10% if the game ignores small turns.
3. Hold the controller as if holding a wheel straight ahead. Squeeze Grip and roll your wrist left, then right: LX should move to opposite sides on the graph. Hold the angle steady and shift your hand sideways: LX should stay put. Release Grip to stop steering; grip again to set a new center.
4. **Close the Steam Overlay to test in the game.** While the dashboard has focus, use the FGS graph to check motion. For a hand-over-hand wheel, repeat step 1 in `Right Hand`, assigning the same `LX (roll)` and `Grip Hold`. Release one grip and steer with the other. If steering is reversed, select LX under `Invert Axis`.

Compare the input angle with the stick output. In this example `Roll +35°` produces `LX +45%`. LY is also assigned so you can see the two-axis pad; pitch stays at zero.

[<img src="images/guide-steering.png" width="420" alt="Left hand using Grip Hold and LX (roll); the pad moves right while pitch stays centered.">](images/guide-steering.png)

## Set up flight controls

Start with `Base Flying`. Hold the left Grip and use one wrist for both axes: tilt sideways for roll (LX), then tip the controller forward or back for pitch (LY). If the nose drops when you want it to rise, invert LY. `Base Space Flight` adds your right hand to drive the right stick. The game's own bindings determine what each stick does.

Turn on `View` for the axes you want to see and tilt one controller at a time to see which stick responds. Gamepad output gives you four stick axes and one more axis split across LT/RT. You can leave other actions on the buttons.

For push-on, push-off control, choose `LB Toggle` for the left hand and `RB Toggle` for the right. Press once to engage and again to release. Blue buttons show assigned axes even when the hand reads `Idle`.

[<img src="images/guide-flight.png" width="420" alt="Left roll and pitch assigned to LX and LY; right roll and pitch assigned to RX and RY while the right hand is idle.">](images/guide-flight.png)

## Center, curves and saved layouts

- **Center:** `On Activation` takes your current pose as neutral each time you engage. For a repeatable center, choose `Fixed`, press `Set (2s)` and hold that hand still in its neutral pose for two seconds. Calibrate the other hand separately. `Grip Toggle` latches on one press and releases on the next; LB (left) and RB (right) also offer Hold and Toggle.

[<img src="images/guide-center.png" width="460" alt="On Activation and Fixed: Set first; the Calibrate (2 s) prompt requests a neutral pose that has not yet been saved.">](images/guide-center.png)

1. Under `View`, select the graphs to display. Under `Edit`, select only the axes you want to change.
2. Start with `Linear`. With `Range` at 90°, a 90° tilt gives full stick output. Lower `Range` for a tighter turn with less tilt.

[<img src="images/guide-curves.png" width="600" alt="All four stick axes selected for both View and Edit, with Linear response and a 90° range.">](images/guide-curves.png)

### Game layouts and templates

1. Open the profile name in the top row. `Game layouts` save automatically. In `LIBRARY`, check the destination under `Clone settings` before using `Clone` to copy settings into the active layout.

[<img src="images/guide-library.png" width="680" alt="Rally Practice marked Active and named as the clone destination, beside the three base templates.">](images/guide-library.png)

- **Create a copy:** Choose `+ New template`, enter a unique name and press `Save template`. Existing templates keep their settings.
- **Update a template:** Choose `Overwrite` on its row. Compare `Before` and `After` before confirming `Overwrite`. The example would change the LX range in `Track Steering` from 90° to 75°.
- **Try settings:** Edits made while previewing a template go to `Last used`. The named template stays unchanged until you overwrite it. Deleting the selected entry also returns you to `Last used`.

[<img src="images/guide-template.png" width="500" alt="Separate dialogs: save a new Rally Practice 75 template, or review the LX range change before overwriting Track Steering.">](images/guide-template.png)

## If the game does not respond

Check detection first. In the top example, `Left controller lost` and `Not Detected` mean there is no input angle; the pad is centered. Below, `LX, LY: Live tilt` and `Active` show a detected hand: compare the +35° roll input with the +45% LX output.

[<img src="images/guide-status.png" width="400" alt="Two demo states: missing left controller with centered pad above; active left hand with the pad displaced right below.">](images/guide-status.png)

1. **No graph movement:** check `GYRO ON`, the hand, highlighted assignment, `View` and the activation button. If `Fixed: Set first` appears, calibrate. Check `STATUS` and wake the controller if missing.
2. **Graph moves, game does not:** close the dashboard. With `GYRO OFF`, test the same axis on the physical stick. If that fails too, correct the game's bindings or Steam layout first. If it works, recheck the FGS output mode and assigned stick, then enable gyro again.
3. **Wrong center or direction:** release and re-engage in a neutral pose, or repeat fixed calibration. Check `Invert Axis`. If reporting a problem, include the game, local/streamed mode, hand, axis, activation, `STATUS`, and whether the graph and physical stick each worked.

## Tuning by feel: examples from saved profiles

**The car ignores small steering inputs.** Watch LX on the graph, close the overlay and repeat the same movement in the game. If the graph responds immediately but you have to tilt much farther before the car turns, start with `Linear` and raise `Anti-deadzone` a little at a time. Stop when a small correction keeps you on line. If the steering jumps as soon as you move, back it off. `Deadzone`, measured in degrees, does the opposite: it ignores small movements of your wrist.

| Saved LX settings | What they do |
|---|---|
| [GRIP: Combat Racing](images/grip.png): `Wide`, **32.4%** anti-deadzone | It took a strong initial stick signal to get the car turning. The 32.4% is the compensation in the profile, not a measurement of the game's internal deadzone. |
| Colin McRae Rally 2.0, standalone Quest port: `Linear`, **13.5%** | After that initial compensation, steering increases evenly as you tilt. The saved curve is a straight line. |
| [Mafia VR](images/mafia.png): `Wide`, **10%**, range **±107°** | Either hand can steer the same LX. Custom curve points bring the steering in earlier while leaving plenty of wrist travel for a sweeping turn. |
| EVERSPACE 2, `es2` template: `Relaxed`, **0%** | A softer center helps with small course corrections: halfway through the tilt range, the stick is only about 30% across. I found two or three axes split between both hands comfortable in flight. |

**Which curve should I try?** If the game responds as soon as you move, try `Linear` at 0% anti-deadzone. If you keep weaving on a straight or overshooting a target, `Relaxed` gives you more wrist travel for small corrections. If a quick maneuver takes too much tilt, try `Aggressive`: the stick moves farther near center. Try it without a large anti-deadzone first.

In [Gran Turismo 3](images/gt3.png), one hand steers LX in `Standalone Frame Controller` mode. Here's the other end of the scale: my Aircar profile drives four axes in `Standalone Gamepad` mode.

### Other tested cases and limits

These are games I've driven, flown or checked on development installations. They were not retested with this first-install package.

| Game runs on | Game | Tested input |
|---|---|---|
| Frame | BeamNG.drive (flat); GRIP (PCVR build) | Gamepad steering |
| Frame | Colin McRae Rally 2.0 (Quest VR port) | Steering in Android/OpenXR |
| Frame | Mafia 1 with the ALXGtech VR mod | Steering in the OpenXR PCVR build |
| Frame | ARK-ADE | Stick input in the OpenVR PCVR build |
| Frame | Aircar | Two-stick flight |
| PC stream | Assetto Corsa VR; BeamNG.drive (flat and VR) | Steering in each mode |
| PC stream | EVERSPACE 2 | Flight |

Standalone ARM/OpenVR bindings in Half-Life: Alyx remain unconfirmed. Virtual HOTAS/HOSAS, a position-tracked cockpit and other headsets are outside tested support.

[Early steering demo (older panel)](https://www.youtube.com/watch?v=TSsdyM_nV_k) · [Devlog: four stick axes](https://t.me/ganjjgames/4/6554) · [YouTube EN](https://www.youtube.com/@GanJJGames) · [YouTube RU](https://www.youtube.com/@AlexGoncharovYT) · [ALXGtech](https://github.com/ALXGtech/)
