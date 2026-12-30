using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace FucPcBridge
{
    public sealed class VJoySlotInfo
    {
        public const int VJD_STAT_OWN  = 0;
        public const int VJD_STAT_FREE = 1;
        public const int VJD_STAT_BUSY = 2;
        public const int VJD_STAT_MISS = 3;
        public const int VJD_STAT_UNKN = 4;

        public uint Id;
        public int Status;
        public int AxisCount;
        public int ButtonCount;
        public bool Has6Axes;
        public bool HasAll8Axes;

        public bool IsFree
        {
            get { return Status == VJD_STAT_FREE || Status == VJD_STAT_OWN; }
        }

        public bool IsMissing
        {
            get { return Status == VJD_STAT_MISS; }
        }

        public bool Compatible
        {
            get { return HasAll8Axes && ButtonCount >= 32; }
        }

        public bool CompatibleFgs
        {
            get { return Has6Axes && ButtonCount >= 1; }
        }

        public string StatusName
        {
            get
            {
                if (Status == VJD_STAT_OWN) return "OWN";
                if (Status == VJD_STAT_FREE) return "FREE";
                if (Status == VJD_STAT_BUSY) return "BUSY";
                if (Status == VJD_STAT_MISS) return "MISS";
                return "UNKN";
            }
        }
    }

    public sealed class VJoySlotChoice
    {
        public string Action;
        public uint SlotId;
        public string Reason;
    }

    public sealed class VJoyDynamicClient : IDisposable
    {
        private const uint HID_USAGE_X   = 0x30;
        private const uint HID_USAGE_Y   = 0x31;
        private const uint HID_USAGE_Z   = 0x32;
        private const uint HID_USAGE_RX  = 0x33;
        private const uint HID_USAGE_RY  = 0x34;
        private const uint HID_USAGE_RZ  = 0x35;
        private const uint HID_USAGE_SL0 = 0x36;
        private const uint HID_USAGE_SL1 = 0x37;

        // Verified against vJoy 2.1.9 vJoyInterfaceWrap.dll: natural 4-byte packing, 108 bytes total.
        [StructLayout(LayoutKind.Sequential)]
        public struct JOYSTICK_POSITION_V2
        {
            public byte bDevice;
            public int wThrottle;
            public int wRudder;
            public int wAileron;
            public int wAxisX;
            public int wAxisY;
            public int wAxisZ;
            public int wAxisXRot;
            public int wAxisYRot;
            public int wAxisZRot;
            public int wSlider;
            public int wDial;
            public int wWheel;
            public int wAxisVX;
            public int wAxisVY;
            public int wAxisVZ;
            public int wAxisVBRX;
            public int wAxisVBRY;
            public int wAxisVBRZ;
            public uint lButtons;
            public uint bHats;
            public uint bHatsEx1;
            public uint bHatsEx2;
            public uint bHatsEx3;
            public uint lButtonsEx1;
            public uint lButtonsEx2;
            public uint lButtonsEx3;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr LoadLibrary(string lpFileName);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        private static extern IntPtr GetProcAddress(IntPtr hModule, string procName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool FreeLibrary(IntPtr hModule);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnVJoyEnabled();

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnDriverMatch(ref ushort dllVer, ref ushort drvVer);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate int FnGetVJDStatus(uint rID);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnAcquireVJD(uint rID);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate void FnRelinquishVJD(uint rID);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnGetVJDAxisExist(uint rID, uint axis);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnGetVJDAxisMin(uint rID, uint axis, ref int minVal);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnGetVJDAxisMax(uint rID, uint axis, ref int maxVal);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate int FnGetVJDButtonNumber(uint rID);

        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
        private delegate bool FnUpdateVJD(uint rID, ref JOYSTICK_POSITION_V2 pData);

        // Cache vJoyInterface.dll handle and exports process-wide; FreeLibrary + reload stalls 71-794s inside vJoyInterface.dll.
        private static readonly object DllLock = new object();
        private static IntPtr _sharedDll = IntPtr.Zero;
        private static FnVJoyEnabled _fnEnabled;
        private static FnDriverMatch _fnDriverMatch;
        private static FnGetVJDStatus _fnGetStatus;
        private static FnAcquireVJD _fnAcquire;
        private static FnRelinquishVJD _fnRelinquish;
        private static FnGetVJDAxisExist _fnAxisExist;
        private static FnGetVJDAxisMin _fnAxisMin;
        private static FnGetVJDAxisMax _fnAxisMax;
        private static FnGetVJDButtonNumber _fnBtnCount;
        private static FnUpdateVJD _fnUpdate;

        private readonly bool _dryRun;
        private readonly bool _require8Axes;
        private readonly bool _dryRunDualSlots;
        private uint _deviceId;

        private readonly Dictionary<uint, int> _axisMin = new Dictionary<uint, int>();
        private readonly Dictionary<uint, int> _axisMax = new Dictionary<uint, int>();

        public uint DeviceId { get { return _deviceId; } }
        public bool Available { get; private set; }
        public bool Acquired { get; private set; }
        public int AxisCount { get; private set; }
        public int ButtonCount { get; private set; }
        public string StatusText { get; private set; }

        private static readonly uint[] Core6AxisUsages = new uint[] {
            HID_USAGE_X, HID_USAGE_Y, HID_USAGE_Z, HID_USAGE_RX,
            HID_USAGE_RY, HID_USAGE_RZ
        };

        private static readonly uint[] AllAxisUsages = new uint[] {
            HID_USAGE_X, HID_USAGE_Y, HID_USAGE_Z, HID_USAGE_RX,
            HID_USAGE_RY, HID_USAGE_RZ, HID_USAGE_SL0, HID_USAGE_SL1
        };

        public VJoyDynamicClient(bool dryRun, uint deviceId)
            : this(dryRun, deviceId, true, false)
        {
        }

        public VJoyDynamicClient(bool dryRun, uint deviceId, bool require8Axes)
            : this(dryRun, deviceId, require8Axes, false)
        {
        }

        public VJoyDynamicClient(bool dryRun, uint deviceId, bool require8Axes, bool dryRunDualSlots)
        {
            _dryRun = dryRun;
            _require8Axes = require8Axes;
            _dryRunDualSlots = dryRunDualSlots;
            _deviceId = (deviceId >= 1 && deviceId <= 16) ? deviceId : 1u;
            StatusText = "Not probed";
            foreach (uint u in AllAxisUsages)
            {
                _axisMin[u] = 1;
                _axisMax[u] = 32768;
            }
            Probe();
        }

        public static int StructSize()
        {
            return Marshal.SizeOf(typeof(JOYSTICK_POSITION_V2));
        }

        public static string FindVJoyInstallDir()
        {
            string[] roots = new string[] {
                @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                @"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
            };
            foreach (string root in roots)
            {
                try
                {
                    using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(root, false))
                    {
                        if (rk == null) continue;
                        foreach (string sub in rk.GetSubKeyNames())
                        {
                            try
                            {
                                using (RegistryKey sk = rk.OpenSubKey(sub, false))
                                {
                                    if (sk == null) continue;
                                    string dn = Convert.ToString(sk.GetValue("DisplayName"));
                                    if (string.IsNullOrEmpty(dn)) continue;
                                    if (dn.IndexOf("vJoy", StringComparison.OrdinalIgnoreCase) < 0) continue;
                                    string loc = Convert.ToString(sk.GetValue("InstallLocation"));
                                    if (!string.IsNullOrEmpty(loc))
                                    {
                                        loc = loc.Trim().Trim('"');
                                        if (Directory.Exists(loc)) return loc;
                                    }
                                    string uninst = Convert.ToString(sk.GetValue("UninstallString"));
                                    if (!string.IsNullOrEmpty(uninst))
                                    {
                                        string exe = ExtractExePath(uninst);
                                        if (!string.IsNullOrEmpty(exe))
                                        {
                                            string dir = Path.GetDirectoryName(exe);
                                            if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir)) return dir;
                                        }
                                    }
                                }
                            }
                            catch { }
                        }
                    }
                }
                catch { }
            }

            string[] fallbacks = new string[] {
                @"C:\Program Files\vJoy",
                @"C:\Program Files (x86)\vJoy"
            };
            foreach (string fb in fallbacks)
            {
                if (Directory.Exists(fb)) return fb;
            }
            return null;
        }

        public static string ExtractExePath(string cmdLine)
        {
            if (string.IsNullOrEmpty(cmdLine)) return null;
            string s = cmdLine.Trim();
            if (s.StartsWith("\""))
            {
                int end = s.IndexOf('"', 1);
                if (end > 1) return s.Substring(1, end - 1);
            }
            int sp = s.IndexOf(' ');
            return sp > 0 ? s.Substring(0, sp) : s;
        }

        public static VJoySlotChoice ChooseSlot(List<VJoySlotInfo> slots, bool vjoyExistedBefore)
        {
            if (slots == null) slots = new List<VJoySlotInfo>();

            if (!vjoyExistedBefore)
            {
                foreach (VJoySlotInfo s in slots)
                {
                    if (s.Id == 1 && s.IsFree && s.Compatible)
                    {
                        return new VJoySlotChoice {
                            Action = "reuse",
                            SlotId = 1,
                            Reason = "Fresh vJoy slot #1 already has 8 axes and >=32 buttons"
                        };
                    }
                }
                return new VJoySlotChoice {
                    Action = "reconfigure_fresh",
                    SlotId = 1,
                    Reason = "Fresh vJoy installed by FUC: configure slot #1 for 8 axes / 32 buttons"
                };
            }

            // Pre-existing vJoy: never overwrite a user's incompatible slot.
            foreach (VJoySlotInfo s in slots)
            {
                if (s.IsFree && s.Compatible)
                {
                    return new VJoySlotChoice {
                        Action = "reuse",
                        SlotId = s.Id,
                        Reason = string.Format("Reuse existing compatible vJoy slot #{0} ({1}ax/{2}btn) with zero registry edits", s.Id, s.AxisCount, s.ButtonCount)
                    };
                }
            }

            foreach (VJoySlotInfo s in slots)
            {
                if (s.IsMissing)
                {
                    return new VJoySlotChoice {
                        Action = "create_free",
                        SlotId = s.Id,
                        Reason = string.Format("Create new vJoy slot #{0} (8ax/32btn) without touching existing user slots", s.Id)
                    };
                }
            }

            return new VJoySlotChoice {
                Action = "full_error",
                SlotId = 0,
                Reason = "All 16 vJoy slots are occupied and none have 8 axes + >=32 buttons; refusing to overwrite user slots"
            };
        }

        public static VJoySlotChoice ChooseFgsSlot(List<VJoySlotInfo> slots, uint fucSlotId)
        {
            if (slots == null) slots = new List<VJoySlotInfo>();

            // Reuse an existing free slot != fucSlotId that has all 6 core axes (X..Rz) and >=1 button.
            foreach (VJoySlotInfo s in slots)
            {
                if (s.Id == fucSlotId) continue;
                if (s.IsFree && s.CompatibleFgs)
                {
                    return new VJoySlotChoice {
                        Action = "reuse",
                        SlotId = s.Id,
                        Reason = string.Format("Reuse existing compatible FGS vJoy slot #{0} ({1}ax/{2}btn) distinct from FUC slot #{3}", s.Id, s.AxisCount, s.ButtonCount, fucSlotId)
                    };
                }
            }

            foreach (VJoySlotInfo s in slots)
            {
                if (s.Id == fucSlotId) continue;
                if (s.IsMissing)
                {
                    return new VJoySlotChoice {
                        Action = "create_free",
                        SlotId = s.Id,
                        Reason = string.Format("Create dedicated FGS vJoy slot #{0} (8ax/32btn) without touching slot #{1}", s.Id, fucSlotId)
                    };
                }
            }

            return new VJoySlotChoice {
                Action = "full_error",
                SlotId = 0,
                Reason = "No free or empty vJoy slot available for FGS (distinct from FUC slot #" + fucSlotId + ")"
            };
        }

        private static T LoadFn<T>(IntPtr hDll, string name) where T : class
        {
            IntPtr p = GetProcAddress(hDll, name);
            if (p == IntPtr.Zero) return null;
            return Marshal.GetDelegateForFunctionPointer(p, typeof(T)) as T;
        }

        private static bool EnsureDllLoaded()
        {
            lock (DllLock)
            {
                if (_sharedDll != IntPtr.Zero) return true;
                string exeDir = AppDomain.CurrentDomain.BaseDirectory;
                var candidates = new List<string>();
                candidates.Add(Path.Combine(exeDir, "vJoyInterface.dll"));
                string installDir = FindVJoyInstallDir();
                if (!string.IsNullOrEmpty(installDir))
                {
                    candidates.Add(Path.Combine(installDir, @"x64\vJoyInterface.dll"));
                    candidates.Add(Path.Combine(installDir, "vJoyInterface.dll"));
                }
                candidates.Add(@"C:\Program Files\vJoy\x64\vJoyInterface.dll");
                candidates.Add("vJoyInterface.dll");

                foreach (string path in candidates)
                {
                    if (string.IsNullOrEmpty(path)) continue;
                    IntPtr h = LoadLibrary(path);
                    if (h == IntPtr.Zero) continue;

                    FnVJoyEnabled fnEnabled = LoadFn<FnVJoyEnabled>(h, "vJoyEnabled");
                    FnGetVJDStatus fnGetStatus = LoadFn<FnGetVJDStatus>(h, "GetVJDStatus");
                    FnAcquireVJD fnAcquire = LoadFn<FnAcquireVJD>(h, "AcquireVJD");
                    FnRelinquishVJD fnRelinquish = LoadFn<FnRelinquishVJD>(h, "RelinquishVJD");
                    FnUpdateVJD fnUpdate = LoadFn<FnUpdateVJD>(h, "UpdateVJD");

                    if (fnEnabled != null && fnGetStatus != null && fnAcquire != null &&
                        fnRelinquish != null && fnUpdate != null)
                    {
                        _fnEnabled = fnEnabled;
                        _fnDriverMatch = LoadFn<FnDriverMatch>(h, "DriverMatch");
                        _fnGetStatus = fnGetStatus;
                        _fnAcquire = fnAcquire;
                        _fnRelinquish = fnRelinquish;
                        _fnAxisExist = LoadFn<FnGetVJDAxisExist>(h, "GetVJDAxisExist");
                        _fnAxisMin = LoadFn<FnGetVJDAxisMin>(h, "GetVJDAxisMin");
                        _fnAxisMax = LoadFn<FnGetVJDAxisMax>(h, "GetVJDAxisMax");
                        _fnBtnCount = LoadFn<FnGetVJDButtonNumber>(h, "GetVJDButtonNumber");
                        _fnUpdate = fnUpdate;
                        _sharedDll = h;
                        return true;
                    }
                    FreeLibrary(h);
                }
                return false;
            }
        }

        public bool IsDriverEnabled()
        {
            if (_dryRun) return true;
            if (!EnsureDllLoaded()) return false;
            try { return _fnEnabled(); }
            catch { return false; }
        }

        public List<VJoySlotInfo> ScanSlots()
        {
            var list = new List<VJoySlotInfo>();
            if (_dryRun)
            {
                list.Add(new VJoySlotInfo {
                    Id = 1,
                    Status = VJoySlotInfo.VJD_STAT_FREE,
                    AxisCount = 8,
                    ButtonCount = 32,
                    Has6Axes = true,
                    HasAll8Axes = true
                });
                if (_dryRunDualSlots)
                {
                    list.Add(new VJoySlotInfo {
                        Id = 2,
                        Status = VJoySlotInfo.VJD_STAT_FREE,
                        AxisCount = 8,
                        ButtonCount = 32,
                        Has6Axes = true,
                        HasAll8Axes = true
                    });
                }
                return list;
            }
            if (!EnsureDllLoaded()) return list;
            try
            {
                if (!_fnEnabled()) return list;
                for (uint id = 1; id <= 16; id++)
                {
                    int st = _fnGetStatus(id);
                    var info = new VJoySlotInfo {
                        Id = id,
                        Status = st,
                        AxisCount = 0,
                        ButtonCount = 0,
                        Has6Axes = false,
                        HasAll8Axes = false
                    };
                    if (st == VJoySlotInfo.VJD_STAT_FREE ||
                        st == VJoySlotInfo.VJD_STAT_OWN ||
                        st == VJoySlotInfo.VJD_STAT_BUSY)
                    {
                        int axesFound = 0;
                        int core6Found = 0;
                        for (int i = 0; i < AllAxisUsages.Length; i++)
                        {
                            uint u = AllAxisUsages[i];
                            bool exists = _fnAxisExist == null || _fnAxisExist(id, u);
                            if (exists)
                            {
                                axesFound++;
                                if (i < Core6AxisUsages.Length) core6Found++;
                            }
                        }
                        info.AxisCount = axesFound;
                        info.Has6Axes = (core6Found == Core6AxisUsages.Length);
                        info.HasAll8Axes = (axesFound == AllAxisUsages.Length);
                        info.ButtonCount = _fnBtnCount != null ? Math.Max(0, _fnBtnCount(id)) : 0;
                    }
                    list.Add(info);
                }
            }
            catch { }
            return list;
        }

        public void SetDeviceId(uint deviceId)
        {
            uint next = (deviceId >= 1 && deviceId <= 16) ? deviceId : 1u;
            if (next != _deviceId && Acquired)
            {
                Relinquish();
            }
            _deviceId = next;
            Probe();
        }

        public bool AutoSelectCompatibleSlot(uint preferredId)
        {
            if (_dryRun) return true;
            List<VJoySlotInfo> slots = ScanSlots();
            if (slots.Count == 0)
            {
                Probe();
                return false;
            }
            if (preferredId >= 1 && preferredId <= 16)
            {
                foreach (VJoySlotInfo s in slots)
                {
                    if (s.Id == preferredId)
                    {
                        if (s.IsFree && s.Compatible)
                        {
                            SetDeviceId(preferredId);
                            return Available;
                        }
                        if (s.Status == VJoySlotInfo.VJD_STAT_BUSY)
                        {
                            // Never silently hop to another slot when preferred slot is held by another process.
                            SetDeviceId(preferredId);
                            return false;
                        }
                        break;
                    }
                }
            }
            foreach (VJoySlotInfo s in slots)
            {
                if (s.IsFree && s.Compatible)
                {
                    SetDeviceId(s.Id);
                    return Available;
                }
            }
            if (preferredId >= 1 && preferredId <= 16) SetDeviceId(preferredId);
            else Probe();
            return Available;
        }

        public bool AutoSelectCompatibleFgsSlot(uint preferredId, uint excludeId)
        {
            uint fallback = (preferredId >= 1 && preferredId <= 16 && preferredId != excludeId)
                ? preferredId
                : (excludeId == 2u ? 1u : 2u);
            if (_dryRun)
            {
                SetDeviceId(fallback);
                return true;
            }
            List<VJoySlotInfo> slots = ScanSlots();
            if (slots.Count == 0)
            {
                SetDeviceId(fallback);
                return false;
            }
            if (preferredId >= 1 && preferredId <= 16 && preferredId != excludeId)
            {
                foreach (VJoySlotInfo s in slots)
                {
                    if (s.Id == preferredId && s.IsFree && s.CompatibleFgs)
                    {
                        SetDeviceId(preferredId);
                        return Available;
                    }
                }
            }
            foreach (VJoySlotInfo s in slots)
            {
                if (s.Id != excludeId && s.IsFree && s.CompatibleFgs)
                {
                    SetDeviceId(s.Id);
                    return Available;
                }
            }
            SetDeviceId(fallback);
            return Available;
        }

        public bool Probe()
        {
            Available = false;
            AxisCount = 0;
            ButtonCount = 0;

            if (_dryRun)
            {
                Available = true;
                AxisCount = 8;
                ButtonCount = 32;
                StatusText = Acquired ? "Dry-run Acquired" : "Dry-run Ready";
                return true;
            }

            if (!EnsureDllLoaded())
            {
                StatusText = "Not installed (vJoyInterface.dll missing)";
                return false;
            }

            try
            {
                if (!_fnEnabled())
                {
                    StatusText = "Disabled / Stopped";
                    return false;
                }
                if (_fnDriverMatch != null)
                {
                    ushort dllVer = 0, drvVer = 0;
                    if (!_fnDriverMatch(ref dllVer, ref drvVer))
                    {
                        StatusText = string.Format("Version mismatch (dll=0x{0:x}, drv=0x{1:x})", dllVer, drvVer);
                        return false;
                    }
                }
                int st = _fnGetStatus(_deviceId);
                if (st != VJoySlotInfo.VJD_STAT_FREE && st != VJoySlotInfo.VJD_STAT_OWN)
                {
                    if (st == VJoySlotInfo.VJD_STAT_BUSY)
                        StatusText = string.Format("Slot #{0} busy (in use by another process)", _deviceId);
                    else
                        StatusText = string.Format("Slot #{0} unavailable (status={1})", _deviceId, st);
                    return false;
                }

                int axesFound = 0;
                int core6Found = 0;
                for (int i = 0; i < AllAxisUsages.Length; i++)
                {
                    uint u = AllAxisUsages[i];
                    bool exists = _fnAxisExist == null || _fnAxisExist(_deviceId, u);
                    if (exists)
                    {
                        axesFound++;
                        if (i < Core6AxisUsages.Length) core6Found++;
                        int lo = 1, hi = 32768;
                        if (_fnAxisMin != null) _fnAxisMin(_deviceId, u, ref lo);
                        if (_fnAxisMax != null) _fnAxisMax(_deviceId, u, ref hi);
                        if (hi <= lo) { lo = 1; hi = 32768; }
                        _axisMin[u] = lo;
                        _axisMax[u] = hi;
                    }
                }
                AxisCount = axesFound;
                ButtonCount = _fnBtnCount != null ? Math.Max(0, _fnBtnCount(_deviceId)) : 0;
                bool okCompat = _require8Axes
                    ? (AxisCount >= AllAxisUsages.Length && ButtonCount >= 32)
                    : (core6Found >= Core6AxisUsages.Length && ButtonCount >= 1);
                if (!okCompat)
                {
                    StatusText = string.Format("Slot #{0} incompatible ({1}ax/{2}btn, need {3})",
                        _deviceId, AxisCount, ButtonCount, _require8Axes ? "8ax/32btn" : "6ax/1btn");
                    return false;
                }
                Available = true;
                StatusText = Acquired
                    ? string.Format("Acquired (Slot #{0}: {1}ax/{2}btn)", _deviceId, AxisCount, ButtonCount)
                    : string.Format("Ready (Slot #{0}: {1}ax/{2}btn)", _deviceId, AxisCount, ButtonCount);
                return true;
            }
            catch
            {
                StatusText = "Probe error";
                return false;
            }
        }

        public bool EnsureAcquired()
        {
            if (_dryRun)
            {
                Acquired = true;
                StatusText = "Dry-run Acquired";
                return true;
            }
            if (Acquired) return true;
            if (!Probe()) return false;
            if (_fnAcquire(_deviceId))
            {
                Acquired = true;
                StatusText = string.Format("Acquired (Slot #{0}: {1}ax/{2}btn)", _deviceId, AxisCount, ButtonCount);
                SubmitState(new HashSet<int>(), new Dictionary<string, int>());
                return true;
            }
            StatusText = "Acquire failed (Slot #" + _deviceId + ")";
            return false;
        }

        public int ScaleAxis(uint usage, int rawSigned16)
        {
            int lo, hi;
            if (!_axisMin.TryGetValue(usage, out lo)) lo = 1;
            if (!_axisMax.TryGetValue(usage, out hi)) hi = 32768;
            if (rawSigned16 < -32768) rawSigned16 = -32768;
            if (rawSigned16 > 32767) rawSigned16 = 32767;
            double frac = (rawSigned16 + 32768.0) / 65535.0;
            return lo + (int)Math.Round(frac * (hi - lo));
        }

        public JOYSTICK_POSITION_V2 BuildState(HashSet<int> btns, Dictionary<string, int> axes)
        {
            var s = new JOYSTICK_POSITION_V2();
            s.bDevice = (byte)_deviceId;
            s.bHats = 0xFFFFFFFF;
            s.bHatsEx1 = 0xFFFFFFFF;
            s.bHatsEx2 = 0xFFFFFFFF;
            s.bHatsEx3 = 0xFFFFFFFF;

            int v;
            s.wAxisX    = ScaleAxis(HID_USAGE_X,   (axes != null && axes.TryGetValue("Joy X", out v))      ? v : 0);
            s.wAxisY    = ScaleAxis(HID_USAGE_Y,   (axes != null && axes.TryGetValue("Joy Y", out v))      ? v : 0);
            s.wAxisZ    = ScaleAxis(HID_USAGE_Z,   (axes != null && axes.TryGetValue("Joy Z", out v))      ? v : 0);
            s.wAxisXRot = ScaleAxis(HID_USAGE_RX,  (axes != null && axes.TryGetValue("Joy Rx", out v))     ? v : 0);
            s.wAxisYRot = ScaleAxis(HID_USAGE_RY,  (axes != null && axes.TryGetValue("Joy Ry", out v))     ? v : 0);
            s.wAxisZRot = ScaleAxis(HID_USAGE_RZ,  (axes != null && axes.TryGetValue("Joy Rz", out v))     ? v : 0);
            s.wSlider   = ScaleAxis(HID_USAGE_SL0, (axes != null && axes.TryGetValue("Joy Slider", out v)) ? v : 0);
            s.wDial     = ScaleAxis(HID_USAGE_SL1, (axes != null && axes.TryGetValue("Joy Dial", out v))   ? v : 0);

            uint mask = 0;
            if (btns != null)
            {
                foreach (int b in btns)
                {
                    if (b >= 1 && b <= 32)
                        mask |= (1u << (b - 1));
                }
            }
            s.lButtons = mask;
            return s;
        }

        public bool SubmitState(HashSet<int> btns, Dictionary<string, int> axes)
        {
            return SubmitState(btns, axes, "fuc");
        }

        public bool SubmitState(HashSet<int> btns, Dictionary<string, int> axes, string clientTag)
        {
            JOYSTICK_POSITION_V2 st = BuildState(btns, axes);
            if (_dryRun)
            {
                string tag = string.IsNullOrEmpty(clientTag) ? "fuc" : clientTag;
                Console.WriteLine(string.Format(
                    "{{\"kind\":\"dry_joy\",\"client\":\"{0}\",\"slot\":{1},\"buttons\":\"0x{2:x8}\",\"x\":{3},\"y\":{4},\"z\":{5},\"rx\":{6},\"ry\":{7},\"rz\":{8},\"slider\":{9},\"dial\":{10}}}",
                    tag, _deviceId, st.lButtons, st.wAxisX, st.wAxisY, st.wAxisZ, st.wAxisXRot, st.wAxisYRot, st.wAxisZRot, st.wSlider, st.wDial
                ));
                return true;
            }
            if (!Acquired) return false;
            return _fnUpdate(_deviceId, ref st);
        }

        public void Relinquish()
        {
            if (!Acquired) return;
            if (_dryRun)
            {
                Acquired = false;
                StatusText = "Dry-run Idle";
                return;
            }
            try
            {
                JOYSTICK_POSITION_V2 neutral = BuildState(new HashSet<int>(), new Dictionary<string, int>());
                _fnUpdate(_deviceId, ref neutral);
                _fnRelinquish(_deviceId);
            }
            finally
            {
                Acquired = false;
                StatusText = Available
                    ? string.Format("Ready (Slot #{0}: {1}ax/{2}btn)", _deviceId, AxisCount, ButtonCount)
                    : "Disabled / Stopped";
            }
        }

        public void Dispose()
        {
            Relinquish();
        }
    }
}
