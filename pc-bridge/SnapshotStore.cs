using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace FucPcBridge
{
    public sealed class RestoreSnapshot
    {
        public int schema_version;
        public string created_utc;
        public string firewall_rule_name;
        public bool firewall_rule_existed_before;
        public bool vigem_existed_before;
        public bool vigem_service_was_running;
        public bool vigem_installed_by_fuc;
        public bool vjoy_existed_before;
        public bool vjoy_pnp_enabled_before;
        public bool vjoy_service_was_running;
        public bool vjoy_installed_by_fuc;
        public string vjoy_registry_backup_file;
        public uint vjoy_slot_id;
        public bool vjoy_slot_created_by_fuc;
        public bool vjoy_slot_modified_by_fuc;
        public uint fgs_vjoy_slot_id;
        public bool fgs_vjoy_slot_created_by_fuc;
        public bool fgs_vjoy_slot_modified_by_fuc;
        public bool autostart_existed_before;

        public RestoreSnapshot()
        {
            schema_version = 1;
            firewall_rule_name = SystemProbe.FirewallRuleName;
            created_utc = "";
            vjoy_registry_backup_file = "";
        }
    }

    public sealed class LauncherState
    {
        public uint vjoy_slot_id;
        public uint fgs_vjoy_slot_id;
        public bool dual_vjoy_slots;
        public int port;

        public LauncherState()
        {
            vjoy_slot_id = 1;
            fgs_vjoy_slot_id = 0;
            dual_vjoy_slots = false;
            port = BridgeEngine.DefaultPort;
        }
    }

    public static class SnapshotStore
    {
        public const string SnapshotFileName = "pc-restore-snapshot.json";
        public const string StateFileName = "pc-bridge-state.json";
        public const string VJoyRegBackupFileName = "vjoy-parameters-backup.reg";

        public static string DefaultAppDataDir()
        {
            string root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrEmpty(root))
                root = AppDomain.CurrentDomain.BaseDirectory;
            return Path.Combine(root, "FrameUniversalCockpit");
        }

        public static string LogsDir(string appDataDir)
        {
            string baseDir = string.IsNullOrEmpty(appDataDir) ? DefaultAppDataDir() : appDataDir;
            return Path.Combine(baseDir, "logs");
        }

        public static void EnsureDirs(string appDataDir)
        {
            string baseDir = string.IsNullOrEmpty(appDataDir) ? DefaultAppDataDir() : appDataDir;
            Directory.CreateDirectory(baseDir);
            Directory.CreateDirectory(Path.Combine(baseDir, "logs"));
        }

        public static string SnapshotPath(string appDataDir)
        {
            string baseDir = string.IsNullOrEmpty(appDataDir) ? DefaultAppDataDir() : appDataDir;
            return Path.Combine(baseDir, SnapshotFileName);
        }

        public static string StatePath(string appDataDir)
        {
            string baseDir = string.IsNullOrEmpty(appDataDir) ? DefaultAppDataDir() : appDataDir;
            return Path.Combine(baseDir, StateFileName);
        }

        public static string VJoyBackupPath(string appDataDir)
        {
            string baseDir = string.IsNullOrEmpty(appDataDir) ? DefaultAppDataDir() : appDataDir;
            return Path.Combine(baseDir, VJoyRegBackupFileName);
        }

        public static bool HasSnapshot(string appDataDir)
        {
            return File.Exists(SnapshotPath(appDataDir));
        }

        private static void WriteAtomicUtf8(string targetPath, string content)
        {
            string dir = Path.GetDirectoryName(targetPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string tmp = targetPath + ".tmp." + Process.GetCurrentProcess().Id;
            File.WriteAllText(tmp, content, new UTF8Encoding(false));
            if (File.Exists(targetPath))
            {
                try
                {
                    File.Replace(tmp, targetPath, null);
                    return;
                }
                catch
                {
                    File.Delete(targetPath);
                }
            }
            File.Move(tmp, targetPath);
        }

        public static RestoreSnapshot LoadSnapshot(string appDataDir)
        {
            string p = SnapshotPath(appDataDir);
            if (!File.Exists(p)) return null;
            try
            {
                string raw = File.ReadAllText(p, Encoding.UTF8);
                var js = new JavaScriptSerializer();
                return js.Deserialize<RestoreSnapshot>(raw);
            }
            catch
            {
                return null;
            }
        }

        public static bool SaveSnapshotOnce(string appDataDir, RestoreSnapshot snap)
        {
            EnsureDirs(appDataDir);
            string p = SnapshotPath(appDataDir);
            if (File.Exists(p)) return false;
            if (string.IsNullOrEmpty(snap.created_utc))
                snap.created_utc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
            var js = new JavaScriptSerializer();
            WriteAtomicUtf8(p, js.Serialize(snap) + "\n");
            return true;
        }

        public static void UpdateSnapshotAdditive(string appDataDir, RestoreSnapshot updates)
        {
            RestoreSnapshot existing = LoadSnapshot(appDataDir);
            if (existing == null)
            {
                SaveSnapshotOnce(appDataDir, updates);
                return;
            }
            // Strictly preserve all *_before original fields; merge only FUC-caused mutations.
            existing.vigem_installed_by_fuc = existing.vigem_installed_by_fuc || updates.vigem_installed_by_fuc;
            existing.vjoy_installed_by_fuc = existing.vjoy_installed_by_fuc || updates.vjoy_installed_by_fuc;
            existing.vjoy_slot_created_by_fuc = existing.vjoy_slot_created_by_fuc || updates.vjoy_slot_created_by_fuc;
            existing.vjoy_slot_modified_by_fuc = existing.vjoy_slot_modified_by_fuc || updates.vjoy_slot_modified_by_fuc;
            if (updates.vjoy_slot_id >= 1 && updates.vjoy_slot_id <= 16)
                existing.vjoy_slot_id = updates.vjoy_slot_id;
            existing.fgs_vjoy_slot_created_by_fuc = existing.fgs_vjoy_slot_created_by_fuc || updates.fgs_vjoy_slot_created_by_fuc;
            existing.fgs_vjoy_slot_modified_by_fuc = existing.fgs_vjoy_slot_modified_by_fuc || updates.fgs_vjoy_slot_modified_by_fuc;
            if (updates.fgs_vjoy_slot_id >= 1 && updates.fgs_vjoy_slot_id <= 16)
                existing.fgs_vjoy_slot_id = updates.fgs_vjoy_slot_id;
            if (string.IsNullOrEmpty(existing.vjoy_registry_backup_file) && !string.IsNullOrEmpty(updates.vjoy_registry_backup_file))
                existing.vjoy_registry_backup_file = updates.vjoy_registry_backup_file;

            var js = new JavaScriptSerializer();
            WriteAtomicUtf8(SnapshotPath(appDataDir), js.Serialize(existing) + "\n");
        }

        public static void ClearFgsSlotCreatedFlag(string appDataDir)
        {
            RestoreSnapshot existing = LoadSnapshot(appDataDir);
            if (existing == null) return;
            // Preserve all immutable *_before and FUC fields verbatim; clear only deleted FGS slot tracking.
            existing.fgs_vjoy_slot_created_by_fuc = false;
            existing.fgs_vjoy_slot_modified_by_fuc = false;
            existing.fgs_vjoy_slot_id = 0;
            var js = new JavaScriptSerializer();
            WriteAtomicUtf8(SnapshotPath(appDataDir), js.Serialize(existing) + "\n");
        }

        public static uint GetBridgeOwnedExtraFgsSlotId(string appDataDir, uint activeFucSlot)
        {
            RestoreSnapshot snap = LoadSnapshot(appDataDir);
            if (snap != null && snap.fgs_vjoy_slot_created_by_fuc &&
                snap.fgs_vjoy_slot_id >= 1 && snap.fgs_vjoy_slot_id <= 16 &&
                snap.fgs_vjoy_slot_id != activeFucSlot)
            {
                return snap.fgs_vjoy_slot_id;
            }
            return 0;
        }

        public static bool ExportVJoyRegistryBackupOnce(string appDataDir, out string detail)
        {
            EnsureDirs(appDataDir);
            string outFile = VJoyBackupPath(appDataDir);
            if (File.Exists(outFile) && new FileInfo(outFile).Length > 0)
            {
                detail = "Existing vJoy registry backup preserved";
                return true;
            }
            bool keyExists = false;
            try
            {
                using (RegistryKey rk = Registry.LocalMachine.OpenSubKey(SystemProbe.VJoyRegParametersPath, false))
                {
                    keyExists = (rk != null);
                }
            }
            catch { }

            if (!keyExists)
            {
                detail = "vJoy registry key absent (no pre-existing config)";
                return false;
            }

            try
            {
                var psi = new ProcessStartInfo("reg.exe",
                    string.Format("export \"HKLM\\{0}\" \"{1}\" /y", SystemProbe.VJoyRegParametersPath, outFile));
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                using (Process p = Process.Start(psi))
                {
                    p.WaitForExit(15000);
                    if (p.ExitCode == 0 && File.Exists(outFile) && new FileInfo(outFile).Length > 0)
                    {
                        detail = "Exported vJoy registry backup (" + new FileInfo(outFile).Length + " bytes)";
                        return true;
                    }
                    detail = "reg.exe export exited with code " + p.ExitCode;
                    return false;
                }
            }
            catch (Exception ex)
            {
                detail = "reg.exe export error: " + ex.Message;
                return false;
            }
        }

        public static void ArchiveAndClearSnapshot(string appDataDir)
        {
            EnsureDirs(appDataDir);
            string p = SnapshotPath(appDataDir);
            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
            if (File.Exists(p))
            {
                string dest = Path.Combine(LogsDir(appDataDir), "restored-snapshot-" + stamp + ".json");
                File.Copy(p, dest, true);
                File.Delete(p);
            }
            string reg = VJoyBackupPath(appDataDir);
            if (File.Exists(reg))
            {
                string destReg = Path.Combine(LogsDir(appDataDir), "restored-vjoy-" + stamp + ".reg");
                File.Copy(reg, destReg, true);
                File.Delete(reg);
            }
        }

        public static LauncherState LoadState(string appDataDir)
        {
            string p = StatePath(appDataDir);
            if (!File.Exists(p)) return new LauncherState();
            try
            {
                var js = new JavaScriptSerializer();
                LauncherState st = js.Deserialize<LauncherState>(File.ReadAllText(p, Encoding.UTF8));
                if (st == null) return new LauncherState();
                if (st.vjoy_slot_id < 1 || st.vjoy_slot_id > 16) st.vjoy_slot_id = 1;
                if (st.dual_vjoy_slots)
                {
                    if (st.fgs_vjoy_slot_id < 1 || st.fgs_vjoy_slot_id > 16 || st.fgs_vjoy_slot_id == st.vjoy_slot_id)
                        st.fgs_vjoy_slot_id = (st.vjoy_slot_id == 2u) ? 1u : 2u;
                }
                else
                {
                    st.fgs_vjoy_slot_id = 0;
                }
                if (st.port <= 0) st.port = BridgeEngine.DefaultPort;
                return st;
            }
            catch
            {
                return new LauncherState();
            }
        }

        public static void SaveState(string appDataDir, LauncherState st)
        {
            EnsureDirs(appDataDir);
            var js = new JavaScriptSerializer();
            WriteAtomicUtf8(StatePath(appDataDir), js.Serialize(st) + "\n");
        }

        public static List<string> BuildRollbackSummary(RestoreSnapshot snap)
        {
            var items = new List<string>();
            if (snap == null)
            {
                items.Add("No restore snapshot found.");
                return items;
            }

            if (snap.vjoy_installed_by_fuc)
            {
                items.Add("Uninstall vJoy driver (installed by FUC)");
            }
            else if (snap.vjoy_existed_before)
            {
                if (snap.vjoy_slot_created_by_fuc && snap.vjoy_slot_id >= 1)
                    items.Add(string.Format("Delete vJoy slot #{0} created by FUC (keep your existing slots)", snap.vjoy_slot_id));
                if (snap.fgs_vjoy_slot_created_by_fuc && snap.fgs_vjoy_slot_id >= 1)
                    items.Add(string.Format("Delete vJoy slot #{0} created for FGS Gyro (keep your existing slots)", snap.fgs_vjoy_slot_id));
                if ((snap.vjoy_slot_modified_by_fuc || snap.fgs_vjoy_slot_modified_by_fuc) && !string.IsNullOrEmpty(snap.vjoy_registry_backup_file))
                    items.Add("Restore original vJoy registry parameters from backup");
                if (!snap.vjoy_pnp_enabled_before)
                    items.Add("Disable vJoy driver back to its original Disabled state");
                if (!snap.vjoy_slot_created_by_fuc && !snap.vjoy_slot_modified_by_fuc &&
                    !snap.fgs_vjoy_slot_created_by_fuc && !snap.fgs_vjoy_slot_modified_by_fuc &&
                    snap.vjoy_pnp_enabled_before)
                    items.Add("Keep pre-existing vJoy untouched (no Bridge changes were made)");
            }

            if (snap.vigem_installed_by_fuc)
            {
                items.Add("Uninstall ViGEmBus driver (installed by FUC)");
            }
            else if (snap.vigem_existed_before)
            {
                if (!snap.vigem_service_was_running)
                    items.Add("Stop pre-existing ViGEmBus service (keep driver installed)");
                else
                    items.Add("Keep pre-existing ViGEmBus driver untouched");
            }

            if (!snap.firewall_rule_existed_before)
            {
                string rule = string.IsNullOrEmpty(snap.firewall_rule_name) ? SystemProbe.FirewallRuleName : snap.firewall_rule_name;
                items.Add("Remove Windows Firewall rule '" + rule + "'");
            }

            if (!snap.autostart_existed_before)
            {
                items.Add("Remove FUC PC Bridge Windows autostart entry (if enabled)");
            }

            return items;
        }

        public static string ComputeFileSha256(string path)
        {
            using (var sha = SHA256.Create())
            using (var fs = File.OpenRead(path))
            {
                byte[] hash = sha.ComputeHash(fs);
                var sb = new StringBuilder(64);
                for (int i = 0; i < hash.Length; i++)
                    sb.Append(hash[i].ToString("x2"));
                return sb.ToString();
            }
        }

        public static bool VerifyPinnedFile(string path, long expectedBytes, string expectedSha256, out string error)
        {
            error = "";
            if (!File.Exists(path))
            {
                error = "File not found: " + path;
                return false;
            }
            long actualBytes = new FileInfo(path).Length;
            if (actualBytes != expectedBytes)
            {
                error = string.Format("Size mismatch for {0}: expected {1} bytes, got {2}",
                    Path.GetFileName(path), expectedBytes, actualBytes);
                return false;
            }
            string actualSha = ComputeFileSha256(path);
            if (!string.Equals(actualSha, expectedSha256, StringComparison.OrdinalIgnoreCase))
            {
                error = string.Format("SHA-256 mismatch for {0}: expected {1}, got {2}",
                    Path.GetFileName(path), expectedSha256, actualSha);
                return false;
            }
            return true;
        }
    }
}
