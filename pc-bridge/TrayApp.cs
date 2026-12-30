using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Net;
using System.Net.Sockets;
using System.Security.Principal;
using System.Threading;
using System.Windows.Forms;

namespace FucPcBridge
{
    public sealed class WindowsBridgeInjector : IBridgeInjector
    {
        private readonly bool _dryRun;
        private readonly string _appDataDir;
        private readonly KeyboardInjector _kb;
        private readonly ViGEmDirectClient _vigem;
        private readonly VJoyDynamicClient _vjoy;
        private readonly VJoyDynamicClient _vjoyFgs;
        private readonly bool _elevated;
        private readonly object _joyLock = new object();

        private bool _dualVjoyMode;
        private bool _fucJoyWanted;
        private bool _fgsJoyWanted;
        private string _sharedJoyOwner;
        private bool _sharedSlotConflict;
        private HashSet<int> _lastFucBtns = new HashSet<int>();
        private Dictionary<string, int> _lastFucAxes = new Dictionary<string, int>();
        private HashSet<int> _lastFgsBtns = new HashSet<int>();
        private Dictionary<string, int> _lastFgsAxes = new Dictionary<string, int>();

        public WindowsBridgeInjector(bool dryRun)
            : this(dryRun, null, null)
        {
        }

        public WindowsBridgeInjector(bool dryRun, bool? dualVjoyOverride, string appDataDirOverride)
        {
            _dryRun = dryRun;
            _appDataDir = string.IsNullOrEmpty(appDataDirOverride) ? SnapshotStore.DefaultAppDataDir() : appDataDirOverride;
            _kb = new KeyboardInjector(dryRun);
            _vigem = new ViGEmDirectClient(dryRun);
            LauncherState st = SnapshotStore.LoadState(_appDataDir);
            _dualVjoyMode = dualVjoyOverride.HasValue ? dualVjoyOverride.Value : st.dual_vjoy_slots;
            _vjoy = new VJoyDynamicClient(dryRun, st.vjoy_slot_id, true, _dualVjoyMode);
            if (!dryRun) _vjoy.AutoSelectCompatibleSlot(st.vjoy_slot_id);
            uint fgsInit = (st.fgs_vjoy_slot_id >= 1 && st.fgs_vjoy_slot_id <= 16 && st.fgs_vjoy_slot_id != _vjoy.DeviceId)
                ? st.fgs_vjoy_slot_id
                : (_vjoy.DeviceId == 2u ? 1u : 2u);
            _vjoyFgs = new VJoyDynamicClient(dryRun, fgsInit, false, _dualVjoyMode);
            if (!dryRun && _dualVjoyMode) _vjoyFgs.AutoSelectCompatibleFgsSlot(fgsInit, _vjoy.DeviceId);
            _elevated = CheckElevated();
        }

        public static bool CheckElevated()
        {
            try
            {
                using (WindowsIdentity id = WindowsIdentity.GetCurrent())
                {
                    var p = new WindowsPrincipal(id);
                    return p.IsInRole(WindowsBuiltInRole.Administrator);
                }
            }
            catch
            {
                return false;
            }
        }

        public bool UipiBlocked { get { return _kb.UipiBlocked; } }
        public int UipiCount { get { return _kb.UipiCount; } }
        public bool PadPlugged { get { return _vigem.Plugged; } }
        public bool DryRun { get { return _dryRun; } }
        public string AppDataDir { get { return _appDataDir; } }
        public bool DualVJoyMode { get { lock (_joyLock) { return _dualVjoyMode; } } }
        public bool SharedSlotConflict { get { lock (_joyLock) { return _sharedSlotConflict; } } }
        public bool AnyJoyAcquired { get { lock (_joyLock) { return _vjoy.Acquired || _vjoyFgs.Acquired; } } }
        public string SharedJoyOwner { get { lock (_joyLock) { return _sharedJoyOwner; } } }
        public bool JoyAcquired { get { lock (_joyLock) { return _dualVjoyMode ? _vjoy.Acquired : (_vjoy.Acquired && _sharedJoyOwner == BridgeEngine.ClientFuc); } } }
        public bool FgsJoyAcquired { get { lock (_joyLock) { return _dualVjoyMode ? _vjoyFgs.Acquired : (_vjoy.Acquired && _sharedJoyOwner == BridgeEngine.ClientFgs); } } }
        public ViGEmDirectClient ViGEm { get { return _vigem; } }
        public VJoyDynamicClient VJoy { get { return _vjoy; } }
        public VJoyDynamicClient VJoyFgs { get { return _vjoyFgs; } }

