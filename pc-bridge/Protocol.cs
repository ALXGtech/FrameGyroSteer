using System;
using System.Collections;
using System.Collections.Generic;
using System.Text;
using System.Web.Script.Serialization;

namespace FucPcBridge
{
    public struct ScanCodeInfo
    {
        public ushort ScanCode;
        public bool Extended;

        public ScanCodeInfo(ushort scanCode, bool extended)
        {
            ScanCode = scanCode;
            Extended = extended;
        }
    }

    public sealed class BridgeCapabilities
    {
        public bool Kb;
        public bool Pad;
        public bool Joy;
        public int JoyAxes;
        public int JoyBtns;
        public uint FucJoySlot;
        public uint FgsJoySlot;
        public bool FgsJoy;
        public int FgsJoyAxes;
        public int FgsJoyBtns;
        public bool DualVJoyMode;
        public bool SharedSlotConflict;
        public bool Elevated;
        public string PadStatus;
        public string JoyStatus;
        public string FgsJoyStatus;
    }

    public interface IBridgeInjector : IDisposable
    {
        BridgeCapabilities GetCapabilities();
        bool UipiBlocked { get; }
        int UipiCount { get; }
        bool PadPlugged { get; }
        bool JoyAcquired { get; }
        bool FgsJoyAcquired { get; }
        bool SharedSlotConflict { get; }
        void SetDevices(bool kb, bool pad, bool joy);
        void SetClientDevices(string client, bool kb, bool pad, bool joy);
        bool SetKey(int evdevCode, bool down);
        void SetPadState(HashSet<string> btns, Dictionary<string, int> axes);
        void SetJoyState(HashSet<int> btns, Dictionary<string, int> axes);
        void SetClientJoyState(string client, HashSet<int> btns, Dictionary<string, int> axes);
        void ReleaseAll();
    }

    public sealed class DecodedFrame
    {
        public int Version;
        public string Client;
        public long Seq;
        public string Session;
        public bool Disarm;
        public string Token;
        public bool DevKb;
        public bool DevPad;
        public bool DevJoy;
        public HashSet<int> Keys = new HashSet<int>();
        public HashSet<string> PadBtns = new HashSet<string>();
        public Dictionary<string, int> PadAxes = new Dictionary<string, int>();
        public HashSet<int> JoyBtns = new HashSet<int>();
        public Dictionary<string, int> JoyAxes = new Dictionary<string, int>();
    }

    public static class KeyMap
    {
        public static readonly Dictionary<int, ScanCodeInfo> EvdevToWin = BuildTable();
        public static readonly HashSet<int> ModifierEvdevCodes = new HashSet<int>(
            new int[] { 29, 97, 42, 54, 56, 100, 125, 126 }
        );

        public static readonly HashSet<string> PadBtnNames = new HashSet<string>(
            new string[] {
                "A", "B", "X", "Y", "LB", "RB", "Back", "Start", "Guide", "LS", "RS",
                "LT", "RT", "D-pad Up", "D-pad Down", "D-pad Left", "D-pad Right"
            }
        );

        public static readonly HashSet<string> PadAxisNames = new HashSet<string>(
            new string[] { "LX", "LY", "RX", "RY", "LT", "RT" }
        );

        public static readonly HashSet<string> JoyAxisNames = new HashSet<string>(
            new string[] { "Joy X", "Joy Y", "Joy Z", "Joy Rx", "Joy Ry", "Joy Rz", "Joy Dial", "Joy Slider" }
        );

