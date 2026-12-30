using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;

namespace FucPcBridge
{
    internal static class Theme
    {
        public static readonly Color BgWindow   = Color.FromArgb(24, 27, 32);    // #181B20
        public static readonly Color BgCard     = Color.FromArgb(32, 37, 45);    // #20252D
        public static readonly Color BgControl  = Color.FromArgb(42, 48, 58);    // #2A303A
        public static readonly Color BgHover    = Color.FromArgb(52, 60, 72);    // #343C48
        public static readonly Color BgLog      = Color.FromArgb(20, 23, 28);    // #14171C
        public static readonly Color Border     = Color.FromArgb(62, 71, 86);    // #3E4756
        public static readonly Color TextMain   = Color.FromArgb(238, 242, 248); // #EEF2F8
        public static readonly Color TextSub    = Color.FromArgb(168, 180, 196); // #A8B4C4
        public static readonly Color TextMuted  = Color.FromArgb(152, 164, 181); // #98A4B5 (5.25:1 on BgControl)

        public static readonly Color AccentCyan   = Color.FromArgb(156, 216, 245); // #9CD8F5
        public static readonly Color AccentCyanFg = Color.FromArgb(20, 24, 30);    // #14181E
        public static readonly Color OkGreen      = Color.FromArgb(134, 228, 179); // #86E4B3
        public static readonly Color OkGreenFg    = Color.FromArgb(16, 26, 21);    // #101A15
        public static readonly Color WarnAmber    = Color.FromArgb(244, 191, 128); // #F4BF80
        public static readonly Color WarnAmberFg  = Color.FromArgb(28, 22, 12);    // #1C160C
        public static readonly Color ErrRose      = Color.FromArgb(255, 121, 125); // #FF797D
        public static readonly Color ErrRoseFg    = Color.FromArgb(30, 16, 17);    // #1E1011
        public static readonly Color IdleGray     = Color.FromArgb(130, 141, 156); // #828D9C
    }

    internal sealed class StatusDot : Control
    {
        private Color _dotColor = Theme.IdleGray;

