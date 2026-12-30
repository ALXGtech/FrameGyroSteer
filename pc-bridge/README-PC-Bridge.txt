Frame PC Bridge (FrameGyroSteer v1.1.0 Windows Companion)
=========================================================

EN / Quick Start
----------------
1. Run Frame-PC-Bridge.exe (single portable x64 executable, no installer or extra DLLs).
   Only one GUI instance runs at a time; launching a second copy brings the running window to front.
   Default mode is 1-slot vJoy (Slot #1 at DirectInput DI[0], 8 axes):
   - Serves FrameGyroSteer Virtual Joy (client="fgs", Joy_X..Joy_Rz) over LAN UDP 39721 with a 500 ms watchdog.
   - Standard FrameGyroSteer stick axes (VR tag) stream natively over Steam Link / VRLink without this app.
   - If you run two virtual-joystick bridge clients simultaneously, tick "Dual vJoy slots" and click Prepare PC.
2. If any readiness item is amber or red, click "Prepare PC (1-Click)" (1 UAC prompt):
   - Saves a restore snapshot of your original PC state (including vJoy registry and PnP state)
     in %LOCALAPPDATA%\FrameUniversalCockpit\ before making any changes.
   - Adds inbound Windows Firewall rule for UDP 39721 (Private profile).
   - Downloads and verifies SHA-256 of missing official ViGEmBus 1.22.0 / vJoy 2.2.2.0 installers
     (or uses offline copies placed in an "installers\" folder beside Frame-PC-Bridge.exe).
   - Preserves pre-existing user vJoy slots: in 1-slot default mode it removes only an extra slot
     previously created by the Bridge so DI[0] always points to active Slot #1.
3. Click "Verify All" anytime (no UAC) to test UDP loopback, Firewall, ViGEmBus, vJoy Slot #1,
   and DirectInput DI[0] device order.
4. On Steam Frame in FrameGyroSteer: select PC Streaming, assign at least one JOY axis (Joy X..Joy Rz),
   then click "PC Bridge" in the header or "Scan LAN" inside the axis popover.
5. Click "Restore Original State" (1 UAC prompt) to undo firewall changes, bridge-created vJoy slots,
   and ONLY drivers installed by the Bridge.
6. CLI flags: --minimized, --wait-single-instance, --dual-vjoy, --single-vjoy,
   --self-test, --probe-drivers, --verify, --test-vigem, --appdata <dir>,
   --headless [--dry-run] [--port N], --render-ui-shots <dir>.

RU / Краткая инструкция
-----------------------
1. Запустите Frame-PC-Bridge.exe (один портативный x64 файл, без установки и внешних DLL).
   Защищён от повторного запуска: повторный клик выводит уже открытое окно на передний план.
   Режим по умолчанию - 1 слот vJoy (Slot #1 на DirectInput DI[0], 8 осей):
   - Принимает оси FrameGyroSteer Virtual Joy (client="fgs", Joy_X..Joy_Rz) по локальной сети UDP 39721 (watchdog 500 мс).
   - Обычные оси стиков FrameGyroSteer (тег VR) работают через Steam Link / VRLink без этой программы.
   - Для одновременной работы двух клиентов виртуального джойстика включите галочку "Dual vJoy slots" и нажмите Prepare PC.
2. Если хотя бы один пункт в чеклисте жёлтый или красный - нажмите "Prepare PC (1-Click)" (1 запрос UAC):
   - До любых правок сохраняет снимок исходного состояния ПК (включая реестр и PnP-состояние vJoy)
     в %LOCALAPPDATA%\FrameUniversalCockpit\.
   - Открывает входящее правило Windows Firewall для UDP 39721 (профиль Private).
   - Скачивает с проверкой SHA-256 недостающие официальные установщики ViGEmBus 1.22.0 / vJoy 2.2.2.0
     (или берёт офлайн-копии из папки "installers\" рядом с Frame-PC-Bridge.exe).
   - Не трогает чужие слоты vJoy: в 1-слотовом режиме удаляет только лишний слот, ранее созданный самим Bridge,
     чтобы DirectInput DI[0] всегда указывал на рабочий Slot #1.
3. Кнопка "Verify All" (без UAC) проверяет UDP loopback, Firewall, ViGEmBus, vJoy Slot #1 и порядок DirectInput DI[0].
4. На Steam Frame в FrameGyroSteer выберите PC Streaming, назначьте хотя бы одну ось JOY (Joy X..Joy Rz),
   затем нажмите "PC Bridge" в шапке или "Scan LAN" в поповере оси.
5. Кнопка "Restore Original State" (1 запрос UAC) полностью откатывает правило Firewall, созданные Bridge слоты vJoy
   и ТОЛЬКО те драйверы, которые установил сам Bridge.