        private static Dictionary<int, ScanCodeInfo> BuildTable()
        {
            var map = new Dictionary<int, ScanCodeInfo>();
            for (int c = 1; c <= 68; c++)
                map[c] = new ScanCodeInfo((ushort)c, false);
            map[69] = new ScanCodeInfo(0x45, true); // Num Lock
            for (int c = 70; c <= 83; c++)
                map[c] = new ScanCodeInfo((ushort)c, false);
            map[86] = new ScanCodeInfo(0x56, false);  // ISO 102nd
            map[87] = new ScanCodeInfo(0x57, false);  // F11
            map[88] = new ScanCodeInfo(0x58, false);  // F12
            map[96] = new ScanCodeInfo(0x1C, true);   // KP Enter
            map[97] = new ScanCodeInfo(0x1D, true);   // Right Ctrl
            map[98] = new ScanCodeInfo(0x35, true);   // KP /
            map[99] = new ScanCodeInfo(0x37, true);   // Print Screen
            map[100] = new ScanCodeInfo(0x38, true);  // Right Alt
            map[102] = new ScanCodeInfo(0x47, true);  // Home
            map[103] = new ScanCodeInfo(0x48, true);  // Up
            map[104] = new ScanCodeInfo(0x49, true);  // Page Up
            map[105] = new ScanCodeInfo(0x4B, true);  // Left
            map[106] = new ScanCodeInfo(0x4D, true);  // Right
            map[107] = new ScanCodeInfo(0x4F, true);  // End
            map[108] = new ScanCodeInfo(0x50, true);  // Down
            map[109] = new ScanCodeInfo(0x51, true);  // Page Down
            map[110] = new ScanCodeInfo(0x52, true);  // Insert
            map[111] = new ScanCodeInfo(0x53, true);  // Delete
            map[119] = new ScanCodeInfo(0x45, false); // Pause
            map[125] = new ScanCodeInfo(0x5B, true);  // Left Meta
            map[126] = new ScanCodeInfo(0x5C, true);  // Right Meta
            map[127] = new ScanCodeInfo(0x5D, true);  // Menu
            for (int i = 0; i < 12; i++)
                map[183 + i] = new ScanCodeInfo((ushort)(0x64 + i), false); // F13..F24
            return map;
        }

        public static List<int> OrderForPress(IEnumerable<int> codes)
        {
            var mods = new List<int>();
            var rest = new List<int>();
            foreach (int c in codes)
            {
                if (ModifierEvdevCodes.Contains(c)) mods.Add(c);
                else rest.Add(c);
            }
            mods.Sort();
            rest.Sort();
            mods.AddRange(rest);
            return mods;
        }

        public static List<int> OrderForRelease(IEnumerable<int> codes)
        {
            var mods = new List<int>();
            var rest = new List<int>();
            foreach (int c in codes)
            {
                if (ModifierEvdevCodes.Contains(c)) mods.Add(c);
                else rest.Add(c);
            }
            rest.Sort();
            mods.Sort();
            rest.AddRange(mods);
            return rest;
        }
    }

    public sealed class BridgeEngine
    {
        public const int DefaultPort = 39721;
        public const int MaxPacketBytes = 2048;
        public const string ClientFuc = "fuc";
        public const string ClientFgs = "fgs";

        private sealed class ClientState
        {
            public readonly string Name;
            public readonly HashSet<int> HeldKeys = new HashSet<int>();
            public HashSet<string> PadBtns = new HashSet<string>();
            public Dictionary<string, int> PadAxes = new Dictionary<string, int>();
            public HashSet<int> JoyBtns = new HashSet<int>();
            public Dictionary<string, int> JoyAxes = new Dictionary<string, int>();

            public volatile bool DevKb;
            public volatile bool DevPad;
            public volatile bool DevJoy;
            public volatile bool Active;
            public string LastSession;
            public long LastSeq = -1;
            public long LastPacketMs;
            public volatile string PeerIp;

            public ClientState(string name)
            {
                Name = name;
            }

            public bool HasLiveState()
            {
                return DevKb || DevPad || DevJoy || HeldKeys.Count > 0 || PadBtns.Count > 0 || JoyBtns.Count > 0;
            }

            public void RefreshActive()
            {
                Active = HasLiveState();
            }
        }

        private readonly IBridgeInjector _injector;
        private readonly string _token;
        private readonly long _timeoutMs;
        private readonly string _hostname;
        private readonly JavaScriptSerializer _json = new JavaScriptSerializer();
        private readonly Dictionary<string, ClientState> _clients;
        private readonly ClientState _fuc;
        private readonly ClientState _fgs;

        private long _lastPacketMs;
        private bool _lastAckUipi;

        public long PacketsOk { get; private set; }
        public long PacketsRejected { get; private set; }
        public long WatchdogTrips { get; private set; }
        public bool DevKb { get { return _fuc.DevKb; } }
        public bool DevPad { get { return _fuc.DevPad; } }
        public bool DevJoy { get { return _fuc.DevJoy; } }
        public bool FgsDevJoy { get { return _fgs.DevJoy; } }
        public string LastPeerIp { get; private set; }
        public long LastPacketMs { get { return _lastPacketMs; } }

        public bool ClientActive(string client)
        {
            ClientState cs;
            if (!string.IsNullOrEmpty(client) && _clients.TryGetValue(client, out cs))
                return cs.Active;
            return false;
        }