        public void ReloadVJoySlot(uint preferredSlot)
        {
            LauncherState st = SnapshotStore.LoadState(_appDataDir);
            ReloadVJoySlots(preferredSlot, st.fgs_vjoy_slot_id);
        }

        public void ReloadVJoySlots(uint preferredFucSlot, uint preferredFgsSlot)
        {
            lock (_joyLock)
            {
                if (!_vjoy.Acquired)
                    _vjoy.AutoSelectCompatibleSlot(preferredFucSlot);
                if (_dualVjoyMode && !_vjoyFgs.Acquired)
                    _vjoyFgs.AutoSelectCompatibleFgsSlot(preferredFgsSlot, _vjoy.DeviceId);
            }
        }

        public void SetDualVJoyMode(bool dual, uint preferredFucSlot, uint preferredFgsSlot)
        {
            lock (_joyLock)
            {
                if (_dualVjoyMode == dual)
                {
                    if (!_vjoy.Acquired) _vjoy.AutoSelectCompatibleSlot(preferredFucSlot);
                    if (_dualVjoyMode && !_vjoyFgs.Acquired) _vjoyFgs.AutoSelectCompatibleFgsSlot(preferredFgsSlot, _vjoy.DeviceId);
                    return;
                }

                // Relinquish departing handle cleanly (neutralized) before changing mode.
                if (!_dualVjoyMode && dual)
                {
                    if (_sharedJoyOwner == BridgeEngine.ClientFgs && _vjoy.Acquired)
                        _vjoy.Relinquish();
                }
                else if (_dualVjoyMode && !dual)
                {
                    if (_vjoyFgs.Acquired)
                        _vjoyFgs.Relinquish();
                }

                _dualVjoyMode = dual;
                _sharedJoyOwner = null;
                _sharedSlotConflict = false;

                if (!_vjoy.Acquired)
                    _vjoy.AutoSelectCompatibleSlot(preferredFucSlot);
                if (_dualVjoyMode && !_vjoyFgs.Acquired)
                    _vjoyFgs.AutoSelectCompatibleFgsSlot(preferredFgsSlot, _vjoy.DeviceId);

                if (_dualVjoyMode)
                {
                    if (_fucJoyWanted && _vjoy.EnsureAcquired())
                        _vjoy.SubmitState(_lastFucBtns, _lastFucAxes, BridgeEngine.ClientFuc);
                    if (_fgsJoyWanted && _vjoyFgs.EnsureAcquired())
                        _vjoyFgs.SubmitState(_lastFgsBtns, _lastFgsAxes, BridgeEngine.ClientFgs);
                }
                else
                {
                    if (_fucJoyWanted)
                    {
                        _sharedJoyOwner = BridgeEngine.ClientFuc;
                        _sharedSlotConflict = _fgsJoyWanted;
                        if (_vjoy.EnsureAcquired())
                            _vjoy.SubmitState(_lastFucBtns, _lastFucAxes, BridgeEngine.ClientFuc);
                    }
                    else if (_fgsJoyWanted)
                    {
                        _sharedJoyOwner = BridgeEngine.ClientFgs;
                        _sharedSlotConflict = false;
                        if (_vjoy.EnsureAcquired())
                            _vjoy.SubmitState(_lastFgsBtns, _lastFgsAxes, BridgeEngine.ClientFgs);
                    }
                }
            }
        }

