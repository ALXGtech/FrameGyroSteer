using System;
using System.Runtime.InteropServices;

namespace FucPcBridge
{
    public sealed class KeyboardInjector
    {
        private const uint INPUT_KEYBOARD = 1;
        private const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
        private const uint KEYEVENTF_KEYUP = 0x0002;
        private const uint KEYEVENTF_SCANCODE = 0x0008;

        [StructLayout(LayoutKind.Sequential)]
        private struct MOUSEINPUT
        {
            public int dx;
            public int dy;
            public uint mouseData;
            public uint dwFlags;
            public uint time;
            public UIntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct KEYBDINPUT
        {
            public ushort wVk;
            public ushort wScan;
            public uint dwFlags;
            public uint time;
            public UIntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct HARDWAREINPUT
        {
            public uint uMsg;
            public ushort wParamL;
            public ushort wParamH;
        }

        [StructLayout(LayoutKind.Explicit)]
        private struct INPUTUNION
        {
            [FieldOffset(0)] public MOUSEINPUT mi;
            [FieldOffset(0)] public KEYBDINPUT ki;
            [FieldOffset(0)] public HARDWAREINPUT hi;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct INPUT
        {
            public uint type;
            public INPUTUNION u;
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

        private readonly bool _dryRun;
        public bool UipiBlocked { get; private set; }
        public int UipiCount { get; private set; }

        public KeyboardInjector(bool dryRun)
        {
            _dryRun = dryRun;
        }

        public static int InputStructSize()
        {
            return Marshal.SizeOf(typeof(INPUT));
        }

        public bool SetKey(int evdevCode, bool down)
        {
            ScanCodeInfo info;
            if (!KeyMap.EvdevToWin.TryGetValue(evdevCode, out info))
                return false;

            if (_dryRun)
            {
                Console.WriteLine(string.Format(
                    "{{\"kind\":\"dry_key\",\"evdev\":{0},\"scan\":\"0x{1:x2}\",\"extended\":{2},\"down\":{3}}}",
                    evdevCode, info.ScanCode, info.Extended ? "true" : "false", down ? "true" : "false"
                ));
                return true;
            }

            uint flags = KEYEVENTF_SCANCODE;
            if (info.Extended) flags |= KEYEVENTF_EXTENDEDKEY;
            if (!down) flags |= KEYEVENTF_KEYUP;

            var inputs = new INPUT[1];
            inputs[0].type = INPUT_KEYBOARD;
            inputs[0].u.ki.wVk = 0;
            inputs[0].u.ki.wScan = info.ScanCode;
            inputs[0].u.ki.dwFlags = flags;
            inputs[0].u.ki.time = 0;
            inputs[0].u.ki.dwExtraInfo = UIntPtr.Zero;

            uint sent = SendInput(1, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent != 1)
            {
                UipiBlocked = true;
                UipiCount++;
                return false;
            }
            return true;
        }
    }
}