        public string ClientPeerIp(string client)
        {
            ClientState cs;
            if (!string.IsNullOrEmpty(client) && _clients.TryGetValue(client, out cs))
                return cs.PeerIp;
            return null;
        }

        public bool IsActiveSession
        {
            get { return _fuc.Active || _fgs.Active; }
        }

        public BridgeEngine(IBridgeInjector injector, string token, int timeoutMs, string hostname)
        {
            _injector = injector;
            _token = token ?? "";
            _timeoutMs = Math.Max(100, timeoutMs);
            _hostname = string.IsNullOrEmpty(hostname) ? Environment.MachineName : hostname;
            _fuc = new ClientState(ClientFuc);
            _fgs = new ClientState(ClientFgs);
            _clients = new Dictionary<string, ClientState>(StringComparer.Ordinal);
            _clients[ClientFuc] = _fuc;
            _clients[ClientFgs] = _fgs;
        }

        private static bool TryGetInt(object obj, out int value)
        {
            value = 0;
            if (obj is int) { value = (int)obj; return true; }
            if (obj is long)
            {
                long l = (long)obj;
                if (l < int.MinValue || l > int.MaxValue) return false;
                value = (int)l;
                return true;
            }
            return false;
        }

        private static bool TryGetLong(object obj, out long value)
        {
            value = 0;
            if (obj is int) { value = (int)obj; return true; }
            if (obj is long) { value = (long)obj; return true; }
            return false;
        }

        private static bool TryGetBool(Dictionary<string, object> dict, string key, bool fallback, out bool value)
        {
            object raw;
            if (!dict.TryGetValue(key, out raw))
            {
                value = fallback;
                return true;
            }
            if (raw is bool)
            {
                value = (bool)raw;
                return true;
            }
            value = fallback;
            return false;
        }

        private Dictionary<string, object> ParseJsonObject(byte[] data)
        {
            if (data == null || data.Length == 0 || data.Length > MaxPacketBytes)
                return null;
            for (int i = 0; i < data.Length; i++)
            {
                if (data[i] >= 128) return null;
            }
            try
            {
                string text = Encoding.ASCII.GetString(data);
                return _json.DeserializeObject(text) as Dictionary<string, object>;
            }
            catch
            {
                return null;
            }
        }

        public bool TryHandlePingOrDiscover(byte[] data, int listenPort, out byte[] reply)
        {
            reply = null;
            var msg = ParseJsonObject(data);
            if (msg == null) return false;

            object vObj;
            int ver;
            if (!msg.TryGetValue("v", out vObj) || !TryGetInt(vObj, out ver) || (ver != 1 && ver != 2))
                return false;

            string nonce = null;
            bool isDiscover = false;
            object pingObj;
            object discObj;
            if (msg.TryGetValue("ping", out pingObj) && pingObj is string)
                nonce = (string)pingObj;
            else if (msg.TryGetValue("discover", out discObj) && discObj is string)
            {
                nonce = (string)discObj;
                isDiscover = true;
            }
            if (nonce == null) return false;

            string pktToken = "";
            object tokObj;
            if (msg.TryGetValue("token", out tokObj) && tokObj != null)
                pktToken = tokObj.ToString();

            if (!string.IsNullOrEmpty(_token) && pktToken != _token)
            {
                if (!isDiscover)
                {
                    PacketsRejected++;
                    return true;
                }
            }

            BridgeCapabilities caps = _injector.GetCapabilities();
            var capsDict = BuildCapsDict(caps);

            var clientsDict = new Dictionary<string, object>();
            clientsDict[ClientFuc] = new Dictionary<string, object> {
                { "active", _fuc.Active },
                { "ip", _fuc.PeerIp ?? "" }
            };
            clientsDict[ClientFgs] = new Dictionary<string, object> {
                { "active", _fgs.Active },
                { "ip", _fgs.PeerIp ?? "" }
            };

            var resp = new Dictionary<string, object>();
            resp["v"] = ver;
            resp["pong"] = nonce;
            resp["host"] = _hostname;
            resp["port"] = listenPort;
            resp["ver"] = "3.0";
            resp["proto"] = "2.1";
            resp["caps"] = capsDict;
            resp["clients"] = clientsDict;
            resp["elevated"] = caps.Elevated;
            resp["uipi_blocked"] = _injector.UipiBlocked;
            resp["auth_required"] = !string.IsNullOrEmpty(_token);

            reply = Encoding.ASCII.GetBytes(_json.Serialize(resp));
            return true;
        }