        public void VerifyVJoyLive(out bool fucOk, out string fucDetail, out bool fgsOk, out string fgsDetail)
        {
            lock (_joyLock)
            {
                if (_vjoy.Acquired)
                {
                    fucOk = true;
                    fucDetail = "PASS - vJoy Slot #" + _vjoy.DeviceId + " already active in live session";
                }
                else if (!_vjoy.Available)
                {
                    fucOk = false;
                    fucDetail = "FAIL - vJoy unavailable (" + _vjoy.StatusText + ")";
                }
                else
                {
                    bool acq = false;
                    try
                    {
                        acq = _vjoy.EnsureAcquired();
                        if (!acq || !_vjoy.Acquired)
                        {
                            fucOk = false;
                            fucDetail = "FAIL - AcquireVJD failed (" + _vjoy.StatusText + ")";
                        }
                        else
                        {
                            bool sub = _vjoy.SubmitState(new HashSet<int>(), new Dictionary<string, int>());
                            Thread.Sleep(25);
                            _vjoy.Relinquish();
                            fucOk = sub && !_vjoy.Acquired;
                            fucDetail = fucOk
                                ? string.Format("PASS - live vJoy Slot #{0} acquire -> neutral -> relinquish ({1}ax/{2}btn)",
                                    _vjoy.DeviceId, _vjoy.AxisCount, _vjoy.ButtonCount)
                                : "FAIL - UpdateVJD or RelinquishVJD failed";
                        }
                    }
                    catch (Exception ex)
                    {
                        fucOk = false;
                        fucDetail = "FAIL - " + ex.Message;
                    }
                    finally
                    {
                        if (acq && _vjoy.Acquired) _vjoy.Relinquish();
                    }
                }

                if (!_dualVjoyMode)
                {
                    fgsOk = fucOk;
                    fgsDetail = fucOk
                        ? string.Format("PASS - shared Slot #{0} (1-slot mode; enable Dual-Slot for FUC+FGS joy together)", _vjoy.DeviceId)
                        : string.Format("FAIL - shared Slot #{0} unavailable", _vjoy.DeviceId);
                    return;
                }

                if (_vjoyFgs.Acquired)
                {
                    fgsOk = true;
                    fgsDetail = "PASS - FGS vJoy Slot #" + _vjoyFgs.DeviceId + " already active in live session";
                }
                else if (!_vjoyFgs.Available || _vjoyFgs.DeviceId == _vjoy.DeviceId)
                {
                    fgsOk = false;
                    fgsDetail = "WARN - FGS vJoy Slot #" + _vjoyFgs.DeviceId + " not created yet (" + _vjoyFgs.StatusText + ") - click Prepare PC";
                }
                else
                {
                    bool acqFgs = false;
                    try
                    {
                        acqFgs = _vjoyFgs.EnsureAcquired();
                        if (!acqFgs || !_vjoyFgs.Acquired)
                        {
                            fgsOk = false;
                            fgsDetail = "FAIL - FGS AcquireVJD failed (" + _vjoyFgs.StatusText + ")";
                        }
                        else
                        {
                            bool sub = _vjoyFgs.SubmitState(new HashSet<int>(), new Dictionary<string, int>(), BridgeEngine.ClientFgs);
                            Thread.Sleep(25);
                            _vjoyFgs.Relinquish();
                            fgsOk = sub && !_vjoyFgs.Acquired;
                            fgsDetail = fgsOk
                                ? string.Format("PASS - live FGS vJoy Slot #{0} acquire -> neutral -> relinquish ({1}ax/{2}btn)",
                                    _vjoyFgs.DeviceId, _vjoyFgs.AxisCount, _vjoyFgs.ButtonCount)
                                : "FAIL - FGS UpdateVJD or RelinquishVJD failed";
                        }
                    }
                    catch (Exception ex)
                    {
                        fgsOk = false;
                        fgsDetail = "FAIL - " + ex.Message;
                    }
                    finally
                    {
                        if (acqFgs && _vjoyFgs.Acquired) _vjoyFgs.Relinquish();
                    }
                }
            }
        }

