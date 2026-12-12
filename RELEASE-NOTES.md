# FrameGyroSteer v1.0.2

## English

### Bug fixes
- **Simultaneous two-hand control fixed.** Left and right hands now steer at the same time when assigned to separate sticks (for example, Left Stick on the left hand and Right Stick on the right hand in standalone Frame Controller, Non-Steam Force On, Standalone Gamepad, and PC Streaming). Previously, activating the second hand stole single global ownership and zeroed the first hand, and pressing both hands in the same poll ignored both.
- **Independent release, tracking loss, and calibration per hand.** Releasing one hand, losing tracking on one controller, or leaving one hand uncalibrated no longer cancels or resets the other hand's active steering.
- **Shared-axis handoff preserved.** When both hands map to the same stick axis (such as `Base Steering`) or the shared `LT/RT` yaw channel, last-press handoff still carries the live filtered angle smoothly without jumps or snap-back.
- **Dashboard dual-hand telemetry.** Both Left Hand and Right Hand cards now display `Active` together, the status bar lists all active axes (for example `LX, LY, RX, RY: Live tilt`), all active axis plots update simultaneously, each stick readout names its actual hand owner, and controller-loss notices trigger for either active hand.

### Included from v1.0.1
- **Non-Steam Force On** in **Standalone Frame Controller** for compatible standalone VR games launched outside Steam, sharing **Last used** with **PC Streaming**.
- **Clean first-run dashboard** with three built-in templates even if older legacy profiles cannot be imported.

[Quick start](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.0.2/README.md) · [Installation and upgrade](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.0.2/INSTALL.md)

## Русский

### Исправленные ошибки
- **Починено одновременное управление двумя руками.** Левая и правая руки теперь работают одновременно, когда назначены на разные стики (например, левый стик на левой руке и правый на правой - в Standalone Frame Controller, Non-Steam Force On, Standalone Gamepad и PC Streaming). Раньше активация второй руки забирала единственного глобального владельца и сбрасывала первую руку в ноль, а одновременное нажатие обеих рук в одном кадре отбрасывало обе.
- **Независимые отпускание, потеря трекинга и калибровка для каждой руки.** Отпускание одной руки, временная потеря трекинга, отключение или отсутствие калибровки на одном контроллере больше не сбрасывают активное управление второй рукой.
- **Сохранён плавный перехват на общих осях.** Когда обе руки назначены на одну и ту же ось стика (как в `Base Steering`) или на общий канал рысканья `LT/RT`, перехват по последнему нажатию сохраняет текущий отфильтрованный угол без рывка и без автовозврата отпущенного hold.
- **Отображение обеих рук на дашборде.** Обе карточки (`Left Hand` и `Right Hand`) одновременно показывают `Active`, в шапке выводятся все активные оси (например, `LX, LY, RX, RY: Live tilt`), одновременно обновляются графики всех активных осей, подписи стиков показывают реального владельца, а уведомление о потере контроллера срабатывает для любой активной руки.

### Включено из v1.0.1
- **Non-Steam Force On** в режиме **Standalone Frame Controller** для совместимых автономных VR-игр, запущенных вне Steam, с общим **Last used** для **PC Streaming**.
- **Новый дашборд сразу при первой установке** с тремя встроенными шаблонами, даже если старые профили не удалось перенести.

[Быстрый старт](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.0.2/README.ru.md) · [Установка и обновление](https://github.com/ALXGtech/FrameGyroSteer/blob/v1.0.2/INSTALL.md)