        private static Dictionary<string, object> BuildCapsDict(BridgeCapabilities caps)
        {
            var capsDict = new Dictionary<string, object>();
            capsDict["kb"] = caps.Kb;
            capsDict["pad"] = caps.Pad;
            capsDict["joy"] = caps.Joy;
            capsDict["joy_axes"] = caps.JoyAxes;
            capsDict["joy_btns"] = caps.JoyBtns;
            capsDict["fuc_joy_slot"] = caps.FucJoySlot;
            capsDict["fuc_joy_ok"] = caps.Joy;
            capsDict["fgs_joy_slot"] = caps.FgsJoySlot;
            capsDict["fgs_joy"] = caps.FgsJoy;
            capsDict["fgs_joy_ok"] = caps.FgsJoy;
            capsDict["fgs_joy_axes"] = caps.FgsJoyAxes;
            capsDict["dual_vjoy_slots"] = caps.DualVJoyMode;
            capsDict["fgs_joy_shared"] = (!caps.DualVJoyMode && caps.FgsJoy);
            capsDict["shared_slot_conflict"] = caps.SharedSlotConflict;
            return capsDict;
        }

        public DecodedFrame DecodeFrame(byte[] data)
        {
            var msg = ParseJsonObject(data);
            if (msg == null) return null;

            object vObj;
            int ver;
            if (!msg.TryGetValue("v", out vObj) || !TryGetInt(vObj, out ver) || (ver != 1 && ver != 2))
                return null;

            object seqObj;
            long seq;
            if (!msg.TryGetValue("seq", out seqObj) || !TryGetLong(seqObj, out seq) || seq < 0)
                return null;

            object sessObj;
            if (!msg.TryGetValue("session", out sessObj) || !(sessObj is string) || string.IsNullOrEmpty((string)sessObj))
                return null;

            bool disarm;
            if (!TryGetBool(msg, "disarm", false, out disarm))
                return null;

            string client = ClientFuc;
            object clientObj;
            if (msg.TryGetValue("client", out clientObj) && clientObj != null)
            {
                string rawClient = clientObj as string;
                if (rawClient == null) return null;
                if (rawClient.Length > 0)
                {
                    if (rawClient != ClientFuc && rawClient != ClientFgs)
                        return null;
                    client = rawClient;
                }
            }

            var frame = new DecodedFrame();
            frame.Version = ver;
            frame.Client = (ver == 1) ? ClientFuc : client;
            frame.Seq = seq;
            frame.Session = (string)sessObj;
            frame.Disarm = disarm;

            object tokObj;
            frame.Token = (msg.TryGetValue("token", out tokObj) && tokObj != null) ? tokObj.ToString() : "";

            object keysObj;
            if (msg.TryGetValue("keys", out keysObj) && keysObj != null)
            {
                var arr = keysObj as object[];
                if (arr == null) return null;
                foreach (object item in arr)
                {
                    int code;
                    if (!TryGetInt(item, out code) || code < 0 || code > 767) return null;
                    frame.Keys.Add(code);
                }
            }

            if (ver == 1)
            {
                object axesObj;
                if (msg.TryGetValue("axes", out axesObj) && axesObj != null)
                {
                    var dict = axesObj as Dictionary<string, object>;
                    if (dict == null) return null;
                    foreach (var kv in dict)
                    {
                        int val;
                        if (!TryGetInt(kv.Value, out val) || val < -32768 || val > 32767) return null;
                        if (KeyMap.PadAxisNames.Contains(kv.Key)) frame.PadAxes[kv.Key] = val;
                        else if (KeyMap.JoyAxisNames.Contains(kv.Key)) frame.JoyAxes[kv.Key] = val;
                    }
                }
                frame.DevKb = !disarm;
                frame.DevPad = !disarm && frame.PadAxes.Count > 0;
                frame.DevJoy = !disarm && frame.JoyAxes.Count > 0;
                return frame;
            }

            // Protocol v2
            object devsObj;
            if (msg.TryGetValue("devices", out devsObj) && devsObj != null)
            {
                var d = devsObj as Dictionary<string, object>;
                if (d == null) return null;
                bool kb, pad, joy;
                if (!TryGetBool(d, "kb", true, out kb)) return null;
                if (!TryGetBool(d, "pad", false, out pad)) return null;
                if (!TryGetBool(d, "joy", false, out joy)) return null;
                frame.DevKb = kb;
                frame.DevPad = pad;
                frame.DevJoy = joy;
            }
            else
            {
                frame.DevKb = !disarm;
                frame.DevPad = false;
                frame.DevJoy = false;
            }

            object pbtnsObj;
            if (msg.TryGetValue("pad_btns", out pbtnsObj) && pbtnsObj != null)
            {
                var arr = pbtnsObj as object[];
                if (arr == null) return null;
                foreach (object item in arr)
                {
                    string s = item as string;
                    if (s == null || !KeyMap.PadBtnNames.Contains(s)) return null;
                    frame.PadBtns.Add(s);
                }
            }

            object paxesObj;
            if (msg.TryGetValue("pad_axes", out paxesObj) && paxesObj != null)
            {
                var dict = paxesObj as Dictionary<string, object>;
                if (dict == null) return null;
                foreach (var kv in dict)
                {
                    int val;
                    if (!KeyMap.PadAxisNames.Contains(kv.Key) || !TryGetInt(kv.Value, out val) || val < -32768 || val > 32767)
                        return null;
                    frame.PadAxes[kv.Key] = val;
                }
            }

            object jbtnsObj;
            if (msg.TryGetValue("joy_btns", out jbtnsObj) && jbtnsObj != null)
            {
                var arr = jbtnsObj as object[];
                if (arr == null) return null;
                foreach (object item in arr)
                {
                    int b;
                    if (!TryGetInt(item, out b) || b < 1 || b > 32) return null;
                    frame.JoyBtns.Add(b);
                }
            }

            object jaxesObj;
            if (msg.TryGetValue("joy_axes", out jaxesObj) && jaxesObj != null)
            {
                var dict = jaxesObj as Dictionary<string, object>;
                if (dict == null) return null;
                foreach (var kv in dict)
                {
                    int val;
                    if (!KeyMap.JoyAxisNames.Contains(kv.Key) || !TryGetInt(kv.Value, out val) || val < -32768 || val > 32767)
                        return null;
                    frame.JoyAxes[kv.Key] = val;
                }
            }

            return frame;
        }