        public void RefreshDrivers()
        {
            if (!_vigem.Plugged) _vigem.Probe();
            LauncherState st = SnapshotStore.LoadState(_appDataDir);
            ReloadVJoySlots(st.vjoy_slot_id, st.fgs_vjoy_slot_id);
        }

        public BridgeCapabilities GetCapabilities()
        {
            lock (_joyLock)
            {
                if (!_dualVjoyMode)
                {
                    bool slotAvail = _dryRun || _vjoy.Available;
                    return new BridgeCapabilities {
                        Kb = true,
                        Pad = _dryRun || _vigem.Available,
                        Joy = slotAvail,
                        JoyAxes = _dryRun ? 8 : _vjoy.AxisCount,
                        JoyBtns = _dryRun ? 32 : _vjoy.ButtonCount,
                        FucJoySlot = _vjoy.DeviceId,
                        FgsJoySlot = _vjoy.DeviceId,
                        FgsJoy = slotAvail,
                        FgsJoyAxes = _dryRun ? 8 : _vjoy.AxisCount,
                        FgsJoyBtns = _dryRun ? 32 : _vjoy.ButtonCount,
                        DualVJoyMode = false,
                        SharedSlotConflict = _sharedSlotConflict,
                        Elevated = _elevated,
                        PadStatus = _vigem.StatusText,
                        JoyStatus = _vjoy.StatusText,
                        FgsJoyStatus = _vjoy.Available
                            ? ("Shared Slot #" + _vjoy.DeviceId + " (solo FGS)")
                            : _vjoy.StatusText
                    };
                }

                bool fgsAvail = _dryRun || (_vjoyFgs.Available && _vjoyFgs.DeviceId != _vjoy.DeviceId);
                return new BridgeCapabilities {
                    Kb = true,
                    Pad = _dryRun || _vigem.Available,
                    Joy = _dryRun || _vjoy.Available,
                    JoyAxes = _dryRun ? 8 : _vjoy.AxisCount,
                    JoyBtns = _dryRun ? 32 : _vjoy.ButtonCount,
                    FucJoySlot = _vjoy.DeviceId,
                    FgsJoySlot = _vjoyFgs.DeviceId,
                    FgsJoy = fgsAvail,
                    FgsJoyAxes = _dryRun ? 8 : (fgsAvail ? _vjoyFgs.AxisCount : 0),
                    FgsJoyBtns = _dryRun ? 32 : (fgsAvail ? _vjoyFgs.ButtonCount : 0),
                    DualVJoyMode = true,
                    SharedSlotConflict = false,
                    Elevated = _elevated,
                    PadStatus = _vigem.StatusText,
                    JoyStatus = _vjoy.StatusText,
                    FgsJoyStatus = _vjoyFgs.StatusText
                };
            }
        }

        public void SetDevices(bool kb, bool pad, bool joy)
        {
            SetClientDevices(BridgeEngine.ClientFuc, kb, pad, joy);
        }

