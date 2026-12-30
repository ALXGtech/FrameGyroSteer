using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;

namespace FucPcBridge
{
    public sealed class ViGEmDirectClient : IDisposable
    {
        private static readonly Guid GUID_DEVINTERFACE_BUSENUM_VIGEM =
            new Guid("96E42B22-F5E9-42F8-B043-ED0F932F014F");

        private const uint DIGCF_PRESENT = 0x00000002;
        private const uint DIGCF_DEVICEINTERFACE = 0x00000010;

        private const uint GENERIC_READ = 0x80000000;
        private const uint GENERIC_WRITE = 0x40000000;
        private const uint FILE_SHARE_READ = 0x00000001;
        private const uint FILE_SHARE_WRITE = 0x00000002;
        private const uint OPEN_EXISTING = 3;
        private const uint FILE_ATTRIBUTE_NORMAL = 0x00000080;
        private const uint FILE_FLAG_NO_BUFFERING = 0x20000000;
        private const uint FILE_FLAG_OVERLAPPED = 0x40000000;
        private const uint FILE_FLAG_WRITE_THROUGH = 0x80000000;
        private const int ERROR_IO_PENDING = 997;

        [StructLayout(LayoutKind.Sequential)]
        private struct OVERLAPPED
        {
            public IntPtr Internal;
            public IntPtr InternalHigh;
            public uint Offset;
            public uint OffsetHigh;
            public IntPtr hEvent;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr CreateEvent(IntPtr lpEventAttributes, bool bManualReset, bool bInitialState, IntPtr lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetOverlappedResult(IntPtr hFile, ref OVERLAPPED lpOverlapped, out uint lpNumberOfBytesTransferred, bool bWait);

        private static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

        // CTL_CODE(FILE_DEVICE_BUS_EXTENDER=0x2A, func, METHOD_BUFFERED=0, FILE_WRITE_DATA=2)
        private const uint IOCTL_VIGEM_PLUGIN_TARGET = 0x002AA004;
        private const uint IOCTL_VIGEM_UNPLUG_TARGET = 0x002AA008;
        private const uint IOCTL_VIGEM_CHECK_VERSION = 0x002AA00C;
        private const uint IOCTL_XUSB_SUBMIT_REPORT  = 0x002AA808;

        private const uint VIGEM_COMMON_VERSION = 0x0001;
        private const uint TARGET_XBOX360_WIRED = 0;
        private const ushort X360_VID = 0x045E;
        private const ushort X360_PID = 0x028E;

        [StructLayout(LayoutKind.Sequential)]
        private struct SP_DEVICE_INTERFACE_DATA
        {
            public uint cbSize;
            public Guid InterfaceClassGuid;
            public uint Flags;
            public IntPtr Reserved;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct VIGEM_CHECK_VERSION
        {
            public uint Size;
            public uint Version;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct VIGEM_PLUGIN_TARGET
        {
            public uint Size;
            public uint SerialNo;
            public uint TargetType;
            public ushort VendorId;
            public ushort ProductId;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct VIGEM_UNPLUG_TARGET
        {
            public uint Size;
            public uint SerialNo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct XUSB_REPORT
        {
            public ushort wButtons;
            public byte bLeftTrigger;
            public byte bRightTrigger;
            public short sThumbLX;
            public short sThumbLY;
            public short sThumbRX;
            public short sThumbRY;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct XUSB_SUBMIT_REPORT
        {
            public uint Size;
            public uint SerialNo;
            public XUSB_REPORT Report;
        }

        [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr SetupDiGetClassDevs(
            ref Guid classGuid, IntPtr enumerator, IntPtr hwndParent, uint flags);

        [DllImport("setupapi.dll", SetLastError = true)]
        private static extern bool SetupDiEnumDeviceInterfaces(
            IntPtr deviceInfoSet, IntPtr deviceInfoData, ref Guid interfaceClassGuid,
            uint memberIndex, ref SP_DEVICE_INTERFACE_DATA deviceInterfaceData);

        [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool SetupDiGetDeviceInterfaceDetail(
            IntPtr deviceInfoSet, ref SP_DEVICE_INTERFACE_DATA deviceInterfaceData,
            IntPtr deviceInterfaceDetailData, uint deviceInterfaceDetailDataSize,
            out uint requiredSize, IntPtr deviceInfoData);

        [DllImport("setupapi.dll", SetLastError = true)]
        private static extern bool SetupDiDestroyDeviceInfoList(IntPtr deviceInfoSet);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateFile(
            string lpFileName, uint dwDesiredAccess, uint dwShareMode,
            IntPtr lpSecurityAttributes, uint dwCreationDisposition,
            uint dwFlagsAndAttributes, IntPtr hTemplateFile);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool DeviceIoControl(
            IntPtr hDevice, uint dwIoControlCode,
            IntPtr lpInBuffer, uint nInBufferSize,
            IntPtr lpOutBuffer, uint nOutBufferSize,
            out uint lpBytesReturned, ref OVERLAPPED lpOverlapped);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        private readonly bool _dryRun;
        private IntPtr _busHandle = INVALID_HANDLE_VALUE;
        private uint _serialNo;

        public bool Available { get; private set; }
        public bool Plugged { get; private set; }
        public string StatusText { get; private set; }
        public int LastWin32Error { get; private set; }

        public ViGEmDirectClient(bool dryRun)
        {
            _dryRun = dryRun;
            StatusText = "Not probed";
            Probe();
        }

        private bool SendIoctl<T>(IntPtr handle, uint ioctl, T payload) where T : struct
        {
            int size = Marshal.SizeOf(typeof(T));
            IntPtr ptr = Marshal.AllocHGlobal(size);
            IntPtr hEvt = CreateEvent(IntPtr.Zero, false, false, IntPtr.Zero);
            try
            {
                Marshal.StructureToPtr(payload, ptr, false);
                var ov = new OVERLAPPED();
                ov.hEvent = hEvt;
                uint returned;
                bool ok = DeviceIoControl(handle, ioctl, ptr, (uint)size, IntPtr.Zero, 0, out returned, ref ov);
                if (!ok)
                {
                    int err = Marshal.GetLastWin32Error();
                    if (err == ERROR_IO_PENDING)
                    {
                        ok = GetOverlappedResult(handle, ref ov, out returned, true);
                        if (!ok) err = Marshal.GetLastWin32Error();
                    }
                    LastWin32Error = ok ? 0 : err;
                }
                else
                {
                    LastWin32Error = 0;
                }
                return ok;
            }
            finally
            {
                if (hEvt != IntPtr.Zero) CloseHandle(hEvt);
                Marshal.FreeHGlobal(ptr);
            }
        }

        public bool Probe()
        {
            if (_busHandle != INVALID_HANDLE_VALUE)
            {
                Available = true;
                StatusText = Plugged ? "Plugged" : "Ready (Unplugged)";
                return true;
            }

            Guid guid = GUID_DEVINTERFACE_BUSENUM_VIGEM;
            IntPtr devInfo = SetupDiGetClassDevs(ref guid, IntPtr.Zero, IntPtr.Zero, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
            if (devInfo == INVALID_HANDLE_VALUE || devInfo == IntPtr.Zero)
            {
                Available = false;
                StatusText = "Driver missing";
                return false;
            }

            try
            {
                var iface = new SP_DEVICE_INTERFACE_DATA();
                iface.cbSize = (uint)Marshal.SizeOf(typeof(SP_DEVICE_INTERFACE_DATA));
                uint idx = 0;
                while (SetupDiEnumDeviceInterfaces(devInfo, IntPtr.Zero, ref guid, idx++, ref iface))
                {
                    uint reqSize;
                    SetupDiGetDeviceInterfaceDetail(devInfo, ref iface, IntPtr.Zero, 0, out reqSize, IntPtr.Zero);
                    if (reqSize == 0) continue;

                    IntPtr detailBuf = Marshal.AllocHGlobal((int)reqSize);
                    try
                    {
                        Marshal.WriteInt32(detailBuf, IntPtr.Size == 8 ? 8 : 6);
                        uint dummy;
                        if (!SetupDiGetDeviceInterfaceDetail(devInfo, ref iface, detailBuf, reqSize, out dummy, IntPtr.Zero))
                            continue;
                        string devPath = Marshal.PtrToStringUni(new IntPtr(detailBuf.ToInt64() + 4));
                        if (string.IsNullOrEmpty(devPath)) continue;

                        IntPtr h = CreateFile(
                            devPath,
                            GENERIC_READ | GENERIC_WRITE,
                            FILE_SHARE_READ | FILE_SHARE_WRITE,
                            IntPtr.Zero,
                            OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH | FILE_FLAG_OVERLAPPED,
                            IntPtr.Zero
                        );
                        if (h == INVALID_HANDLE_VALUE) continue;

                        var ver = new VIGEM_CHECK_VERSION();
                        ver.Size = (uint)Marshal.SizeOf(typeof(VIGEM_CHECK_VERSION));
                        ver.Version = VIGEM_COMMON_VERSION;
                        if (SendIoctl(h, IOCTL_VIGEM_CHECK_VERSION, ver))
                        {
                            _busHandle = h;
                            Available = true;
                            StatusText = "Ready (Unplugged)";
                            return true;
                        }
                        CloseHandle(h);
                    }
                    finally
                    {
                        Marshal.FreeHGlobal(detailBuf);
                    }
                }
            }
            finally
            {
                SetupDiDestroyDeviceInfoList(devInfo);
            }

            Available = false;
            StatusText = "Driver missing";
            return false;
        }

        public bool EnsurePlugged()
        {
            if (_dryRun)
            {
                Plugged = true;
                StatusText = "Dry-run Plugged";
                return true;
            }
            if (Plugged) return true;
            if (!Probe()) return false;

            for (uint serial = 1; serial <= 16; serial++)
            {
                var plug = new VIGEM_PLUGIN_TARGET();
                plug.Size = (uint)Marshal.SizeOf(typeof(VIGEM_PLUGIN_TARGET));
                plug.SerialNo = serial;
                plug.TargetType = TARGET_XBOX360_WIRED;
                plug.VendorId = X360_VID;
                plug.ProductId = X360_PID;
                if (SendIoctl(_busHandle, IOCTL_VIGEM_PLUGIN_TARGET, plug))
                {
                    _serialNo = serial;
                    Plugged = true;
                    StatusText = "Plugged (Xbox 360 #" + serial + ")";
                    return true;
                }
            }
            StatusText = "Plug failed";
            return false;
        }

        public static XUSB_REPORT BuildReport(HashSet<string> btns, Dictionary<string, int> axes)
        {
            var r = new XUSB_REPORT();
            ushort w = 0;
            bool digLt = false;
            bool digRt = false;
            if (btns != null)
            {
                if (btns.Contains("D-pad Up"))    w |= 0x0001;
                if (btns.Contains("D-pad Down"))  w |= 0x0002;
                if (btns.Contains("D-pad Left"))  w |= 0x0004;
                if (btns.Contains("D-pad Right")) w |= 0x0008;
                if (btns.Contains("Start"))       w |= 0x0010;
                if (btns.Contains("Back"))        w |= 0x0020;
                if (btns.Contains("LS"))          w |= 0x0040;
                if (btns.Contains("RS"))          w |= 0x0080;
                if (btns.Contains("LB"))          w |= 0x0100;
                if (btns.Contains("RB"))          w |= 0x0200;
                if (btns.Contains("Guide"))       w |= 0x0400;
                if (btns.Contains("A"))           w |= 0x1000;
                if (btns.Contains("B"))           w |= 0x2000;
                if (btns.Contains("X"))           w |= 0x4000;
                if (btns.Contains("Y"))           w |= 0x8000;
                digLt = btns.Contains("LT");
                digRt = btns.Contains("RT");
            }
            r.wButtons = w;

            int v;
            int lt = (axes != null && axes.TryGetValue("LT", out v)) ? Clamp(v, 0, 255) : 0;
            int rt = (axes != null && axes.TryGetValue("RT", out v)) ? Clamp(v, 0, 255) : 0;
            if (digLt) lt = 255;
            if (digRt) rt = 255;
            r.bLeftTrigger = (byte)lt;
            r.bRightTrigger = (byte)rt;

            r.sThumbLX = (short)((axes != null && axes.TryGetValue("LX", out v)) ? Clamp(v, -32768, 32767) : 0);
            r.sThumbLY = (short)((axes != null && axes.TryGetValue("LY", out v)) ? Clamp(v, -32768, 32767) : 0);
            r.sThumbRX = (short)((axes != null && axes.TryGetValue("RX", out v)) ? Clamp(v, -32768, 32767) : 0);
            r.sThumbRY = (short)((axes != null && axes.TryGetValue("RY", out v)) ? Clamp(v, -32768, 32767) : 0);
            return r;
        }

        private static int Clamp(int val, int lo, int hi)
        {
            if (val < lo) return lo;
            if (val > hi) return hi;
            return val;
        }

        public bool SubmitState(HashSet<string> btns, Dictionary<string, int> axes)
        {
            XUSB_REPORT rep = BuildReport(btns, axes);
            if (_dryRun)
            {
                Console.WriteLine(string.Format(
                    "{{\"kind\":\"dry_pad\",\"wButtons\":{0},\"lt\":{1},\"rt\":{2},\"lx\":{3},\"ly\":{4},\"rx\":{5},\"ry\":{6}}}",
                    rep.wButtons, rep.bLeftTrigger, rep.bRightTrigger,
                    rep.sThumbLX, rep.sThumbLY, rep.sThumbRX, rep.sThumbRY
                ));
                return true;
            }
            if (!Plugged) return false;

            var submit = new XUSB_SUBMIT_REPORT();
            submit.Size = (uint)Marshal.SizeOf(typeof(XUSB_SUBMIT_REPORT));
            submit.SerialNo = _serialNo;
            submit.Report = rep;
            // Right after IOCTL_VIGEM_PLUGIN_TARGET, Windows PnP may briefly return ERROR_BUSY (170)
            // while finishing XUSB PDO bring-up. Bounded retry avoids dropping the initial report.
            for (int attempt = 0; attempt < 10; attempt++)
            {
                if (SendIoctl(_busHandle, IOCTL_XUSB_SUBMIT_REPORT, submit))
                    return true;
                if (LastWin32Error != 170)
                    return false;
                Thread.Sleep(20);
            }
            return false;
        }

        public void Unplug()
        {
            if (!Plugged) return;
            if (_dryRun)
            {
                Plugged = false;
                StatusText = "Dry-run Unplugged";
                return;
            }
            try
            {
                var zero = new XUSB_SUBMIT_REPORT();
                zero.Size = (uint)Marshal.SizeOf(typeof(XUSB_SUBMIT_REPORT));
                zero.SerialNo = _serialNo;
                SendIoctl(_busHandle, IOCTL_XUSB_SUBMIT_REPORT, zero);

                var unplug = new VIGEM_UNPLUG_TARGET();
                unplug.Size = (uint)Marshal.SizeOf(typeof(VIGEM_UNPLUG_TARGET));
                unplug.SerialNo = _serialNo;
                SendIoctl(_busHandle, IOCTL_VIGEM_UNPLUG_TARGET, unplug);
            }
            finally
            {
                Plugged = false;
                _serialNo = 0;
                StatusText = Available ? "Ready (Unplugged)" : "Driver missing";
            }
        }

        public void Dispose()
        {
            Unplug();
            if (_busHandle != INVALID_HANDLE_VALUE)
            {
                CloseHandle(_busHandle);
                _busHandle = INVALID_HANDLE_VALUE;
            }
        }
    }
}