        private void ApplyClientDevices(ClientState cs, bool kb, bool pad, bool joy)
        {
            if (cs.Name == ClientFgs)
            {
                // FGS owns only its dedicated virtual joy slot; never alter KB or Pad.
                kb = false;
                pad = false;
            }
            if (kb == cs.DevKb && pad == cs.DevPad && joy == cs.DevJoy)
                return;
            cs.DevKb = kb;
            cs.DevPad = pad;
            cs.DevJoy = joy;
            _injector.SetClientDevices(cs.Name, kb, pad, joy);
            cs.RefreshActive();
        }

        private static bool SetsEqual<T>(HashSet<T> a, HashSet<T> b)
        {
            if (a.Count != b.Count) return false;
            return a.SetEquals(b);
        }

        private static bool DictsEqual(Dictionary<string, int> a, Dictionary<string, int> b)
        {
            if (a.Count != b.Count) return false;
            foreach (var kv in a)
            {
                int v;
                if (!b.TryGetValue(kv.Key, out v) || v != kv.Value) return false;
            }
            return true;
        }

        public bool ReleaseClient(string client, string reason)
        {
            ClientState cs;
            if (string.IsNullOrEmpty(client) || !_clients.TryGetValue(client, out cs))
                return false;

            bool hadState = cs.HasLiveState() || cs.PadAxes.Count > 0 || cs.JoyAxes.Count > 0;
            if (cs.Name == ClientFuc)
            {
                foreach (int code in KeyMap.OrderForRelease(cs.HeldKeys))
                    _injector.SetKey(code, false);
                cs.HeldKeys.Clear();

                if (cs.PadBtns.Count > 0 || cs.PadAxes.Count > 0)
                {
                    cs.PadBtns.Clear();
                    cs.PadAxes.Clear();
                    _injector.SetPadState(cs.PadBtns, cs.PadAxes);
                }
            }

            if (cs.JoyBtns.Count > 0 || cs.JoyAxes.Count > 0)
            {
                cs.JoyBtns.Clear();
                cs.JoyAxes.Clear();
                _injector.SetClientJoyState(cs.Name, cs.JoyBtns, cs.JoyAxes);
            }
            ApplyClientDevices(cs, false, false, false);
            cs.RefreshActive();
            return hadState;
        }

        public bool ReleaseAll(string reason)
        {
            bool a = ReleaseClient(ClientFuc, reason);
            bool b = ReleaseClient(ClientFgs, reason);
            return a || b;
        }