        public void SetClientDevices(string client, bool kb, bool pad, bool joy)
        {
            bool isFgs = string.Equals(client, BridgeEngine.ClientFgs, StringComparison.Ordinal);
            if (_dryRun)
            {
                Console.WriteLine(string.Format(
                    "{{\"kind\":\"dry_devices\",\"client\":\"{0}\",\"kb\":{1},\"pad\":{2},\"joy\":{3}}}",
                    isFgs ? BridgeEngine.ClientFgs : BridgeEngine.ClientFuc,
                    kb ? "true" : "false", pad ? "true" : "false", joy ? "true" : "false"
                ));
            }

            if (!isFgs)
            {
                if (pad) _vigem.EnsurePlugged();
                else _vigem.Unplug();
            }

            lock (_joyLock)
            {
                if (_dualVjoyMode)
                {
                    if (isFgs)
                    {
                        _fgsJoyWanted = joy;
                        if (joy) _vjoyFgs.EnsureAcquired();
                        else
                        {
                            _lastFgsBtns.Clear();
                            _lastFgsAxes.Clear();
                            _vjoyFgs.Relinquish();
                        }
                    }
                    else
                    {
                        _fucJoyWanted = joy;
                        if (joy) _vjoy.EnsureAcquired();
                        else
                        {
                            _lastFucBtns.Clear();
                            _lastFucAxes.Clear();
                            _vjoy.Relinquish();
                        }
                    }
                    return;
                }

                // 1-slot shared arbiter: FUC has priority when both request joy; solo FGS uses Slot #1 cleanly.
                if (isFgs)
                {
                    _fgsJoyWanted = joy;
                    if (joy)
                    {
                        if (_fucJoyWanted)
                        {
                            _sharedSlotConflict = true;
                        }
                        else
                        {
                            _sharedJoyOwner = BridgeEngine.ClientFgs;
                            _sharedSlotConflict = false;
                            _vjoy.EnsureAcquired();
                        }
                    }
                    else
                    {
                        _lastFgsBtns.Clear();
                        _lastFgsAxes.Clear();
                        _sharedSlotConflict = false;
                        if (_sharedJoyOwner == BridgeEngine.ClientFgs)
                        {
                            _sharedJoyOwner = null;
                            _vjoy.Relinquish();
                        }
                    }
                }
                else
                {
                    _fucJoyWanted = joy;
                    if (joy)
                    {
                        if (_sharedJoyOwner == BridgeEngine.ClientFgs)
                        {
                            _sharedJoyOwner = BridgeEngine.ClientFuc;
                            _sharedSlotConflict = true;
                            if (_vjoy.EnsureAcquired())
                                _vjoy.SubmitState(_lastFucBtns, _lastFucAxes, BridgeEngine.ClientFuc);
                        }
                        else
                        {
                            _sharedJoyOwner = BridgeEngine.ClientFuc;
                            _sharedSlotConflict = _fgsJoyWanted;
                            _vjoy.EnsureAcquired();
                        }
                    }
                    else
                    {
                        _lastFucBtns.Clear();
                        _lastFucAxes.Clear();
                        if (_sharedJoyOwner == BridgeEngine.ClientFuc)
                        {
                            if (_fgsJoyWanted)
                            {
                                _sharedJoyOwner = BridgeEngine.ClientFgs;
                                _sharedSlotConflict = false;
                                if (_vjoy.EnsureAcquired())
                                    _vjoy.SubmitState(_lastFgsBtns, _lastFgsAxes, BridgeEngine.ClientFgs);
                            }
                            else
                            {
                                _sharedJoyOwner = null;
                                _sharedSlotConflict = false;
                                _vjoy.Relinquish();
                            }
                        }
                    }
                }
            }
        }

        public bool SetKey(int evdevCode, bool down)
        {
            return _kb.SetKey(evdevCode, down);
        }

        public void SetPadState(HashSet<string> btns, Dictionary<string, int> axes)
        {
            _vigem.SubmitState(btns, axes);
        }

        public void SetJoyState(HashSet<int> btns, Dictionary<string, int> axes)
        {
            SetClientJoyState(BridgeEngine.ClientFuc, btns, axes);
        }

