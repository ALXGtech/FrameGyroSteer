# FrameGyroSteer v1.1.0

## English

### New features
- **Virtual Joy (6 independent bipolar axes `Joy_X..Joy_Rz`, schema v5).** Route any wrist motion (Roll, Pitch, Yaw) on either hand to six standalone or PC-streamed virtual joystick axes alongside standard gamepad and VR-controller sticks.
  - **Standalone on Steam Frame (no PC):** exposes a Linux `/dev/uinput` virtual joystick (`FGS Virtual Stick`) with pure-Joy **Non-Steam Force On** support.
  - **PC Streaming (`Frame-PC-Bridge-v1.1.0-Windows.zip`):** optional single-EXE Windows companion (`Frame-PC-Bridge.exe`) receives `Joy_X..Joy_Rz` over LAN (`UDP 39721`, `500 ms` watchdog) and drives Windows `vJoy` `Slot #1` at DirectInput `DI[0]` by default (with opt-in `--dual-vjoy`, 1-click `Prepare PC`, `Verify All`, and full `Restore Original State` rollback). Clean C# build sources are included under `pc-bridge/` in `FrameGyroSteer-v1.1.0-source.zip`.
- **Updated Dashboard UI (1-click Axis Routing popover).** Compact `Axis Routing` selectors per hand with color-coded `PAD` / `VR` / `JOY` output tags, inline **Invert**, 1-click output popover with **Scan LAN**, top-header **PC Bridge** status button, and dynamic curve grid supporting up to 6 simultaneous live plots.

### Fixes & diagnostics
- **Fixed standby wake deadlock in `driver_fgsstream.so`.** Moved `TrackedDevicePoseUpdated` callbacks out from under the driver state mutex with safe shutdown drain, preventing `vrserver` hangs when waking Steam Frame from standby.
- **Reliable `Fixed` calibration and smooth live curves in `PC Streaming`.** `PC Streaming` now auto-resumes after `Fixed` (`Calibrated`) 2-second calibration, opens zero UDP sockets when `Joy_*` axes are not active in `PC Streaming`, and updates the live tilt curve without `5 FPS` stalls or RTT-jitter redraws.
- **Eliminated `dt_gap` frame hitches.** Replaced full `/proc` scans with a single-file `/proc/<vrserver_pid>/stat` fast path (`~0.04 ms`), cached `IVRPaths_002` handles, and added `0.1..0.5 s` hitch tolerance so opening the dashboard or brief load spikes no longer drop steering.
- **Lightweight transition diagnostics.** Edge-triggered JSON state-change logging (`steer_acquired`, `steer_dropped`, `steer_dt_hitch`, `steer_suspended`, `steer_resumed`) in `journalctl --user -b -u framegyrosteer.service` with zero hot-loop cost.

### Included from v1.0.1 and v1.0.2
- Simultaneous two-hand control with independent release/calibration and smooth shared-axis handoff.
- **Non-Steam Force On** for standalone VR games launched outside Steam, sharing **Last used** with **PC Streaming**.

[Quick start & axis guide](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.1.0/README.md) · [Installation and upgrade](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.1.0/INSTALL.md)

## Русский

### Новые возможности
- **Virtual Joy (6 независимых двунаправленных осей `Joy_X..Joy_Rz`, схема v5).** Назначайте любое движение кисти (Roll, Pitch, Yaw) обеих рук на шесть осей виртуального джойстика наряду со стандартными осями геймпада и стиков VR-контроллеров.
  - **Автономно на Steam Frame (без ПК):** создаёт виртуальный Linux `/dev/uinput` джойстик (`FGS Virtual Stick`) с поддержкой **Non-Steam Force On** для профилей только с `JOY`.
  - **Стрим с ПК (`Frame-PC-Bridge-v1.1.0-Windows.zip`):** опциональный портативный однофайловый мост `Frame-PC-Bridge.exe` для Windows принимает `Joy_X..Joy_Rz` по локальной сети (`UDP 39721`, watchdog `500 мс`) и подаёт их в `vJoy Slot #1` на DirectInput `DI[0]` по умолчанию (поддерживает 1-клик `Prepare PC`, `Verify All`, `Restore Original State` и opt-in `--dual-vjoy`). Исходный код C# включён в `pc-bridge/` внутри `FrameGyroSteer-v1.1.0-source.zip`.
- **Обновлённый интерфейс дашборда (1-клик поповер Axis Routing).** Компактные селекторы `Axis Routing` на карточках рук с цветовыми тегами `PAD` / `VR` / `JOY`, кнопка **Invert** прямо над осью, 1-клик поповер с кнопкой **Scan LAN**, индикатор **PC Bridge** в шапке и динамическая сетка до 6 живых графиков одновременно.

### Исправления и диагностика
- **Устранён deadlock `driver_fgsstream.so` при выходе из сна.** Вызовы `TrackedDevicePoseUpdated` вынесены из-под мьютекса состояния драйвера с безопасным завершением при выгрузке, чтобы `vrserver` не зависал после пробуждения Steam Frame.
- **Калибровка `Fixed` и плавный график в `PC Streaming`.** Режим `PC Streaming` автоматически возвращается после 2-секундной калибровки `Fixed` (`Calibrated`), открывает UDP-сокеты только при активных осях `Joy_*` в `PC Streaming` и обновляет живой график наклона без просадок до `5 FPS` и лишних перерисовок от джиттера RTT.
- **Устранены сбросы `dt_gap` под нагрузкой.** Полный скан `/proc` заменён на быстрое чтение одного файла `/proc/<vrserver_pid>/stat` (`~0.04 мс`), закэшированы хэндлы `IVRPaths_002`, добавлен допуск кратких просадок `0.1..0.5 с`.
- **Лёгкий журнал переходов состояния.** Логирование смен состояния (`steer_acquired`, `steer_dropped`, `steer_dt_hitch`, `steer_suspended`, `steer_resumed`) в `journalctl --user -b -u framegyrosteer.service` без нагрузки на основной цикл.

### Включено из v1.0.1 и v1.0.2
- Одновременное управление двумя руками с независимым отпусканием/калибровкой и плавным перехватом на общих осях.
- **Non-Steam Force On** для автономных VR-игр вне Steam с общим **Last used** для **PC Streaming**.

[Быстрый старт и гайд по осям](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.1.0/README.ru.md) · [Установка и обновление](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.1.0/INSTALL.md)