        private byte[] BuildAck()
        {
            BridgeCapabilities caps = _injector.GetCapabilities();
            var ack = new Dictionary<string, object>();
            ack["v"] = 2;
            ack["kind"] = "ack";
            ack["uipi_blocked"] = _injector.UipiBlocked;
            ack["caps"] = BuildCapsDict(caps);
            return Encoding.ASCII.GetBytes(_json.Serialize(ack));
        }

        public bool ApplyPacket(byte[] data, long nowMs, string peerIp, out byte[] ackReply)
        {
            ackReply = null;
            DecodedFrame frame = DecodeFrame(data);
            if (frame == null)
            {
                PacketsRejected++;
                return false;
            }
            if (!string.IsNullOrEmpty(_token) && frame.Token != _token)
            {
                PacketsRejected++;
                return false;
            }

            ClientState cs = _clients[frame.Client];
            if (frame.Session == cs.LastSession && frame.Seq <= cs.LastSeq)
                return false;
            if (frame.Session != cs.LastSession)
            {
                ReleaseClient(cs.Name, "session_change");
                cs.LastSession = frame.Session;
            }

            cs.LastSeq = frame.Seq;
            cs.LastPacketMs = nowMs;
            _lastPacketMs = nowMs;
            if (!string.IsNullOrEmpty(peerIp))
            {
                cs.PeerIp = peerIp;
                LastPeerIp = peerIp;
            }
            PacketsOk++;

            if (frame.Disarm)
            {
                ReleaseClient(cs.Name, "disarm");
                return true;
            }

            ApplyClientDevices(cs, frame.DevKb, frame.DevPad, frame.DevJoy);

            if (cs.Name == ClientFuc)
            {
                var wantedKeys = frame.DevKb ? frame.Keys : new HashSet<int>();
                var toRelease = new List<int>();
                foreach (int code in cs.HeldKeys)
                {
                    if (!wantedKeys.Contains(code)) toRelease.Add(code);
                }
                foreach (int code in KeyMap.OrderForRelease(toRelease))
                {
                    _injector.SetKey(code, false);
                    cs.HeldKeys.Remove(code);
                }

                var toPress = new List<int>();
                foreach (int code in wantedKeys)
                {
                    if (!cs.HeldKeys.Contains(code)) toPress.Add(code);
                }
                foreach (int code in KeyMap.OrderForPress(toPress))
                {
                    if (_injector.SetKey(code, true))
                        cs.HeldKeys.Add(code);
                }

                var wantedPadBtns = frame.DevPad ? frame.PadBtns : new HashSet<string>();
                var wantedPadAxes = frame.DevPad ? frame.PadAxes : new Dictionary<string, int>();
                if (!SetsEqual(wantedPadBtns, cs.PadBtns) || !DictsEqual(wantedPadAxes, cs.PadAxes))
                {
                    cs.PadBtns = new HashSet<string>(wantedPadBtns);
                    cs.PadAxes = new Dictionary<string, int>(wantedPadAxes);
                    _injector.SetPadState(cs.PadBtns, cs.PadAxes);
                }
            }

            var wantedJoyBtns = frame.DevJoy ? frame.JoyBtns : new HashSet<int>();
            var wantedJoyAxes = frame.DevJoy ? frame.JoyAxes : new Dictionary<string, int>();
            if (!SetsEqual(wantedJoyBtns, cs.JoyBtns) || !DictsEqual(wantedJoyAxes, cs.JoyAxes))
            {
                cs.JoyBtns = new HashSet<int>(wantedJoyBtns);
                cs.JoyAxes = new Dictionary<string, int>(wantedJoyAxes);
                _injector.SetClientJoyState(cs.Name, cs.JoyBtns, cs.JoyAxes);
            }

            cs.RefreshActive();

            bool curUipi = _injector.UipiBlocked;
            if (curUipi != _lastAckUipi)
            {
                _lastAckUipi = curUipi;
                ackReply = BuildAck();
            }
            return true;
        }

        public bool CheckWatchdog(long nowMs)
        {
            bool tripped = false;
            foreach (var kv in _clients)
            {
                ClientState cs = kv.Value;
                if (!cs.HasLiveState() && cs.PadAxes.Count == 0 && cs.JoyAxes.Count == 0)
                    continue;
                if (cs.LastPacketMs > 0 && (nowMs - cs.LastPacketMs) >= _timeoutMs)
                {
                    ReleaseClient(cs.Name, "watchdog");
                    WatchdogTrips++;
                    tripped = true;
                }
            }
            return tripped;
        }
    }
}
