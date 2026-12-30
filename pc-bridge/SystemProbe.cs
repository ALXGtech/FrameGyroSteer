using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Management;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace FucPcBridge
{
    public sealed class FirewallProbe
    {
        public bool Checked;
        public bool RulePresent;
        public bool RuleEnabled;
        public string Detail;
    }

    public sealed class DriverProbe
    {
        public bool Installed;
        public bool Running;
        public bool Available;
        public string Detail;
    }

    public sealed class VJoySystemProbe
    {
        public bool Installed;
        public bool PnpFound;
        public bool PnpEnabled;
        public int PnpErrorCode;
        public string PnpInstanceId;
        public bool ServiceRunning;
        public bool DriverEnabled;
        public bool RegistryHasDevices;
        public string InstallDir;
        public string ConfigExePath;
        public uint ActiveSlotId;
        public bool CompatibleReady;
        public int AxisCount;
        public int ButtonCount;
        public uint FgsSlotId;
        public bool FgsCompatibleReady;
        public int FgsAxisCount;
        public int FgsButtonCount;
        public List<VJoySlotInfo> Slots = new List<VJoySlotInfo>();
        public string Detail;
    }

    public sealed class DirectInputDeviceInfo
    {
        public int Index;
        public string ProductName;
        public string InstanceName;
        public string HidPath;
        public int Axes;
        public int Buttons;
        public bool IsVJoy;
        public uint VJoySlotId;
    }

    public sealed class DirectInputOrderProbe
    {
        public bool Checked;
        public bool OrderOk;
        public bool HasWarning;
        public int VJoyCount;
        public uint FirstVJoySlotId;
        public int FirstVJoyDiIndex;
        public bool FirstVJoyMatchesActive;
        public string Detail;
        public List<DirectInputDeviceInfo> Devices = new List<DirectInputDeviceInfo>();

        public DirectInputOrderProbe()
        {
            OrderOk = true;
            FirstVJoyDiIndex = -1;
            Detail = "";
        }
    }

    public sealed class PcReadinessSnapshot
    {
        public string HostName;
        public List<string> LanIps = new List<string>();
        public double CFreeGb;
        public bool Elevated;
        public bool DualVJoyMode;
        public FirewallProbe Firewall = new FirewallProbe();
        public DriverProbe ViGEm = new DriverProbe();
        public VJoySystemProbe VJoy = new VJoySystemProbe();
        public DirectInputOrderProbe DirectInput = new DirectInputOrderProbe();

        public bool AllReady
        {
            get
            {
                return Firewall.RulePresent && Firewall.RuleEnabled &&
                       ViGEm.Available &&
                       VJoy.CompatibleReady &&
                       DirectInput.OrderOk &&
                       (!DualVJoyMode || VJoy.FgsCompatibleReady);
            }
        }
    }

    public sealed class LiveVerifyReport
    {
        public bool Ok;
        public bool UdpOk;
        public string UdpDetail;
        public bool FirewallOk;
        public string FirewallDetail;
        public bool ViGEmOk;
        public string ViGEmDetail;
        public bool VJoyOk;
        public string VJoyDetail;
        public bool FgsVJoyOk;
        public string FgsVJoyDetail;
        public bool DiOrderOk;
        public string DiOrderDetail;
    }

    public static class SystemProbe
    {
        public const string FirewallRuleName = "FUC PC Bridge (UDP 39721)";
        public const string VJoyRegParametersPath = @"SYSTEM\CurrentControlSet\Services\vjoy\Parameters";

        private static readonly Guid IidIDirectInput8W = new Guid("BF798031-483A-4DA2-AA99-5D64ED369700");
        private static readonly Guid VJoyProductGuid = new Guid("BEAD1234-0000-0000-0000-504944564944");
        private const uint DIRECTINPUT_VERSION = 0x0800;
        private const uint DI8DEVCLASS_GAMECTRL = 4;
        private const uint DIEDFL_ATTACHEDONLY = 0x00000001;
        private const int DIENUM_CONTINUE = 1;
        private const uint DIPH_DEVICE = 0;
        private const int DIPROP_GUIDANDPATH = 12;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct DIDEVICEINSTANCEW
        {
            public uint dwSize;
            public Guid guidInstance;
            public Guid guidProduct;
            public uint dwDevType;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string tszInstanceName;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string tszProductName;
            public Guid guidFFDriver;
            public ushort wUsagePage;
            public ushort wUsage;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct DIDEVCAPS
        {
            public uint dwSize;
            public uint dwFlags;
            public uint dwDevType;
            public uint dwAxes;
            public uint dwButtons;
            public uint dwPOVs;
            public uint dwFFSamplePeriod;
            public uint dwFFMinTimeResolution;
            public uint dwFirmwareRevision;
            public uint dwHardwareRevision;
            public uint dwFFDriverVersion;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct DIPROPHEADER
        {
            public uint dwSize;
            public uint dwHeaderSize;
            public uint dwObj;
            public uint dwHow;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct DIPROPGUIDANDPATH
        {
            public DIPROPHEADER diph;
            public Guid guidClass;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string wszPath;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr GetModuleHandle(string lpModuleName);

        [DllImport("dinput8.dll", ExactSpelling = true)]
        private static extern int DirectInput8Create(IntPtr hinst, uint dwVersion, ref Guid riidltf, out IntPtr ppvOut, IntPtr punkOuter);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate uint FnComRelease(IntPtr thisPtr);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FnDiCreateDevice(IntPtr thisPtr, ref Guid rguid, out IntPtr lplpDirectInputDevice, IntPtr pUnkOuter);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FnDiEnumDevicesCallback(IntPtr lpddi, IntPtr pvRef);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FnDiEnumDevices(IntPtr thisPtr, uint dwDevType, FnDiEnumDevicesCallback lpCallback, IntPtr pvRef, uint dwFlags);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FnDiDevGetCapabilities(IntPtr thisPtr, ref DIDEVCAPS lpDIDevCaps);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FnDiDevGetProperty(IntPtr thisPtr, IntPtr rguidProp, ref DIPROPGUIDANDPATH pdiph);

        public static void DirectInputStructSizes(out int instSize, out int capsSize, out int propHdrSize, out int guidPathSize)
        {
            instSize = Marshal.SizeOf(typeof(DIDEVICEINSTANCEW));
            capsSize = Marshal.SizeOf(typeof(DIDEVCAPS));
            propHdrSize = Marshal.SizeOf(typeof(DIPROPHEADER));
            guidPathSize = Marshal.SizeOf(typeof(DIPROPGUIDANDPATH));
        }

        private static Delegate GetComMethod(IntPtr comPtr, int vtableIndex, Type delegateType)
        {
            IntPtr vtbl = Marshal.ReadIntPtr(comPtr);
            IntPtr fnPtr = Marshal.ReadIntPtr(vtbl, vtableIndex * IntPtr.Size);
            return Marshal.GetDelegateForFunctionPointer(fnPtr, delegateType);
        }

        private static void ReleaseCom(IntPtr comPtr)
        {
            if (comPtr == IntPtr.Zero) return;
            try
            {
                var rel = (FnComRelease)GetComMethod(comPtr, 2, typeof(FnComRelease));
                rel(comPtr);
            }
            catch { }
        }

        private static int ParseHidColIndex(string hidPath)
        {
            if (string.IsNullOrEmpty(hidPath)) return 0;
            int idx = hidPath.IndexOf("&col", StringComparison.OrdinalIgnoreCase);
            if (idx < 0) return 0;
            int pos = idx + 4;
            int val = 0;
            int digits = 0;
            while (pos < hidPath.Length && digits < 2)
            {
                char c = hidPath[pos];
                int d = -1;
                if (c >= '0' && c <= '9') d = c - '0';
                else if (c >= 'a' && c <= 'f') d = 10 + (c - 'a');
                else if (c >= 'A' && c <= 'F') d = 10 + (c - 'A');
                if (d < 0) break;
                val = (val << 4) | d;
                digits++;
                pos++;
            }
            return digits > 0 ? val : 0;
        }

        public static List<DirectInputDeviceInfo> EnumerateDirectInputGameControllers(out bool checkedOk)
        {
            var result = new List<DirectInputDeviceInfo>();
            checkedOk = false;
            IntPtr pDi = IntPtr.Zero;
            try
            {
                Guid iid = IidIDirectInput8W;
                IntPtr hInst = GetModuleHandle(null);
                int hr = DirectInput8Create(hInst, DIRECTINPUT_VERSION, ref iid, out pDi, IntPtr.Zero);
                if (hr < 0 || pDi == IntPtr.Zero)
                    return result;

                var createDev = (FnDiCreateDevice)GetComMethod(pDi, 3, typeof(FnDiCreateDevice));
                var enumDevs = (FnDiEnumDevices)GetComMethod(pDi, 4, typeof(FnDiEnumDevices));
                int nextIdx = 0;

                FnDiEnumDevicesCallback cb = delegate(IntPtr lpddi, IntPtr pvRef)
                {
                    if (lpddi == IntPtr.Zero) return DIENUM_CONTINUE;
                    var inst = (DIDEVICEINSTANCEW)Marshal.PtrToStructure(lpddi, typeof(DIDEVICEINSTANCEW));
                    string prodName = inst.tszProductName ?? "";
                    string instName = inst.tszInstanceName ?? "";
                    bool isVjoy = (inst.guidProduct == VJoyProductGuid) ||
                                  (prodName.IndexOf("vJoy", StringComparison.OrdinalIgnoreCase) >= 0);

                    int axes = 0;
                    int btns = 0;
                    string hidPath = "";
                    IntPtr pDev = IntPtr.Zero;
                    try
                    {
                        Guid devGuid = inst.guidInstance;
                        if (createDev(pDi, ref devGuid, out pDev, IntPtr.Zero) >= 0 && pDev != IntPtr.Zero)
                        {
                            var caps = new DIDEVCAPS();
                            caps.dwSize = (uint)Marshal.SizeOf(typeof(DIDEVCAPS));
                            var getCaps = (FnDiDevGetCapabilities)GetComMethod(pDev, 3, typeof(FnDiDevGetCapabilities));
                            if (getCaps(pDev, ref caps) >= 0)
                            {
                                axes = (int)caps.dwAxes;
                                btns = (int)caps.dwButtons;
                            }

                            var gp = new DIPROPGUIDANDPATH();
                            gp.diph.dwSize = (uint)Marshal.SizeOf(typeof(DIPROPGUIDANDPATH));
                            gp.diph.dwHeaderSize = (uint)Marshal.SizeOf(typeof(DIPROPHEADER));
                            gp.diph.dwObj = 0;
                            gp.diph.dwHow = DIPH_DEVICE;
                            var getProp = (FnDiDevGetProperty)GetComMethod(pDev, 5, typeof(FnDiDevGetProperty));
                            if (getProp(pDev, new IntPtr(DIPROP_GUIDANDPATH), ref gp) >= 0)
                            {
                                hidPath = gp.wszPath ?? "";
                            }
                        }
                    }
                    catch { }
                    finally
                    {
                        ReleaseCom(pDev);
                    }

                    result.Add(new DirectInputDeviceInfo {
                        Index = nextIdx++,
                        ProductName = prodName,
                        InstanceName = instName,
                        HidPath = hidPath,
                        Axes = axes,
                        Buttons = btns,
                        IsVJoy = isVjoy,
                        VJoySlotId = 0
                    });
                    return DIENUM_CONTINUE;
                };

                int hrEnum = enumDevs(pDi, DI8DEVCLASS_GAMECTRL, cb, IntPtr.Zero, DIEDFL_ATTACHEDONLY);
                GC.KeepAlive(cb);
                if (hrEnum >= 0)
                    checkedOk = true;
            }
            catch
            {
                checkedOk = false;
            }
            finally
            {
                ReleaseCom(pDi);
            }
            return result;
        }

        public static DirectInputOrderProbe EvaluateDirectInputOrder(
            bool diChecked,
            List<DirectInputDeviceInfo> devices,
            List<VJoySlotInfo> vjoySlots,
            uint activeFucSlot,
            bool dualVjoyMode,
            bool vjoyReady,
            uint bridgeOwnedExtraSlotId)
        {
            var probe = new DirectInputOrderProbe();
            probe.Checked = diChecked;

            var existingSlots = new List<VJoySlotInfo>();
            if (vjoySlots != null)
            {
                foreach (VJoySlotInfo s in vjoySlots)
                {
                    if (s == null) continue;
                    if (s.Status == VJoySlotInfo.VJD_STAT_OWN ||
                        s.Status == VJoySlotInfo.VJD_STAT_FREE ||
                        s.Status == VJoySlotInfo.VJD_STAT_BUSY)
                    {
                        existingSlots.Add(s);
                    }
                }
                existingSlots.Sort(delegate(VJoySlotInfo a, VJoySlotInfo b) { return a.Id.CompareTo(b.Id); });
            }

            var copied = new List<DirectInputDeviceInfo>();
            var vjoyDevs = new List<DirectInputDeviceInfo>();
            if (devices != null)
            {
                foreach (DirectInputDeviceInfo src in devices)
                {
                    if (src == null) continue;
                    var copy = new DirectInputDeviceInfo {
                        Index = src.Index,
                        ProductName = src.ProductName ?? "",
                        InstanceName = src.InstanceName ?? "",
                        HidPath = src.HidPath ?? "",
                        Axes = src.Axes,
                        Buttons = src.Buttons,
                        IsVJoy = src.IsVJoy,
                        VJoySlotId = src.VJoySlotId
                    };
                    copied.Add(copy);
                    if (copy.IsVJoy) vjoyDevs.Add(copy);
                }
            }

            // Map each DirectInput vJoy entry onto its vJoy slot ID via &colXX, single-slot fallback, or unique (axes, btns).
            foreach (DirectInputDeviceInfo d in vjoyDevs)
            {
                if (d.VJoySlotId != 0) continue;
                int colIdx = ParseHidColIndex(d.HidPath);
                if (colIdx >= 1 && colIdx <= existingSlots.Count)
                {
                    d.VJoySlotId = existingSlots[colIdx - 1].Id;
                }
                else if (vjoyDevs.Count == 1 && existingSlots.Count == 1)
                {
                    d.VJoySlotId = existingSlots[0].Id;
                }
                else if (existingSlots.Count > 0)
                {
                    uint uniqueMatchId = 0;
                    int matchCount = 0;
                    foreach (VJoySlotInfo s in existingSlots)
                    {
                        if (s.AxisCount == d.Axes && s.ButtonCount == d.Buttons)
                        {
                            uniqueMatchId = s.Id;
                            matchCount++;
                        }
                    }
                    if (matchCount == 1) d.VJoySlotId = uniqueMatchId;
                }
            }

            probe.Devices = copied;
            probe.VJoyCount = vjoyDevs.Count;
            if (vjoyDevs.Count > 0)
            {
                probe.FirstVJoyDiIndex = vjoyDevs[0].Index;
                probe.FirstVJoySlotId = vjoyDevs[0].VJoySlotId;
            }

            if (!vjoyReady)
            {
                probe.OrderOk = true;
                probe.HasWarning = false;
                probe.Detail = "vJoy inactive (DirectInput check skipped)";
                return probe;
            }
            if (!diChecked)
            {
                probe.OrderOk = true;
                probe.HasWarning = false;
                probe.Detail = "DirectInput8 probe unavailable (skipped)";
                return probe;
            }
            if (vjoyDevs.Count == 0)
            {
                probe.OrderOk = false;
                probe.HasWarning = true;
                probe.Detail = "vJoy driver ready, but 0 vJoy devices visible in DirectInput";
                return probe;
            }

            DirectInputDeviceInfo firstVJoy = vjoyDevs[0];
            if (vjoyDevs.Count == 1)
            {
                bool matches = (firstVJoy.VJoySlotId == 0 || firstVJoy.VJoySlotId == activeFucSlot);
                probe.FirstVJoyMatchesActive = matches;
                if (matches)
                {
                    probe.OrderOk = true;
                    probe.HasWarning = false;
                    uint displaySlot = firstVJoy.VJoySlotId > 0 ? firstVJoy.VJoySlotId : activeFucSlot;
                    if (firstVJoy.Index == 0)
                    {
                        probe.Detail = string.Format("DI[0] = vJoy Slot #{0} ({1}ax/{2}btn) - single vJoy OK",
                            displaySlot, firstVJoy.Axes, firstVJoy.Buttons);
                    }
                    else
                    {
                        string other = (copied.Count > 0 && !string.IsNullOrEmpty(copied[0].ProductName))
                            ? copied[0].ProductName
                            : "other device";
                        probe.Detail = string.Format("DI[{0}] = vJoy Slot #{1} (DI[0] is '{2}')",
                            firstVJoy.Index, displaySlot, other);
                    }
                }
                else
                {
                    probe.OrderOk = false;
                    probe.HasWarning = true;
                    probe.Detail = string.Format("DirectInput shows vJoy Slot #{0}, NOT active FUC Slot #{1}",
                        firstVJoy.VJoySlotId, activeFucSlot);
                }
                return probe;
            }

            // vjoyDevs.Count >= 2
            if (firstVJoy.VJoySlotId != 0 && firstVJoy.VJoySlotId != activeFucSlot)
            {
                probe.OrderOk = false;
                probe.HasWarning = true;
                probe.FirstVJoyMatchesActive = false;
                int activeDiIdx = -1;
                foreach (DirectInputDeviceInfo d in vjoyDevs)
                {
                    if (d.VJoySlotId == activeFucSlot)
                    {
                        activeDiIdx = d.Index;
                        break;
                    }
                }
                string atActive = activeDiIdx >= 0 ? string.Format(" (at DI[{0}])", activeDiIdx) : "";
                probe.Detail = string.Format("DI[{0}] is vJoy Slot #{1} ({2}btn), NOT active FUC Slot #{3}{4} - click Prepare PC (1-slot)",
                    firstVJoy.Index, firstVJoy.VJoySlotId, firstVJoy.Buttons, activeFucSlot, atActive);
                return probe;
            }

            probe.FirstVJoyMatchesActive = true;
            uint resolvedFirst = firstVJoy.VJoySlotId > 0 ? firstVJoy.VJoySlotId : activeFucSlot;
            if (!dualVjoyMode)
            {
                if (bridgeOwnedExtraSlotId >= 1)
                {
                    probe.OrderOk = false;
                    probe.HasWarning = true;
                    probe.Detail = string.Format("Extra bridge vJoy Slot #{0} present in 1-slot mode - click Prepare PC to remove",
                        bridgeOwnedExtraSlotId);
                }
                else
                {
                    probe.OrderOk = true;
                    probe.HasWarning = false;
                    probe.Detail = string.Format("DI[{0}] = vJoy Slot #{1} OK (extra user-owned vJoy slot preserved)",
                        firstVJoy.Index, resolvedFirst);
                }
            }
            else
            {
                probe.OrderOk = true;
                probe.HasWarning = false;
                probe.Detail = string.Format("DI[{0}] = vJoy Slot #{1} FUC + {2} vJoy slots (Dual-Slot mode)",
                    firstVJoy.Index, resolvedFirst, vjoyDevs.Count);
            }
            return probe;
        }

        public static List<string> GetLanIpv4Addresses()
        {
            var preferred = new List<string>();
            var others = new List<string>();
            try
            {
                foreach (NetworkInterface ni in NetworkInterface.GetAllNetworkInterfaces())
                {
                    if (ni.OperationalStatus != OperationalStatus.Up) continue;
                    if (ni.NetworkInterfaceType == NetworkInterfaceType.Loopback ||
                        ni.NetworkInterfaceType == NetworkInterfaceType.Tunnel)
                        continue;
                    IPInterfaceProperties props = ni.GetIPProperties();
                    foreach (UnicastIPAddressInformation ua in props.UnicastAddresses)
                    {
                        if (ua.Address == null || ua.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                        string ip = ua.Address.ToString();
                        if (ip.StartsWith("127.") || ip.StartsWith("169.254.")) continue;
                        if (ip.StartsWith("192.168.") || ip.StartsWith("10.") || ip.StartsWith("172."))
                        {
                            if (!preferred.Contains(ip)) preferred.Add(ip);
                        }
                        else
                        {
                            if (!others.Contains(ip)) others.Add(ip);
                        }
                    }
                }
            }
            catch { }
            preferred.AddRange(others);
            return preferred;
        }

        public static double GetCDriveFreeGb()
        {
            try
            {
                var di = new DriveInfo("C");
                return Math.Round(di.AvailableFreeSpace / (1024.0 * 1024.0 * 1024.0), 2);
            }
            catch
            {
                return 0.0;
            }
        }

        public static FirewallProbe CheckFirewallRule(string ruleName)
        {
            var fp = new FirewallProbe {
                Checked = false,
                RulePresent = false,
                RuleEnabled = false,
                Detail = "Unable to query Windows Firewall"
            };
            try
            {
                Type t = Type.GetTypeFromProgID("HNetCfg.FwPolicy2");
                if (t == null)
                {
                    fp.Detail = "HNetCfg.FwPolicy2 unavailable";
                    return fp;
                }
                object policy = Activator.CreateInstance(t);
                object rulesObj = t.InvokeMember("Rules", BindingFlags.GetProperty, null, policy, null);
                var enumerable = rulesObj as IEnumerable;
                if (enumerable == null)
                {
                    fp.Detail = "Firewall rules enumeration unavailable";
                    return fp;
                }
                fp.Checked = true;
                bool found = false;
                bool enabled = false;
                foreach (object rule in enumerable)
                {
                    if (rule == null) continue;
                    Type rt = rule.GetType();
                    string name = Convert.ToString(rt.InvokeMember("Name", BindingFlags.GetProperty, null, rule, null));
                    if (!string.Equals(name, ruleName, StringComparison.OrdinalIgnoreCase)) continue;
                    found = true;
                    bool en = Convert.ToBoolean(rt.InvokeMember("Enabled", BindingFlags.GetProperty, null, rule, null));
                    int dir = Convert.ToInt32(rt.InvokeMember("Direction", BindingFlags.GetProperty, null, rule, null));
                    int act = Convert.ToInt32(rt.InvokeMember("Action", BindingFlags.GetProperty, null, rule, null));
                    int proto = Convert.ToInt32(rt.InvokeMember("Protocol", BindingFlags.GetProperty, null, rule, null));
                    string ports = Convert.ToString(rt.InvokeMember("LocalPorts", BindingFlags.GetProperty, null, rule, null));
                    if (en && dir == 1 && act == 1 && proto == 17 &&
                        !string.IsNullOrEmpty(ports) && ports.IndexOf("39721", StringComparison.Ordinal) >= 0)
                    {
                        enabled = true;
                        break;
                    }
                }
                fp.RulePresent = found;
                fp.RuleEnabled = enabled;
                if (found && enabled) fp.Detail = "Allowed inbound UDP 39721 (Private)";
                else if (found) fp.Detail = "Rule present but disabled or mismatched";
                else fp.Detail = "Missing rule - Steam Frame may not reach PC";
            }
            catch (Exception ex)
            {
                fp.Detail = "Firewall query error: " + ex.Message;
            }
            return fp;
        }

        public static bool ServiceExistsAndRunning(string serviceName, out bool exists, out bool running, out string statusText)
        {
            exists = false;
            running = false;
            statusText = "Not installed";
            try
            {
                // ViGEmBus and vjoy are kernel drivers (SERVICE_DRIVER), returned by GetDevices(),
                // NOT by GetServices() (which only enumerates user-mode SERVICE_WIN32 services).
                var lists = new ServiceController[][] {
                    ServiceController.GetDevices(),
                    ServiceController.GetServices()
                };
                foreach (ServiceController[] arr in lists)
                {
                    foreach (ServiceController sc in arr)
                    {
                        try
                        {
                            if (!exists && string.Equals(sc.ServiceName, serviceName, StringComparison.OrdinalIgnoreCase))
                            {
                                exists = true;
                                ServiceControllerStatus st = sc.Status;
                                running = (st == ServiceControllerStatus.Running);
                                statusText = st.ToString();
                            }
                        }
                        finally
                        {
                            sc.Dispose();
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                statusText = "Query error: " + ex.Message;
            }
            return exists;
        }

        public static bool RegistryHasVJoyDevices()
        {
            try
            {
                using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(VJoyRegParametersPath, false))
                {
                    if (rk == null) return false;
                    foreach (string sub in rk.GetSubKeyNames())
                    {
                        if (sub.StartsWith("Device", StringComparison.OrdinalIgnoreCase))
                            return true;
                    }
                }
            }
            catch { }
            return false;
        }

        public static void QueryVJoyPnp(out bool found, out bool enabled, out int errorCode, out string instanceId)
        {
            found = false;
            enabled = false;
            errorCode = -1;
            instanceId = "";
            try
            {
                var opts = new EnumerationOptions();
                opts.Timeout = TimeSpan.FromSeconds(5);
                opts.ReturnImmediately = true;
                using (var searcher = new ManagementObjectSearcher(
                    new ManagementScope(@"root\cimv2"),
                    new ObjectQuery("SELECT Name, Status, ConfigManagerErrorCode, DeviceID FROM Win32_PnPEntity WHERE Name LIKE '%vJoy%'"),
                    opts))
                using (ManagementObjectCollection results = searcher.Get())
                {
                    foreach (ManagementBaseObject mo in results)
                    {
                        string name = Convert.ToString(mo["Name"]);
                        string devId = Convert.ToString(mo["DeviceID"]);
                        int err = mo["ConfigManagerErrorCode"] != null ? Convert.ToInt32(mo["ConfigManagerErrorCode"]) : -1;
                        if (string.IsNullOrEmpty(name)) continue;
                        // Prefer the HIDClass "vJoy Device" node when present.
                        bool isDevice = name.IndexOf("vJoy Device", StringComparison.OrdinalIgnoreCase) >= 0;
                        if (!found || isDevice)
                        {
                            found = true;
                            errorCode = err;
                            enabled = (err == 0);
                            instanceId = devId ?? "";
                            if (isDevice) break;
                        }
                    }
                }
            }
            catch { }
        }

        public static PcReadinessSnapshot Collect(WindowsBridgeInjector injector, uint preferredVjoySlot)
        {
            string appDataDir = SnapshotStore.DefaultAppDataDir();
            LauncherState st = SnapshotStore.LoadState(appDataDir);
            return Collect(injector, preferredVjoySlot, st.fgs_vjoy_slot_id, st.dual_vjoy_slots, appDataDir);
        }

        public static PcReadinessSnapshot Collect(WindowsBridgeInjector injector, uint preferredVjoySlot, uint preferredFgsSlot)
        {
            string appDataDir = SnapshotStore.DefaultAppDataDir();
            LauncherState st = SnapshotStore.LoadState(appDataDir);
            return Collect(injector, preferredVjoySlot, preferredFgsSlot, st.dual_vjoy_slots, appDataDir);
        }

        public static PcReadinessSnapshot Collect(WindowsBridgeInjector injector, uint preferredVjoySlot, uint preferredFgsSlot, bool dualVjoyMode, string appDataDir)
        {
            string effectiveAppData = string.IsNullOrEmpty(appDataDir) ? SnapshotStore.DefaultAppDataDir() : appDataDir;
            var snap = new PcReadinessSnapshot();
            snap.HostName = Environment.MachineName;
            snap.LanIps = GetLanIpv4Addresses();
            snap.CFreeGb = GetCDriveFreeGb();
            snap.Elevated = WindowsBridgeInjector.CheckElevated();
            snap.DualVJoyMode = dualVjoyMode;
            snap.Firewall = CheckFirewallRule(FirewallRuleName);

            // ViGEmBus
            bool vigemExists, vigemRunning;
            string vigemSvcText;
            ServiceExistsAndRunning("ViGEmBus", out vigemExists, out vigemRunning, out vigemSvcText);
            if (injector != null && !injector.PadPlugged) injector.ViGEm.Probe();
            bool vigemAvail = injector != null && injector.ViGEm.Available;
            snap.ViGEm.Installed = vigemExists || vigemAvail;
            snap.ViGEm.Running = vigemRunning || vigemAvail;
            snap.ViGEm.Available = vigemAvail;
            if (vigemAvail)
                snap.ViGEm.Detail = injector.PadPlugged ? "Ready - Xbox 360 plugged (active)" : "Ready (plugs on demand when Pad ON)";
            else if (vigemExists && !vigemRunning)
                snap.ViGEm.Detail = "Service installed but stopped (" + vigemSvcText + ")";
            else
                snap.ViGEm.Detail = "Not installed";

            // vJoy
            bool vjoySvcExists, vjoySvcRunning;
            string vjoySvcText;
            ServiceExistsAndRunning("vjoy", out vjoySvcExists, out vjoySvcRunning, out vjoySvcText);
            string installDir = VJoyDynamicClient.FindVJoyInstallDir();
            string cfgExe = !string.IsNullOrEmpty(installDir) ? Path.Combine(installDir, @"x64\vJoyConfig.exe") : null;
            if (cfgExe != null && !File.Exists(cfgExe)) cfgExe = null;

            if (injector != null)
            {
                // Reloads strictly under _joyLock and guards !VJoy.Acquired so solo FGS on Slot #1 is never clobbered.
                injector.ReloadVJoySlots(preferredVjoySlot, preferredFgsSlot);
            }
            bool drvEnabled = injector != null && injector.VJoy.IsDriverEnabled();
            bool compatReady = injector != null && injector.VJoy.Available;
            bool fgsCompatReady = dualVjoyMode
                ? (injector != null && injector.VJoyFgs.Available && injector.VJoyFgs.DeviceId != injector.VJoy.DeviceId)
                : compatReady;

            bool pnpFound = false;
            bool pnpEnabled = false;
            int pnpErr = -1;
            string pnpId = "";
            if (drvEnabled && vjoySvcRunning)
            {
                // Fast path: live vJoyInterface.dll + running kernel driver already prove PnP is enabled;
                // skip slow WMI Win32_PnPEntity full-bus enumeration.
                pnpFound = true;
                pnpEnabled = true;
                pnpErr = 0;
            }
            else if (vjoySvcExists || !string.IsNullOrEmpty(installDir))
            {
                QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
            }

            List<VJoySlotInfo> slots = injector != null ? injector.VJoy.ScanSlots() : new List<VJoySlotInfo>();
            snap.VJoy.InstallDir = installDir ?? "";
            snap.VJoy.ConfigExePath = cfgExe ?? "";
            snap.VJoy.Installed = vjoySvcExists || pnpFound || !string.IsNullOrEmpty(installDir);
            snap.VJoy.PnpFound = pnpFound;
            snap.VJoy.PnpEnabled = pnpEnabled;
            snap.VJoy.PnpErrorCode = pnpErr;
            snap.VJoy.PnpInstanceId = pnpId;
            snap.VJoy.ServiceRunning = vjoySvcRunning;
            snap.VJoy.RegistryHasDevices = RegistryHasVJoyDevices();
            snap.VJoy.DriverEnabled = drvEnabled;
            snap.VJoy.Slots = slots;
            snap.VJoy.ActiveSlotId = injector != null ? injector.VJoy.DeviceId : preferredVjoySlot;
            snap.VJoy.CompatibleReady = compatReady;
            snap.VJoy.AxisCount = injector != null ? injector.VJoy.AxisCount : 0;
            snap.VJoy.ButtonCount = injector != null ? injector.VJoy.ButtonCount : 0;
            if (dualVjoyMode)
            {
                snap.VJoy.FgsSlotId = injector != null ? injector.VJoyFgs.DeviceId : preferredFgsSlot;
                snap.VJoy.FgsCompatibleReady = fgsCompatReady;
                snap.VJoy.FgsAxisCount = injector != null ? injector.VJoyFgs.AxisCount : 0;
                snap.VJoy.FgsButtonCount = injector != null ? injector.VJoyFgs.ButtonCount : 0;
            }
            else
            {
                snap.VJoy.FgsSlotId = snap.VJoy.ActiveSlotId;
                snap.VJoy.FgsCompatibleReady = compatReady;
                snap.VJoy.FgsAxisCount = snap.VJoy.AxisCount;
                snap.VJoy.FgsButtonCount = snap.VJoy.ButtonCount;
            }

            bool diChecked = false;
            List<DirectInputDeviceInfo> diDevs = new List<DirectInputDeviceInfo>();
            if (injector != null && !injector.DryRun && compatReady)
            {
                diDevs = EnumerateDirectInputGameControllers(out diChecked);
            }
            uint extraBridgeSlot = SnapshotStore.GetBridgeOwnedExtraFgsSlotId(effectiveAppData, snap.VJoy.ActiveSlotId);
            snap.DirectInput = EvaluateDirectInputOrder(
                diChecked, diDevs, slots, snap.VJoy.ActiveSlotId, dualVjoyMode, compatReady, extraBridgeSlot);

            if (!dualVjoyMode)
            {
                if (snap.VJoy.CompatibleReady && !snap.DirectInput.OrderOk)
                {
                    snap.VJoy.Detail = snap.DirectInput.Detail;
                }
                else if (snap.VJoy.CompatibleReady)
                {
                    string owner = injector != null ? injector.SharedJoyOwner : null;
                    if (owner == BridgeEngine.ClientFuc)
                    {
                        snap.VJoy.Detail = string.Format("Slot #{0} FUC ACTIVE ({1}ax/{2}btn) | Shared solo FGS",
                            snap.VJoy.ActiveSlotId, snap.VJoy.AxisCount, snap.VJoy.ButtonCount);
                    }
                    else if (owner == BridgeEngine.ClientFgs)
                    {
                        snap.VJoy.Detail = string.Format("Slot #{0} FGS ACTIVE ({1}ax/{2}btn) | Shared solo FGS",
                            snap.VJoy.ActiveSlotId, snap.VJoy.AxisCount, snap.VJoy.ButtonCount);
                    }
                    else
                    {
                        string diTag = snap.DirectInput.Checked
                            ? ("DI[" + (snap.DirectInput.FirstVJoyDiIndex >= 0 ? snap.DirectInput.FirstVJoyDiIndex : 0) + "] OK")
                            : "DI ok";
                        snap.VJoy.Detail = string.Format("Slot #{0} ready ({1}ax/{2}btn) | {3} | Shared solo FGS",
                            snap.VJoy.ActiveSlotId, snap.VJoy.AxisCount, snap.VJoy.ButtonCount, diTag);
                    }
                }
                else if (!snap.VJoy.Installed)
                {
                    snap.VJoy.Detail = "Not installed";
                }
                else if (pnpFound && !pnpEnabled)
                {
                    snap.VJoy.Detail = string.Format("Installed but disabled in Device Manager (code {0})", pnpErr);
                }
                else if (!snap.VJoy.DriverEnabled)
                {
                    snap.VJoy.Detail = "Installed but driver stopped (" + vjoySvcText + ")";
                }
                else
                {
                    snap.VJoy.Detail = (injector != null && !string.IsNullOrEmpty(injector.VJoy.StatusText))
                        ? injector.VJoy.StatusText
                        : "Enabled, but no compatible vJoy slots ready";
                }
            }
            else if (snap.VJoy.CompatibleReady && snap.VJoy.FgsCompatibleReady)
            {
                if (!snap.DirectInput.OrderOk)
                {
                    snap.VJoy.Detail = snap.DirectInput.Detail;
                }
                else
                {
                    string fucTag = injector.JoyAcquired ? "ACTIVE" : "ready";
                    string fgsTag = injector.FgsJoyAcquired ? "ACTIVE" : "ready";
                    snap.VJoy.Detail = string.Format("Slot #{0} FUC {1} ({2}ax/{3}btn) | Slot #{4} FGS {5} ({6}ax/{7}btn)",
                        snap.VJoy.ActiveSlotId, fucTag, snap.VJoy.AxisCount, snap.VJoy.ButtonCount,
                        snap.VJoy.FgsSlotId, fgsTag, snap.VJoy.FgsAxisCount, snap.VJoy.FgsButtonCount);
                }
            }
            else if (snap.VJoy.CompatibleReady)
            {
                snap.VJoy.Detail = string.Format("Slot #{0} FUC ready ({1}ax/{2}btn) | Slot #{3} FGS missing (click Prepare PC)",
                    snap.VJoy.ActiveSlotId, snap.VJoy.AxisCount, snap.VJoy.ButtonCount, snap.VJoy.FgsSlotId);
            }
            else if (!snap.VJoy.Installed)
            {
                snap.VJoy.Detail = "Not installed";
            }
            else if (pnpFound && !pnpEnabled)
            {
                snap.VJoy.Detail = string.Format("Installed but disabled in Device Manager (code {0})", pnpErr);
            }
            else if (!snap.VJoy.DriverEnabled)
            {
                snap.VJoy.Detail = "Installed but driver stopped (" + vjoySvcText + ")";
            }
            else
            {
                snap.VJoy.Detail = (injector != null && !string.IsNullOrEmpty(injector.VJoy.StatusText))
                    ? injector.VJoy.StatusText
                    : "Enabled, but no compatible vJoy slots ready";
            }

            return snap;
        }

        public static LiveVerifyReport RunLiveVerification(WindowsBridgeInjector injector, int listenPort, string token, PcReadinessSnapshot snap)
        {
            var rep = new LiveVerifyReport();

            // 1. UDP loopback ping verification
            UdpBridgeRunner tempRunner = null;
            int targetPort = listenPort;
            try
            {
                if (targetPort <= 0)
                {
                    tempRunner = new UdpBridgeRunner(injector, 0, token ?? "", 500);
                    tempRunner.StartBackground();
                    targetPort = tempRunner.ListenPort;
                }
                using (var cli = new UdpClient())
                {
                    cli.Client.ReceiveTimeout = 600;
                    string nonce = "verify-" + Environment.TickCount;
                    byte[] payload = Encoding.ASCII.GetBytes("{\"v\":2,\"ping\":\"" + nonce + "\"}");
                    cli.Send(payload, payload.Length, "127.0.0.1", targetPort);
                    var remote = new IPEndPoint(IPAddress.Any, 0);
                    byte[] resp = cli.Receive(ref remote);
                    string text = Encoding.ASCII.GetString(resp);
                    if (text.Contains("\"pong\":\"" + nonce + "\""))
                    {
                        rep.UdpOk = true;
                        rep.UdpDetail = "PASS - loopback UDP " + targetPort + " pong received";
                    }
                    else
                    {
                        rep.UdpOk = false;
                        rep.UdpDetail = "FAIL - unexpected reply on UDP " + targetPort;
                    }
                }
            }
            catch (Exception ex)
            {
                rep.UdpOk = false;
                rep.UdpDetail = "FAIL - UDP ping error: " + ex.Message;
            }
            finally
            {
                if (tempRunner != null) tempRunner.Dispose();
            }

            // 2. Firewall check
            FirewallProbe fw = snap != null ? snap.Firewall : CheckFirewallRule(FirewallRuleName);
            rep.FirewallOk = fw.RulePresent && fw.RuleEnabled;
            rep.FirewallDetail = rep.FirewallOk ? "PASS - " + fw.Detail : "WARN - " + fw.Detail;

            // 3. ViGEmBus live plug/report/unplug verification
            if (injector == null)
            {
                rep.ViGEmOk = false;
                rep.ViGEmDetail = "FAIL - no injector";
            }
            else if (injector.PadPlugged)
            {
                rep.ViGEmOk = true;
                rep.ViGEmDetail = "PASS - Xbox 360 already active in live session";
            }
            else if (!injector.ViGEm.Available)
            {
                rep.ViGEmOk = false;
                rep.ViGEmDetail = "FAIL - ViGEmBus unavailable (" + injector.ViGEm.StatusText + ")";
            }
            else
            {
                bool plugged = false;
                try
                {
                    plugged = injector.ViGEm.EnsurePlugged();
                    if (!plugged || !injector.ViGEm.Plugged)
                    {
                        rep.ViGEmOk = false;
                        rep.ViGEmDetail = "FAIL - EnsurePlugged failed (" + injector.ViGEm.StatusText + ")";
                    }
                    else
                    {
                        var btns = new HashSet<string>();
                        var axes = new Dictionary<string, int>();
                        bool sub = injector.ViGEm.SubmitState(btns, axes);
                        Thread.Sleep(25);
                        injector.ViGEm.Unplug();
                        rep.ViGEmOk = sub && !injector.ViGEm.Plugged;
                        rep.ViGEmDetail = rep.ViGEmOk
                            ? "PASS - live Xbox 360 plug -> report -> unplug (0 leftover)"
                            : "FAIL - report or unplug failed";
                    }
                }
                catch (Exception ex)
                {
                    rep.ViGEmOk = false;
                    rep.ViGEmDetail = "FAIL - " + ex.Message;
                }
                finally
                {
                    if (plugged && injector.ViGEm.Plugged) injector.ViGEm.Unplug();
                }
            }

            // 4. Atomic live vJoy verification (under _joyLock; safe during active FUC or solo-FGS sessions)
            bool dualMode = (snap != null) ? snap.DualVJoyMode : (injector != null && injector.DualVJoyMode);
            if (injector == null)
            {
                rep.VJoyOk = false;
                rep.VJoyDetail = "FAIL - no injector";
                rep.FgsVJoyOk = false;
                rep.FgsVJoyDetail = "FAIL - no injector";
            }
            else
            {
                injector.VerifyVJoyLive(out rep.VJoyOk, out rep.VJoyDetail, out rep.FgsVJoyOk, out rep.FgsVJoyDetail);
            }

            // 5. DirectInput device order verification
            DirectInputOrderProbe di = (snap != null) ? snap.DirectInput : null;
            if (di == null && injector != null && !injector.DryRun)
            {
                bool diChecked;
                List<DirectInputDeviceInfo> diDevs = EnumerateDirectInputGameControllers(out diChecked);
                List<VJoySlotInfo> slots = injector.VJoy.ScanSlots();
                uint extra = SnapshotStore.GetBridgeOwnedExtraFgsSlotId(injector.AppDataDir, injector.VJoy.DeviceId);
                di = EvaluateDirectInputOrder(diChecked, diDevs, slots, injector.VJoy.DeviceId, dualMode, injector.VJoy.Available, extra);
            }
            if (di != null)
            {
                rep.DiOrderOk = di.OrderOk;
                rep.DiOrderDetail = di.Detail;
            }
            else
            {
                rep.DiOrderOk = true;
                rep.DiOrderDetail = "DirectInput check skipped";
            }

            rep.Ok = rep.UdpOk && rep.FirewallOk && rep.ViGEmOk && rep.VJoyOk && rep.DiOrderOk && (!dualMode || rep.FgsVJoyOk);
            return rep;
        }
    }
}
