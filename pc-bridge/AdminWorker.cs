using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace FucPcBridge
{
    public sealed class ProgressEvent
    {
        public int step;
        public int total;
        public string phase;
        public string level;
        public string message;
        public bool done;
        public bool ok;
    }

    public static class AdminWorker
    {
        public const string ViGEmFileName = "ViGEmBus_1.22.0_x64_x86_arm64.exe";
        public const string ViGEmUrl = "https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe";
        public const long ViGEmBytes = 6278576L;
        public const string ViGEmSha256 = "89220a7865076b342892f98865f3499fb7c4cfd673159e89d352c360fd014c6a";

        public const string VJoyFileName = "vJoySetup_v2.2.2.0_Win10_Win11.exe";
        public const string VJoyUrl = "https://github.com/BrunnerInnovation/vJoy/releases/download/v2.2.2.0/vJoySetup_v2.2.2.0_Win10_Win11.exe";
        public const long VJoyBytes = 5302312L;
        public const string VJoySha256 = "ef569a3105cd301b89580f18f60c66b339e95296acf2c0dfcaf4b4bbf8ab68fe";

        private sealed class Reporter
        {
            private readonly string _progressPath;
            private readonly string _logPath;
            private readonly JavaScriptSerializer _js = new JavaScriptSerializer();

            public Reporter(string progressPath, string logPath)
            {
                _progressPath = progressPath;
                _logPath = logPath;
            }

            public void Emit(int step, int total, string phase, string level, string message, bool done, bool ok)
            {
                var ev = new ProgressEvent {
                    step = step,
                    total = total,
                    phase = phase ?? "",
                    level = level ?? "info",
                    message = message ?? "",
                    done = done,
                    ok = ok
                };
                string json = _js.Serialize(ev);
                if (!string.IsNullOrEmpty(_progressPath))
                {
                    try
                    {
                        using (var fs = new FileStream(_progressPath, FileMode.Append, FileAccess.Write, FileShare.ReadWrite))
                        using (var sw = new StreamWriter(fs, new UTF8Encoding(false)))
                        {
                            sw.WriteLine(json);
                        }
                    }
                    catch { }
                }
                if (!string.IsNullOrEmpty(_logPath))
                {
                    try
                    {
                        string line = string.Format("[{0}] [{1}/{2}] [{3}] {4}: {5}",
                            DateTime.Now.ToString("HH:mm:ss"), step, total, level, phase, message);
                        File.AppendAllText(_logPath, line + Environment.NewLine, new UTF8Encoding(false));
                    }
                    catch { }
                }
                Console.WriteLine(json);
            }
        }

        public static List<ProgressEvent> ReadProgressFile(string path)
        {
            var list = new List<ProgressEvent>();
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return list;
            try
            {
                var js = new JavaScriptSerializer();
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var sr = new StreamReader(fs, Encoding.UTF8))
                {
                    string line;
                    while ((line = sr.ReadLine()) != null)
                    {
                        line = line.Trim();
                        if (line.Length == 0) continue;
                        try
                        {
                            ProgressEvent ev = js.Deserialize<ProgressEvent>(line);
                            if (ev != null) list.Add(ev);
                        }
                        catch { }
                    }
                }
            }
            catch { }
            return list;
        }

        private static bool IsAutostartPresent()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", false))
                {
                    if (k == null) return false;
                    string v = Convert.ToString(k.GetValue("FUCPCBridge"));
                    return !string.IsNullOrEmpty(v);
                }
            }
            catch { return false; }
        }

        private static void RemoveAutostart()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true))
                {
                    if (k != null) k.DeleteValue("FUCPCBridge", false);
                }
            }
            catch { }
        }

        private static RestoreSnapshot EnsureInitialSnapshot(string appDataDir, Reporter rep, int step, int total)
        {
            RestoreSnapshot existing = SnapshotStore.LoadSnapshot(appDataDir);
            if (existing != null)
            {
                rep.Emit(step, total, "snapshot", "info", "Preserving existing original PC restore snapshot from " + existing.created_utc, false, false);
                return existing;
            }

            FirewallProbe fw = SystemProbe.CheckFirewallRule(SystemProbe.FirewallRuleName);
            bool vigemExists, vigemRunning;
            string vigemTxt;
            SystemProbe.ServiceExistsAndRunning("ViGEmBus", out vigemExists, out vigemRunning, out vigemTxt);
            bool vigemBusLive = false;
            using (var vc = new ViGEmDirectClient(false)) { vigemBusLive = vc.Available; }
            vigemExists = vigemExists || vigemBusLive;
            vigemRunning = vigemRunning || vigemBusLive;

            bool vjoySvcExists, vjoySvcRunning;
            string vjoyTxt;
            SystemProbe.ServiceExistsAndRunning("vjoy", out vjoySvcExists, out vjoySvcRunning, out vjoyTxt);
            bool pnpFound, pnpEnabled;
            int pnpErr;
            string pnpId;
            SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
            string vjoyDir = VJoyDynamicClient.FindVJoyInstallDir();
            bool vjoyExisted = vjoySvcExists || pnpFound || !string.IsNullOrEmpty(vjoyDir);

            string regDetail;
            bool regBackedUp = SnapshotStore.ExportVJoyRegistryBackupOnce(appDataDir, out regDetail);

            var snap = new RestoreSnapshot {
                schema_version = 1,
                created_utc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                firewall_rule_name = SystemProbe.FirewallRuleName,
                firewall_rule_existed_before = fw.RulePresent,
                vigem_existed_before = vigemExists,
                vigem_service_was_running = vigemRunning,
                vigem_installed_by_fuc = false,
                vjoy_existed_before = vjoyExisted,
                vjoy_pnp_enabled_before = pnpFound ? pnpEnabled : vjoySvcRunning,
                vjoy_service_was_running = vjoySvcRunning,
                vjoy_installed_by_fuc = false,
                vjoy_registry_backup_file = regBackedUp ? SnapshotStore.VJoyRegBackupFileName : "",
                vjoy_slot_id = 0,
                vjoy_slot_created_by_fuc = false,
                vjoy_slot_modified_by_fuc = false,
                autostart_existed_before = IsAutostartPresent()
            };
            SnapshotStore.SaveSnapshotOnce(appDataDir, snap);
            rep.Emit(step, total, "snapshot", "ok", "Saved original PC restore snapshot (" + regDetail + ")", false, false);
            return snap;
        }

        private static bool EnsureFirewallRule(out string detail)
        {
            FirewallProbe fp = SystemProbe.CheckFirewallRule(SystemProbe.FirewallRuleName);
            if (fp.RulePresent && fp.RuleEnabled)
            {
                detail = "Firewall rule already active (UDP 39721 Private)";
                return true;
            }
            try
            {
                Type tPolicy = Type.GetTypeFromProgID("HNetCfg.FwPolicy2");
                Type tRule = Type.GetTypeFromProgID("HNetCfg.FWRule");
                if (tPolicy != null && tRule != null)
                {
                    object policy = Activator.CreateInstance(tPolicy);
                    object rules = tPolicy.InvokeMember("Rules", BindingFlags.GetProperty, null, policy, null);
                    if (fp.RulePresent)
                    {
                        try { rules.GetType().InvokeMember("Remove", BindingFlags.InvokeMethod, null, rules, new object[] { SystemProbe.FirewallRuleName }); }
                        catch { }
                    }
                    object rule = Activator.CreateInstance(tRule);
                    Type rt = rule.GetType();
                    rt.InvokeMember("Name", BindingFlags.SetProperty, null, rule, new object[] { SystemProbe.FirewallRuleName });
                    rt.InvokeMember("Description", BindingFlags.SetProperty, null, rule, new object[] { "Allow Frame Universal Cockpit UDP bridge from Steam Frame on Private LAN" });
                    rt.InvokeMember("Protocol", BindingFlags.SetProperty, null, rule, new object[] { 17 }); // UDP
                    rt.InvokeMember("LocalPorts", BindingFlags.SetProperty, null, rule, new object[] { "39721" });
                    rt.InvokeMember("Direction", BindingFlags.SetProperty, null, rule, new object[] { 1 }); // Inbound
                    rt.InvokeMember("Action", BindingFlags.SetProperty, null, rule, new object[] { 1 }); // Allow
                    rt.InvokeMember("Profiles", BindingFlags.SetProperty, null, rule, new object[] { 2 }); // Private
                    rt.InvokeMember("Enabled", BindingFlags.SetProperty, null, rule, new object[] { true });
                    rules.GetType().InvokeMember("Add", BindingFlags.InvokeMethod, null, rules, new object[] { rule });
                    detail = "Created inbound Firewall rule UDP 39721 (Private)";
                    return true;
                }
            }
            catch (Exception ex)
            {
                detail = "COM Firewall error: " + ex.Message;
            }

            // Fallback: netsh
            int rc = RunProcess("netsh.exe",
                "advfirewall firewall add rule name=\"" + SystemProbe.FirewallRuleName + "\" dir=in action=allow protocol=UDP localport=39721 profile=private",
                15000);
            detail = rc == 0 ? "Created Firewall rule via netsh" : "Failed to create Firewall rule (exit=" + rc + ")";
            return rc == 0;
        }

        private static bool RemoveFirewallRule(string ruleName, out string detail)
        {
            string name = string.IsNullOrEmpty(ruleName) ? SystemProbe.FirewallRuleName : ruleName;
            try
            {
                Type tPolicy = Type.GetTypeFromProgID("HNetCfg.FwPolicy2");
                if (tPolicy != null)
                {
                    object policy = Activator.CreateInstance(tPolicy);
                    object rules = tPolicy.InvokeMember("Rules", BindingFlags.GetProperty, null, policy, null);
                    rules.GetType().InvokeMember("Remove", BindingFlags.InvokeMethod, null, rules, new object[] { name });
                    detail = "Removed Firewall rule '" + name + "'";
                    return true;
                }
            }
            catch { }

            int rc = RunProcess("netsh.exe",
                "advfirewall firewall delete rule name=\"" + name + "\"",
                15000);
            detail = rc == 0 ? "Removed Firewall rule via netsh" : "Firewall delete returned exit=" + rc;
            return rc == 0;
        }

        private static int RunProcess(string fileName, string arguments, int timeoutMs)
        {
            var psi = new ProcessStartInfo(fileName, arguments);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            using (Process p = Process.Start(psi))
            {
                if (!p.WaitForExit(timeoutMs))
                {
                    try { p.Kill(); } catch { }
                    return -1;
                }
                return p.ExitCode;
            }
        }

        private static string AcquireVerifiedInstaller(string fileName, string url, long expectedBytes, string expectedSha256, string tempDir, Reporter rep, int step, int total, string phase)
        {
            string localPath = Path.Combine(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "installers"), fileName);
            string err;
            if (File.Exists(localPath))
            {
                rep.Emit(step, total, phase, "info", "Found offline installer: " + localPath + " (verifying SHA-256)", false, false);
                if (!SnapshotStore.VerifyPinnedFile(localPath, expectedBytes, expectedSha256, out err))
                    throw new Exception("Offline installer rejected: " + err);
                return localPath;
            }

            double freeGb = SystemProbe.GetCDriveFreeGb();
            if (freeGb < 0.5)
                throw new Exception(string.Format("Insufficient free space on C: ({0:0.00} GB < 0.50 GB required)", freeGb));

            Directory.CreateDirectory(tempDir);
            string dest = Path.Combine(tempDir, fileName);
            rep.Emit(step, total, phase, "info", "Downloading " + fileName + " from official GitHub release...", false, false);
            ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; // TLS 1.2
            using (var wc = new WebClient())
            {
                wc.Headers.Add("User-Agent", "FUC-PC-Bridge");
                wc.DownloadFile(url, dest);
            }
            if (!SnapshotStore.VerifyPinnedFile(dest, expectedBytes, expectedSha256, out err))
                throw new Exception("Downloaded installer rejected: " + err);
            rep.Emit(step, total, phase, "ok", "Verified SHA-256 for " + fileName, false, false);
            return dest;
        }

        private static bool EnsureServiceState(string serviceName, bool start, out string detail)
        {
            try
            {
                using (var sc = new ServiceController(serviceName))
                {
                    ServiceControllerStatus st = sc.Status;
                    if (start)
                    {
                        if (st != ServiceControllerStatus.Running)
                        {
                            sc.Start();
                            sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(10));
                        }
                        detail = serviceName + " service running";
                        return true;
                    }
                    else
                    {
                        if (st != ServiceControllerStatus.Stopped)
                        {
                            sc.Stop();
                            sc.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(10));
                        }
                        detail = serviceName + " service stopped";
                        return true;
                    }
                }
            }
            catch (Exception ex)
            {
                detail = serviceName + " service control error: " + ex.Message;
                return false;
            }
        }

        private static bool SetVJoyEnabledState(bool enable, out string detail)
        {
            string dir = VJoyDynamicClient.FindVJoyInstallDir();
            string cfgExe = !string.IsNullOrEmpty(dir) ? Path.Combine(dir, @"x64\vJoyConfig.exe") : null;
            bool pnpFound, pnpEnabled;
            int pnpErr;
            string pnpId;
            SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);

            if (!string.IsNullOrEmpty(cfgExe) && File.Exists(cfgExe))
            {
                int rc = RunProcess(cfgExe, enable ? "enable on" : "enable off", 20000);
                Thread.Sleep(800);
                SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
                if (pnpFound && pnpEnabled == enable)
                {
                    if (enable)
                    {
                        string sDet;
                        EnsureServiceState("vjoy", true, out sDet);
                    }
                    detail = enable ? "vJoy enabled via vJoyConfig" : "vJoy disabled via vJoyConfig";
                    return true;
                }
                if (rc == 0 && !pnpFound)
                {
                    detail = "vJoyConfig returned 0";
                    return true;
                }
            }

            if (!string.IsNullOrEmpty(pnpId))
            {
                string verb = enable ? "/enable-device" : "/disable-device";
                int rc = RunProcess("pnputil.exe", verb + " \"" + pnpId + "\"", 20000);
                Thread.Sleep(1000);
                if (enable)
                {
                    string sDet;
                    EnsureServiceState("vjoy", true, out sDet);
                }
                SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
                if (pnpFound && pnpEnabled == enable)
                {
                    detail = enable ? "vJoy enabled via pnputil" : "vJoy disabled via pnputil";
                    return true;
                }
                detail = "pnputil " + verb + " exited " + rc + " (PnP code=" + pnpErr + ")";
                return false;
            }

            detail = "vJoyConfig.exe and vJoy PnP device not found";
            return false;
        }

        private static bool FindUninstallEntry(string nameContains, out string uninstallStr, out string quietUninstallStr)
        {
            uninstallStr = "";
            quietUninstallStr = "";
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
                                    if (dn.IndexOf(nameContains, StringComparison.OrdinalIgnoreCase) < 0) continue;
                                    uninstallStr = Convert.ToString(sk.GetValue("UninstallString")) ?? "";
                                    quietUninstallStr = Convert.ToString(sk.GetValue("QuietUninstallString")) ?? "";
                                    return true;
                                }
                            }
                            catch { }
                        }
                    }
                }
                catch { }
            }
            return false;
        }

        private static string ExtractMsiGuid(string cmd)
        {
            if (string.IsNullOrEmpty(cmd)) return null;
            int a = cmd.IndexOf('{');
            int b = a >= 0 ? cmd.IndexOf('}', a) : -1;
            if (a >= 0 && b > a) return cmd.Substring(a, b - a + 1);
            return null;
        }

        private static int RunSetup(string appDataDir, Reporter rep, bool? dualVjoyOverride)
        {
            const int total = 6;
            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
            string tempDir = Path.Combine(Path.GetTempPath(), "FUC-Bridge-Setup-" + stamp);
            string logsDir = SnapshotStore.LogsDir(appDataDir);
            bool rebootSuggested = false;

            try
            {
                LauncherState st = SnapshotStore.LoadState(appDataDir);
                bool dualVjoy = dualVjoyOverride.HasValue ? dualVjoyOverride.Value : st.dual_vjoy_slots;

                // Step 1: Immutable snapshot BEFORE any system change
                RestoreSnapshot snap = EnsureInitialSnapshot(appDataDir, rep, 1, total);

                // Step 2: Windows Firewall rule
                string fwDetail;
                bool fwOk = EnsureFirewallRule(out fwDetail);
                rep.Emit(2, total, "firewall", fwOk ? "ok" : "error", fwDetail, false, false);
                if (!fwOk) throw new Exception(fwDetail);

                // Step 3: ViGEmBus (check BOTH kernel driver service AND live bus interface so pre-existing ViGEmBus is never needlessly re-downloaded)
                bool vigemExists, vigemRunning;
                string vigemTxt;
                SystemProbe.ServiceExistsAndRunning("ViGEmBus", out vigemExists, out vigemRunning, out vigemTxt);
                bool vigemBusLive = false;
                using (var vc = new ViGEmDirectClient(false)) { vigemBusLive = vc.Available; }
                if (vigemExists || vigemBusLive)
                {
                    if (!vigemRunning && !vigemBusLive)
                    {
                        string sDet;
                        if (!EnsureServiceState("ViGEmBus", true, out sDet))
                            throw new Exception(sDet);
                        rep.Emit(3, total, "vigem", "ok", "Started existing ViGEmBus driver", false, false);
                    }
                    else
                    {
                        rep.Emit(3, total, "vigem", "ok", "Existing ViGEmBus driver already running (no download needed)", false, false);
                    }
                }
                else
                {
                    string exe = AcquireVerifiedInstaller(ViGEmFileName, ViGEmUrl, ViGEmBytes, ViGEmSha256, tempDir, rep, 3, total, "vigem");
                    string installLog = Path.Combine(logsDir, "vigem-install-" + stamp + ".log");
                    rep.Emit(3, total, "vigem", "info", "Installing ViGEmBus 1.22.0 silently...", false, false);
                    int rc = RunProcess(exe, string.Format("/exenoui /qn /norestart /L*V \"{0}\"", installLog), 180000);
                    if (rc != 0 && rc != 3010)
                        throw new Exception("ViGEmBus installer failed with exit code " + rc + " (see " + installLog + ")");
                    if (rc == 3010) rebootSuggested = true;
                    snap.vigem_installed_by_fuc = true;
                    SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                    rep.Emit(3, total, "vigem", "ok", "Installed ViGEmBus 1.22.0 (exit=" + rc + ")", false, false);
                }

                // Step 4: vJoy driver installation / enable
                bool vjoyTopologyChanged = false;
                bool vjoySvcExists, vjoySvcRunning;
                string vjoyTxt;
                SystemProbe.ServiceExistsAndRunning("vjoy", out vjoySvcExists, out vjoySvcRunning, out vjoyTxt);
                string vjoyDir = VJoyDynamicClient.FindVJoyInstallDir();
                bool vjoyInstalledNow = vjoySvcExists || !string.IsNullOrEmpty(vjoyDir);

                if (!vjoyInstalledNow)
                {
                    string exe = AcquireVerifiedInstaller(VJoyFileName, VJoyUrl, VJoyBytes, VJoySha256, tempDir, rep, 4, total, "vjoy");
                    string installLog = Path.Combine(logsDir, "vjoy-install-" + stamp + ".log");
                    rep.Emit(4, total, "vjoy", "info", "Installing vJoy 2.2.2.0 silently...", false, false);
                    int rc = RunProcess(exe, string.Format("/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /LOG=\"{0}\"", installLog), 180000);
                    if (rc != 0 && rc != 3010)
                        throw new Exception("vJoy installer failed with exit code " + rc + " (see " + installLog + ")");
                    if (rc == 3010) rebootSuggested = true;
                    snap.vjoy_installed_by_fuc = true;
                    SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                    vjoyTopologyChanged = true;
                    Thread.Sleep(1200);
                    rep.Emit(4, total, "vjoy", "ok", "Installed vJoy 2.2.2.0 (exit=" + rc + ")", false, false);
                }
                else
                {
                    bool pnpFound, pnpEnabled;
                    int pnpErr;
                    string pnpId;
                    SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
                    if (pnpFound && pnpEnabled && vjoySvcRunning)
                    {
                        rep.Emit(4, total, "vjoy", "ok", "vJoy already enabled (skipping redundant PnP toggle)", false, false);
                    }
                    else
                    {
                        string enDetail;
                        bool enOk = SetVJoyEnabledState(true, out enDetail);
                        if (!enOk) throw new Exception("Failed to enable vJoy: " + enDetail);
                        vjoyTopologyChanged = true;
                        rep.Emit(4, total, "vjoy", "ok", enDetail, false, false);
                    }
                }

                // Step 5: Safe vJoy selection (1-slot default preserves DI[0]; opt-in Dual-Slot adds FGS Slot B)
                uint chosenSlot = 1;
                uint chosenFgsSlot = 0;
                using (var vj = new VJoyDynamicClient(false, 1, true))
                {
                    int waitTries = 0;
                    while (!vj.IsDriverEnabled() && waitTries < 10)
                    {
                        Thread.Sleep(500);
                        waitTries++;
                    }
                    List<VJoySlotInfo> slots = vj.ScanSlots();
                    VJoySlotChoice choice = VJoyDynamicClient.ChooseSlot(slots, snap.vjoy_existed_before && !snap.vjoy_installed_by_fuc);
                    rep.Emit(5, total, "vjoy-slot", "info", "FUC: " + choice.Reason, false, false);

                    if (choice.Action == "full_error")
                        throw new Exception(choice.Reason);

                    chosenSlot = choice.SlotId;
                    string cfgExe = Path.Combine(VJoyDynamicClient.FindVJoyInstallDir() ?? @"C:\Program Files\vJoy", @"x64\vJoyConfig.exe");
                    if (choice.Action == "create_free")
                    {
                        if (!File.Exists(cfgExe)) throw new Exception("vJoyConfig.exe not found at " + cfgExe);
                        int rc = RunProcess(cfgExe, string.Format("{0} -a x y z rx ry rz sl0 sl1 -b 32", chosenSlot), 30000);
                        if (rc != 0) throw new Exception("vJoyConfig failed creating slot #" + chosenSlot + " (exit=" + rc + ")");
                        snap.vjoy_slot_id = chosenSlot;
                        snap.vjoy_slot_created_by_fuc = true;
                        SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                        vjoyTopologyChanged = true;
                        Thread.Sleep(1000);
                    }
                    else if (choice.Action == "reconfigure_fresh")
                    {
                        if (!File.Exists(cfgExe)) throw new Exception("vJoyConfig.exe not found at " + cfgExe);
                        int rc = RunProcess(cfgExe, string.Format("{0} -f -a x y z rx ry rz sl0 sl1 -b 32", chosenSlot), 30000);
                        if (rc != 0) throw new Exception("vJoyConfig failed configuring fresh slot #" + chosenSlot + " (exit=" + rc + ")");
                        snap.vjoy_slot_id = chosenSlot;
                        snap.vjoy_slot_modified_by_fuc = true;
                        SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                        vjoyTopologyChanged = true;
                        Thread.Sleep(1000);
                    }
                    else
                    {
                        snap.vjoy_slot_id = chosenSlot;
                        SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                    }

                    List<VJoySlotInfo> slotsAfterA = vj.ScanSlots();
                    if (!dualVjoy)
                    {
                        // 1-slot default: remove only an extra slot previously created by the Bridge; never touch user slots.
                        if (snap.fgs_vjoy_slot_created_by_fuc && snap.fgs_vjoy_slot_id >= 1 && snap.fgs_vjoy_slot_id != chosenSlot)
                        {
                            uint oldFgs = snap.fgs_vjoy_slot_id;
                            int oldStatus = VJoySlotInfo.VJD_STAT_UNKN;
                            foreach (VJoySlotInfo si in slotsAfterA)
                            {
                                if (si.Id == oldFgs)
                                {
                                    oldStatus = si.Status;
                                    break;
                                }
                            }

                            if (oldStatus == VJoySlotInfo.VJD_STAT_MISS)
                            {
                                SnapshotStore.ClearFgsSlotCreatedFlag(appDataDir);
                                snap.fgs_vjoy_slot_created_by_fuc = false;
                                snap.fgs_vjoy_slot_modified_by_fuc = false;
                                snap.fgs_vjoy_slot_id = 0;
                                rep.Emit(5, total, "vjoy-slot", "info", "Unused bridge FGS slot #" + oldFgs + " already absent (tracking cleared)", false, false);
                            }
                            else if (!File.Exists(cfgExe))
                            {
                                rep.Emit(5, total, "vjoy-slot", "warn", "vJoyConfig.exe missing; could not remove bridge FGS slot #" + oldFgs + " (rollback tracking preserved)", false, false);
                            }
                            else
                            {
                                int rc = RunProcess(cfgExe, "-d " + oldFgs, 20000);
                                if (rc == 0)
                                {
                                    bool confirmedMiss = false;
                                    int waitedMs = 0;
                                    while (waitedMs <= 5000)
                                    {
                                        List<VJoySlotInfo> check = vj.ScanSlots();
                                        int stNow = VJoySlotInfo.VJD_STAT_UNKN;
                                        foreach (VJoySlotInfo si in check)
                                        {
                                            if (si.Id == oldFgs)
                                            {
                                                stNow = si.Status;
                                                break;
                                            }
                                        }
                                        if (stNow == VJoySlotInfo.VJD_STAT_MISS)
                                        {
                                            confirmedMiss = true;
                                            break;
                                        }
                                        Thread.Sleep(250);
                                        waitedMs += 250;
                                    }

                                    if (confirmedMiss)
                                    {
                                        vjoyTopologyChanged = true;
                                        SnapshotStore.ClearFgsSlotCreatedFlag(appDataDir);
                                        snap.fgs_vjoy_slot_created_by_fuc = false;
                                        snap.fgs_vjoy_slot_modified_by_fuc = false;
                                        snap.fgs_vjoy_slot_id = 0;
                                        rep.Emit(5, total, "vjoy-slot", "ok", "Removed unused bridge-created FGS vJoy slot #" + oldFgs + " (1-slot default)", false, false);
                                    }
                                    else
                                    {
                                        rep.Emit(5, total, "vjoy-slot", "warn", "Bridge FGS slot #" + oldFgs + " still present after delete; rollback tracking preserved", false, false);
                                    }
                                }
                                else
                                {
                                    rep.Emit(5, total, "vjoy-slot", "warn", "Could not remove bridge FGS slot #" + oldFgs + " (exit=" + rc + "); rollback tracking preserved", false, false);
                                }
                            }
                        }

                        chosenFgsSlot = chosenSlot;
                        st.vjoy_slot_id = chosenSlot;
                        st.fgs_vjoy_slot_id = 0;
                        st.dual_vjoy_slots = false;
                        SnapshotStore.SaveState(appDataDir, st);
                        rep.Emit(5, total, "vjoy-slot", "ok", string.Format("Active vJoy mode: 1-slot default (Slot #{0} shared: FUC + solo FGS)", chosenSlot), false, false);
                    }
                    else
                    {
                        // Opt-in Dual-Slot mode: dedicated second vJoy slot for FrameGyroSteer
                        VJoySlotChoice fgsChoice = VJoyDynamicClient.ChooseFgsSlot(slotsAfterA, chosenSlot);
                        rep.Emit(5, total, "vjoy-slot", "info", "FGS: " + fgsChoice.Reason, false, false);
                        if (fgsChoice.Action == "full_error")
                            throw new Exception(fgsChoice.Reason);

                        chosenFgsSlot = fgsChoice.SlotId;
                        if (fgsChoice.Action == "create_free")
                        {
                            if (!File.Exists(cfgExe)) throw new Exception("vJoyConfig.exe not found at " + cfgExe);
                            int rc = RunProcess(cfgExe, string.Format("{0} -a x y z rx ry rz sl0 sl1 -b 32", chosenFgsSlot), 30000);
                            if (rc != 0) throw new Exception("vJoyConfig failed creating FGS slot #" + chosenFgsSlot + " (exit=" + rc + ")");
                            snap.fgs_vjoy_slot_id = chosenFgsSlot;
                            snap.fgs_vjoy_slot_created_by_fuc = true;
                            SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                            vjoyTopologyChanged = true;
                            Thread.Sleep(1000);
                        }
                        else
                        {
                            snap.fgs_vjoy_slot_id = chosenFgsSlot;
                            SnapshotStore.UpdateSnapshotAdditive(appDataDir, snap);
                        }

                        st.vjoy_slot_id = chosenSlot;
                        st.fgs_vjoy_slot_id = chosenFgsSlot;
                        st.dual_vjoy_slots = true;
                        SnapshotStore.SaveState(appDataDir, st);
                        rep.Emit(5, total, "vjoy-slot", "ok", string.Format("Active vJoy mode: Dual-Slot (FUC=#{0}, FGS=#{1})", chosenSlot, chosenFgsSlot), false, false);
                    }
                }

                // Step 6: Final non-game driver + DirectInput order probe (uses cached vJoyInterface.dll handle)
                Stopwatch sw = Stopwatch.StartNew();
                rep.Emit(6, total, "verify", "info", "Running final PC readiness probe...", false, false);
                using (var inj = new WindowsBridgeInjector(false, dualVjoy, appDataDir))
                {
                    inj.ReloadVJoySlots(chosenSlot, chosenFgsSlot);
                    PcReadinessSnapshot ready = SystemProbe.Collect(inj, chosenSlot, chosenFgsSlot, dualVjoy, appDataDir);
                    if (vjoyTopologyChanged && (!ready.VJoy.CompatibleReady || (dualVjoy && !ready.VJoy.FgsCompatibleReady) || !ready.DirectInput.OrderOk))
                    {
                        int waitedMs = 0;
                        while (waitedMs < 8000 && (!ready.VJoy.CompatibleReady || (dualVjoy && !ready.VJoy.FgsCompatibleReady) || !ready.DirectInput.OrderOk))
                        {
                            Thread.Sleep(250);
                            waitedMs += 250;
                            ready = SystemProbe.Collect(inj, chosenSlot, chosenFgsSlot, dualVjoy, appDataDir);
                        }
                    }
                    sw.Stop();
                    string modeSummary = dualVjoy
                        ? string.Format("vJoy FUC #{0} + FGS #{1} OK", chosenSlot, chosenFgsSlot)
                        : string.Format("vJoy Slot #{0} OK (1-slot)", chosenSlot);
                    string doneMsg = ready.AllReady
                        ? (string.Format("PC ready in {0} ms! ViGEmBus OK, {1}, DI={2}, Firewall OK.",
                            sw.ElapsedMilliseconds, modeSummary, ready.DirectInput.Detail) + (rebootSuggested ? " (Windows reboot recommended)" : ""))
                        : string.Format("Setup finished with warnings ({0} ms): FW={1}; ViGEm={2}; vJoy={3}; DI={4}",
                            sw.ElapsedMilliseconds, ready.Firewall.Detail, ready.ViGEm.Detail, ready.VJoy.Detail, ready.DirectInput.Detail);
                    rep.Emit(6, total, "complete", ready.AllReady ? "ok" : "warn", doneMsg, true, ready.AllReady);
                    return ready.AllReady ? 0 : 1;
                }
            }
            catch (Exception ex)
            {
                rep.Emit(total, total, "error", "error", ex.Message, true, false);
                return 1;
            }
            finally
            {
                if (Directory.Exists(tempDir))
                {
                    try { Directory.Delete(tempDir, true); } catch { }
                }
            }
        }

        private static int RunRollback(string appDataDir, Reporter rep)
        {
            const int total = 5;
            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
            string logsDir = SnapshotStore.LogsDir(appDataDir);
            var failures = new List<string>();

            try
            {
                RestoreSnapshot snap = SnapshotStore.LoadSnapshot(appDataDir);
                if (snap == null)
                {
                    rep.Emit(1, total, "rollback", "error", "No restore snapshot found on disk.", true, false);
                    return 2;
                }
                rep.Emit(1, total, "rollback", "info", "Loaded restore snapshot from " + snap.created_utc, false, false);

                // Step 2: vJoy rollback
                if (snap.vjoy_installed_by_fuc)
                {
                    string uStr, qStr;
                    if (FindUninstallEntry("vJoy", out uStr, out qStr))
                    {
                        string exe = VJoyDynamicClient.ExtractExePath(!string.IsNullOrEmpty(qStr) ? qStr : uStr);
                        string uLog = Path.Combine(logsDir, "vjoy-uninstall-" + stamp + ".log");
                        rep.Emit(2, total, "vjoy", "info", "Uninstalling vJoy (installed by FUC)...", false, false);
                        int rc = RunProcess(exe, string.Format("/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /LOG=\"{0}\"", uLog), 180000);
                        if (rc != 0 && rc != 3010)
                            failures.Add("vJoy uninstall exited " + rc);
                        else
                            rep.Emit(2, total, "vjoy", "ok", "Uninstalled vJoy (exit=" + rc + ")", false, false);
                    }
                    else
                    {
                        rep.Emit(2, total, "vjoy", "info", "vJoy already uninstalled", false, false);
                    }
                }
                else if (snap.vjoy_existed_before)
                {
                    string vjoyDir = VJoyDynamicClient.FindVJoyInstallDir() ?? @"C:\Program Files\vJoy";
                    string cfgExe = Path.Combine(vjoyDir, @"x64\vJoyConfig.exe");
                    bool needConfigOp = (snap.vjoy_slot_created_by_fuc && snap.vjoy_slot_id >= 1) ||
                                        snap.vjoy_slot_modified_by_fuc ||
                                        (snap.fgs_vjoy_slot_created_by_fuc && snap.fgs_vjoy_slot_id >= 1) ||
                                        snap.fgs_vjoy_slot_modified_by_fuc;

                    if (needConfigOp)
                    {
                        bool pnpFound, pnpEnabled;
                        int pnpErr;
                        string pnpId;
                        SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
                        if (pnpFound && !pnpEnabled)
                        {
                            string enDet;
                            SetVJoyEnabledState(true, out enDet);
                        }
                    }

                    if (snap.fgs_vjoy_slot_created_by_fuc && snap.fgs_vjoy_slot_id >= 1 && File.Exists(cfgExe))
                    {
                        int rc = RunProcess(cfgExe, "-d " + snap.fgs_vjoy_slot_id, 20000);
                        if (rc != 0) failures.Add("vJoyConfig -d " + snap.fgs_vjoy_slot_id + " (FGS) exited " + rc);
                        else rep.Emit(2, total, "vjoy", "ok", "Deleted FGS vJoy slot #" + snap.fgs_vjoy_slot_id + " created by Bridge", false, false);
                    }

                    if (snap.vjoy_slot_created_by_fuc && snap.vjoy_slot_id >= 1 && File.Exists(cfgExe))
                    {
                        int rc = RunProcess(cfgExe, "-d " + snap.vjoy_slot_id, 20000);
                        if (rc != 0) failures.Add("vJoyConfig -d " + snap.vjoy_slot_id + " exited " + rc);
                        else rep.Emit(2, total, "vjoy", "ok", "Deleted vJoy slot #" + snap.vjoy_slot_id + " created by FUC", false, false);
                    }

                    if ((snap.vjoy_slot_modified_by_fuc || snap.fgs_vjoy_slot_modified_by_fuc) && !string.IsNullOrEmpty(snap.vjoy_registry_backup_file))
                    {
                        string regFile = Path.Combine(appDataDir, snap.vjoy_registry_backup_file);
                        if (File.Exists(regFile))
                        {
                            int rc = RunProcess("reg.exe", "import \"" + regFile + "\"", 15000);
                            if (rc != 0) failures.Add("reg import vJoy backup exited " + rc);
                            else rep.Emit(2, total, "vjoy", "ok", "Restored original vJoy registry backup", false, false);
                        }
                    }

                    if (!snap.vjoy_pnp_enabled_before)
                    {
                        string disDet;
                        if (!SetVJoyEnabledState(false, out disDet))
                            failures.Add("Failed disabling vJoy back: " + disDet);
                        else
                            rep.Emit(2, total, "vjoy", "ok", "Restored vJoy back to original Disabled state", false, false);
                    }
                    else
                    {
                        rep.Emit(2, total, "vjoy", "ok", "Pre-existing vJoy preserved in Enabled state", false, false);
                    }
                }
                else
                {
                    rep.Emit(2, total, "vjoy", "info", "vJoy unchanged", false, false);
                }

                // Step 3: ViGEmBus rollback
                if (snap.vigem_installed_by_fuc)
                {
                    string uStr, qStr;
                    if (FindUninstallEntry("ViGEm", out uStr, out qStr))
                    {
                        string guid = ExtractMsiGuid(uStr);
                        if (!string.IsNullOrEmpty(guid))
                        {
                            string uLog = Path.Combine(logsDir, "vigem-uninstall-" + stamp + ".log");
                            rep.Emit(3, total, "vigem", "info", "Uninstalling ViGEmBus (installed by FUC)...", false, false);
                            int rc = RunProcess("msiexec.exe", string.Format("/x {0} /qn /norestart /L*V \"{1}\"", guid, uLog), 180000);
                            if (rc != 0 && rc != 3010) failures.Add("ViGEmBus uninstall exited " + rc);
                            else rep.Emit(3, total, "vigem", "ok", "Uninstalled ViGEmBus (exit=" + rc + ")", false, false);
                        }
                        else
                        {
                            failures.Add("Could not parse ViGEmBus MSI product GUID from " + uStr);
                        }
                    }
                    else
                    {
                        rep.Emit(3, total, "vigem", "info", "ViGEmBus already uninstalled", false, false);
                    }
                }
                else if (snap.vigem_existed_before && !snap.vigem_service_was_running)
                {
                    string sDet;
                    if (!EnsureServiceState("ViGEmBus", false, out sDet))
                        failures.Add(sDet);
                    else
                        rep.Emit(3, total, "vigem", "ok", "Stopped pre-existing ViGEmBus service (kept installed)", false, false);
                }
                else
                {
                    rep.Emit(3, total, "vigem", "ok", "Pre-existing ViGEmBus left untouched", false, false);
                }

                // Step 4: Firewall & Autostart rollback
                if (!snap.firewall_rule_existed_before)
                {
                    string fwDet;
                    if (!RemoveFirewallRule(snap.firewall_rule_name, out fwDet))
                        failures.Add(fwDet);
                    else
                        rep.Emit(4, total, "firewall", "ok", fwDet, false, false);
                }
                else
                {
                    rep.Emit(4, total, "firewall", "ok", "Pre-existing Firewall rule preserved", false, false);
                }

                if (!snap.autostart_existed_before)
                    RemoveAutostart();

                // Step 5: Archive snapshot ONLY if all steps succeeded
                if (failures.Count == 0)
                {
                    SnapshotStore.ArchiveAndClearSnapshot(appDataDir);
                    LauncherState st = SnapshotStore.LoadState(appDataDir);
                    st.vjoy_slot_id = 1;
                    st.fgs_vjoy_slot_id = 0;
                    st.dual_vjoy_slots = false;
                    SnapshotStore.SaveState(appDataDir, st);
                    rep.Emit(5, total, "complete", "ok", "Original PC state restored cleanly. Snapshot archived to logs.", true, true);
                    return 0;
                }
                else
                {
                    string joined = string.Join("; ", failures.ToArray());
                    rep.Emit(5, total, "error", "error", "Rollback had errors (snapshot kept on disk): " + joined, true, false);
                    return 1;
                }
            }
            catch (Exception ex)
            {
                rep.Emit(total, total, "error", "error", "Rollback failed (snapshot kept): " + ex.Message, true, false);
                return 1;
            }
        }

        private static int RunToggleVJoy(string appDataDir, Reporter rep)
        {
            const int total = 2;
            try
            {
                EnsureInitialSnapshot(appDataDir, rep, 1, total);
                bool pnpFound, pnpEnabled;
                int pnpErr;
                string pnpId;
                SystemProbe.QueryVJoyPnp(out pnpFound, out pnpEnabled, out pnpErr, out pnpId);
                bool targetEnable = !pnpEnabled;
                string det;
                bool ok = SetVJoyEnabledState(targetEnable, out det);
                rep.Emit(2, total, "complete", ok ? "ok" : "error", det, true, ok);
                return ok ? 0 : 1;
            }
            catch (Exception ex)
            {
                rep.Emit(total, total, "error", "error", ex.Message, true, false);
                return 1;
            }
        }

        public static int RunAdminOp(string op, string progressPath, string appDataOverride)
        {
            return RunAdminOp(op, progressPath, appDataOverride, null);
        }

        public static int RunAdminOp(string op, string progressPath, string appDataOverride, bool? dualVjoyOverride)
        {
            string appDataDir = string.IsNullOrEmpty(appDataOverride) ? SnapshotStore.DefaultAppDataDir() : appDataOverride;
            SnapshotStore.EnsureDirs(appDataDir);
            string logPath = Path.Combine(SnapshotStore.LogsDir(appDataDir),
                "admin-op-" + (op ?? "unknown") + "-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".log");
            var rep = new Reporter(progressPath, logPath);

            if (!WindowsBridgeInjector.CheckElevated())
            {
                rep.Emit(1, 1, "error", "error", "Administrator privileges required for --admin-op " + op, true, false);
                return 2;
            }

            if (string.Equals(op, "setup", StringComparison.OrdinalIgnoreCase))
                return RunSetup(appDataDir, rep, dualVjoyOverride);
            if (string.Equals(op, "rollback", StringComparison.OrdinalIgnoreCase))
                return RunRollback(appDataDir, rep);
            if (string.Equals(op, "toggle-vjoy", StringComparison.OrdinalIgnoreCase))
                return RunToggleVJoy(appDataDir, rep);

            rep.Emit(1, 1, "error", "error", "Unknown --admin-op: " + op, true, false);
            return 2;
        }
    }
}
