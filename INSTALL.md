# FrameGyroSteer 1.1.0 | Steam Frame

## Install on Steam Frame

Requires ARM64 SteamOS VR, standard system CPython 3.14, SteamVR, system Noto Sans Regular/Bold, and Lepton in the default Steam library. Start SteamVR at least once before installing. No sudo.

1. Download and extract all of `FrameGyroSteer-v1.1.0-SteamFrame.zip` into a new directory. Keep Steam and SteamVR running. In a terminal in that directory, run `sh Install.sh` as the normal desktop user.
2. `pending: install` means the request is queued. The installer applies it at the next normal headset boot. A Steam restart, logout, or sleep does not apply it.
3. After boot, run `sh Install.sh status` and look for `effective: installed (verified)` with no pending request. Open FrameGyroSteer in the SteamVR dashboard. It starts with gyro output off.

## Optional Windows companion (`Frame-PC-Bridge-v1.1.0-Windows.zip`)

Only needed when routing **Virtual Joy (`Joy_X..Joy_Rz`)** axes during **PC Streaming** to Windows `vJoy`. Standard stick axes (`VR` tag) stream natively over VRLink with no Windows app.

1. Extract `Frame-PC-Bridge-v1.1.0-Windows.zip` on your Windows 10/11 PC and launch `Frame-PC-Bridge.exe`.
2. Click **Prepare PC (1-Click)** (1 UAC prompt) if any readiness item is amber or red, then click **Verify All** to confirm `UDP: PASS | ViGEmBus: PASS | vJoy #1 (1-slot): PASS | DI[0] OK`.
3. On Steam Frame in `PC Streaming` mode, click **PC Bridge** in the header (or **Scan LAN** in the axis popover).

## Upgrade from 1.0.0, 1.0.1, or 1.0.2

Remove the installed version first using its **Remove FrameGyroSteer** entry, or run `sh "$HOME/.local/share/FrameGyroSteer/Remove.sh"` and type `REMOVE`. Boot normally, then run `sh Install.sh status` from the **previous version's** extract. Confirm `effective: no RC5 receipt` and no pending request before installing 1.1.0. Removal keeps your profiles in `~/Documents/FrameGyroSteer`.

## Remove or recover

Use **Remove FrameGyroSteer** or the installed `Remove.sh` as above. Removal applies on the next boot. Keep the ZIP that started any pending operation. If the request remains pending, inspect `journalctl --user -b -u fgs-rc5-apply.service` and use `sh Install.sh recover` from that same extract; recovery also applies on the next boot. Do not manually overwrite installed files or delete an installer journal.

Native notices: `maintenance.zip` > `payload/fgs-native-release-notices.zip`.

## Установка и обновление

Нужны ARM64 SteamOS VR, системный CPython 3.14, SteamVR, системные шрифты Noto Sans Regular/Bold и Lepton в стандартной библиотеке Steam. Хотя бы раз запустите SteamVR перед установкой. `sudo` не нужен.

Распакуйте `FrameGyroSteer-v1.1.0-SteamFrame.zip` целиком в новую папку. Из неё выполните `sh Install.sh` без закрытия Steam и SteamVR. `pending: install` означает, что запрос принят и будет выполнен при следующей обычной загрузке шлема. После загрузки выполните `sh Install.sh status`: ожидается `effective: installed (verified)` без pending. Затем откройте FGS в панели SteamVR. Гироскоп при запуске выключен.

**Опциональный компаньон для Windows (`Frame-PC-Bridge-v1.1.0-Windows.zip`):** нужен только для передачи осей **Virtual Joy (`Joy_X..Joy_Rz`)** при стриме с ПК в Windows `vJoy` (обычные оси стиков `VR` идут через VRLink без программ на ПК). Распакуйте архив на ПК, запустите `Frame-PC-Bridge.exe`, при необходимости нажмите **Prepare PC (1-Click)**, проверьте **Verify All** (`DI[0] OK`) и нажмите **PC Bridge / Scan LAN** в панели FGS на шлеме.

Для перехода с 1.0.0, 1.0.1 или 1.0.2 сначала удалите установленную версию через **Remove FrameGyroSteer**, введите `REMOVE` и перезагрузите шлем. В каталоге распакованной **предыдущей версии** выполните `sh Install.sh status`: ожидается `effective: no RC5 receipt` без pending. Затем установите 1.1.0. Удаление сохраняет ваши профили.

Для диагностики незавершённой операции используйте `journalctl --user -b -u fgs-rc5-apply.service`. Запускайте `sh Install.sh recover` из распакованной версии, которая начала эту операцию. Восстановление выполняется при следующей загрузке.
