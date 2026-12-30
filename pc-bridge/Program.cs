using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace FucPcBridge
{
    internal sealed class FakeInjector : IBridgeInjector
    {
        public bool FailSendInput;
        public List<string> Events = new List<string>();
        public bool PadPlugged { get; private set; }
        public bool JoyAcquired { get; private set; }
        public bool FgsJoyAcquired { get; private set; }
        public bool SharedSlotConflict { get { return false; } }
        public bool UipiBlocked { get; private set; }
        public int UipiCount { get; private set; }
        public HashSet<string> LastPadBtns = new HashSet<string>();
        public Dictionary<string, int> LastPadAxes = new Dictionary<string, int>();
        public HashSet<int> LastJoyBtns = new HashSet<int>();
        public Dictionary<string, int> LastJoyAxes = new Dictionary<string, int>();
        public HashSet<int> LastFgsJoyBtns = new HashSet<int>();
        public Dictionary<string, int> LastFgsJoyAxes = new Dictionary<string, int>();

        public BridgeCapabilities GetCapabilities()
        {
            return new BridgeCapabilities {
                Kb = true, Pad = true, Joy = true, JoyAxes = 8, JoyBtns = 32,
                FucJoySlot = 1, FgsJoySlot = 2, FgsJoy = true, FgsJoyAxes = 8, FgsJoyBtns = 32,
                Elevated = false, PadStatus = "Fake", JoyStatus = "Fake", FgsJoyStatus = "Fake"
            };
        }

        public void SetDevices(bool kb, bool pad, bool joy)
        {
            SetClientDevices(BridgeEngine.ClientFuc, kb, pad, joy);
        }

        public void SetClientDevices(string client, bool kb, bool pad, bool joy)
        {
            if (client == BridgeEngine.ClientFgs)
            {
                FgsJoyAcquired = joy;
                Events.Add(string.Format("dev:fgs:{0}", joy ? 1 : 0));
                return;
            }
            PadPlugged = pad;
            JoyAcquired = joy;
            Events.Add(string.Format("dev:{0},{1},{2}", kb ? 1 : 0, pad ? 1 : 0, joy ? 1 : 0));
        }

        public bool SetKey(int evdevCode, bool down)
        {
            if (FailSendInput)
            {
                UipiBlocked = true;
                UipiCount++;
                return false;
            }
            Events.Add((down ? "down:" : "up:") + evdevCode);
            return true;
        }

        public void SetPadState(HashSet<string> btns, Dictionary<string, int> axes)
        {
            LastPadBtns = new HashSet<string>(btns);
            LastPadAxes = new Dictionary<string, int>(axes);
            Events.Add("pad:" + btns.Count + ":" + axes.Count);
        }

        public void SetJoyState(HashSet<int> btns, Dictionary<string, int> axes)
        {
            SetClientJoyState(BridgeEngine.ClientFuc, btns, axes);
        }

        public void SetClientJoyState(string client, HashSet<int> btns, Dictionary<string, int> axes)
        {
            if (client == BridgeEngine.ClientFgs)
            {
                LastFgsJoyBtns = new HashSet<int>(btns);
                LastFgsJoyAxes = new Dictionary<string, int>(axes);
                Events.Add("fgs_joy:" + btns.Count + ":" + axes.Count);
                return;
            }
            LastJoyBtns = new HashSet<int>(btns);
            LastJoyAxes = new Dictionary<string, int>(axes);
            Events.Add("joy:" + btns.Count + ":" + axes.Count);
        }

        public void ReleaseAll() { PadPlugged = false; JoyAcquired = false; FgsJoyAcquired = false; }
        public void Dispose() { }
    }

    internal sealed class SingleInstanceGuard : IDisposable
    {
        private const string BaseMutexName = @"Local\FrameUniversalCockpit_PCBridge_GUI_v1";
        private const string BaseEventName = @"Local\FrameUniversalCockpit_PCBridge_ShowEvt_v1";

        private Mutex _mutex;
        private EventWaitHandle _showEvent;
        private bool _owned;
        private readonly string _eventName;

        public bool Owned { get { return _owned; } }
        public EventWaitHandle ShowEvent { get { return _showEvent; } }

        private SingleInstanceGuard(Mutex mutex, EventWaitHandle showEvent, bool owned, string eventName)
        {
            _mutex = mutex;
            _showEvent = showEvent;
            _owned = owned;
            _eventName = eventName;
        }

        private static string SanitizeTag(string tag)
        {
            if (string.IsNullOrEmpty(tag)) return "";
            var sb = new StringBuilder();
            for (int i = 0; i < tag.Length && sb.Length < 48; i++)
            {
                char c = tag[i];
                if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                    (c >= '0' && c <= '9') || c == '-' || c == '_')
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        public static SingleInstanceGuard TryAcquire(string instanceTag, int waitMs)
        {
            string clean = SanitizeTag(instanceTag);
            string suffix = string.IsNullOrEmpty(clean) ? "" : ("_" + clean);
            string mutexName = BaseMutexName + suffix;
            string eventName = BaseEventName + suffix;

            var authSid = new SecurityIdentifier(WellKnownSidType.AuthenticatedUserSid, null);
            Mutex mutex = null;
            bool owned = false;
            try
            {
                var mSec = new MutexSecurity();
                mSec.AddAccessRule(new MutexAccessRule(authSid, MutexRights.FullControl, AccessControlType.Allow));
                bool createdNew;
                mutex = new Mutex(false, mutexName, out createdNew, mSec);
                try
                {
                    owned = mutex.WaitOne(Math.Max(0, waitMs), false);
                }
                catch (AbandonedMutexException)
                {
                    owned = true;
                }
            }
            catch (UnauthorizedAccessException)
            {
                if (mutex != null)
                {
                    try { mutex.Close(); } catch { }
                    mutex = null;
                }
                return new SingleInstanceGuard(null, null, false, eventName);
            }

            if (!owned)
            {
                return new SingleInstanceGuard(mutex, null, false, eventName);
            }

            EventWaitHandle evt = null;
            try
            {
                var eSec = new EventWaitHandleSecurity();
                eSec.AddAccessRule(new EventWaitHandleAccessRule(
                    authSid,
                    EventWaitHandleRights.Modify | EventWaitHandleRights.Synchronize,
                    AccessControlType.Allow));
                bool evtCreated;
                evt = new EventWaitHandle(false, EventResetMode.AutoReset, eventName, out evtCreated, eSec);
            }
            catch (UnauthorizedAccessException)
            {
                try { evt = EventWaitHandle.OpenExisting(eventName, EventWaitHandleRights.Modify | EventWaitHandleRights.Synchronize); }
                catch { evt = null; }
            }
            return new SingleInstanceGuard(mutex, evt, true, eventName);
        }

        public bool SignalExistingInstance()
        {
            try
            {
                // Open with least privilege so a non-elevated second launch can wake an elevated instance across UIPI.
                using (EventWaitHandle evt = EventWaitHandle.OpenExisting(_eventName, EventWaitHandleRights.Modify))
                {
                    return evt.Set();
                }
            }
            catch
            {
                return false;
            }
        }

        public void Dispose()
        {
            if (_owned && _mutex != null)
            {
                try { _mutex.ReleaseMutex(); } catch { }
            }
            if (_showEvent != null)
            {
                try { _showEvent.Close(); } catch { }
                _showEvent = null;
            }
            if (_mutex != null)
            {
                try { _mutex.Close(); } catch { }
                _mutex = null;
            }
            _owned = false;
        }
    }

    internal static class Program
    {
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AttachConsole(int dwProcessId);

        private static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("SELF-TEST FAILED: " + msg);
        }

        private static List<VJoySlotInfo> MakeEmpty16Slots()
        {
            var list = new List<VJoySlotInfo>();
            for (uint i = 1; i <= 16; i++)
            {
                list.Add(new VJoySlotInfo { Id = i, Status = VJoySlotInfo.VJD_STAT_MISS });
            }
            return list;
        }

        private static int RunSelfTest()
        {
            // 1. Struct ABI sizes
            int inpSize = KeyboardInjector.InputStructSize();
            Assert(inpSize == (IntPtr.Size == 8 ? 40 : 28), "Unexpected Win32 INPUT size: " + inpSize);
            int vjoySize = VJoyDynamicClient.StructSize();
            Assert(vjoySize == 108, "Unexpected JOYSTICK_POSITION_V2 size: " + vjoySize);

            // 2. Scancode table completeness (117 entries incl. F13..F24 and modifiers)
            Assert(KeyMap.EvdevToWin.Count == 117, "Expected 117 scancode mappings, got " + KeyMap.EvdevToWin.Count);
            Assert(KeyMap.EvdevToWin[29].ScanCode == 0x1D && !KeyMap.EvdevToWin[29].Extended, "Left Ctrl mismatch");
            Assert(KeyMap.EvdevToWin[97].ScanCode == 0x1D && KeyMap.EvdevToWin[97].Extended, "Right Ctrl mismatch");
            Assert(KeyMap.EvdevToWin[194].ScanCode == 0x6F, "F24 mismatch");

            // 3. Modifier press/release ordering
            List<int> pOrd = KeyMap.OrderForPress(new int[] { 38, 29, 42 });
            Assert(pOrd[0] == 29 && pOrd[1] == 42 && pOrd[2] == 38, "Press order wrong");
            List<int> rOrd = KeyMap.OrderForRelease(new int[] { 29, 38, 42 });
            Assert(rOrd[0] == 38 && rOrd[1] == 29 && rOrd[2] == 42, "Release order wrong");

            // 4. Protocol v2 + devices plug/unplug + watchdog + discovery + UIPI ACK
            var fake = new FakeInjector();
            var eng = new BridgeEngine(fake, "sec", 500, "TEST-PC");

            byte[] discReply;
            Assert(eng.TryHandlePingOrDiscover(Encoding.ASCII.GetBytes("{\"v\":2,\"discover\":\"abcd1234\"}"), 39721, out discReply), "Discover failed");
            string discJson = Encoding.ASCII.GetString(discReply);
            Assert(discJson.Contains("\"pong\":\"abcd1234\"") && discJson.Contains("\"joy_axes\":8") && discJson.Contains("\"auth_required\":true"), "Bad discover reply: " + discJson);

            byte[] ack;
            string pkt1 = "{\"v\":2,\"seq\":1,\"session\":\"s1\",\"token\":\"sec\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":true,\"joy\":true},\"keys\":[38,29],\"pad_btns\":[\"A\",\"RT\"],\"pad_axes\":{\"LX\":16384,\"RT\":100},\"joy_btns\":[1,32],\"joy_axes\":{\"Joy Z\":32767}}";
            Assert(eng.ApplyPacket(Encoding.ASCII.GetBytes(pkt1), 1000, "192.0.2.20", out ack), "pkt1 rejected");
            Assert(fake.PadPlugged && fake.JoyAcquired, "Devices not plugged");
            Assert(fake.Events[1] == "down:29" && fake.Events[2] == "down:38", "Modifier not pressed first");

            ViGEmDirectClient.XUSB_REPORT xrep = ViGEmDirectClient.BuildReport(fake.LastPadBtns, fake.LastPadAxes);
            Assert((xrep.wButtons & 0x1000) != 0 && xrep.bRightTrigger == 255 && xrep.sThumbLX == 16384, "XUSB report mismatch");

            using (var vj = new VJoyDynamicClient(true, 2))
            {
                VJoyDynamicClient.JOYSTICK_POSITION_V2 jst = vj.BuildState(fake.LastJoyBtns, fake.LastJoyAxes);
                Assert(jst.bDevice == 2, "vJoy bDevice slot #2 mismatch: " + jst.bDevice);
                Assert(jst.lButtons == (1u | (1u << 31)), "vJoy bitmask mismatch: " + jst.lButtons);
                Assert(jst.wAxisZ == 32768, "vJoy Z max mismatch: " + jst.wAxisZ);
            }

            Assert(!eng.CheckWatchdog(1400), "Watchdog tripped early");
            Assert(eng.CheckWatchdog(1500), "Watchdog did not trip at 500ms");
            Assert(!fake.PadPlugged && !fake.JoyAcquired, "Watchdog left devices plugged");

            fake.FailSendInput = true;
            string pkt2 = "{\"v\":2,\"seq\":2,\"session\":\"s1\",\"token\":\"sec\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":false,\"joy\":false},\"keys\":[30]}";
            Assert(eng.ApplyPacket(Encoding.ASCII.GetBytes(pkt2), 2000, "192.0.2.20", out ack), "pkt2 rejected");
            Assert(fake.UipiBlocked && ack != null && Encoding.ASCII.GetString(ack).Contains("\"uipi_blocked\":true"), "UIPI ACK missing");

            // 4b. Multi-client isolation (client="fuc" + client="fgs" simultaneous, independent disarm + watchdog)
            var fake2 = new FakeInjector();
            var eng2 = new BridgeEngine(fake2, "", 500, "TEST-PC");
            // Omitting "client" defaults to "fuc"
            string fucPkt = "{\"v\":2,\"seq\":1,\"session\":\"fuc-1\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":true,\"joy\":true},\"keys\":[29,38],\"pad_btns\":[\"A\"],\"pad_axes\":{\"LX\":10000},\"joy_btns\":[1],\"joy_axes\":{\"Joy X\":12000}}";
            Assert(eng2.ApplyPacket(Encoding.ASCII.GetBytes(fucPkt), 1000, "192.0.2.20", out ack), "fucPkt rejected");
            string fgsPkt = "{\"v\":2,\"client\":\"fgs\",\"seq\":1,\"session\":\"fgs-1\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":-20000,\"Joy Rz\":32767}}";
            Assert(eng2.ApplyPacket(Encoding.ASCII.GetBytes(fgsPkt), 1100, "192.0.2.20", out ack), "fgsPkt rejected");
            Assert(eng2.ClientActive("fuc") && eng2.ClientActive("fgs"), "Both clients should be active");
            Assert(fake2.PadPlugged && fake2.JoyAcquired && fake2.FgsJoyAcquired, "All 3 devices should be active simultaneously");
            Assert(fake2.LastJoyAxes["Joy X"] == 12000 && fake2.LastFgsJoyAxes["Joy X"] == -20000 && fake2.LastFgsJoyAxes["Joy Rz"] == 32767, "FUC and FGS joy states collided");
            // Disarm FGS -> FUC stays completely intact
            string fgsDisarm = "{\"v\":2,\"client\":\"fgs\",\"seq\":2,\"session\":\"fgs-1\",\"disarm\":true}";
            Assert(eng2.ApplyPacket(Encoding.ASCII.GetBytes(fgsDisarm), 1200, "192.0.2.20", out ack), "fgsDisarm rejected");
            Assert(!eng2.ClientActive("fgs") && !fake2.FgsJoyAcquired, "FGS should be disarmed");
            Assert(eng2.ClientActive("fuc") && fake2.PadPlugged && fake2.JoyAcquired && fake2.LastJoyAxes["Joy X"] == 12000, "FGS disarm corrupted FUC state");
            // Re-arm FGS at t=1300; refresh FUC at t=1400; at t=1800 FGS times out (1800-1300=500) while FUC is fresh (1800-1400=400)
            string fgsRearm = "{\"v\":2,\"client\":\"fgs\",\"seq\":3,\"session\":\"fgs-1\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy Z\":16000}}";
            string fucKeep = "{\"v\":2,\"client\":\"fuc\",\"seq\":2,\"session\":\"fuc-1\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":true,\"joy\":true},\"keys\":[29,38],\"pad_btns\":[\"A\"],\"pad_axes\":{\"LX\":10000},\"joy_btns\":[1],\"joy_axes\":{\"Joy X\":12000}}";
            Assert(eng2.ApplyPacket(Encoding.ASCII.GetBytes(fgsRearm), 1300, "192.0.2.20", out ack), "fgsRearm rejected");
            Assert(eng2.ApplyPacket(Encoding.ASCII.GetBytes(fucKeep), 1400, "192.0.2.20", out ack), "fucKeep rejected");
            Assert(eng2.CheckWatchdog(1800), "Expected FGS watchdog trip at 1800ms");
            Assert(!eng2.ClientActive("fgs") && !fake2.FgsJoyAcquired, "FGS watchdog did not release FGS");
            Assert(eng2.ClientActive("fuc") && fake2.PadPlugged && fake2.JoyAcquired, "FGS watchdog dropped live FUC client");
            // Reject invalid client value
            string badClient = "{\"v\":2,\"client\":\"evil\",\"seq\":1,\"session\":\"x\",\"disarm\":false}";
            Assert(!eng2.ApplyPacket(Encoding.ASCII.GetBytes(badClient), 1850, "192.0.2.20", out ack), "Invalid client was accepted");
            // Discover exposes both slots, client states, and v2.1 mode keys
            byte[] disc2;
            Assert(eng2.TryHandlePingOrDiscover(Encoding.ASCII.GetBytes("{\"v\":2,\"discover\":\"dual1\"}"), 39721, out disc2), "Dual discover failed");
            string d2s = Encoding.ASCII.GetString(disc2);
            Assert(d2s.Contains("\"fuc_joy_slot\":1") && d2s.Contains("\"fgs_joy_slot\":2") && d2s.Contains("\"fgs_joy\":true") && d2s.Contains("\"clients\"") &&
                   d2s.Contains("\"dual_vjoy_slots\":") && d2s.Contains("\"fgs_joy_shared\":") && d2s.Contains("\"shared_slot_conflict\":"),
                   "Dual discover reply missing fields: " + d2s);

            // 5. Safe multi-slot vJoy selection logic (FUC + FGS)
            // Case 5a: pre-existing compatible free slot #1 -> reuse with zero edits; FGS chooses #2 (create_free) without touching #1
            List<VJoySlotInfo> s1 = MakeEmpty16Slots();
            s1[0] = new VJoySlotInfo { Id = 1, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 128, Has6Axes = true, HasAll8Axes = true };
            VJoySlotChoice c1 = VJoyDynamicClient.ChooseSlot(s1, true);
            Assert(c1.Action == "reuse" && c1.SlotId == 1, "Expected reuse #1, got " + c1.Action + " #" + c1.SlotId);
            VJoySlotChoice cf1 = VJoyDynamicClient.ChooseFgsSlot(s1, c1.SlotId);
            Assert(cf1.Action == "create_free" && cf1.SlotId == 2, "Expected FGS create_free #2, got " + cf1.Action + " #" + cf1.SlotId);

            // Case 5a2: slot #1 FUC + existing compatible 6ax/1btn slot #2 -> FGS reuses #2
            s1[1] = new VJoySlotInfo { Id = 2, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 6, ButtonCount = 1, Has6Axes = true, HasAll8Axes = false };
            VJoySlotChoice cf2 = VJoyDynamicClient.ChooseFgsSlot(s1, 1);
            Assert(cf2.Action == "reuse" && cf2.SlotId == 2, "Expected FGS reuse #2, got " + cf2.Action + " #" + cf2.SlotId);

            // Case 5b: pre-existing incompatible custom slot #1 (3ax/12btn) -> create free #2 without overwrite
            List<VJoySlotInfo> s2 = MakeEmpty16Slots();
            s2[0] = new VJoySlotInfo { Id = 1, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 3, ButtonCount = 12, HasAll8Axes = false };
            VJoySlotChoice c2 = VJoyDynamicClient.ChooseSlot(s2, true);
            Assert(c2.Action == "create_free" && c2.SlotId == 2, "Expected create_free #2, got " + c2.Action + " #" + c2.SlotId);

            // Case 5c: fresh vJoy install with default 8-button slot #1 -> reconfigure_fresh #1
            List<VJoySlotInfo> s3 = MakeEmpty16Slots();
            s3[0] = new VJoySlotInfo { Id = 1, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 8, HasAll8Axes = true };
            VJoySlotChoice c3 = VJoyDynamicClient.ChooseSlot(s3, false);
            Assert(c3.Action == "reconfigure_fresh" && c3.SlotId == 1, "Expected reconfigure_fresh #1, got " + c3.Action);

            // Case 5d: all 16 slots occupied & incompatible -> full_error (never overwrite)
            var s4 = new List<VJoySlotInfo>();
            for (uint i = 1; i <= 16; i++)
                s4.Add(new VJoySlotInfo { Id = i, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 2, ButtonCount = 4, HasAll8Axes = false });
            VJoySlotChoice c4 = VJoyDynamicClient.ChooseSlot(s4, true);
            Assert(c4.Action == "full_error" && c4.SlotId == 0, "Expected full_error, got " + c4.Action);

            // 6. SnapshotStore immutability, rollback plan summary, SHA-256 verification, JSONL progress IPC
            string tmpRoot = Path.Combine(Path.GetTempPath(), "fuc-selftest-" + Environment.TickCount);
            try
            {
                // Missing state defaults to 1-slot mode (dual_vjoy_slots=false, fgs_vjoy_slot_id=0)
                LauncherState defSt = SnapshotStore.LoadState(tmpRoot);
                Assert(!defSt.dual_vjoy_slots && defSt.vjoy_slot_id == 1 && defSt.fgs_vjoy_slot_id == 0, "Default LauncherState mismatch");

                // Legacy state without dual_vjoy_slots normalizes to 1-slot mode without forcing fgs_vjoy_slot_id=2
                Directory.CreateDirectory(tmpRoot);
                File.WriteAllText(SnapshotStore.StatePath(tmpRoot), "{\"vjoy_slot_id\":1,\"fgs_vjoy_slot_id\":2,\"port\":39721}\n", new UTF8Encoding(false));
                LauncherState legacySt = SnapshotStore.LoadState(tmpRoot);
                Assert(!legacySt.dual_vjoy_slots && legacySt.vjoy_slot_id == 1 && legacySt.fgs_vjoy_slot_id == 0, "Legacy LauncherState did not normalize to 1-slot");

                var orig = new RestoreSnapshot {
                    created_utc = "2026-12-19T09:00:00Z",
                    firewall_rule_existed_before = false,
                    vigem_existed_before = true,
                    vigem_service_was_running = true,
                    vjoy_existed_before = true,
                    vjoy_pnp_enabled_before = false,
                    autostart_existed_before = false
                };
                Assert(SnapshotStore.SaveSnapshotOnce(tmpRoot, orig), "Initial SaveSnapshotOnce returned false");

                // Attempt second SaveSnapshotOnce with mutated *_before -> MUST NOT overwrite
                var second = new RestoreSnapshot {
                    firewall_rule_existed_before = true,
                    vjoy_pnp_enabled_before = true
                };
                Assert(!SnapshotStore.SaveSnapshotOnce(tmpRoot, second), "Second SaveSnapshotOnce overwrote original!");

                // Additive update preserves *_before while merging FUC & FGS slot creation
                var add = new RestoreSnapshot {
                    vjoy_slot_id = 2,
                    vjoy_slot_created_by_fuc = true,
                    fgs_vjoy_slot_id = 3,
                    fgs_vjoy_slot_created_by_fuc = true,
                    vjoy_pnp_enabled_before = true
                };
                SnapshotStore.UpdateSnapshotAdditive(tmpRoot, add);
                RestoreSnapshot loaded = SnapshotStore.LoadSnapshot(tmpRoot);
                Assert(!loaded.vjoy_pnp_enabled_before && !loaded.firewall_rule_existed_before, "Original *_before fields corrupted!");
                Assert(loaded.vjoy_slot_created_by_fuc && loaded.vjoy_slot_id == 2, "Additive FUC fields not merged!");
                Assert(loaded.fgs_vjoy_slot_created_by_fuc && loaded.fgs_vjoy_slot_id == 3, "Additive FGS fields not merged!");
                Assert(SnapshotStore.GetBridgeOwnedExtraFgsSlotId(tmpRoot, 1) == 3, "GetBridgeOwnedExtraFgsSlotId should return 3");

                // Rollback summary checks
                List<string> sum1 = SnapshotStore.BuildRollbackSummary(loaded);
                string joined1 = string.Join(" | ", sum1.ToArray());
                Assert(joined1.Contains("Delete vJoy slot #2") && joined1.Contains("Delete vJoy slot #3") && joined1.Contains("Disable vJoy") && joined1.Contains("Keep pre-existing ViGEmBus"), "Rollback summary mismatch: " + joined1);

                // ClearFgsSlotCreatedFlag preserves *_before and FUC fields while clearing deleted FGS slot
                SnapshotStore.ClearFgsSlotCreatedFlag(tmpRoot);
                RestoreSnapshot cleared = SnapshotStore.LoadSnapshot(tmpRoot);
                Assert(!cleared.vjoy_pnp_enabled_before && !cleared.firewall_rule_existed_before && cleared.vigem_existed_before, "ClearFgsSlotCreatedFlag mutated *_before!");
                Assert(cleared.vjoy_slot_created_by_fuc && cleared.vjoy_slot_id == 2, "ClearFgsSlotCreatedFlag mutated FUC slot fields!");
                Assert(!cleared.fgs_vjoy_slot_created_by_fuc && !cleared.fgs_vjoy_slot_modified_by_fuc && cleared.fgs_vjoy_slot_id == 0, "ClearFgsSlotCreatedFlag did not clear FGS fields!");
                Assert(SnapshotStore.GetBridgeOwnedExtraFgsSlotId(tmpRoot, 1) == 0, "GetBridgeOwnedExtraFgsSlotId should return 0 after clear");
                string joinedCleared = string.Join(" | ", SnapshotStore.BuildRollbackSummary(cleared).ToArray());
                Assert(joinedCleared.Contains("Delete vJoy slot #2") && !joinedCleared.Contains("Delete vJoy slot #3"), "Rollback summary still mentions cleared FGS slot: " + joinedCleared);

                var freshSnap = new RestoreSnapshot {
                    vigem_existed_before = false,
                    vigem_installed_by_fuc = true,
                    vjoy_existed_before = false,
                    vjoy_installed_by_fuc = true,
                    firewall_rule_existed_before = false
                };
                string joined2 = string.Join(" | ", SnapshotStore.BuildRollbackSummary(freshSnap).ToArray());
                Assert(joined2.Contains("Uninstall vJoy") && joined2.Contains("Uninstall ViGEmBus"), "Fresh rollback summary mismatch: " + joined2);

                // SHA-256 verification positive & mutated negative test
                string sample = Path.Combine(tmpRoot, "sample.bin");
                byte[] sampleBytes = Encoding.ASCII.GetBytes("FUC-SHA256-CHECK-PAYLOAD");
                File.WriteAllBytes(sample, sampleBytes);
                string goodSha = SnapshotStore.ComputeFileSha256(sample);
                string shaErr;
                Assert(SnapshotStore.VerifyPinnedFile(sample, sampleBytes.Length, goodSha, out shaErr), "VerifyPinnedFile failed on valid file: " + shaErr);
                sampleBytes[0] = (byte)'X';
                File.WriteAllBytes(sample, sampleBytes);
                Assert(!SnapshotStore.VerifyPinnedFile(sample, sampleBytes.Length, goodSha, out shaErr), "VerifyPinnedFile failed to reject mutated file!");

                // JSONL progress IPC readback
                string progPath = Path.Combine(tmpRoot, "prog.jsonl");
                File.WriteAllText(progPath, "{\"step\":1,\"total\":6,\"phase\":\"snapshot\",\"level\":\"ok\",\"message\":\"saved\",\"done\":false,\"ok\":false}\n{\"step\":6,\"total\":6,\"phase\":\"complete\",\"level\":\"ok\",\"message\":\"ready\",\"done\":true,\"ok\":true}\n", new UTF8Encoding(false));
                List<ProgressEvent> pevs = AdminWorker.ReadProgressFile(progPath);
                Assert(pevs.Count == 2 && pevs[0].phase == "snapshot" && pevs[1].done && pevs[1].ok, "ProgressEvent IPC readback mismatch");

                // ArchiveAndClearSnapshot
                SnapshotStore.ArchiveAndClearSnapshot(tmpRoot);
                Assert(!SnapshotStore.HasSnapshot(tmpRoot), "Snapshot not cleared after ArchiveAndClearSnapshot");
            }
            finally
            {
                if (Directory.Exists(tmpRoot))
                {
                    try { Directory.Delete(tmpRoot, true); } catch { }
                }
            }

            // 7. Kernel driver detection guard: if ViGEmBus is live, ServiceExistsAndRunning MUST find it via GetDevices()
            using (var vc = new ViGEmDirectClient(false))
            {
                if (vc.Available)
                {
                    bool vEx, vRun;
                    string vTxt;
                    SystemProbe.ServiceExistsAndRunning("ViGEmBus", out vEx, out vRun, out vTxt);
                    Assert(vEx && vRun, "ServiceExistsAndRunning missed live ViGEmBus kernel driver: " + vTxt);
                }
            }

            // 8. DirectInput x64 struct sizes
            int diInstSize, diCapsSize, diHdrSize, diGuidPathSize;
            SystemProbe.DirectInputStructSizes(out diInstSize, out diCapsSize, out diHdrSize, out diGuidPathSize);
            Assert(diInstSize == 1100, "Unexpected DIDEVICEINSTANCEW size: " + diInstSize);
            Assert(diCapsSize == 44, "Unexpected DIDEVCAPS size: " + diCapsSize);
            Assert(diHdrSize == 16, "Unexpected DIPROPHEADER size: " + diHdrSize);
            Assert(diGuidPathSize == 552, "Unexpected DIPROPGUIDANDPATH size: " + diGuidPathSize);

            // 9. EvaluateDirectInputOrder deterministic matrix
            var slot1Only = new List<VJoySlotInfo> {
                new VJoySlotInfo { Id = 1, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 128, Has6Axes = true, HasAll8Axes = true }
            };
            var twoSlots = new List<VJoySlotInfo> {
                new VJoySlotInfo { Id = 1, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 128, Has6Axes = true, HasAll8Axes = true },
                new VJoySlotInfo { Id = 2, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 32, Has6Axes = true, HasAll8Axes = true }
            };
            // 9a: 1-slot DI[0] OK
            var di1Ok = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true }
                }, slot1Only, 1, false, true, 0);
            Assert(di1Ok.OrderOk && !di1Ok.HasWarning && di1Ok.FirstVJoySlotId == 1, "DI 9a failed: " + di1Ok.Detail);
            // 9b: Single-slot vJoy omitting &col01 OK
            var di1NoCol = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass#1", Axes = 8, Buttons = 128, IsVJoy = true }
                }, slot1Only, 1, false, true, 0);
            Assert(di1NoCol.OrderOk && di1NoCol.FirstVJoySlotId == 1, "DI 9b failed: " + di1NoCol.Detail);
            // 9c: Physical controller at DI[0] + vJoy Slot #1 at DI[1] OK
            var diPhys = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "Fanatec Wheel", HidPath = @"\\?\hid#vid_0eb7#1", Axes = 4, Buttons = 20, IsVJoy = false },
                    new DirectInputDeviceInfo { Index = 1, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true }
                }, slot1Only, 1, false, true, 0);
            Assert(diPhys.OrderOk && diPhys.FirstVJoyDiIndex == 1 && diPhys.Detail.Contains("Fanatec Wheel"), "DI 9c failed: " + diPhys.Detail);
            // 9d: Inverted DI[0]=Slot#2 / DI[1]=Slot#1 FAIL
            var diInv = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col02#1", Axes = 8, Buttons = 32, IsVJoy = true },
                    new DirectInputDeviceInfo { Index = 1, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true }
                }, twoSlots, 1, false, true, 2);
            Assert(!diInv.OrderOk && diInv.HasWarning && !diInv.FirstVJoyMatchesActive && diInv.FirstVJoySlotId == 2 && diInv.Detail.Contains("at DI[1]"), "DI 9d failed: " + diInv.Detail);
            // 9e: 2 slots in 1-slot mode with bridge-owned extra FAIL
            var diBridgeExtra = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true },
                    new DirectInputDeviceInfo { Index = 1, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col02#1", Axes = 8, Buttons = 32, IsVJoy = true }
                }, twoSlots, 1, false, true, 2);
            Assert(!diBridgeExtra.OrderOk && diBridgeExtra.HasWarning && diBridgeExtra.FirstVJoyMatchesActive, "DI 9e failed: " + diBridgeExtra.Detail);
            // 9f: 2 slots in 1-slot mode with user-owned extra OK (never delete user slot!)
            var diUserExtra = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true },
                    new DirectInputDeviceInfo { Index = 1, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col02#1", Axes = 8, Buttons = 32, IsVJoy = true }
                }, twoSlots, 1, false, true, 0);
            Assert(diUserExtra.OrderOk && !diUserExtra.HasWarning && diUserExtra.Detail.Contains("user-owned"), "DI 9f failed: " + diUserExtra.Detail);
            // 9g: Dual-slot mode DI[0]=Slot#1 OK
            var diDualOk = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col01#1", Axes = 8, Buttons = 128, IsVJoy = true },
                    new DirectInputDeviceInfo { Index = 1, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col02#1", Axes = 8, Buttons = 32, IsVJoy = true }
                }, twoSlots, 1, true, true, 2);
            Assert(diDualOk.OrderOk && !diDualOk.HasWarning, "DI 9g failed: " + diDualOk.Detail);
            // 9h: Hex &col0a parsing (10th slot)
            var tenSlots = new List<VJoySlotInfo>();
            for (uint i = 1; i <= 10; i++)
                tenSlots.Add(new VJoySlotInfo { Id = i, Status = VJoySlotInfo.VJD_STAT_FREE, AxisCount = 8, ButtonCount = 32, Has6Axes = true, HasAll8Axes = true });
            var diHex = SystemProbe.EvaluateDirectInputOrder(true,
                new List<DirectInputDeviceInfo> {
                    new DirectInputDeviceInfo { Index = 0, ProductName = "vJoy Device", HidPath = @"\\?\hid#hidclass&col0a#1", Axes = 8, Buttons = 32, IsVJoy = true }
                }, tenSlots, 10, false, true, 0);
            Assert(diHex.OrderOk && diHex.FirstVJoySlotId == 10, "DI 9h hex &col0a failed: " + diHex.Detail);
            // 9i: !diChecked fail-open OK
            var diUnavail = SystemProbe.EvaluateDirectInputOrder(false, new List<DirectInputDeviceInfo>(), slot1Only, 1, false, true, 0);
            Assert(diUnavail.OrderOk && !diUnavail.HasWarning, "DI 9i fail-open failed");
            // 9j: vJoy ready + diChecked + 0 vJoy devices FAIL
            var diZero = SystemProbe.EvaluateDirectInputOrder(true, new List<DirectInputDeviceInfo>(), slot1Only, 1, false, true, 0);
            Assert(!diZero.OrderOk && diZero.HasWarning, "DI 9j zero devices failed");

            // 10. Shared-slot arbiter (1-slot default) + Dual-slot mode + mode switching
            string tmpArb = Path.Combine(Path.GetTempPath(), "fuc-arb-selftest-" + Environment.TickCount);
            TextWriter origOut = Console.Out;
            var captured = new StringWriter();
            try
            {
                Console.SetOut(captured);
                using (var inj = new WindowsBridgeInjector(true, false, tmpArb))
                {
                    BridgeCapabilities c0 = inj.GetCapabilities();
                    Assert(!c0.DualVJoyMode && c0.FucJoySlot == 1 && c0.FgsJoySlot == 1 && c0.FgsJoy && !c0.SharedSlotConflict, "1-slot initial caps mismatch");

                    // 10a: Solo FUC -> Slot #1
                    inj.SetClientDevices(BridgeEngine.ClientFuc, true, false, true);
                    Assert(inj.JoyAcquired && !inj.FgsJoyAcquired && !inj.SharedSlotConflict, "Solo FUC failed");
                    inj.ReleaseAll();
                    Assert(!inj.JoyAcquired && !inj.FgsJoyAcquired && !inj.AnyJoyAcquired && !inj.SharedSlotConflict, "ReleaseAll failed after FUC");

                    // 10b: Solo FGS -> Slot #1
                    inj.SetClientDevices(BridgeEngine.ClientFgs, false, false, true);
                    Assert(inj.FgsJoyAcquired && !inj.JoyAcquired && !inj.SharedSlotConflict, "Solo FGS failed");
                    inj.ReleaseAll();

                    // 10c: FUC KB+Pad (joy=false) + FGS joy=true -> zero conflict
                    inj.SetClientDevices(BridgeEngine.ClientFuc, true, true, false);
                    inj.SetClientDevices(BridgeEngine.ClientFgs, false, false, true);
                    Assert(inj.PadPlugged && inj.FgsJoyAcquired && !inj.JoyAcquired && !inj.SharedSlotConflict, "FUC KB+Pad + solo FGS failed");
                    inj.ReleaseAll();

                    // 10d: Simultaneous FUC joy + FGS joy via BridgeEngine (covers Protocol.cs:685,728 handoff sequence!)
                    var arbEng = new BridgeEngine(inj, "", 500, "TEST-PC");
                    byte[] arbAck;
                    string aFuc = "{\"v\":2,\"client\":\"fuc\",\"seq\":1,\"session\":\"fuc-a\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":false,\"joy\":true},\"joy_btns\":[1],\"joy_axes\":{\"Joy X\":20000}}";
                    Assert(arbEng.ApplyPacket(Encoding.ASCII.GetBytes(aFuc), 1000, "127.0.0.1", out arbAck), "arb FUC pkt failed");
                    captured.GetStringBuilder().Length = 0;

                    string aFgs = "{\"v\":2,\"client\":\"fgs\",\"seq\":1,\"session\":\"fgs-a\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":-25000}}";
                    Assert(arbEng.ApplyPacket(Encoding.ASCII.GetBytes(aFgs), 1050, "127.0.0.1", out arbAck), "arb FGS pkt failed");
                    Assert(inj.JoyAcquired && !inj.FgsJoyAcquired && inj.SharedSlotConflict, "Simultaneous FUC+FGS conflict state wrong");
                    Assert(!captured.ToString().Contains("\"kind\":\"dry_joy\",\"client\":\"fgs\""), "FGS wrote to Slot #1 while FUC owned it: " + captured.ToString());

                    // FGS watchdog times out while FUC is refreshed -> FUC stays completely intact
                    string aFucKeep = "{\"v\":2,\"client\":\"fuc\",\"seq\":2,\"session\":\"fuc-a\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":false,\"joy\":true},\"joy_btns\":[1],\"joy_axes\":{\"Joy X\":20000}}";
                    Assert(arbEng.ApplyPacket(Encoding.ASCII.GetBytes(aFucKeep), 1400, "127.0.0.1", out arbAck), "arb FUC keep failed");
                    Assert(arbEng.CheckWatchdog(1600), "Expected FGS watchdog trip");
                    Assert(inj.JoyAcquired && !inj.FgsJoyAcquired && !inj.SharedSlotConflict, "FGS watchdog disturbed FUC owner");

                    // Re-arm FGS under FUC conflict, then turn FUC joy=false -> clean handoff with NO trailing FUC neutral clobber!
                    string aFgs2 = "{\"v\":2,\"client\":\"fgs\",\"seq\":2,\"session\":\"fgs-a\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":-30000}}";
                    Assert(arbEng.ApplyPacket(Encoding.ASCII.GetBytes(aFgs2), 1650, "127.0.0.1", out arbAck), "arb FGS2 failed");
                    Assert(inj.SharedSlotConflict && inj.JoyAcquired, "Expected conflict on FGS2");
                    captured.GetStringBuilder().Length = 0;

                    string aFucJoyOff = "{\"v\":2,\"client\":\"fuc\",\"seq\":3,\"session\":\"fuc-a\",\"disarm\":false,\"devices\":{\"kb\":true,\"pad\":false,\"joy\":false}}";
                    Assert(arbEng.ApplyPacket(Encoding.ASCII.GetBytes(aFucJoyOff), 1700, "127.0.0.1", out arbAck), "arb FUC joy=false failed");
                    string handoffOut = captured.ToString();
                    Assert(!inj.JoyAcquired && inj.FgsJoyAcquired && !inj.SharedSlotConflict, "Handoff to FGS failed");
                    Assert(handoffOut.Contains("\"kind\":\"dry_joy\",\"client\":\"fgs\"") && !handoffOut.Contains("\"kind\":\"dry_joy\",\"client\":\"fuc\""),
                           "Trailing FUC write clobbered FGS handoff: " + handoffOut);

                    // 10e: SetDualVJoyMode false -> true while solo FGS holds Slot #1 releases _vjoy and moves FGS to Slot #2
                    inj.SetDualVJoyMode(true, 1, 2);
                    Assert(inj.DualVJoyMode && !inj.VJoy.Acquired && inj.VJoyFgs.Acquired && inj.VJoyFgs.DeviceId == 2 && !inj.SharedSlotConflict,
                           "SetDualVJoyMode false->true failed to migrate solo FGS cleanly");
                    // Add FUC joy in dual mode -> both active simultaneously
                    inj.SetClientDevices(BridgeEngine.ClientFuc, true, false, true);
                    Assert(inj.JoyAcquired && inj.FgsJoyAcquired && !inj.SharedSlotConflict, "Dual mode FUC+FGS simultaneous failed");
                    // Switch true -> false while both wanted -> Slot #2 relinquished, FUC holds Slot #1, conflict flagged
                    inj.SetDualVJoyMode(false, 1, 2);
                    Assert(!inj.DualVJoyMode && !inj.VJoyFgs.Acquired && inj.JoyAcquired && !inj.FgsJoyAcquired && inj.SharedSlotConflict,
                           "SetDualVJoyMode true->false with both wanted failed");
                    inj.ReleaseAll();
                    Assert(!inj.AnyJoyAcquired && !inj.SharedSlotConflict, "ReleaseAll failed after mode switch");
                }

                // 10f: Fresh Dual-Slot constructor
                using (var injDual = new WindowsBridgeInjector(true, true, tmpArb))
                {
                    BridgeCapabilities cd = injDual.GetCapabilities();
                    Assert(cd.DualVJoyMode && cd.FucJoySlot == 1 && cd.FgsJoySlot == 2 && cd.FgsJoy, "Dual-slot caps mismatch");
                    injDual.SetClientDevices(BridgeEngine.ClientFuc, true, false, true);
                    injDual.SetClientDevices(BridgeEngine.ClientFgs, false, false, true);
                    Assert(injDual.JoyAcquired && injDual.FgsJoyAcquired && !injDual.SharedSlotConflict, "Fresh dual-slot simultaneous failed");
                    injDual.ReleaseAll();
                }

                // 11. UdpBridgeRunner Pause / Resume ignores heartbeats while paused and re-arms on resume
                var fakePause = new FakeInjector();
                using (var runner = new UdpBridgeRunner(fakePause, 0, "", 500))
                {
                    runner.StartBackground();
                    using (var cli = new UdpClient())
                    {
                        byte[] p1 = Encoding.ASCII.GetBytes("{\"v\":2,\"seq\":1,\"session\":\"ps1\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":5000}}");
                        cli.Send(p1, p1.Length, "127.0.0.1", runner.ListenPort);
                        int wait = 0;
                        while (!fakePause.JoyAcquired && wait < 500) { Thread.Sleep(10); wait += 10; }
                        Assert(fakePause.JoyAcquired, "Runner did not acquire joy on initial packet");

                        runner.Pause();
                        Assert(runner.IsPaused && !fakePause.JoyAcquired, "Runner Pause did not release joy");

                        for (int k = 2; k <= 4; k++)
                        {
                            byte[] hb = Encoding.ASCII.GetBytes("{\"v\":2,\"seq\":" + k + ",\"session\":\"ps1\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":5000}}");
                            cli.Send(hb, hb.Length, "127.0.0.1", runner.ListenPort);
                            Thread.Sleep(25);
                        }
                        Thread.Sleep(80);
                        Assert(!fakePause.JoyAcquired, "Paused runner re-acquired joy from UDP heartbeat!");

                        runner.Resume();
                        Assert(!runner.IsPaused, "Runner Resume did not clear IsPaused");
                        byte[] p5 = Encoding.ASCII.GetBytes("{\"v\":2,\"seq\":5,\"session\":\"ps1\",\"disarm\":false,\"devices\":{\"kb\":false,\"pad\":false,\"joy\":true},\"joy_axes\":{\"Joy X\":6000}}");
                        cli.Send(p5, p5.Length, "127.0.0.1", runner.ListenPort);
                        wait = 0;
                        while (!fakePause.JoyAcquired && wait < 500) { Thread.Sleep(10); wait += 10; }
                        Assert(fakePause.JoyAcquired, "Runner did not re-acquire joy after Resume");
                    }
                }
            }
            finally
            {
                Console.SetOut(origOut);
                if (Directory.Exists(tmpArb))
                {
                    try { Directory.Delete(tmpArb, true); } catch { }
                }
            }

            // 12. VJoyDynamicClient repeated construct/probe/dispose cycle (proves zero FreeLibrary reload stall)
            Stopwatch vjoySw = Stopwatch.StartNew();
            for (int iter = 0; iter < 10; iter++)
            {
                using (var vj = new VJoyDynamicClient(false, 1, true))
                {
                    vj.IsDriverEnabled();
                }
            }
            vjoySw.Stop();
            Assert(vjoySw.ElapsedMilliseconds < 2000, "VJoyDynamicClient 10x cycle too slow: " + vjoySw.ElapsedMilliseconds + " ms");

            // 13. SingleInstanceGuard cross-thread non-reentrant rejection, wake signal, and release re-acquire
            string siTag = "selftest_" + Process.GetCurrentProcess().Id + "_" + Environment.TickCount;
            using (var g1 = SingleInstanceGuard.TryAcquire(siTag, 0))
            {
                Assert(g1.Owned && g1.ShowEvent != null, "SingleInstanceGuard primary acquire failed");
                bool secondOwned = true;
                bool secondSignaled = false;
                var t2 = new Thread(delegate() {
                    using (var g2 = SingleInstanceGuard.TryAcquire(siTag, 0))
                    {
                        secondOwned = g2.Owned;
                        if (!g2.Owned) secondSignaled = g2.SignalExistingInstance();
                    }
                });
                t2.Start();
                Assert(t2.Join(3000), "SingleInstanceGuard second thread timed out");
                Assert(!secondOwned && secondSignaled, "SingleInstanceGuard failed to reject/signal on second thread");
                Assert(g1.ShowEvent.WaitOne(1000), "SingleInstanceGuard ShowEvent was not signaled");
            }
            bool reacquired = false;
            var t3 = new Thread(delegate() {
                using (var g3 = SingleInstanceGuard.TryAcquire(siTag, 0))
                {
                    reacquired = g3.Owned;
                }
            });
            t3.Start();
            Assert(t3.Join(3000), "SingleInstanceGuard re-acquire thread timed out");
            Assert(reacquired, "SingleInstanceGuard could not re-acquire after Dispose");

            Console.WriteLine("{\"self_test\":\"PASS\",\"input_size\":" + inpSize + ",\"vjoy_size\":" + vjoySize + ",\"scancodes\":" + KeyMap.EvdevToWin.Count + ",\"vjoy_10x_ms\":" + vjoySw.ElapsedMilliseconds + ",\"launcher_checks\":41}");
            return 0;
        }

        private static int RunProbeDrivers(string appDataOverride, bool? dualOverride)
        {
            string appDataDir = string.IsNullOrEmpty(appDataOverride) ? SnapshotStore.DefaultAppDataDir() : appDataOverride;
            LauncherState st = SnapshotStore.LoadState(appDataDir);
            bool dualMode = dualOverride.HasValue ? dualOverride.Value : st.dual_vjoy_slots;
            using (var inj = new WindowsBridgeInjector(false, dualMode, appDataDir))
            {
                PcReadinessSnapshot snap = SystemProbe.Collect(inj, st.vjoy_slot_id, st.fgs_vjoy_slot_id, dualMode, appDataDir);
                BridgeCapabilities caps = inj.GetCapabilities();
                var js = new JavaScriptSerializer();
                var obj = new Dictionary<string, object>();
                obj["host"] = snap.HostName;
                obj["lan_ips"] = snap.LanIps;
                obj["c_free_gb"] = snap.CFreeGb;
                obj["elevated"] = snap.Elevated;
                obj["all_ready"] = snap.AllReady;
                obj["has_snapshot"] = SnapshotStore.HasSnapshot(appDataDir);
                obj["dual_vjoy_slots"] = dualMode;
                obj["firewall_checked"] = snap.Firewall.Checked;
                obj["firewall_ok"] = snap.Firewall.RulePresent && snap.Firewall.RuleEnabled;
                obj["firewall_detail"] = snap.Firewall.Detail;
                obj["kb"] = caps.Kb;
                obj["pad"] = caps.Pad;
                obj["vigem_installed"] = snap.ViGEm.Installed;
                obj["vigem_service_running"] = snap.ViGEm.Running;
                obj["pad_status"] = caps.PadStatus;
                obj["joy"] = caps.Joy;
                obj["joy_slot"] = caps.FucJoySlot;
                obj["joy_axes"] = caps.JoyAxes;
                obj["joy_btns"] = caps.JoyBtns;
                obj["joy_status"] = caps.JoyStatus;
                obj["fgs_joy"] = caps.FgsJoy;
                obj["fgs_joy_slot"] = caps.FgsJoySlot;
                obj["fgs_joy_axes"] = caps.FgsJoyAxes;
                obj["fgs_joy_btns"] = caps.FgsJoyBtns;
                obj["fgs_joy_status"] = caps.FgsJoyStatus;
                obj["vjoy_installed"] = snap.VJoy.Installed;
                obj["vjoy_pnp_enabled"] = snap.VJoy.PnpEnabled;
                obj["vjoy_pnp_error_code"] = snap.VJoy.PnpErrorCode;
                obj["vjoy_registry_devices"] = snap.VJoy.RegistryHasDevices;
                obj["di_checked"] = snap.DirectInput.Checked;
                obj["di_order_ok"] = snap.DirectInput.OrderOk;
                obj["di_order_detail"] = snap.DirectInput.Detail;
                obj["di_vjoy_count"] = snap.DirectInput.VJoyCount;
                obj["di_first_vjoy_slot"] = snap.DirectInput.FirstVJoySlotId;
                var diList = new List<Dictionary<string, object>>();
                foreach (DirectInputDeviceInfo d in snap.DirectInput.Devices)
                {
                    diList.Add(new Dictionary<string, object> {
                        { "index", d.Index },
                        { "product_name", d.ProductName },
                        { "instance_name", d.InstanceName },
                        { "hid_path", d.HidPath },
                        { "axes", d.Axes },
                        { "buttons", d.Buttons },
                        { "is_vjoy", d.IsVJoy },
                        { "vjoy_slot_id", d.VJoySlotId }
                    });
                }
                obj["di_devices"] = diList;
                Console.WriteLine(js.Serialize(obj));
            }
            return 0;
        }

        private static int RunVerifyCli(string appDataOverride, bool? dualOverride)
        {
            string appDataDir = string.IsNullOrEmpty(appDataOverride) ? SnapshotStore.DefaultAppDataDir() : appDataOverride;
            LauncherState st = SnapshotStore.LoadState(appDataDir);
            bool dualMode = dualOverride.HasValue ? dualOverride.Value : st.dual_vjoy_slots;
            using (var inj = new WindowsBridgeInjector(false, dualMode, appDataDir))
            {
                PcReadinessSnapshot snap = SystemProbe.Collect(inj, st.vjoy_slot_id, st.fgs_vjoy_slot_id, dualMode, appDataDir);
                LiveVerifyReport rep = SystemProbe.RunLiveVerification(inj, 0, "", snap);
                var js = new JavaScriptSerializer();
                var obj = new Dictionary<string, object>();
                obj["ok"] = rep.Ok;
                obj["dual_vjoy_slots"] = dualMode;
                obj["udp_ok"] = rep.UdpOk;
                obj["udp_detail"] = rep.UdpDetail;
                obj["firewall_ok"] = rep.FirewallOk;
                obj["firewall_detail"] = rep.FirewallDetail;
                obj["vigem_ok"] = rep.ViGEmOk;
                obj["vigem_detail"] = rep.ViGEmDetail;
                obj["vjoy_ok"] = rep.VJoyOk;
                obj["vjoy_detail"] = rep.VJoyDetail;
                obj["fgs_vjoy_ok"] = rep.FgsVJoyOk;
                obj["fgs_vjoy_detail"] = rep.FgsVJoyDetail;
                obj["di_order_ok"] = rep.DiOrderOk;
                obj["di_order_detail"] = rep.DiOrderDetail;
                Console.WriteLine(js.Serialize(obj));
                return rep.UdpOk && rep.ViGEmOk ? 0 : 1;
            }
        }

        private static int RunTestViGEm()
        {
            using (var vigem = new ViGEmDirectClient(false))
            {
                if (!vigem.Available)
                {
                    Console.WriteLine("{\"vigem_test\":\"SKIP\",\"reason\":\"" + vigem.StatusText + "\"}");
                    return 2;
                }
                bool plugged = vigem.EnsurePlugged();
                Assert(plugged && vigem.Plugged, "ViGEm EnsurePlugged failed: " + vigem.StatusText);
                var btns = new HashSet<string>(new string[] { "A", "RB" });
                var axes = new Dictionary<string, int> { { "LX", 16384 }, { "RT", 191 } };
                bool sub1 = vigem.SubmitState(btns, axes);
                Assert(sub1, "ViGEm SubmitState active failed (win32=" + vigem.LastWin32Error + ")");
                Thread.Sleep(50);
                bool sub2 = vigem.SubmitState(new HashSet<string>(), new Dictionary<string, int>());
                Assert(sub2, "ViGEm SubmitState neutral failed (win32=" + vigem.LastWin32Error + ")");
                vigem.Unplug();
                Assert(!vigem.Plugged, "ViGEm Unplug did not clear Plugged");
                Console.WriteLine("{\"vigem_test\":\"PASS\",\"plugged_and_unplugged\":true}");
                return 0;
            }
        }

        private static int RunTestSingleInstance(string tag, int holdMs)
        {
            int clampedHold = Math.Max(200, Math.Min(15000, holdMs));
            using (var guard = SingleInstanceGuard.TryAcquire(tag, 0))
            {
                if (!guard.Owned)
                {
                    bool signaled = guard.SignalExistingInstance();
                    Console.WriteLine(string.Format(
                        "{{\"kind\":\"single_instance_second\",\"owned\":false,\"signaled\":{0}}}",
                        signaled ? "true" : "false"));
                    Console.Out.Flush();
                    return 0;
                }
                Console.WriteLine("{\"kind\":\"single_instance_ready\",\"owned\":true}");
                Console.Out.Flush();
                bool woken = (guard.ShowEvent != null) && guard.ShowEvent.WaitOne(clampedHold);
                Console.WriteLine(string.Format(
                    "{{\"kind\":\"single_instance_done\",\"owned\":true,\"woken\":{0}}}",
                    woken ? "true" : "false"));
                Console.Out.Flush();
                return 0;
            }
        }

        [STAThread]
        public static int Main(string[] args)
        {
            bool selfTest = false;
            bool probeDrivers = false;
            bool verifyCli = false;
            bool testVigem = false;
            bool headless = false;
            bool dryRun = false;
            bool minimized = false;
            bool waitSingleInstance = false;
            bool? dualOverride = null;
            string adminOp = null;
            string progressPath = null;
            string appDataOverride = null;
            string renderShotsDir = null;
            string instanceId = null;
            string testSingleInstanceTag = null;
            int holdMs = 4000;
            int port = BridgeEngine.DefaultPort;
            string token = "";
            int timeoutMs = 500;

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--self-test") selfTest = true;
                else if (a == "--probe-drivers") probeDrivers = true;
                else if (a == "--verify") verifyCli = true;
                else if (a == "--test-vigem") testVigem = true;
                else if (a == "--headless") headless = true;
                else if (a == "--dry-run") dryRun = true;
                else if (a == "--minimized") minimized = true;
                else if (a == "--wait-single-instance") waitSingleInstance = true;
                else if (a == "--dual-vjoy") dualOverride = true;
                else if (a == "--single-vjoy") dualOverride = false;
                else if (a == "--admin-op" && i + 1 < args.Length) adminOp = args[++i];
                else if (a == "--progress" && i + 1 < args.Length) progressPath = args[++i];
                else if (a == "--appdata" && i + 1 < args.Length) appDataOverride = args[++i];
                else if (a == "--render-ui-shots" && i + 1 < args.Length) renderShotsDir = args[++i];
                else if (a == "--instance-id" && i + 1 < args.Length) instanceId = args[++i];
                else if (a == "--test-single-instance" && i + 1 < args.Length) testSingleInstanceTag = args[++i];
                else if (a == "--hold-ms" && i + 1 < args.Length) holdMs = int.Parse(args[++i]);
                else if (a == "--port" && i + 1 < args.Length) port = int.Parse(args[++i]);
                else if (a == "--token" && i + 1 < args.Length) token = args[++i];
                else if (a == "--timeout-ms" && i + 1 < args.Length) timeoutMs = int.Parse(args[++i]);
            }

            bool cliMode = selfTest || probeDrivers || verifyCli || testVigem || headless ||
                           !string.IsNullOrEmpty(adminOp) || !string.IsNullOrEmpty(renderShotsDir) ||
                           !string.IsNullOrEmpty(testSingleInstanceTag);
            if (cliMode && !Console.IsOutputRedirected)
            {
                AttachConsole(-1);
            }

            try
            {
                if (selfTest) return RunSelfTest();
                if (probeDrivers) return RunProbeDrivers(appDataOverride, dualOverride);
                if (verifyCli) return RunVerifyCli(appDataOverride, dualOverride);
                if (testVigem) return RunTestViGEm();
                if (!string.IsNullOrEmpty(testSingleInstanceTag))
                    return RunTestSingleInstance(testSingleInstanceTag, holdMs);
                if (!string.IsNullOrEmpty(adminOp))
                    return AdminWorker.RunAdminOp(adminOp, progressPath, appDataOverride, dualOverride);

                if (!string.IsNullOrEmpty(renderShotsDir))
                {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    MainForm.RenderDemoStatesToDir(renderShotsDir);
                    Console.WriteLine("{\"render_ui_shots\":\"PASS\",\"dir\":\"" + renderShotsDir.Replace("\\", "\\\\") + "\"}");
                    return 0;
                }

                if (headless)
                {
                    using (var injector = new WindowsBridgeInjector(dryRun, dualOverride, appDataOverride))
                    using (var runner = new UdpBridgeRunner(injector, port, token, timeoutMs))
                    {
                        var stop = new ManualResetEvent(false);
                        Console.CancelKeyPress += delegate(object s, ConsoleCancelEventArgs e) {
                            e.Cancel = true;
                            stop.Set();
                        };
                        BridgeCapabilities caps = injector.GetCapabilities();
                        Console.WriteLine(string.Format(
                            "{{\"kind\":\"pc_bridge_ready\",\"port\":{0},\"dry_run\":{1},\"kb\":true,\"pad\":{2},\"joy\":{3}}}",
                            runner.ListenPort, dryRun ? "true" : "false",
                            caps.Pad ? "true" : "false", caps.Joy ? "true" : "false"
                        ));
                        Console.Out.Flush();
                        runner.RunBlocking(stop);
                        Console.WriteLine(string.Format(
                            "{{\"kind\":\"pc_bridge_stopped\",\"packets_ok\":{0},\"packets_rejected\":{1},\"watchdog_trips\":{2}}}",
                            runner.Engine.PacketsOk, runner.Engine.PacketsRejected, runner.Engine.WatchdogTrips
                        ));
                        return 0;
                    }
                }

                // Nest SingleInstanceGuard OUTSIDE injector and runner so UDP 39721 and vJoy release BEFORE the Mutex.
                int waitMs = waitSingleInstance ? 5000 : 0;
                using (var guard = SingleInstanceGuard.TryAcquire(instanceId, waitMs))
                {
                    if (!guard.Owned)
                    {
                        guard.SignalExistingInstance();
                        return 0;
                    }
                    using (var injector = new WindowsBridgeInjector(dryRun, dualOverride, appDataOverride))
                    using (var runner = new UdpBridgeRunner(injector, port, token, timeoutMs))
                    {
                        Application.EnableVisualStyles();
                        Application.SetCompatibleTextRenderingDefault(false);
                        Application.Run(new TrayApp(injector, runner, minimized, guard.ShowEvent));
                        return 0;
                    }
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                return 1;
            }
        }
    }
}