        public StatusDot()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint, true);
            Size = new Size(12, 12);
            TabStop = false;
        }

        public Color DotColor
        {
            get { return _dotColor; }
            set
            {
                if (_dotColor != value)
                {
                    _dotColor = value;
                    Invalidate();
                }
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (var br = new SolidBrush(_dotColor))
            {
                e.Graphics.FillEllipse(br, 1, 1, Width - 3, Height - 3);
            }
        }
    }

    internal sealed class FlatProgressBar : Control
    {
        private int _percent;
        private Color _fillColor = Theme.AccentCyan;

        public FlatProgressBar()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint, true);
            Height = 8;
            TabStop = false;
        }

        public int Percent
        {
            get { return _percent; }
            set
            {
                int clamped = Math.Max(0, Math.Min(100, value));
                if (_percent != clamped)
                {
                    _percent = clamped;
                    Invalidate();
                }
            }
        }

        public Color FillColor
        {
            get { return _fillColor; }
            set
            {
                if (_fillColor != value)
                {
                    _fillColor = value;
                    Invalidate();
                }
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            using (var bg = new SolidBrush(Theme.BgLog))
                e.Graphics.FillRectangle(bg, ClientRectangle);
            int w = (int)Math.Round((Width - 2) * (_percent / 100.0));
            if (w > 0)
            {
                using (var fg = new SolidBrush(_fillColor))
                    e.Graphics.FillRectangle(fg, 1, 1, w, Math.Max(1, Height - 2));
            }
            using (var pen = new Pen(Theme.Border))
                e.Graphics.DrawRectangle(pen, 0, 0, Width - 1, Height - 1);
        }
    }

    internal sealed class DarkButton : Button
    {
        private Color _borderColor = Theme.Border;
        private bool _hovering;

        public DarkButton()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint, true);
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            Cursor = Cursors.Hand;
        }

        public Color BorderColor
        {
            get { return _borderColor; }
            set { _borderColor = value; Invalidate(); }
        }

        protected override void OnMouseEnter(EventArgs e)
        {
            _hovering = true;
            base.OnMouseEnter(e);
            Invalidate();
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            _hovering = false;
            base.OnMouseLeave(e);
            Invalidate();
        }

        protected override void OnEnabledChanged(EventArgs e)
        {
            base.OnEnabledChanged(e);
            Cursor = Enabled ? Cursors.Hand : Cursors.Default;
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Color bg = Enabled ? (_hovering ? ControlPaint.Light(BackColor, 0.08f) : BackColor) : Color.FromArgb(36, 41, 50);
            Color fg = Enabled ? ForeColor : Theme.TextMuted;
            Color bd = Focused ? Theme.AccentCyan : (Enabled ? _borderColor : Color.FromArgb(54, 62, 74));

            using (var br = new SolidBrush(bg))
                e.Graphics.FillRectangle(br, ClientRectangle);
            using (var pen = new Pen(bd, Focused ? 2f : 1f))
                e.Graphics.DrawRectangle(pen, 0, 0, Width - 1, Height - 1);

            TextRenderer.DrawText(
                e.Graphics, Text, Font, ClientRectangle, fg,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine
            );
        }
    }

    internal sealed class RollbackConfirmDialog : Form
    {
        public RollbackConfirmDialog(RestoreSnapshot snap)
        {
            Text = "Restore Original PC State";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MaximizeBox = false;
            MinimizeBox = false;
            ShowInTaskbar = false;
            BackColor = Theme.BgWindow;
            ForeColor = Theme.TextMain;
            Font = new Font("Segoe UI", 9.5f);
            ClientSize = new Size(520, 320);
            HandleCreated += delegate { MainForm.TryEnableDarkTitleBar(Handle); };

            var lblTitle = new Label {
                Text = "Restore PC to its pre-FUC state?",
                Font = new Font("Segoe UI", 12f, FontStyle.Bold),
                ForeColor = Theme.TextMain,
                Location = new Point(20, 16),
                AutoSize = true
            };

            string created = (snap != null && !string.IsNullOrEmpty(snap.created_utc)) ? snap.created_utc : "unknown";
            var lblSub = new Label {
                Text = "Snapshot captured before first FUC change (" + created + "). Actions to run:",
                Font = new Font("Segoe UI", 9f),
                ForeColor = Theme.TextSub,
                Location = new Point(20, 44),
                Size = new Size(480, 22)
            };

            var listPanel = new Panel {
                Location = new Point(20, 74),
                Size = new Size(480, 174),
                BackColor = Theme.BgCard,
                Padding = new Padding(12)
            };
            listPanel.Paint += delegate(object s, PaintEventArgs pe) {
                using (var pen = new Pen(Theme.Border))
                    pe.Graphics.DrawRectangle(pen, 0, 0, listPanel.Width - 1, listPanel.Height - 1);
            };

            List<string> lines = SnapshotStore.BuildRollbackSummary(snap);
            int y = 12;
            foreach (string line in lines)
            {
                var item = new Label {
                    Text = "- " + line,
                    ForeColor = Theme.TextMain,
                    Font = new Font("Segoe UI", 9.2f),
                    Location = new Point(14, y),
                    Size = new Size(452, 24)
                };
                listPanel.Controls.Add(item);
                y += 26;
                if (y > 144) break;
            }

            var btnCancel = CreateButton("Cancel", new Point(236, 266), new Size(106, 36), Theme.BgControl, Theme.TextMain, Theme.Border);
            btnCancel.DialogResult = DialogResult.Cancel;

            var btnConfirm = CreateButton("Confirm Restore", new Point(352, 266), new Size(148, 36), Theme.ErrRose, Theme.ErrRoseFg, Theme.ErrRose);
            btnConfirm.DialogResult = DialogResult.OK;

            Controls.Add(lblTitle);
            Controls.Add(lblSub);
            Controls.Add(listPanel);
            Controls.Add(btnCancel);
            Controls.Add(btnConfirm);

            AcceptButton = btnConfirm;
            CancelButton = btnCancel;
        }

        internal static DarkButton CreateButton(string text, Point loc, Size size, Color back, Color fore, Color border)
        {
            var b = new DarkButton {
                Text = text,
                Location = loc,
                Size = size,
                BackColor = back,
                ForeColor = fore,
                BorderColor = border,
                Font = new Font("Segoe UI", 9.2f, FontStyle.Bold)
            };
            return b;
        }
    }

    public sealed class MainForm : Form
    {
        private const string RunRegPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string RunValueName = "FUCPCBridge";

        private readonly WindowsBridgeInjector _injector;
        private readonly UdpBridgeRunner _runner;
        private readonly Action _onExplicitExit;
        private readonly string _appDataDir;

        private readonly Label _lblHeaderState;
        private readonly StatusDot _dotFuc;
        private readonly Label _lblFucState;
        private readonly Label _lblChanKb;
        private readonly Label _lblChanPad;
        private readonly Label _lblChanJoy;
        private readonly StatusDot _dotFgs;
        private readonly Label _lblFgsState;
        private readonly Label _lblChanFgs;
        private readonly Label _lblLanIp;
        private readonly DarkButton _btnCopyIp;
        private readonly DarkButton _btnToTray;

        private readonly StatusDot _dotFw;
        private readonly Label _lblFwDetail;
        private readonly StatusDot _dotKb;
        private readonly Label _lblKbDetail;
        private readonly DarkButton _btnRestartAdmin;
        private readonly StatusDot _dotPad;
        private readonly Label _lblPadDetail;
        private readonly StatusDot _dotJoy;
        private readonly Label _lblJoyTitle;
        private readonly Label _lblJoyDetail;
        private readonly DarkButton _btnToggleVjoy;

        private readonly DarkButton _btnPrepare;
        private readonly DarkButton _btnVerify;
        private readonly DarkButton _btnRollback;
        private readonly DarkButton _btnRescan;

        private readonly Label _lblProgressTitle;
        private readonly FlatProgressBar _progressBar;
        private readonly TextBox _txtLog;
        private readonly CheckBox _chkDualVjoy;
        private readonly CheckBox _chkAutostart;
        private readonly DarkButton _btnOpenLogs;
        private readonly DarkButton _btnExit;

        private readonly System.Windows.Forms.Timer _pollTimer;

        private PcReadinessSnapshot _lastProbe;
        private Process _adminProc;
        private string _adminOpName;
        private string _adminProgressFile;
        private int _adminProgressSeen;
        private bool _allowRealClose;
        private bool _wasConnected;
        private bool _wasConflict;
        private bool _suppressDualCheck;
        private bool _demoMode;

        public PcReadinessSnapshot LastProbe { get { return _lastProbe; } }

        public MainForm(WindowsBridgeInjector injector, UdpBridgeRunner runner, Action onExplicitExit)
        {
            _injector = injector;
            _runner = runner;
            _onExplicitExit = onExplicitExit;
            _appDataDir = (_injector != null && !string.IsNullOrEmpty(_injector.AppDataDir))
                ? _injector.AppDataDir
                : SnapshotStore.DefaultAppDataDir();

            Text = "Frame PC Bridge";
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            BackColor = Theme.BgWindow;
            ForeColor = Theme.TextMain;
            Font = new Font("Segoe UI", 9.5f);
            ClientSize = new Size(700, 684);
            Icon = CreateAppIcon();
            HandleCreated += delegate { TryEnableDarkTitleBar(Handle); };

            // 1. Header panel
            var pnlHeader = new Panel {
                Location = new Point(0, 0),
                Size = new Size(700, 74),
                BackColor = Theme.BgCard
            };
            pnlHeader.Paint += delegate(object s, PaintEventArgs pe) {
                using (var pen = new Pen(Theme.Border))
                    pe.Graphics.DrawLine(pen, 0, pnlHeader.Height - 1, pnlHeader.Width, pnlHeader.Height - 1);
            };

            var lblTitle = new Label {
                Text = "Frame PC Bridge",
                Font = new Font("Segoe UI", 14f, FontStyle.Bold),
                ForeColor = Theme.TextMain,
                Location = new Point(20, 12),
                AutoSize = true
            };

            _lblHeaderState = new Label {
                Text = "Checking PC...",
                Font = new Font("Segoe UI", 8.8f, FontStyle.Bold),
                ForeColor = Theme.AccentCyanFg,
                BackColor = Theme.AccentCyan,
                Location = new Point(188, 16),
                Padding = new Padding(8, 3, 8, 3),
                AutoSize = true
            };

            _lblLanIp = new Label {
                Text = "LAN IP: detecting... | UDP " + (_runner != null ? _runner.ListenPort : BridgeEngine.DefaultPort),
                Font = new Font("Segoe UI", 8.8f),
                ForeColor = Theme.TextSub,
                Location = new Point(21, 44),
                Size = new Size(480, 20)
            };

            _btnCopyIp = RollbackConfirmDialog.CreateButton("Copy IP", new Point(518, 20), new Size(78, 32), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnCopyIp.Font = new Font("Segoe UI", 8.8f, FontStyle.Regular);
            _btnCopyIp.TabIndex = 0;
            _btnCopyIp.Click += OnCopyIp;

            _btnToTray = RollbackConfirmDialog.CreateButton("To Tray", new Point(604, 20), new Size(76, 32), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnToTray.Font = new Font("Segoe UI", 8.8f, FontStyle.Regular);
            _btnToTray.TabIndex = 1;
            _btnToTray.Click += delegate { Hide(); };

            pnlHeader.Controls.Add(lblTitle);
            pnlHeader.Controls.Add(_lblHeaderState);
            pnlHeader.Controls.Add(_lblLanIp);
            pnlHeader.Controls.Add(_btnCopyIp);
            pnlHeader.Controls.Add(_btnToTray);
            Controls.Add(pnlHeader);

            // 1b. Dual-client live status strip (FUC Cockpit + FGS Gyro)
            var pnlClients = MakeCard(new Point(20, 86), new Size(660, 42));
            _dotFuc = new StatusDot { Location = new Point(14, 15) };
            var lblFucTitle = new Label {
                Text = "FUC Cockpit",
                Font = new Font("Segoe UI", 8.8f, FontStyle.Bold),
                ForeColor = Theme.TextMain,
                Location = new Point(32, 12),
                AutoSize = true
            };
            _lblFucState = new Label {
                Text = "Idle",
                Font = new Font("Segoe UI", 8.4f),
                ForeColor = Theme.TextSub,
                Location = new Point(116, 13),
                Size = new Size(92, 18)
            };
            _lblChanKb = MakeChannelPill("KB", new Point(210, 11));
            _lblChanPad = MakeChannelPill("PAD", new Point(244, 11));
            _lblChanJoy = MakeChannelPill("J#1", new Point(288, 11));

            var divClients = new Panel {
                Location = new Point(342, 8),
                Size = new Size(1, 26),
                BackColor = Theme.Border
            };

            _dotFgs = new StatusDot { Location = new Point(356, 15) };
            var lblFgsTitle = new Label {
                Text = "FGS Gyro",
                Font = new Font("Segoe UI", 8.8f, FontStyle.Bold),
                ForeColor = Theme.TextMain,
                Location = new Point(374, 12),
                AutoSize = true
            };
            _lblFgsState = new Label {
                Text = "Idle",
                Font = new Font("Segoe UI", 8.4f),
                ForeColor = Theme.TextSub,
                Location = new Point(442, 13),
                Size = new Size(124, 18)
            };
            _lblChanFgs = MakeChannelPill("JOY #2", new Point(572, 11));

            pnlClients.Controls.Add(_dotFuc);
            pnlClients.Controls.Add(lblFucTitle);
            pnlClients.Controls.Add(_lblFucState);
            pnlClients.Controls.Add(_lblChanKb);
            pnlClients.Controls.Add(_lblChanPad);
            pnlClients.Controls.Add(_lblChanJoy);
            pnlClients.Controls.Add(divClients);
            pnlClients.Controls.Add(_dotFgs);
            pnlClients.Controls.Add(lblFgsTitle);
            pnlClients.Controls.Add(_lblFgsState);
            pnlClients.Controls.Add(_lblChanFgs);
            Controls.Add(pnlClients);

            // 2. Readiness checklist card
            var pnlChecks = MakeCard(new Point(20, 140), new Size(660, 224));
            var lblChkHead = new Label {
                Text = "PC READINESS CHECKLIST",
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                ForeColor = Theme.TextSub,
                Location = new Point(16, 12),
                AutoSize = true
            };
            _btnRescan = RollbackConfirmDialog.CreateButton("Re-scan", new Point(568, 8), new Size(76, 26), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnRescan.Font = new Font("Segoe UI", 8.5f, FontStyle.Regular);
            _btnRescan.TabIndex = 2;
            _btnRescan.Click += delegate { RefreshSystemProbe(true); };
            pnlChecks.Controls.Add(lblChkHead);
            pnlChecks.Controls.Add(_btnRescan);

            // Row 1: Firewall
            AddCheckRow(pnlChecks, 42, "Network & Firewall (UDP 39721)", out _dotFw, out _lblFwDetail);
            // Row 2: Keyboard
            AddCheckRow(pnlChecks, 86, "Keyboard (SendInput)", out _dotKb, out _lblKbDetail);
            _btnRestartAdmin = RollbackConfirmDialog.CreateButton("Restart as Admin", new Point(512, 92), new Size(132, 28), Theme.WarnAmber, Theme.WarnAmberFg, Theme.WarnAmber);
            _btnRestartAdmin.Font = new Font("Segoe UI", 8.4f, FontStyle.Bold);
            _btnRestartAdmin.Visible = false;
            _btnRestartAdmin.TabIndex = 3;
            _btnRestartAdmin.Click += OnRestartAdmin;
            pnlChecks.Controls.Add(_btnRestartAdmin);

            // Row 3: ViGEmBus
            AddCheckRow(pnlChecks, 130, "Gamepad (ViGEmBus)", out _dotPad, out _lblPadDetail);
            // Row 4: vJoy
            AddCheckRow(pnlChecks, 174, "Joystick (vJoy: 1-Slot Default)", out _dotJoy, out _lblJoyTitle, out _lblJoyDetail);
            _lblJoyDetail.Size = new Size(506, 18);
            _btnToggleVjoy = RollbackConfirmDialog.CreateButton("vJoy: OFF", new Point(550, 180), new Size(94, 28), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnToggleVjoy.Font = new Font("Segoe UI", 8.5f, FontStyle.Bold);
            _btnToggleVjoy.Visible = false;
            _btnToggleVjoy.TabIndex = 4;
            _btnToggleVjoy.Click += delegate { LaunchAdminOp("toggle-vjoy"); };
            pnlChecks.Controls.Add(_btnToggleVjoy);

            Controls.Add(pnlChecks);

            // 3. Primary action bar
            _btnPrepare = RollbackConfirmDialog.CreateButton("Prepare PC (1-Click)", new Point(20, 376), new Size(238, 42), Theme.AccentCyan, Theme.AccentCyanFg, Theme.AccentCyan);
            _btnPrepare.Font = new Font("Segoe UI", 10f, FontStyle.Bold);
            _btnPrepare.TabIndex = 5;
            _btnPrepare.Click += delegate { LaunchAdminOp("setup"); };

            _btnVerify = RollbackConfirmDialog.CreateButton("Verify All", new Point(270, 376), new Size(176, 42), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnVerify.Font = new Font("Segoe UI", 9.8f, FontStyle.Bold);
            _btnVerify.TabIndex = 6;
            _btnVerify.Click += OnVerifyClicked;

            _btnRollback = RollbackConfirmDialog.CreateButton("Restore Original State", new Point(458, 376), new Size(222, 42), Theme.BgControl, Theme.TextMuted, Theme.Border);
            _btnRollback.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            _btnRollback.TabIndex = 7;
            _btnRollback.Enabled = false;
            _btnRollback.Click += OnRollbackClicked;

            Controls.Add(_btnPrepare);
            Controls.Add(_btnVerify);
            Controls.Add(_btnRollback);

            // 4. Activity & progress card
            var pnlLog = MakeCard(new Point(20, 430), new Size(660, 158));
            _lblProgressTitle = new Label {
                Text = "ACTIVITY LOG",
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                ForeColor = Theme.TextSub,
                Location = new Point(16, 10),
                Size = new Size(460, 18)
            };
            _progressBar = new FlatProgressBar {
                Location = new Point(16, 30),
                Size = new Size(628, 8),
                Visible = false
            };
            _txtLog = new TextBox {
                Location = new Point(16, 42),
                Size = new Size(628, 104),
                Multiline = true,
                ReadOnly = true,
                ScrollBars = ScrollBars.Vertical,
                BackColor = Theme.BgLog,
                ForeColor = Color.FromArgb(213, 222, 232),
                BorderStyle = BorderStyle.FixedSingle,
                Font = new Font("Consolas", 8.6f),
                TabIndex = 8
            };
            pnlLog.Controls.Add(_lblProgressTitle);
            pnlLog.Controls.Add(_progressBar);
            pnlLog.Controls.Add(_txtLog);
            Controls.Add(pnlLog);

            // 5. Mode toggle + footer bar
            _chkDualVjoy = new CheckBox {
                Text = "Dual vJoy slots (FUC + FGS joy together)",
                ForeColor = Theme.TextSub,
                Location = new Point(22, 596),
                AutoSize = true,
                Checked = false,
                TabIndex = 9
            };
            _chkDualVjoy.CheckedChanged += OnDualVjoyChanged;

            _chkAutostart = new CheckBox {
                Text = "Start with Windows (in tray)",
                ForeColor = Theme.TextSub,
                Location = new Point(22, 632),
                AutoSize = true,
                Checked = IsAutostartEnabled(),
                TabIndex = 10
            };
            _chkAutostart.CheckedChanged += OnAutostartChanged;

            _btnOpenLogs = RollbackConfirmDialog.CreateButton("Open Logs", new Point(458, 626), new Size(106, 34), Theme.BgControl, Theme.TextMain, Theme.Border);
            _btnOpenLogs.Font = new Font("Segoe UI", 8.8f, FontStyle.Regular);
            _btnOpenLogs.TabIndex = 11;
            _btnOpenLogs.Click += OnOpenLogs;

            _btnExit = RollbackConfirmDialog.CreateButton("Exit", new Point(576, 626), new Size(104, 34), Theme.BgControl, Theme.ErrRose, Theme.Border);
            _btnExit.Font = new Font("Segoe UI", 9f, FontStyle.Bold);
            _btnExit.TabIndex = 12;
            _btnExit.Click += delegate {
                _allowRealClose = true;
                if (_onExplicitExit != null) _onExplicitExit();
                else Close();
            };

            Controls.Add(_chkDualVjoy);
            Controls.Add(_chkAutostart);
            Controls.Add(_btnOpenLogs);
            Controls.Add(_btnExit);

            FormClosing += OnMainFormClosing;

            _pollTimer = new System.Windows.Forms.Timer();
            _pollTimer.Interval = 250;
            _pollTimer.Tick += OnPollTick;

            if (_injector != null && _runner != null)
            {
                AppendLog("Frame PC Bridge started on UDP " + _runner.ListenPort + " (FUC + FGS dual-client).");
                RefreshSystemProbe(false);
                _pollTimer.Start();
            }
        }

        private static Panel MakeCard(Point loc, Size size)
        {
            var p = new Panel {
                Location = loc,
                Size = size,
                BackColor = Theme.BgCard
            };
            p.Paint += delegate(object s, PaintEventArgs pe) {
                using (var pen = new Pen(Theme.Border))
                    pe.Graphics.DrawRectangle(pen, 0, 0, p.Width - 1, p.Height - 1);
            };
            return p;
        }

        private static Label MakeChannelPill(string text, Point loc)
        {
            return new Label {
                Text = text,
                Font = new Font("Segoe UI", 8f, FontStyle.Bold),
                ForeColor = Theme.TextMuted,
                BackColor = Theme.BgControl,
                Location = loc,
                Padding = new Padding(6, 2, 6, 2),
                AutoSize = true
            };
        }

        private static void AddCheckRow(Panel parent, int top, string title, out StatusDot dot, out Label lblDetail)
        {
            Label unused;
            AddCheckRow(parent, top, title, out dot, out unused, out lblDetail);
        }

        private static void AddCheckRow(Panel parent, int top, string title, out StatusDot dot, out Label lblName, out Label lblDetail)
        {
            if (top > 45)
            {
                var sep = new Panel {
                    Location = new Point(16, top - 4),
                    Size = new Size(628, 1),
                    BackColor = Color.FromArgb(46, 53, 64)
                };
                parent.Controls.Add(sep);
            }
            dot = new StatusDot { Location = new Point(16, top + 12) };
            lblName = new Label {
                Text = title,
                UseMnemonic = false,
                Font = new Font("Segoe UI", 9.4f, FontStyle.Bold),
                ForeColor = Theme.TextMain,
                Location = new Point(36, top + 2),
                Size = new Size(450, 18)
            };
            lblDetail = new Label {
                Text = "Checking...",
                UseMnemonic = false,
                Font = new Font("Segoe UI", 8.6f),
                ForeColor = Theme.TextSub,
                Location = new Point(36, top + 21),
                Size = new Size(468, 18)
            };
            parent.Controls.Add(dot);
            parent.Controls.Add(lblName);
            parent.Controls.Add(lblDetail);
        }

        public void AllowRealClose()
        {
            _allowRealClose = true;
            _pollTimer.Stop();
        }

        private void OnMainFormClosing(object sender, FormClosingEventArgs e)
        {
            if (!_allowRealClose && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                Hide();
            }
        }

        public void AppendLog(string msg)
        {
            string line = "[" + DateTime.Now.ToString("HH:mm:ss") + "] " + msg;
            if (_txtLog.TextLength > 0) _txtLog.AppendText(Environment.NewLine + line);
            else _txtLog.AppendText(line);
            _txtLog.SelectionStart = _txtLog.TextLength;
            _txtLog.ScrollToCaret();
        }

        public void RefreshSystemProbe(bool logSummary)
        {
            if (_injector == null || _demoMode) return;
            LauncherState st = SnapshotStore.LoadState(_appDataDir);
            if (_injector.DualVJoyMode != st.dual_vjoy_slots)
                _injector.SetDualVJoyMode(st.dual_vjoy_slots, st.vjoy_slot_id, st.fgs_vjoy_slot_id);
            else
                _injector.ReloadVJoySlots(st.vjoy_slot_id, st.fgs_vjoy_slot_id);
            _lastProbe = SystemProbe.Collect(_injector, st.vjoy_slot_id, st.fgs_vjoy_slot_id, st.dual_vjoy_slots, _appDataDir);
            ApplyProbeToUi(_lastProbe, SnapshotStore.HasSnapshot(_appDataDir));
            if (logSummary)
            {
                AppendLog(string.Format("Probe: mode={0}, FW={1}, ViGEm={2}, vJoy={3}, DI={4}",
                    _lastProbe.DualVJoyMode ? "dual" : "1-slot",
                    _lastProbe.Firewall.RuleEnabled ? "OK" : "MISSING",
                    _lastProbe.ViGEm.Available ? "OK" : "OFF",
                    _lastProbe.VJoy.CompatibleReady ? ("#" + _lastProbe.VJoy.ActiveSlotId) : "OFF",
                    _lastProbe.DirectInput.OrderOk ? "OK" : "WARN"));
            }
        }

        private void OnDualVjoyChanged(object sender, EventArgs e)
        {
            if (_demoMode || _suppressDualCheck) return;
            bool dual = _chkDualVjoy.Checked;
            LauncherState st = SnapshotStore.LoadState(_appDataDir);
            st.dual_vjoy_slots = dual;
            if (!dual)
            {
                st.fgs_vjoy_slot_id = 0;
            }
            else if (st.fgs_vjoy_slot_id < 1 || st.fgs_vjoy_slot_id == st.vjoy_slot_id)
            {
                st.fgs_vjoy_slot_id = (st.vjoy_slot_id == 2u) ? 1u : 2u;
            }
            SnapshotStore.SaveState(_appDataDir, st);
            if (_injector != null)
                _injector.SetDualVJoyMode(dual, st.vjoy_slot_id, st.fgs_vjoy_slot_id);
            AppendLog(dual
                ? "Switched to Dual-Slot vJoy mode (click 'Prepare PC' to configure Slot #2 if needed)."
                : "Switched to 1-slot default vJoy mode (DI[0] safe; click 'Prepare PC' to remove extra bridge slot).");
            RefreshSystemProbe(true);
        }

        private void ApplyProbeToUi(PcReadinessSnapshot p, bool hasSnapshot)
        {
            string primaryIp = (p.LanIps != null && p.LanIps.Count > 0) ? p.LanIps[0] : "none";
            int port = _runner != null ? _runner.ListenPort : BridgeEngine.DefaultPort;
            _lblLanIp.Text = string.Format("LAN IP: {0}  |  UDP {1}", primaryIp, port);

            // Firewall row
            bool fwOk = p.Firewall.RulePresent && p.Firewall.RuleEnabled;
            _dotFw.DotColor = fwOk ? Theme.OkGreen : Theme.WarnAmber;
            _lblFwDetail.Text = p.Firewall.Detail;

            // Keyboard row
            bool uipi = _injector != null && _injector.UipiBlocked;
            _dotKb.DotColor = uipi ? Theme.WarnAmber : Theme.OkGreen;
            if (uipi)
            {
                _lblKbDetail.Text = string.Format("UIPI blocked {0} key(s) in an elevated game - click Restart as Admin", _injector.UipiCount);
                _btnRestartAdmin.Visible = !p.Elevated;
            }
            else
            {
                _lblKbDetail.Text = p.Elevated ? "Ready (SendInput - running as Administrator)" : "Ready (SendInput - 117 scancodes)";
                _btnRestartAdmin.Visible = false;
            }

            // ViGEm row
            bool padPlugged = _injector != null && _injector.PadPlugged;
            _dotPad.DotColor = p.ViGEm.Available ? Theme.OkGreen : (p.ViGEm.Installed ? Theme.WarnAmber : Theme.ErrRose);
            _lblPadDetail.Text = padPlugged ? "Ready - Xbox 360 currently PLUGGED (active session)" : p.ViGEm.Detail;

            // vJoy row (1-slot default or opt-in Dual-Slot)
            bool busy = (_adminProc != null);
            _suppressDualCheck = true;
            _chkDualVjoy.Checked = p.DualVJoyMode;
            _chkDualVjoy.Enabled = !busy;
            _suppressDualCheck = false;

            bool conflict = (_injector != null && _injector.SharedSlotConflict);
            bool diOk = (p.DirectInput == null || p.DirectInput.OrderOk);
            bool vjoyReadyOk = p.VJoy.CompatibleReady && diOk && (!p.DualVJoyMode || p.VJoy.FgsCompatibleReady) && !conflict;
            _lblJoyTitle.Text = p.DualVJoyMode ? "Joystick (vJoy: Dual-Slot FUC + FGS)" : "Joystick (vJoy: 1-Slot Default)";
            _dotJoy.DotColor = vjoyReadyOk ? Theme.OkGreen : (p.VJoy.Installed ? Theme.WarnAmber : Theme.ErrRose);
            _lblJoyDetail.Text = conflict
                ? string.Format("Shared Slot #{0} conflict: FUC owns joy (enable Dual-Slot for both)", p.VJoy.ActiveSlotId)
                : p.VJoy.Detail;
            if (p.VJoy.ActiveSlotId >= 1)
                _lblChanJoy.Text = "J#" + p.VJoy.ActiveSlotId;
            if (p.DualVJoyMode)
            {
                if (p.VJoy.FgsSlotId >= 1)
                    _lblChanFgs.Text = "JOY #" + p.VJoy.FgsSlotId;
            }
            else
            {
                uint sharedSlot = p.VJoy.ActiveSlotId >= 1 ? p.VJoy.ActiveSlotId : 1u;
                _lblChanFgs.Text = "J#" + sharedSlot;
            }

            _btnToggleVjoy.Visible = p.VJoy.Installed && !busy;
            if (p.VJoy.Installed)
            {
                bool on = p.VJoy.PnpEnabled || p.VJoy.DriverEnabled;
                _btnToggleVjoy.Text = on ? "vJoy: ON" : "vJoy: OFF";
                _btnToggleVjoy.BackColor = on ? Color.FromArgb(32, 62, 48) : Theme.BgControl;
                _btnToggleVjoy.ForeColor = on ? Theme.OkGreen : Theme.WarnAmber;
                _btnToggleVjoy.BorderColor = on ? Theme.OkGreen : Theme.WarnAmber;
            }

            // Primary action buttons styling
            _btnPrepare.Enabled = !busy;
            _btnVerify.Enabled = !busy;
            _btnRescan.Enabled = !busy;

            if (p.AllReady)
            {
                _btnPrepare.Text = "Re-check / Repair Setup";
                _btnPrepare.BackColor = Theme.BgControl;
                _btnPrepare.ForeColor = Theme.TextMain;
                _btnPrepare.BorderColor = Theme.Border;
            }
            else
            {
                _btnPrepare.Text = "Prepare PC (1-Click)";
                _btnPrepare.BackColor = Theme.AccentCyan;
                _btnPrepare.ForeColor = Theme.AccentCyanFg;
                _btnPrepare.BorderColor = Theme.AccentCyan;
            }

            _btnRollback.Enabled = hasSnapshot && !busy;
            if (hasSnapshot && !busy)
            {
                _btnRollback.BackColor = Theme.BgControl;
                _btnRollback.ForeColor = Theme.ErrRose;
                _btnRollback.BorderColor = Theme.ErrRose;
            }
            else
            {
                _btnRollback.BackColor = Theme.BgControl;
                _btnRollback.ForeColor = Theme.TextMuted;
                _btnRollback.BorderColor = Theme.Border;
            }

            UpdateLiveSessionBanner(p);
        }

        private void UpdateLiveSessionBanner(PcReadinessSnapshot p)
        {
            bool fucConn = _runner != null && _runner.Engine.ClientActive(BridgeEngine.ClientFuc);
            bool fgsConn = _runner != null && _runner.Engine.ClientActive(BridgeEngine.ClientFgs);
            bool connected = fucConn || fgsConn;

            _dotFuc.DotColor = fucConn ? Theme.OkGreen : Theme.IdleGray;
            _lblFucState.Text = fucConn ? "Connected" : "Idle";
            _lblFucState.ForeColor = fucConn ? Theme.OkGreen : Theme.TextSub;

            _dotFgs.DotColor = fgsConn ? Theme.OkGreen : Theme.IdleGray;
            _lblFgsState.Text = fgsConn ? "Connected" : "Idle";
            _lblFgsState.ForeColor = fgsConn ? Theme.OkGreen : Theme.TextSub;

            if (connected)
            {
                BridgeEngine eng = _runner.Engine;
                bool conflict = (_injector != null && _injector.SharedSlotConflict);
                string who = (fucConn && fgsConn) ? "FUC+FGS" : (fgsConn ? "FGS" : "FUC");
                _lblHeaderState.Text = string.Format("Connected [{0}]: {1}", who, eng.LastPeerIp ?? "Frame");
                _lblHeaderState.BackColor = (_injector != null && (_injector.UipiBlocked || conflict)) ? Theme.WarnAmber : Theme.OkGreen;
                _lblHeaderState.ForeColor = (_injector != null && (_injector.UipiBlocked || conflict)) ? Theme.WarnAmberFg : Theme.OkGreenFg;
                StyleChannelPill(_lblChanKb, eng.DevKb, Theme.OkGreen, Theme.OkGreenFg);
                StyleChannelPill(_lblChanPad, eng.DevPad, Theme.WarnAmber, Theme.WarnAmberFg);
                StyleChannelPill(_lblChanJoy, eng.DevJoy, Theme.AccentCyan, Theme.AccentCyanFg);
                StyleChannelPill(_lblChanFgs, eng.FgsDevJoy || conflict, conflict ? Theme.WarnAmber : Theme.OkGreen, conflict ? Theme.WarnAmberFg : Theme.OkGreenFg);
            }
            else
            {
                bool ready = p != null && p.AllReady;
                _lblHeaderState.Text = ready ? "Ready - Waiting for Frame" : "Setup Needed";
                _lblHeaderState.BackColor = ready ? Theme.AccentCyan : Theme.WarnAmber;
                _lblHeaderState.ForeColor = ready ? Theme.AccentCyanFg : Theme.WarnAmberFg;
                StyleChannelPill(_lblChanKb, false, Theme.OkGreen, Theme.OkGreenFg);
                StyleChannelPill(_lblChanPad, false, Theme.WarnAmber, Theme.WarnAmberFg);
                StyleChannelPill(_lblChanJoy, false, Theme.AccentCyan, Theme.AccentCyanFg);
                StyleChannelPill(_lblChanFgs, false, Theme.OkGreen, Theme.OkGreenFg);
            }
        }

        private static void StyleChannelPill(Label lbl, bool active, Color activeBg, Color activeFg)
        {
            lbl.BackColor = active ? activeBg : Theme.BgControl;
            lbl.ForeColor = active ? activeFg : Theme.TextMuted;
        }

        private void OnPollTick(object sender, EventArgs e)
        {
            if (_demoMode) return;

            // Tail elevated admin operation if running
            if (_adminProc != null)
            {
                List<ProgressEvent> events = AdminWorker.ReadProgressFile(_adminProgressFile);
                for (int i = _adminProgressSeen; i < events.Count; i++)
                {
                    ProgressEvent ev = events[i];
                    int pct = ev.total > 0 ? (int)Math.Round(100.0 * ev.step / ev.total) : 0;
                    _progressBar.Percent = pct;
                    _progressBar.FillColor = ev.level == "error" ? Theme.ErrRose : (ev.level == "warn" ? Theme.WarnAmber : Theme.AccentCyan);
                    _lblProgressTitle.Text = string.Format("RUNNING {0}: [{1}/{2}] {3}", _adminOpName.ToUpperInvariant(), ev.step, ev.total, ev.phase);
                    AppendLog(string.Format("[{0}/{1}] {2}", ev.step, ev.total, ev.message));
                }
                _adminProgressSeen = events.Count;

                if (_adminProc.HasExited)
                {
                    int rc = _adminProc.ExitCode;
                    string op = _adminOpName;
                    _adminProc.Dispose();
                    _adminProc = null;
                    _adminOpName = null;
                    try { if (!string.IsNullOrEmpty(_adminProgressFile) && File.Exists(_adminProgressFile)) File.Delete(_adminProgressFile); }
                    catch { }
                    _progressBar.Visible = false;
                    _lblProgressTitle.Text = "ACTIVITY LOG";
                    AppendLog(string.Format("Operation '{0}' finished (exit={1}).", op, rc));
                    try
                    {
                        RefreshSystemProbe(true);
                    }
                    finally
                    {
                        if (_runner != null) _runner.Resume();
                    }
                    if (op == "setup" && rc == 0)
                    {
                        RunVerificationUi();
                    }
                }
                return;
            }

            // Track live Steam Frame connect/disconnect transitions
            bool connected = _runner != null && _runner.Engine.IsActiveSession;
            if (connected != _wasConnected)
            {
                _wasConnected = connected;
                AppendLog(connected
                    ? ("Steam Frame connected (" + (_runner.Engine.LastPeerIp ?? "LAN") + ").")
                    : "Steam Frame disconnected (virtual devices released).");
            }
            bool conflictNow = _injector != null && _injector.SharedSlotConflict;
            if (conflictNow && !_wasConflict)
            {
                AppendLog("WARN: Both FUC and FGS requested vJoy in 1-slot mode; FUC holds Slot #" + _injector.VJoy.DeviceId + ". Enable 'Dual vJoy slots' for simultaneous joy.");
            }
            _wasConflict = conflictNow;
            if (_lastProbe != null)
            {
                ApplyProbeToUi(_lastProbe, SnapshotStore.HasSnapshot(_appDataDir));
            }
        }

        private void LaunchAdminOp(string op)
        {
            if (_adminProc != null) return;
            // Pause UDP runner before releasing handles so Frame's 10 Hz heartbeat cannot re-acquire during setup.
            if (_runner != null) _runner.Pause();
            if (_injector != null) _injector.ReleaseAll();

            string progFile = Path.Combine(Path.GetTempPath(), "fuc-admin-progress-" + Process.GetCurrentProcess().Id + "-" + Environment.TickCount + ".jsonl");
            try
            {
                LauncherState st = SnapshotStore.LoadState(_appDataDir);
                string modeFlag = "";
                if (string.Equals(op, "setup", StringComparison.OrdinalIgnoreCase))
                    modeFlag = st.dual_vjoy_slots ? " --dual-vjoy" : " --single-vjoy";
                string args = string.Format("--admin-op {0}{1} --progress \"{2}\" --appdata \"{3}\"", op, modeFlag, progFile, _appDataDir);
                var psi = new ProcessStartInfo(Application.ExecutablePath, args);
                psi.Verb = "runas";
                psi.UseShellExecute = true;
                Process p = Process.Start(psi);
                if (p == null)
                {
                    if (_runner != null) _runner.Resume();
                    return;
                }
                _adminProc = p;
                _adminOpName = op;
                _adminProgressFile = progFile;
                _adminProgressSeen = 0;
                _progressBar.Percent = 5;
                _progressBar.FillColor = Theme.AccentCyan;
                _progressBar.Visible = true;
                _lblProgressTitle.Text = "RUNNING " + op.ToUpperInvariant() + "...";
                AppendLog("Started elevated operation: " + op + "...");
                if (_lastProbe != null) ApplyProbeToUi(_lastProbe, SnapshotStore.HasSnapshot(_appDataDir));
            }
            catch (Exception ex)
            {
                if (_runner != null) _runner.Resume();
                AppendLog("Operation '" + op + "' cancelled or failed to elevate: " + ex.Message);
            }
        }

        private void OnVerifyClicked(object sender, EventArgs e)
        {
            RunVerificationUi();
        }

        private void RunVerificationUi()
        {
            if (_injector == null || _runner == null) return;
            AppendLog("Running live PC verification (UDP + Firewall + ViGEmBus + vJoy)...");
            RefreshSystemProbe(false);
            LiveVerifyReport rep = SystemProbe.RunLiveVerification(_injector, _runner.ListenPort, "", _lastProbe);
            AppendLog("  UDP:      " + rep.UdpDetail);
            AppendLog("  Firewall: " + rep.FirewallDetail);
            AppendLog("  ViGEmBus: " + rep.ViGEmDetail);
            AppendLog("  vJoy FUC: " + rep.VJoyDetail);
            AppendLog("  vJoy FGS: " + rep.FgsVJoyDetail);
            AppendLog("  DI Order: " + rep.DiOrderDetail);
            AppendLog(rep.Ok ? "VERIFY RESULT: ALL CHECKS PASSED - PC IS READY." : "VERIFY RESULT: SOME CHECKS NEED ATTENTION.");
            RefreshSystemProbe(false);
        }

        private void OnRollbackClicked(object sender, EventArgs e)
        {
            RestoreSnapshot snap = SnapshotStore.LoadSnapshot(_appDataDir);
            if (snap == null)
            {
                AppendLog("No restore snapshot found.");
                RefreshSystemProbe(false);
                return;
            }
            using (var dlg = new RollbackConfirmDialog(snap))
            {
                if (dlg.ShowDialog(this) == DialogResult.OK)
                {
                    LaunchAdminOp("rollback");
                }
            }
        }

        private void OnCopyIp(object sender, EventArgs e)
        {
            if (_lastProbe != null && _lastProbe.LanIps != null && _lastProbe.LanIps.Count > 0)
            {
                try
                {
                    Clipboard.SetText(_lastProbe.LanIps[0]);
                    AppendLog("Copied LAN IP to clipboard: " + _lastProbe.LanIps[0]);
                }
                catch { }
            }
        }

        private void OnRestartAdmin(object sender, EventArgs e)
        {
            try
            {
                var psi = new ProcessStartInfo(Application.ExecutablePath, "--wait-single-instance");
                psi.Verb = "runas";
                psi.UseShellExecute = true;
                Process.Start(psi);
                _allowRealClose = true;
                if (_onExplicitExit != null) _onExplicitExit();
                else Close();
            }
            catch (Exception ex)
            {
                AppendLog("Restart as Admin cancelled: " + ex.Message);
            }
        }

        private void OnOpenLogs(object sender, EventArgs e)
        {
            string dir = SnapshotStore.LogsDir(_appDataDir);
            Directory.CreateDirectory(dir);
            try { Process.Start("explorer.exe", "\"" + dir + "\""); }
            catch { }
        }

        public static bool IsAutostartEnabled()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunRegPath, false))
                {
                    if (key == null) return false;
                    object val = key.GetValue(RunValueName);
                    return val != null && !string.IsNullOrEmpty(val.ToString());
                }
            }
            catch { return false; }
        }

        private void OnAutostartChanged(object sender, EventArgs e)
        {
            if (_demoMode) return;
            bool enable = _chkAutostart.Checked;
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunRegPath, true))
                {
                    if (key != null)
                    {
                        if (enable) key.SetValue(RunValueName, "\"" + Application.ExecutablePath + "\" --minimized");
                        else key.DeleteValue(RunValueName, false);
                    }
                }
                AppendLog(enable ? "Enabled Start with Windows (minimized in tray)." : "Disabled Start with Windows.");
            }
            catch (Exception ex)
            {
                AppendLog("Autostart setting error: " + ex.Message);
            }
        }

        // Renders 4 real WinForms UI state screenshots for visual inspection (zero system mutations).
        public static void RenderDemoStatesToDir(string outDir)
        {
            Directory.CreateDirectory(outDir);

            // 1. Needs setup (1-slot default showing DI[0] inversion warning)
            using (var f = new MainForm(null, null, null))
            {
                f._demoMode = true;
                var snap = new PcReadinessSnapshot {
                    HostName = "GAMING-PC",
                    LanIps = new List<string> { "192.0.2.10" },
                    Elevated = false,
                    DualVJoyMode = false,
                    Firewall = new FirewallProbe { Checked = true, RulePresent = false, RuleEnabled = false, Detail = "Missing rule - Steam Frame may not reach PC" },
                    ViGEm = new DriverProbe { Installed = true, Running = true, Available = true, Detail = "Ready (plugs on demand when Pad ON)" },
                    VJoy = new VJoySystemProbe {
                        Installed = true, PnpFound = true, PnpEnabled = true, DriverEnabled = true,
                        CompatibleReady = true, ActiveSlotId = 1, AxisCount = 8, ButtonCount = 128,
                        FgsCompatibleReady = true, FgsSlotId = 1, FgsAxisCount = 8, FgsButtonCount = 128,
                        Detail = "DI[0] is vJoy Slot #2 (32btn), NOT active FUC Slot #1 (at DI[1]) - click Prepare PC (1-slot)"
                    },
                    DirectInput = new DirectInputOrderProbe {
                        Checked = true, OrderOk = false, HasWarning = true, VJoyCount = 2,
                        FirstVJoySlotId = 2, FirstVJoyDiIndex = 0, FirstVJoyMatchesActive = false,
                        Detail = "DI[0] is vJoy Slot #2 (32btn), NOT active FUC Slot #1 (at DI[1]) - click Prepare PC (1-slot)"
                    }
                };
                f.ApplyProbeToUi(snap, false);
                f.AppendLog("PC probe completed: Firewall rule missing, DI[0] is Slot #2 (inverted).");
                f.AppendLog("Click 'Prepare PC (1-Click)' to fix to 1-slot default safely.");
                SaveFormBitmap(f, Path.Combine(outDir, "fuc-pc-launcher-needs-setup.png"));
            }

            // 2. Ready + snapshot present (1-slot default, DI[0] OK)
            using (var f = new MainForm(null, null, null))
            {
                f._demoMode = true;
                var snap = new PcReadinessSnapshot {
                    HostName = "GAMING-PC",
                    LanIps = new List<string> { "192.0.2.10" },
                    Elevated = false,
                    DualVJoyMode = false,
                    Firewall = new FirewallProbe { Checked = true, RulePresent = true, RuleEnabled = true, Detail = "Allowed inbound UDP 39721 (Private)" },
                    ViGEm = new DriverProbe { Installed = true, Running = true, Available = true, Detail = "Ready (plugs on demand when Pad ON)" },
                    VJoy = new VJoySystemProbe {
                        Installed = true, PnpFound = true, PnpEnabled = true, DriverEnabled = true,
                        CompatibleReady = true, ActiveSlotId = 1, AxisCount = 8, ButtonCount = 128,
                        FgsCompatibleReady = true, FgsSlotId = 1, FgsAxisCount = 8, FgsButtonCount = 128,
                        Detail = "Slot #1 ready (8ax/128btn) | DI[0] OK | Shared solo FGS"
                    },
                    DirectInput = new DirectInputOrderProbe {
                        Checked = true, OrderOk = true, HasWarning = false, VJoyCount = 1,
                        FirstVJoySlotId = 1, FirstVJoyDiIndex = 0, FirstVJoyMatchesActive = true,
                        Detail = "DI[0] = vJoy Slot #1 (8ax/128btn) - single vJoy OK"
                    }
                };
                f.ApplyProbeToUi(snap, true);
                f.AppendLog("VERIFY RESULT: ALL CHECKS PASSED - PC IS READY.");
                f.AppendLog("  UDP: PASS | ViGEmBus: PASS | vJoy #1 (1-slot): PASS | DI[0] OK");
                SaveFormBitmap(f, Path.Combine(outDir, "fuc-pc-launcher-ready.png"));
            }

            // 3. Connected to Steam Frame (opt-in Dual-Slot mode active: FUC + FGS)
            using (var f = new MainForm(null, null, null))
            {
                f._demoMode = true;
                var snap = new PcReadinessSnapshot {
                    HostName = "GAMING-PC",
                    LanIps = new List<string> { "192.0.2.10" },
                    Elevated = false,
                    DualVJoyMode = true,
                    Firewall = new FirewallProbe { Checked = true, RulePresent = true, RuleEnabled = true, Detail = "Allowed inbound UDP 39721 (Private)" },
                    ViGEm = new DriverProbe { Installed = true, Running = true, Available = true, Detail = "Ready - Xbox 360 currently PLUGGED (active session)" },
                    VJoy = new VJoySystemProbe {
                        Installed = true, PnpFound = true, PnpEnabled = true, DriverEnabled = true,
                        CompatibleReady = true, ActiveSlotId = 1, AxisCount = 8, ButtonCount = 128,
                        FgsCompatibleReady = true, FgsSlotId = 2, FgsAxisCount = 8, FgsButtonCount = 32,
                        Detail = "Slot #1 FUC ACTIVE (8ax/128btn) | Slot #2 FGS ACTIVE (8ax/32btn)"
                    },
                    DirectInput = new DirectInputOrderProbe {
                        Checked = true, OrderOk = true, HasWarning = false, VJoyCount = 2,
                        FirstVJoySlotId = 1, FirstVJoyDiIndex = 0, FirstVJoyMatchesActive = true,
                        Detail = "DI[0] = vJoy Slot #1 FUC + 2 vJoy slots (Dual-Slot mode)"
                    }
                };
                f.ApplyProbeToUi(snap, true);
                f._lblHeaderState.Text = "Connected [FUC+FGS]: 192.0.2.20";
                f._lblHeaderState.BackColor = Theme.OkGreen;
                f._lblHeaderState.ForeColor = Theme.OkGreenFg;
                f._dotFuc.DotColor = Theme.OkGreen;
                f._lblFucState.Text = "Connected";
                f._lblFucState.ForeColor = Theme.OkGreen;
                f._dotFgs.DotColor = Theme.OkGreen;
                f._lblFgsState.Text = "Connected";
                f._lblFgsState.ForeColor = Theme.OkGreen;
                StyleChannelPill(f._lblChanKb, true, Theme.OkGreen, Theme.OkGreenFg);
                StyleChannelPill(f._lblChanPad, true, Theme.WarnAmber, Theme.WarnAmberFg);
                StyleChannelPill(f._lblChanJoy, true, Theme.AccentCyan, Theme.AccentCyanFg);
                StyleChannelPill(f._lblChanFgs, true, Theme.OkGreen, Theme.OkGreenFg);
                f.AppendLog("Steam Frame connected (192.0.2.20) - FUC [KB][PAD][J#1] + FGS [JOY #2].");
                SaveFormBitmap(f, Path.Combine(outDir, "fuc-pc-launcher-connected.png"));
            }

            // 4. Rollback confirmation dialog
            var demoSnap = new RestoreSnapshot {
                created_utc = "2026-12-19T09:10:00Z",
                firewall_rule_existed_before = false,
                vigem_existed_before = true,
                vigem_service_was_running = true,
                vigem_installed_by_fuc = false,
                vjoy_existed_before = true,
                vjoy_pnp_enabled_before = false,
                vjoy_slot_id = 1,
                vjoy_slot_created_by_fuc = false,
                fgs_vjoy_slot_id = 2,
                fgs_vjoy_slot_created_by_fuc = true,
                autostart_existed_before = false
            };
            using (var dlg = new RollbackConfirmDialog(demoSnap))
            {
                SaveFormBitmap(dlg, Path.Combine(outDir, "fuc-pc-launcher-rollback.png"));
            }
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        internal static void TryEnableDarkTitleBar(IntPtr hwnd)
        {
            try
            {
                int val = 1;
                DwmSetWindowAttribute(hwnd, 20, ref val, sizeof(int));
            }
            catch { }
        }

        internal static Icon CreateAppIcon()
        {
            using (var bmp = new Bitmap(32, 32))
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.Clear(Color.Transparent);
                using (var bg = new SolidBrush(Theme.BgCard))
                    g.FillEllipse(bg, 1, 1, 29, 29);
                using (var pen = new Pen(Theme.AccentCyan, 2.5f))
                    g.DrawEllipse(pen, 3, 3, 25, 25);
                using (var dot = new SolidBrush(Theme.OkGreen))
                    g.FillEllipse(dot, 11, 11, 10, 10);
                return Icon.FromHandle(bmp.GetHicon());
            }
        }

        private static void SaveFormBitmap(Form form, string path)
        {
            form.StartPosition = FormStartPosition.Manual;
            form.Location = new Point(-3200, -3200);
            form.ShowInTaskbar = false;
            form.Show();
            form.PerformLayout();
            Application.DoEvents();
            using (var bmp = new Bitmap(form.Width, form.Height))
            {
                form.DrawToBitmap(bmp, new Rectangle(0, 0, form.Width, form.Height));
                bmp.Save(path, System.Drawing.Imaging.ImageFormat.Png);
            }
            form.Hide();
        }
    }
}
