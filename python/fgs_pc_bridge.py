"""Non-blocking UDP v2.1 client for FGS Virtual Joy -> Windows Frame-PC-Bridge.exe.

Stdlib-only and completely independent of FrameUniversalCockpit.
Uses client="fgs" so Frame-PC-Bridge routes axes to vJoy Slot #1 (default shared
1-slot mode) or vJoy Slot #2 (opt-in --dual-vjoy mode) with an independent
500 ms watchdog and zero impact on FUC clients.
"""
import json
import os
from pathlib import Path
import socket
import threading
import time
import uuid

from multi import JOY_WIRE_NAMES

PROTOCOL_VERSION = 2
CLIENT_ID = 'fgs'
DEFAULT_PORT = 39721
HEARTBEAT_S = 0.10
PROBE_INTERVAL_S = 2.0
OFFLINE_PROBE_INTERVAL_S = 10.0
OFFLINE_GRACE_S = 4.5
MAX_PACKET_BYTES = 2048
_VALID_WIRE_AXES = tuple(JOY_WIRE_NAMES.values())


def default_config_path():
    return Path.home() / 'Documents/FrameGyroSteer/pc-bridge.json'


def _stat_sig(path):
    cfg_path = default_config_path() if path is None else Path(path)
    try:
        st = os.stat(cfg_path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def load_config(path=None):
    cfg_path = default_config_path() if path is None else Path(path)
    empty = dict(host='', port=DEFAULT_PORT, token='', host_name='')
    if not cfg_path.is_file():
        return empty
    try:
        raw = json.loads(cfg_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    host = str(raw.get('host', '') or '').strip()
    try:
        port = int(raw.get('port', DEFAULT_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    if not (1 <= port <= 65535):
        port = DEFAULT_PORT
    token = str(raw.get('token', '') or '').strip()
    host_name = str(raw.get('host_name', '') or '').strip()
    return dict(host=host, port=port, token=token, host_name=host_name)


def save_config(cfg, path=None):
    cfg_path = default_config_path() if path is None else Path(path)
    host = str((cfg or {}).get('host', '') or '').strip()
    port = int((cfg or {}).get('port', DEFAULT_PORT))
    if not (1 <= port <= 65535):
        raise ValueError(f'Invalid PC Bridge port: {port}')
    token = str((cfg or {}).get('token', '') or '').strip()
    host_name = str((cfg or {}).get('host_name', '') or '').strip()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        dict(host=host, port=port, token=token, host_name=host_name),
        indent=2,
    ) + '\n'
    tmp = cfg_path.with_suffix('.tmp')
    tmp.write_text(payload, encoding='utf-8')
    os.replace(tmp, cfg_path)
    return cfg_path


def _parse_pong(raw_bytes, expected_nonce, ip, port, rtt_ms):
    try:
        msg = json.loads(raw_bytes.decode('ascii'))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(msg, dict) or msg.get('v') not in (1, 2):
        return None
    if expected_nonce is not None and msg.get('pong') != expected_nonce:
        return None
    if 'pong' not in msg:
        return None
    caps = msg.get('caps') if isinstance(msg.get('caps'), dict) else {}
    fgs_slot = int(caps.get('fgs_joy_slot', 0) or 0)
    fgs_ok = bool(caps.get('fgs_joy_ok', caps.get('fgs_joy', False)))
    fgs_axes = int(caps.get('fgs_joy_axes', 0) or 0)
    fuc_slot = int(caps.get('fuc_joy_slot', 1) or 1)
    return dict(
        ip=str(ip),
        host=str(msg.get('host') or ip),
        port=int(msg.get('port') or port),
        rtt_ms=round(float(rtt_ms), 1),
        fgs_joy_slot=fgs_slot,
        fgs_joy_ok=fgs_ok,
        fgs_joy_axes=fgs_axes,
        fuc_joy_slot=fuc_slot,
        ver=str(msg.get('ver') or '3.0'),
        proto=str(msg.get('proto') or '2.0'),
        caps=caps,
        clients=msg.get('clients') if isinstance(msg.get('clients'), dict) else {},
        auth_required=bool(msg.get('auth_required', False)),
        nonce=str(msg.get('pong') or ''),
    )


def discover(port=DEFAULT_PORT, token='', timeout_s=0.45, addresses=('255.255.255.255',)):
    """Broadcast LAN discovery probe on UDP 39721 and return responding PC bridges."""
    port = int(port)
    if not (1 <= port <= 65535):
        return []
    nonce = uuid.uuid4().hex[:8]
    pkt = dict(v=PROTOCOL_VERSION, discover=nonce)
    if token:
        pkt['token'] = str(token)
    raw = json.dumps(pkt, separators=(',', ':')).encode('ascii')
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found = {}
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        t0 = time.monotonic()
        for addr in addresses:
            try:
                sock.sendto(raw, (str(addr), port))
            except OSError:
                pass
        deadline = t0 + max(0.05, float(timeout_s))
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            sock.settimeout(rem)
            try:
                reply, peer = sock.recvfrom(MAX_PACKET_BYTES)
            except (socket.timeout, OSError):
                break
            parsed = _parse_pong(reply, nonce, peer[0], port, (time.monotonic() - t0) * 1000.0)
            if parsed is not None:
                key = (parsed['ip'], parsed['port'])
                if key not in found or parsed['rtt_ms'] < found[key]['rtt_ms']:
                    found[key] = parsed
    finally:
        sock.close()
    return sorted(found.values(), key=lambda row: (not row['fgs_joy_ok'], row['rtt_ms'], row['ip']))


def ping(host, port=DEFAULT_PORT, token='', timeout_s=0.35):
    """Send a side-effect-free UDP ping to host:port and return parsed pong dict or None."""
    host = str(host or '').strip()
    if not host:
        return None
    port = int(port)
    if not (1 <= port <= 65535):
        return None
    nonce = uuid.uuid4().hex[:8]
    pkt = dict(v=PROTOCOL_VERSION, ping=nonce)
    if token:
        pkt['token'] = str(token)
    raw = json.dumps(pkt, separators=(',', ':')).encode('ascii')
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(max(0.05, float(timeout_s)))
        t0 = time.monotonic()
        sock.sendto(raw, (host, port))
        reply, peer = sock.recvfrom(MAX_PACKET_BYTES)
        return _parse_pong(reply, nonce, peer[0], port, (time.monotonic() - t0) * 1000.0)
    except (OSError, ValueError):
        return None
    finally:
        sock.close()


class FgsPcBridgeClient:
    """Non-blocking UDP v2.1 sender for FGS Virtual Joy (client='fgs').

    Never blocks the 60 Hz steering loop and never raises socket errors to callers.
    """

    def __init__(self, config_path=None, port=DEFAULT_PORT):
        self.config_path = config_path
        self._cfg_sig = _stat_sig(config_path)
        cfg = load_config(config_path)
        self.host = cfg['host']
        self.port = cfg['port'] if cfg['host'] else int(port)
        self.token = cfg['token']
        self.host_name = cfg['host_name']

        self._lock = threading.Lock()
        self._sock = None
        self._session = uuid.uuid4().hex[:12]
        self._seq = 0
        self._armed = False
        self._last_axes = None
        self._last_send = None
        self._last_probe_sent = None
        self._pending_nonce = None
        self._pending_ping_t0 = None
        self._last_pong = None
        self._last_cfg_check = None

        self.online = False
        self.rtt_ms = None
        self.fgs_slot = 1
        self.fgs_slot_ok = False
        self.last_error = ''
        self.packets_sent = 0
        self.probes_sent = 0

    def _ensure_sock_locked(self):
        if self._sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            self._sock = s
        return self._sock

    def _encode_frame_locked(self, axes_dict, disarm=False):
        self._seq += 1
        pkt = {
            'v': PROTOCOL_VERSION,
            'client': CLIENT_ID,
            'seq': self._seq,
            'session': self._session,
            'disarm': bool(disarm),
        }
        if self.token:
            pkt['token'] = self.token
        if not disarm:
            clean = {}
            for name in _VALID_WIRE_AXES:
                if axes_dict and name in axes_dict:
                    clean[name] = max(-32768, min(32767, int(axes_dict[name])))
            pkt['devices'] = {'kb': False, 'pad': False, 'joy': True}
            pkt['joy_axes'] = clean
        return json.dumps(pkt, separators=(',', ':')).encode('ascii')

    def _send_disarm_locked(self):
        was_armed = self._armed
        self._armed = False
        self._last_axes = None
        host, port = self.host, self.port
        if not was_armed or not host:
            return
        try:
            sock = self._ensure_sock_locked()
            payload = self._encode_frame_locked({}, disarm=True)
            sock.sendto(payload, (host, port))
            self.packets_sent += 1
        except OSError:
            pass

    def _apply_reloaded_locked(self, sig, cfg):
        self._cfg_sig = sig
        changed = (cfg['host'] != self.host or cfg['port'] != self.port or cfg['token'] != self.token)
        if not changed:
            self.host_name = cfg['host_name']
            return
        self._send_disarm_locked()
        self.host = cfg['host']
        self.port = cfg['port']
        self.token = cfg['token']
        self.host_name = cfg['host_name']
        self.online = False
        self.rtt_ms = None
        self.fgs_slot = 1
        self.fgs_slot_ok = False
        self.last_error = ''
        self.probes_sent = 0
        self._pending_nonce = None
        self._pending_ping_t0 = None
        self._last_probe_sent = None
        self._last_pong = None

    def reload_config(self):
        sig = _stat_sig(self.config_path)
        cfg = load_config(self.config_path)
        with self._lock:
            self._apply_reloaded_locked(sig, cfg)

    def _reload_if_sig(self, expected_prev_sig):
        sig = _stat_sig(self.config_path)
        cfg = load_config(self.config_path)
        with self._lock:
            if self._cfg_sig != expected_prev_sig:
                return False
            self._apply_reloaded_locked(sig, cfg)
            return True

    def maybe_reload_config(self, now=None, check_interval_s=0.5):
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._last_cfg_check is not None and (now - self._last_cfg_check) < check_interval_s:
                return False
            self._last_cfg_check = now
            prev_sig = self._cfg_sig
        cur_sig = _stat_sig(self.config_path)
        if cur_sig == prev_sig:
            return False
        return self._reload_if_sig(prev_sig)

    def _drain_nonblocking_locked(self, now, interval_s=PROBE_INTERVAL_S):
        if self._sock is not None:
            for _ in range(8):
                try:
                    reply, peer = self._sock.recvfrom(MAX_PACKET_BYTES)
                except (BlockingIOError, OSError):
                    break
                rtt = ((now - self._pending_ping_t0) * 1000.0
                       if (self._pending_nonce and self._pending_ping_t0 is not None) else 0.0)
                parsed = _parse_pong(reply, self._pending_nonce, peer[0], self.port, rtt)
                if parsed is not None:
                    self._pending_nonce = None
                    self._pending_ping_t0 = None
                    self._last_pong = now
                    self.online = True
                    self.probes_sent = 0
                    self.rtt_ms = parsed['rtt_ms']
                    self.host_name = parsed['host']
                    self.fgs_slot = parsed['fgs_joy_slot'] or 1
                    self.fgs_slot_ok = parsed['fgs_joy_ok']
                    self.last_error = '' if parsed['fgs_joy_ok'] else 'vJoy slot missing (Prepare PC)'
        grace = max(OFFLINE_GRACE_S, float(interval_s) + 1.5)
        if (self._last_probe_sent is not None
                and (self._last_pong is None or (now - self._last_pong) > grace)
                and (now - self._last_probe_sent) >= 0.4):
            self.online = False

    def _maybe_send_probe_locked(self, now, interval_s=PROBE_INTERVAL_S):
        if not self.host:
            return
        if self._last_probe_sent is not None and (now - self._last_probe_sent) < interval_s:
            return
        try:
            sock = self._ensure_sock_locked()
            nonce = uuid.uuid4().hex[:8]
            pkt = dict(v=PROTOCOL_VERSION, ping=nonce)
            if self.token:
                pkt['token'] = self.token
            raw = json.dumps(pkt, separators=(',', ':')).encode('ascii')
            sock.sendto(raw, (self.host, self.port))
            self._pending_nonce = nonce
            self._pending_ping_t0 = now
            self._last_probe_sent = now
            self.probes_sent += 1
        except OSError as error:
            self.online = False
            self.last_error = str(error) or type(error).__name__

    def scan(self, timeout_s=0.45, addresses=('255.255.255.255',)):
        """Discover Frame-PC-Bridge on LAN, persist host, and update live status."""
        with self._lock:
            scan_port = self.port or DEFAULT_PORT
            scan_token = self.token
            saved_host = self.host
        results = discover(port=scan_port, token=scan_token,
                           timeout_s=timeout_s, addresses=addresses)
        if not results:
            # Fallback: ping previously saved host if broadcast did not answer.
            if saved_host:
                info = ping(saved_host, scan_port, scan_token, timeout_s=min(0.35, timeout_s))
                if info is not None:
                    results = [info]
        if not results:
            with self._lock:
                self.online = False
                self.rtt_ms = None
                self.last_error = 'No Frame-PC-Bridge found on LAN'
            return None
        best = results[0]
        with self._lock:
            if (best['ip'], best['port']) != (self.host, self.port):
                self._send_disarm_locked()
            self.host = best['ip']
            self.port = best['port']
            self.host_name = best['host']
            self.online = True
            self.rtt_ms = best['rtt_ms']
            self.fgs_slot = best['fgs_joy_slot'] or 1
            self.fgs_slot_ok = best['fgs_joy_ok']
            self.last_error = '' if best['fgs_joy_ok'] else 'vJoy slot missing (Prepare PC)'
            self.probes_sent = 0
            self._pending_nonce = None
            self._pending_ping_t0 = None
            self._last_probe_sent = None
            self._last_pong = time.monotonic()
            save_payload = dict(host=self.host, port=self.port, token=self.token, host_name=self.host_name)
            try:
                save_config(save_payload, self.config_path)
                self._cfg_sig = _stat_sig(self.config_path)
            except OSError:
                pass
        return best

    def probe_now(self, timeout_s=0.25):
        """Synchronous one-shot ping (for UI/tests, never call from 60 Hz steering loop)."""
        with self._lock:
            host, port, token = self.host, self.port, self.token
        if not host:
            with self._lock:
                self.online = False
                self.rtt_ms = None
            return False
        info = ping(host, port, token, timeout_s=timeout_s)
        with self._lock:
            if info is None:
                self.online = False
                self.rtt_ms = None
                return False
            self.online = True
            self.probes_sent = 0
            self.rtt_ms = info['rtt_ms']
            self.host_name = info['host']
            self.fgs_slot = info['fgs_joy_slot'] or 1
            self.fgs_slot_ok = info['fgs_joy_ok']
            self.last_error = '' if info['fgs_joy_ok'] else 'vJoy slot missing (Prepare PC)'
            self._last_pong = time.monotonic()
            return True

    def poll_status(self, now=None, interval_s=None):
        """Non-blocking status check safe to call on idle PC Streaming ticks."""
        now = time.monotonic() if now is None else now
        interval = PROBE_INTERVAL_S if interval_s is None else float(interval_s)
        with self._lock:
            if not self.host:
                self.online = False
                return
            self._drain_nonblocking_locked(now, interval_s=interval)
            self._maybe_send_probe_locked(now, interval_s=interval)

    def missed_probe_ready(self, now=None, wait_s=0.4):
        """Return True when a configured host has at least one unanswered probe past wait_s."""
        now = time.monotonic() if now is None else now
        with self._lock:
            return bool(
                self.host
                and not self.online
                and self.probes_sent >= 1
                and self._last_probe_sent is not None
                and (now - self._last_probe_sent) >= wait_s
            )

    def encode_frame(self, axes_dict, disarm=False):
        with self._lock:
            return self._encode_frame_locked(axes_dict, disarm=disarm)

    def send_axes(self, axes_dict, active, now=None, probe_interval_s=None, poll=True):
        """Send Virtual Joy axes over UDP (immediate on change, 10 Hz heartbeat)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if not active:
                self._send_disarm_locked()
                return
            host, port = self.host, self.port
            if not host:
                self.online = False
                self.last_error = 'Run Frame-PC-Bridge.exe and Scan'
                return
            if poll:
                interval = (float(probe_interval_s) if probe_interval_s is not None
                            else (PROBE_INTERVAL_S if self.online else OFFLINE_PROBE_INTERVAL_S))
                self._drain_nonblocking_locked(now, interval_s=interval)
                self._maybe_send_probe_locked(now, interval_s=interval)
            clean = {name: max(-32768, min(32767, int(axes_dict.get(name, 0))))
                     for name in _VALID_WIRE_AXES if axes_dict and name in axes_dict}
            due = (not self._armed) or (clean != self._last_axes) or (
                self._last_send is None or (now - self._last_send) >= HEARTBEAT_S
            )
            if not due:
                return
            try:
                sock = self._ensure_sock_locked()
                payload = self._encode_frame_locked(clean, disarm=False)
                sock.sendto(payload, (host, port))
                self._armed = True
                self._last_axes = clean
                self._last_send = now
                self.packets_sent += 1
            except OSError as error:
                self.online = False
                self.last_error = str(error) or type(error).__name__

    def disarm(self):
        with self._lock:
            self._send_disarm_locked()

    def close(self):
        sock = None
        with self._lock:
            self._send_disarm_locked()
            sock = self._sock
            self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def status_dict(self):
        with self._lock:
            return dict(
                configured=bool(self.host),
                online=bool(self.online),
                host=self.host,
                host_name=self.host_name,
                port=self.port,
                rtt_ms=self.rtt_ms,
                fgs_slot=self.fgs_slot,
                fgs_slot_ok=bool(self.fgs_slot_ok),
                error=self.last_error,
            )