        public void SetClientJoyState(string client, HashSet<int> btns, Dictionary<string, int> axes)
        {
            bool isFgs = string.Equals(client, BridgeEngine.ClientFgs, StringComparison.Ordinal);
            HashSet<int> btnsCopy = (btns != null) ? new HashSet<int>(btns) : new HashSet<int>();
            Dictionary<string, int> axesCopy = (axes != null) ? new Dictionary<string, int>(axes) : new Dictionary<string, int>();

            lock (_joyLock)
            {
                if (isFgs)
                {
                    _lastFgsBtns = btnsCopy;
                    _lastFgsAxes = axesCopy;
                    if (_dualVjoyMode)
                        _vjoyFgs.SubmitState(btnsCopy, axesCopy, BridgeEngine.ClientFgs);
                    else if (_sharedJoyOwner == BridgeEngine.ClientFgs)
                        _vjoy.SubmitState(btnsCopy, axesCopy, BridgeEngine.ClientFgs);
                }
                else
                {
                    _lastFucBtns = btnsCopy;
                    _lastFucAxes = axesCopy;
                    if (_dualVjoyMode || _sharedJoyOwner == BridgeEngine.ClientFuc)
                        _vjoy.SubmitState(btnsCopy, axesCopy, BridgeEngine.ClientFuc);
                }
            }
        }

        public void ReleaseAll()
        {
            _vigem.Unplug();
            lock (_joyLock)
            {
                _fucJoyWanted = false;
                _fgsJoyWanted = false;
                _sharedJoyOwner = null;
                _sharedSlotConflict = false;
                _lastFucBtns.Clear();
                _lastFucAxes.Clear();
                _lastFgsBtns.Clear();
                _lastFgsAxes.Clear();
                _vjoy.Relinquish();
                _vjoyFgs.Relinquish();
            }
        }

        public void Dispose()
        {
            _vigem.Dispose();
            lock (_joyLock)
            {
                _vjoy.Dispose();
                _vjoyFgs.Dispose();
            }
        }
    }

    public sealed class UdpBridgeRunner : IDisposable
    {
        private readonly UdpClient _udp;
        private readonly BridgeEngine _engine;
        private readonly Stopwatch _clock = Stopwatch.StartNew();
        private readonly object _pollLock = new object();
        private readonly int _port;
        private volatile bool _running;
        private volatile bool _paused;
        private Thread _thread;

        public int ListenPort { get { return _port; } }
        public BridgeEngine Engine { get { return _engine; } }
        public bool IsPaused { get { return _paused; } }

        public UdpBridgeRunner(IBridgeInjector injector, int port, string token, int timeoutMs)
        {
            _udp = new UdpClient();
            _udp.Client.ExclusiveAddressUse = true;
            _udp.Client.Bind(new IPEndPoint(IPAddress.Any, port));
            _udp.Client.ReceiveTimeout = 50;
            _udp.EnableBroadcast = true;
            _port = ((IPEndPoint)_udp.Client.LocalEndPoint).Port;
            _engine = new BridgeEngine(injector, token, timeoutMs, Environment.MachineName);
        }

        public void Pause()
        {
            _paused = true;
            lock (_pollLock)
            {
                _engine.ReleaseAll("admin_op_pause");
            }
        }

        public void Resume()
        {
            lock (_pollLock)
            {
                _paused = false;
            }
        }

        public void StartBackground()
        {
            _running = true;
            _thread = new Thread(RunLoop);
            _thread.IsBackground = true;
            _thread.Name = "FUC-UDP-Bridge";
            _thread.Start();
        }

        public void RunBlocking(ManualResetEvent stopEvent)
        {
            _running = true;
            try
            {
                while (_running && (stopEvent == null || !stopEvent.WaitOne(0)))
                {
                    PollOnce();
                }
            }
            finally
            {
                lock (_pollLock)
                {
                    _engine.ReleaseAll("close");
                }
            }
        }

        private void RunLoop()
        {
            try
            {
                while (_running)
                {
                    PollOnce();
                }
            }
            finally
            {
                lock (_pollLock)
                {
                    _engine.ReleaseAll("close");
                }
            }
        }

        public void PollOnce()
        {
            IPEndPoint peer = null;
            byte[] data = null;
            try
            {
                data = _udp.Receive(ref peer);
            }
            catch (SocketException ex)
            {
                if (ex.SocketErrorCode != SocketError.TimedOut)
                    return;
            }
            catch (ObjectDisposedException)
            {
                _running = false;
                return;
            }

            long nowMs = _clock.ElapsedMilliseconds;
            lock (_pollLock)
            {
                // Drain datagrams while paused to prevent stale backlog, but ignore them until resumed.
                if (_paused) return;
                if (data != null && peer != null)
                {
                    byte[] reply;
                    if (_engine.TryHandlePingOrDiscover(data, _port, out reply))
                    {
                        if (reply != null)
                        {
                            try { _udp.Send(reply, reply.Length, peer); } catch { }
                        }
                    }
                    else
                    {
                        byte[] ack;
                        _engine.ApplyPacket(data, nowMs, peer.Address.ToString(), out ack);
                        if (ack != null)
                        {
                            try { _udp.Send(ack, ack.Length, peer); } catch { }
                        }
                    }
                }
                _engine.CheckWatchdog(nowMs);
            }
        }

        public void Stop()
        {
            _running = false;
            try { _udp.Close(); } catch { }
            if (_thread != null && _thread.IsAlive)
            {
                _thread.Join(1000);
            }
            lock (_pollLock)
            {
                _engine.ReleaseAll("stop");
            }
        }

        public void Dispose()
        {
            Stop();
        }
    }

    public sealed class TrayApp : ApplicationContext
    {
        private readonly WindowsBridgeInjector _injector;
        private readonly UdpBridgeRunner _runner;
        private readonly EventWaitHandle _showEvent;
        private readonly MainForm _form;
        private readonly NotifyIcon _tray;
        private readonly System.Windows.Forms.Timer _uiTimer;

        private readonly ToolStripMenuItem _miStatus;
        private readonly ToolStripMenuItem _miKb;
        private readonly ToolStripMenuItem _miPad;
        private readonly ToolStripMenuItem _miJoy;

        private readonly Icon _iconIdle;
        private readonly Icon _iconActive;
        private readonly Icon _iconWarn;

        public TrayApp(WindowsBridgeInjector injector, UdpBridgeRunner runner, bool startMinimized)
            : this(injector, runner, startMinimized, null)
        {
        }

        public TrayApp(WindowsBridgeInjector injector, UdpBridgeRunner runner, bool startMinimized, EventWaitHandle showEvent)
        {
            _injector = injector;
            _runner = runner;
            _showEvent = showEvent;

            _iconIdle = CreateDotIcon(Color.FromArgb(142, 152, 168));
            _iconActive = CreateDotIcon(Color.FromArgb(134, 228, 179));
            _iconWarn = CreateDotIcon(Color.FromArgb(244, 191, 128));

            _runner.StartBackground();
            _form = new MainForm(_injector, _runner, ExitApp);

            var menu = new ContextMenuStrip();
            var miOpen = new ToolStripMenuItem("Open Frame PC Bridge", null, delegate { ShowMainWindow(); });
            miOpen.Font = new Font(miOpen.Font, FontStyle.Bold);
            _miStatus = new ToolStripMenuItem("Listening UDP " + _runner.ListenPort) { Enabled = false };
            _miKb = new ToolStripMenuItem("Keyboard: Ready") { Enabled = false };
            _miPad = new ToolStripMenuItem("Gamepad (ViGEm): ...") { Enabled = false };
            _miJoy = new ToolStripMenuItem("Joystick (vJoy): ...") { Enabled = false };
            var miExit = new ToolStripMenuItem("Exit", null, delegate { ExitApp(); });

            menu.Items.Add(miOpen);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(_miStatus);
            menu.Items.Add(_miKb);
            menu.Items.Add(_miPad);
            menu.Items.Add(_miJoy);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(miExit);

            _tray = new NotifyIcon();
            _tray.Icon = _iconIdle;
            _tray.Text = "Frame PC Bridge (UDP " + _runner.ListenPort + ")";
            _tray.ContextMenuStrip = menu;
            _tray.DoubleClick += delegate { ShowMainWindow(); };
            _tray.Visible = true;

            _uiTimer = new System.Windows.Forms.Timer();
            _uiTimer.Interval = 500;
            _uiTimer.Tick += delegate {
                // Poll wake event strictly on UI thread (safe even when --minimized and handle not yet created).
                if (_showEvent != null && _showEvent.WaitOne(0))
                    ShowMainWindow();
                UpdateTray();
            };
            _uiTimer.Start();
            UpdateTray();

            if (!startMinimized)
            {
                ShowMainWindow();
            }
        }

        private void ShowMainWindow()
        {
            if (!_form.Visible) _form.Show();
            if (_form.WindowState == FormWindowState.Minimized)
                _form.WindowState = FormWindowState.Normal;
            _form.Activate();
        }

        private static Icon CreateDotIcon(Color fill)
        {
            using (var bmp = new Bitmap(16, 16))
            using (var g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Transparent);
                using (var bg = new SolidBrush(Color.FromArgb(24, 27, 32)))
                    g.FillEllipse(bg, 0, 0, 15, 15);
                using (var br = new SolidBrush(fill))
                    g.FillEllipse(br, 3, 3, 10, 10);
                IntPtr hIcon = bmp.GetHicon();
                return Icon.FromHandle(hIcon);
            }
        }

        private void UpdateTray()
        {
            PcReadinessSnapshot lp = _form.LastProbe;
            BridgeCapabilities caps = _injector.GetCapabilities();
            BridgeEngine eng = _runner.Engine;
            bool fucAct = eng.ClientActive(BridgeEngine.ClientFuc);
            bool fgsAct = eng.ClientActive(BridgeEngine.ClientFgs);
            bool active = fucAct || fgsAct;
            bool diWarn = (lp != null && !lp.DirectInput.OrderOk);
            bool warn = _injector.UipiBlocked || !caps.Pad || !caps.Joy || (caps.DualVJoyMode && !caps.FgsJoy) || caps.SharedSlotConflict || diWarn;

            if (active)
            {
                string who = (fucAct && fgsAct) ? "FUC+FGS" : (fgsAct ? "FGS" : "FUC");
                if (caps.SharedSlotConflict)
                    _miStatus.Text = string.Format("Connected [{0}] - Shared vJoy conflict (FUC holds #{1})", who, caps.FucJoySlot);
                else
                    _miStatus.Text = string.Format("Connected [{0}] ({1}) - pkts={2}", who, eng.LastPeerIp ?? "Frame", eng.PacketsOk);
                _tray.Icon = (_injector.UipiBlocked || caps.SharedSlotConflict || diWarn) ? _iconWarn : _iconActive;
            }
            else
            {
                _miStatus.Text = string.Format("Listening UDP {0} - {1}", _runner.ListenPort, diWarn ? "DI order warning" : "Waiting");
                _tray.Icon = warn ? _iconWarn : _iconIdle;
            }

            _miKb.Text = "Keyboard: " + (eng.DevKb ? "Active (SendInput)" : "Ready");
            _miPad.Text = "Gamepad (ViGEm): " + caps.PadStatus;
            if (caps.DualVJoyMode)
            {
                _miJoy.Text = string.Format("vJoy (Dual): FUC #{0} ({1}) | FGS #{2} ({3})",
                    caps.FucJoySlot, caps.Joy ? "OK" : "OFF",
                    caps.FgsJoySlot, caps.FgsJoy ? "OK" : "OFF");
            }
            else
            {
                string stateTag = caps.SharedSlotConflict ? "CONFLICT" : (diWarn ? "DI WARN" : (caps.Joy ? "OK" : "OFF"));
                _miJoy.Text = string.Format("vJoy (1-slot): #{0} ({1}, shared solo FGS)", caps.FucJoySlot, stateTag);
            }
        }

        private void ExitApp()
        {
            _uiTimer.Stop();
            _tray.Visible = false;
            _form.AllowRealClose();
            try { _form.Close(); } catch { }
            _runner.Dispose();
            _injector.Dispose();
            ExitThread();
        }
    }
}
