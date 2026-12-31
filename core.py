"""Core backend for Brawl Online US East Companion (sing-box + Wintun per-app WireGuard)."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass


APP_NAME = "Brawl Online US Companion"
APP_VERSION = "v14"
GITHUB_REPO = "ipunchips-lab/BO-US-Companion"
CLASH_API_HOST = "127.0.0.1"
CLASH_API_PORT = 19095


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_bin_dir() -> Path:
    app_dir = get_app_dir()
    for cand in (app_dir / "bin", app_dir):
        if (cand / "sing-box.exe").is_file():
            return cand
    if getattr(sys, "_MEIPASS", None):
        meipass = Path(sys._MEIPASS) / "bin"
        if (meipass / "sing-box.exe").is_file():
            return meipass
    return app_dir / "bin"


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    if sys.platform != "win32":
        return False
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        exe = sys.executable
        params = subprocess.list2cmdline([str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(get_app_dir()), 1)
    return rc > 32


@dataclass
class WireGuardConfig:
    private_key: str
    addresses: list[str]
    dns_servers: list[str]
    mtu: int
    peer_public_key: str
    peer_preshared_key: str
    endpoint_host: str
    endpoint_port: int
    allowed_ips: list[str]
    persistent_keepalive: int
    source_path: str = ""


def parse_wireguard_conf(path: Path) -> WireGuardConfig:
    """Parse a standard WireGuard .conf file into a structured WireGuardConfig."""
    text = path.read_text(encoding="utf-8", errors="replace")
    section = ""
    iface: dict[str, str] = {}
    peer: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if section == "interface":
            iface[k] = v
        elif section == "peer" and k not in peer:
            peer[k] = v

    priv = iface.get("privatekey", "").strip()
    pub = peer.get("publickey", "").strip()
    endpoint = peer.get("endpoint", "").strip()
    if not priv or not pub or not endpoint:
        raise ValueError("Fichier .conf invalide (PrivateKey, PublicKey ou Endpoint manquant).")

    # Split host:port (handles IPv4, hostname, and [IPv6]:port)
    if endpoint.startswith("[") and "]:" in endpoint:
        ep_host, ep_port_s = endpoint[1:].rsplit("]:", 1)
    elif ":" in endpoint:
        ep_host, ep_port_s = endpoint.rsplit(":", 1)
    else:
        raise ValueError(f"Endpoint invalide : {endpoint}")
    ep_port = int(ep_port_s)

    addresses = [a.strip() for a in iface.get("address", "10.8.0.2/32").split(",") if a.strip()]
    addresses = [a if "/" in a else f"{a}/32" for a in addresses]
    dns_servers = [d.strip() for d in iface.get("dns", "1.1.1.1").split(",") if d.strip()]
    allowed_ips = [a.strip() for a in peer.get("allowedips", "0.0.0.0/0").split(",") if a.strip()]
    try:
        mtu = int(iface.get("mtu", "1380"))
    except ValueError:
        mtu = 1380
    try:
        keepalive = int(peer.get("persistentkeepalive", "25"))
    except ValueError:
        keepalive = 25

    return WireGuardConfig(
        private_key=priv,
        addresses=addresses,
        dns_servers=dns_servers or ["1.1.1.1"],
        mtu=max(1280, min(1420, mtu)),
        peer_public_key=pub,
        peer_preshared_key=peer.get("presharedkey", "").strip(),
        endpoint_host=ep_host.strip(),
        endpoint_port=ep_port,
        allowed_ips=allowed_ips or ["0.0.0.0/0"],
        persistent_keepalive=max(0, keepalive),
        source_path=str(path),
    )


def find_default_conf() -> Path | None:
    """Locate a WireGuard .conf file automatically next to the app or in Desktop/Downloads."""
    app_dir = get_app_dir()
    for base in (app_dir, app_dir / "config", Path.home() / "Desktop"):
        if not base.is_dir():
            continue
        confs = sorted(base.glob("*.conf"))
        for preferred in ("us-east.conf", "brawl-us.conf"):
            for c in confs:
                if c.name.lower() == preferred:
                    return c
        if confs:
            return confs[0]
    return None


def detect_brawl_online_paths() -> tuple[str, str]:
    """Auto-detect (install_dir, netplay_dir) for Brawl Online on any Windows PC."""
    # 1. Netplay Dolphin folder (always under %APPDATA%\Brawl Online\netplay)
    netplay_dir = ""
    appdata = os.environ.get("APPDATA")
    if appdata:
        cand = Path(appdata) / "Brawl Online" / "netplay"
        if (cand / "Dolphin.exe").is_file() or cand.is_dir():
            netplay_dir = str(cand)

    # 2. Install folder containing Brawl Online.exe
    install_dir = ""
    # 2a. Check running process first (exact truth!)
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Process -Filter \"Name='Brawl Online.exe'\" | Select-Object -First 1 -ExpandProperty ExecutablePath)",
                ],
                text=True,
                timeout=4,
                creationflags=0x08000000,
            ).strip()
            if out and Path(out).is_file():
                install_dir = str(Path(out).resolve().parent)
        except Exception:
            pass

    # 2b. Registry Uninstall keys
    if not install_dir and sys.platform == "win32":
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for sub in (
                    r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                    r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                ):
                    try:
                        with winreg.OpenKey(hive, sub) as key:
                            for i in range(winreg.QueryInfoKey(key)[0]):
                                try:
                                    sname = winreg.EnumKey(key, i)
                                    with winreg.OpenKey(key, sname) as sk:
                                        try:
                                            disp = str(winreg.QueryValueEx(sk, "DisplayName")[0])
                                        except OSError:
                                            continue
                                        if "brawl online" not in disp.lower():
                                            continue
                                        for val_name in ("InstallLocation", "DisplayIcon"):
                                            try:
                                                raw = str(winreg.QueryValueEx(sk, val_name)[0]).split(",")[0].strip().strip('"')
                                                p = Path(raw)
                                                if p.is_file() and p.name.lower() == "brawl online.exe":
                                                    install_dir = str(p.parent)
                                                    break
                                                if p.is_dir() and (p / "Brawl Online.exe").is_file():
                                                    install_dir = str(p)
                                                    break
                                            except OSError:
                                                continue
                                        if install_dir:
                                            break
                                except OSError:
                                    continue
                    except OSError:
                        continue
        except Exception:
            pass

    # 2c. Common directories & drive roots
    if not install_dir:
        candidates: list[Path] = []
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Brawl Online")
            candidates.append(Path(local_app) / "Brawl Online")
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            root = Path(f"{letter}:\\")
            if root.is_dir():
                candidates.extend([
                    root / "BrawlOnline" / "Brawl Online",
                    root / "BrawlOnline",
                    root / "Brawl Online",
                    root / "Program Files" / "Brawl Online",
                ])
        for cand in candidates:
            try:
                if (cand / "Brawl Online.exe").is_file():
                    install_dir = str(cand)
                    break
            except OSError:
                continue

    return install_dir, netplay_dir


def detect_brawlback_dir() -> str:
    """Auto-detect the Brawlback Client installation directory on Windows."""
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Process -Filter \"Name='Brawlback Client.exe'\" | Select-Object -First 1 -ExpandProperty ExecutablePath)",
                ],
                text=True,
                timeout=4,
                creationflags=0x08000000,
            ).strip()
            if out and Path(out).is_file():
                return str(Path(out).resolve().parent)
        except Exception:
            pass

    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "Brawlback Client")
        candidates.append(Path(local_app) / "Brawlback Client")
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if root.is_dir():
            candidates.extend([
                root / "Brawlback Client",
                root / "Brawlback",
                root / "Program Files" / "Brawlback Client",
            ])
    for cand in candidates:
        try:
            if (cand / "Brawlback Client.exe").is_file() or (cand / "Dolphin" / "brawlback-dolphin-nogui.exe").is_file():
                return str(cand)
        except OSError:
            continue
    return ""


def _dir_to_windows_regex(folder: str) -> str:
    norm = os.path.normpath(folder).rstrip("\\/")
    return f"(?i)^{re.escape(norm)}\\\\.*\\.exe$"


def _dir_to_playback_exclude_regex(folder: str) -> str:
    norm = os.path.normpath(folder).rstrip("\\/")
    return f"(?i)^{re.escape(norm)}\\\\(?:.*\\\\)?(?:playback|spectate)\\\\.*\\.exe$"


_PLAYBACK_TOKENS = (
    "\\emissary-recomp\\playback\\",
    "\\emissary-recomp\\spectate\\",
    "\\netplay\\playback\\",
    "\\netplay\\spectate\\",
    "\\brawl online\\playback\\",
    "\\brawl online\\spectate\\",
)

_GAME_ENGINE_NAMES = frozenset((
    "wiicompiled.exe",
    "dolphin.exe",
    "brawlback-dolphin-nogui.exe",
))

_LAUNCHER_NAMES = frozenset((
    "brawl online.exe",
    "brawlback client.exe",
))


def is_playback_path(full_path: str) -> bool:
    """True when an executable belongs to Brawl Online's Spectator / Playback engine."""
    if not full_path:
        return False
    norm = full_path.replace("/", "\\").lower()
    return any(tok in norm for tok in _PLAYBACK_TOKENS)


def is_matchmaking_process(name: str, full_path: str = "") -> bool:
    """True only for real play/matchmaking engines (excludes Spectator/Playback)."""
    if (name or "").lower() not in _GAME_ENGINE_NAMES:
        return False
    return not is_playback_path(full_path)


def build_singbox_config(
    wg: WireGuardConfig,
    install_dir: str,
    netplay_dir: str,
    brawlback_dir: str = "",
    *,
    include_launcher: bool = True,
    clash_port: int = CLASH_API_PORT,
    log_file: str = "",
) -> dict:
    """Build a sing-box v1.14 config that routes ONLY netplay game engines (+ optional launcher) via WireGuard."""
    dirs = (install_dir, netplay_dir, brawlback_dir) if include_launcher else (netplay_dir, brawlback_dir)
    regexes: list[str] = []
    exclude_regexes: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        d = (d or "").strip()
        if not d:
            continue
        rx = _dir_to_windows_regex(d)
        if rx not in seen:
            seen.add(rx)
            regexes.append(rx)
            exclude_regexes.append(_dir_to_playback_exclude_regex(d))
    if not regexes:
        raise ValueError("Aucun dossier Brawl Online / Brawlback configuré.")

    dns_ip = next((d for d in wg.dns_servers if ":" not in d), "1.1.1.1")
    peer_obj: dict = {
        "address": wg.endpoint_host,
        "port": wg.endpoint_port,
        "public_key": wg.peer_public_key,
        "allowed_ips": wg.allowed_ips,
    }
    if wg.peer_preshared_key:
        peer_obj["pre_shared_key"] = wg.peer_preshared_key
    if wg.persistent_keepalive > 0:
        peer_obj["persistent_keepalive_interval"] = wg.persistent_keepalive

    # IPv4-only address list if server only routes IPv4
    tun_addrs = ["172.19.0.1/30"]
    wg_addrs = wg.addresses if any(":" in a for a in wg.addresses) else [a for a in wg.addresses if ":" not in a]
    if not wg_addrs:
        wg_addrs = ["10.8.0.2/32"]

    # Brawl Online Ranked (ENet) sends 1392-byte UDP get-ticket-resp payloads (1420-byte IPv4 packets).
    # MTU 1380 drops/fragments them and triggers "Lost connection to the mm server"; 1420 is WireGuard's
    # default and fits inside both 1500 Ethernet (1480 total) and 1492 PPPoE (1480 total).
    tunnel_mtu = max(1420, wg.mtu)

    log_cfg: dict = {"level": "warn", "timestamp": True}
    if log_file:
        log_cfg["output"] = log_file

    return {
        "log": log_cfg,
        "experimental": {
            "clash_api": {
                "external_controller": f"{CLASH_API_HOST}:{clash_port}",
            }
        },
        "dns": {
            "servers": [
                {
                    "tag": "dns-local",
                    "type": "udp",
                    "server": "1.1.1.1",
                },
                {
                    "tag": "dns-us",
                    "type": "udp",
                    "server": dns_ip,
                    "detour": "wg-us",
                },
            ],
            "rules": [
                {
                    "process_path_regex": exclude_regexes,
                    "server": "dns-local",
                },
                {
                    "process_path_regex": regexes,
                    "server": "dns-us",
                },
            ],
            "final": "dns-local",
            "strategy": "ipv4_only",
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": "bo-us-tun",
                "address": tun_addrs,
                "mtu": tunnel_mtu,
                "auto_route": True,
                "strict_route": False,
                "route_exclude_address": [f"{wg.endpoint_host}/32"] if ":" not in wg.endpoint_host else [],
                "stack": "gvisor",
            }
        ],
        "endpoints": [
            {
                "type": "wireguard",
                "tag": "wg-us",
                "system": False,
                "address": wg_addrs,
                "private_key": wg.private_key,
                "mtu": tunnel_mtu,
                "peers": [peer_obj],
            }
        ],
        "outbounds": [
            {
                "type": "direct",
                "tag": "direct",
            }
        ],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "dns-local",
            "rules": [
                {
                    "port": 53,
                    "action": "hijack-dns",
                },
                {
                    "ip_cidr": ["172.19.0.0/30"],
                    "action": "reject",
                    "method": "drop",
                },
                {
                    "ip_cidr": ["10.8.0.1/32"],
                    "outbound": "wg-us",
                },
                {
                    "ip_is_private": True,
                    "outbound": "direct",
                },
                {
                    "process_path_regex": exclude_regexes,
                    "outbound": "direct",
                },
                {
                    "process_path_regex": regexes,
                    "outbound": "wg-us",
                },
            ],
            "final": "direct",
        },
    }


def load_settings() -> dict:
    path = get_app_dir() / "companion_config.json"
    install_dir, netplay_dir = detect_brawl_online_paths()
    brawlback_dir = detect_brawlback_dir()
    def_conf = find_default_conf()
    defaults = {
        "conf_path": str(def_conf) if def_conf else "",
        "install_dir": install_dir,
        "netplay_dir": netplay_dir,
        "brawlback_dir": brawlback_dir,
        "auto_tunnel": True,
        "auto_mode": "matchmaking",  # "matchmaking" | "launcher"
        "open_with_bo": False,
    }
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update({k: v for k, v in loaded.items() if v is not None})
        except (OSError, ValueError):
            pass
    # Refresh missing auto-detected fields
    if not defaults.get("install_dir") or not Path(defaults["install_dir"]).is_dir():
        defaults["install_dir"] = install_dir
    if not defaults.get("netplay_dir") or not Path(defaults["netplay_dir"]).is_dir():
        defaults["netplay_dir"] = netplay_dir
    if not defaults.get("brawlback_dir") or not Path(defaults["brawlback_dir"]).is_dir():
        defaults["brawlback_dir"] = brawlback_dir
    if not defaults.get("conf_path") or not Path(defaults["conf_path"]).is_file():
        if def_conf:
            defaults["conf_path"] = str(def_conf)
    return defaults


def save_settings(settings: dict) -> None:
    path = get_app_dir() / "companion_config.json"
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _query_process_image_path(k32, pid: int) -> str:
    """Return full lowercase executable path for pid via QueryFullProcessImageNameW, or ''."""
    import ctypes.wintypes as wt

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_len = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return buf.value.lower()
        return ""
    finally:
        k32.CloseHandle(handle)


def _running_process_entries(resolve_paths_for: frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    """Return (lower_name, lower_full_path) pairs instantly using Win32 Toolhelp32."""
    if sys.platform != "win32":
        return []
    import ctypes.wintypes as wt

    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == ctypes.c_void_p(-1).value or snap == -1:
        return []
    entries: list[tuple[str, str]] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                name = pe.szExeFile.lower()
                full_path = _query_process_image_path(k32, pe.th32ProcessID) if name in resolve_paths_for else ""
                entries.append((name, full_path))
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        k32.CloseHandle(snap)
    return entries


def _running_process_names() -> set[str]:
    """Return lowercase process executable names instantly (<0.2 ms) using Win32 Toolhelp32."""
    return {name for name, _ in _running_process_entries()}


def is_matchmaking_running() -> bool:
    """True only while a real Brawl Online or Brawlback game/matchmaking engine is running (not Spectator/Playback)."""
    for name, full_path in _running_process_entries(resolve_paths_for=_GAME_ENGINE_NAMES):
        if is_matchmaking_process(name, full_path):
            return True
    return False


def is_game_client_running(mode: str = "matchmaking") -> bool:
    """Return True if the selected trigger mode (matchmaking or launcher) is active."""
    if mode == "matchmaking":
        return is_matchmaking_running()
    for name, full_path in _running_process_entries(resolve_paths_for=_GAME_ENGINE_NAMES):
        if name in _LAUNCHER_NAMES or is_matchmaking_process(name, full_path):
            return True
    return False


def is_brawl_online_running() -> bool:
    return is_game_client_running("launcher")


AUTOSTART_TASK_NAME = "BrawlUSCompanion_AutoStart"


def _decode_cmd_bytes(raw: bytes | None) -> str:
    """Decode Windows console command output safely without UTF-8 reader-thread errors."""
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:64]:
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("oem", "utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("latin-1", errors="replace")


def is_autostart_enabled() -> bool:
    """Return True if the Windows logon scheduled task for BrawlUSCompanion exists."""
    if sys.platform != "win32":
        return False
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", AUTOSTART_TASK_NAME],
            capture_output=True,
            timeout=4,
            creationflags=0x08000000,
        )
        return res.returncode == 0
    except Exception:
        return False


def check_disabled_ipv6_adapters() -> list[str]:
    """Return names of connected Windows adapters that have IPv6 (ms_tcpip6) disabled."""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.Virtual -eq $false } | "
                "ForEach-Object { $b = Get-NetAdapterBinding -Name $_.Name -ComponentID ms_tcpip6 -EA SilentlyContinue; "
                "if ($b -and -not $b.Enabled) { $_.Name } }",
            ],
            text=True,
            timeout=5,
            creationflags=0x08000000,
        )
        return [line.strip() for line in out.splitlines() if line.strip()]
    except Exception:
        return []


def enable_ipv6_binding(adapter_names: list[str]) -> tuple[bool, str]:
    """Enable ms_tcpip6 on the given Windows adapters (requires Admin)."""
    if sys.platform != "win32" or not adapter_names:
        return True, ""
    if not is_admin():
        return False, "Droits Administrateur requis."
    try:
        for name in adapter_names:
            safe = name.replace("'", "''")
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Enable-NetAdapterBinding -Name '{safe}' -ComponentID ms_tcpip6",
                ],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=0x08000000,
            )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Create or remove an elevated Windows logon task (--minimized, zero UAC prompt)."""
    if sys.platform != "win32":
        return False, "Disponible uniquement sur Windows."
    if not enabled:
        try:
            res = subprocess.run(
                ["schtasks", "/Delete", "/TN", AUTOSTART_TASK_NAME, "/F"],
                capture_output=True,
                timeout=5,
                creationflags=0x08000000,
            )
            err_s = _decode_cmd_bytes(res.stderr)
            out_s = _decode_cmd_bytes(res.stdout)
            if res.returncode == 0 or "cannot find" in err_s.lower() or "introuvable" in err_s.lower():
                return True, ""
            return False, (err_s or out_s or "Suppression impossible.").strip()
        except Exception as exc:
            return False, str(exc)

    if not is_admin():
        return False, "Droits Administrateur requis pour créer la tâche de démarrage auto."

    if getattr(sys, "frozen", False):
        tr = f'"{sys.executable}" --minimized'
    else:
        script = str(Path(__file__).resolve().with_name("app.py"))
        tr = f'"{sys.executable}" "{script}" --minimized'

    try:
        res = subprocess.run(
            [
                "schtasks",
                "/Create",
                "/TN",
                AUTOSTART_TASK_NAME,
                "/TR",
                tr,
                "/SC",
                "ONLOGON",
                "/RL",
                "HIGHEST",
                "/F",
            ],
            capture_output=True,
            timeout=6,
            creationflags=0x08000000,
        )
        if res.returncode == 0:
            return True, ""
        err_s = _decode_cmd_bytes(res.stderr)
        out_s = _decode_cmd_bytes(res.stdout)
        return False, (err_s or out_s or "Création de la tâche impossible.").strip()
    except Exception as exc:
        return False, str(exc)


def parse_version_num(tag: str) -> int:
    """Extract numeric version from tags like 'v12' or '12' (returns 0 if unparseable)."""
    m = re.search(r"(\d+)", str(tag or ""))
    return int(m.group(1)) if m else 0


def check_latest_release(repo: str = GITHUB_REPO, timeout: float = 6.0) -> dict:
    """Query GitHub Releases API for the latest portable BrawlUSCompanion zip."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"BrawlUSCompanion/{APP_VERSION}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    tag = str(data.get("tag_name") or "").strip()
    assets = data.get("assets") or []
    zip_url = ""
    for a in assets:
        name = str(a.get("name") or "").lower()
        dl = str(a.get("browser_download_url") or "")
        if name.endswith(".zip") and dl.startswith("https://github.com/"):
            zip_url = dl
            break
    return {
        "tag": tag,
        "version": parse_version_num(tag),
        "zip_url": zip_url,
        "html_url": str(data.get("html_url") or f"https://github.com/{repo}/releases/latest"),
        "notes": str(data.get("body") or "").strip(),
        "is_newer": parse_version_num(tag) > parse_version_num(APP_VERSION) and bool(zip_url),
    }


def stage_update_zip(zip_path: Path, staging_root: Path) -> Path:
    """Extract a release zip into staging_root safely and return the directory containing BrawlUSCompanion.exe."""
    if staging_root.exists():
        shutil.rmtree(staging_root, ignore_errors=True)
    staging_root.mkdir(parents=True, exist_ok=True)
    resolved_root = staging_root.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (resolved_root / member.filename).resolve()
            if resolved_root not in target.parents and target != resolved_root:
                raise ValueError(f"Chemin zip non autorisé : {member.filename}")
        zf.extractall(resolved_root)
    for exe in sorted(resolved_root.rglob("BrawlUSCompanion.exe")):
        return exe.parent
    raise ValueError("Archive de mise à jour invalide (BrawlUSCompanion.exe introuvable).")


def download_and_stage_update(zip_url: str, progress_cb=None) -> Path:
    """Download a GitHub release zip and extract it to runtime/update_staging."""
    if not zip_url.startswith(f"https://github.com/{GITHUB_REPO}/releases/download/"):
        raise ValueError("URL de mise à jour non autorisée.")
    rt = get_app_dir() / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    zip_path = rt / "update.zip"
    req = urllib.request.Request(zip_url, headers={"User-Agent": f"BrawlUSCompanion/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=60.0) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        tmp_zip = zip_path.with_suffix(".zip.part")
        with open(tmp_zip, "wb") as out:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress_cb and total > 0:
                    progress_cb(int(done * 100 / total))
        tmp_zip.replace(zip_path)
    return stage_update_zip(zip_path, rt / "update_staging")


def _build_updater_ps1() -> str:
    """PowerShell script that safely replaces exe/bin/README once PyInstaller bootloader exits."""
    return r"""param(
    [int]$OldPid,
    [string]$SrcDir,
    [string]$DstDir,
    [string]$RtDir,
    [int]$NoRelaunch = 0
)
$ErrorActionPreference = "Stop"
$LogFile = Join-Path $RtDir "update.log"
function Log([string]$Msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Add-Content -LiteralPath $LogFile -Value "[$ts] $Msg" -Encoding UTF8 -ErrorAction SilentlyContinue
}
function Replace-FileSafe([string]$Src, [string]$Dst) {
    $srcLen = (Get-Item -LiteralPath $Src).Length
    $tmpNew = "$Dst.new"
    $tmpBak = "$Dst.bak"
    for ($t = 0; $t -lt 30; $t++) {
        try {
            if (Test-Path -LiteralPath $tmpNew) { Remove-Item -LiteralPath $tmpNew -Force -ErrorAction SilentlyContinue }
            Copy-Item -LiteralPath $Src -Destination $tmpNew -Force
            if ((Get-Item -LiteralPath $tmpNew).Length -ne $srcLen) {
                throw "Size mismatch after copy for $Dst"
            }
            if (Test-Path -LiteralPath $Dst) {
                if (Test-Path -LiteralPath $tmpBak) { Remove-Item -LiteralPath $tmpBak -Force -ErrorAction SilentlyContinue }
                Rename-Item -LiteralPath $Dst -NewName ([System.IO.Path]::GetFileName($tmpBak)) -Force
            }
            Move-Item -LiteralPath $tmpNew -Destination $Dst -Force
            if (Test-Path -LiteralPath $tmpBak) { Remove-Item -LiteralPath $tmpBak -Force -ErrorAction SilentlyContinue }
            Log "Replaced $Dst ($srcLen bytes)"
            return
        } catch {
            if ((-not (Test-Path -LiteralPath $Dst)) -and (Test-Path -LiteralPath $tmpBak)) {
                Rename-Item -LiteralPath $tmpBak -NewName ([System.IO.Path]::GetFileName($Dst)) -Force -ErrorAction SilentlyContinue
            }
            if ($t -eq 29) { throw }
            Start-Sleep -Milliseconds 400
        }
    }
}
try {
    Log "Updater started (OldPid=$OldPid Src=$SrcDir Dst=$DstDir)"
    $exe = Join-Path $DstDir "BrawlUSCompanion.exe"
    $exeLower = $exe.ToLowerInvariant()
    $dstLower = $DstDir.ToLowerInvariant()
    # Wait for BOTH Python child ($OldPid) AND PyInstaller --onefile parent bootloader
    for ($i = 0; $i -lt 60; $i++) {
        $alive = $false
        if ($OldPid -gt 0 -and (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) {
            $alive = $true
        }
        if (-not $alive) {
            $sameExe = Get-CimInstance Win32_Process -Filter "Name='BrawlUSCompanion.exe'" -ErrorAction SilentlyContinue |
                Where-Object { $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant() -eq $exeLower }
            if ($sameExe) { $alive = $true }
        }
        if (-not $alive) { break }
        Start-Sleep -Milliseconds 300
    }
    # Stop any lingering sing-box.exe belonging to this exact folder
    Get-CimInstance Win32_Process -Filter "Name='sing-box.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($dstLower) } |
        ForEach-Object {
            Log "Stopping lingering sing-box PID=$($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    # Wait until target exe is truly unlocked
    if (Test-Path -LiteralPath $exe) {
        for ($w = 0; $w -lt 40; $w++) {
            try {
                $fs = [System.IO.File]::Open($exe, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
                $fs.Close()
                break
            } catch {
                Start-Sleep -Milliseconds 250
            }
        }
    }
    # Replace ONLY application binaries & README (never touches *.conf or companion_config.json)
    foreach ($f in @("BrawlUSCompanion.exe", "README.md")) {
        $s = Join-Path $SrcDir $f
        if (Test-Path -LiteralPath $s) {
            Replace-FileSafe $s (Join-Path $DstDir $f)
        }
    }
    $srcBin = Join-Path $SrcDir "bin"
    if (Test-Path -LiteralPath $srcBin) {
        $dstBin = Join-Path $DstDir "bin"
        New-Item -ItemType Directory -Force -Path $dstBin | Out-Null
        Get-ChildItem -LiteralPath $srcBin -File | ForEach-Object {
            Replace-FileSafe $_.FullName (Join-Path $dstBin $_.Name)
        }
    }
    Remove-Item -LiteralPath (Join-Path $RtDir "update.zip") -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $RtDir "update_staging") -Recurse -Force -ErrorAction SilentlyContinue
    Log "Update complete!"
    if ($NoRelaunch -eq 0 -and (Test-Path -LiteralPath $exe)) {
        Start-Process -FilePath $exe -WorkingDirectory $DstDir
    }
} catch {
    Log "ERROR: $($_.Exception.Message)"
    Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
    [System.Windows.MessageBox]::Show("Echec de la mise a jour :`n$($_.Exception.Message)`n`nJournal : $LogFile", "Brawl Online US Companion") | Out-Null
}
"""


def launch_self_updater(staging_dir: Path, app_dir: Path | None = None, *, no_relaunch: bool = False) -> None:
    """Spawn a detached PowerShell updater that replaces exe/bin/README once this PID exits."""
    if sys.platform != "win32":
        raise RuntimeError("Mise à jour auto disponible uniquement sur Windows.")
    target_dir = (app_dir or get_app_dir()).resolve()
    rt = target_dir / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    ps_script = rt / "apply_update.ps1"
    ps_script.write_text(_build_updater_ps1(), encoding="utf-8")
    # IMPORTANT: never combine CREATE_NO_WINDOW (0x08000000) with DETACHED_PROCESS (0x00000008);
    # on Windows they conflict and silently stop powershell.exe from executing the script!
    args = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(ps_script),
        "-OldPid",
        str(os.getpid()),
        "-SrcDir",
        str(staging_dir.resolve()),
        "-DstDir",
        str(target_dir),
        "-RtDir",
        str(rt.resolve()),
    ]
    if no_relaunch:
        args.extend(["-NoRelaunch", "1"])
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000 | 0x00000200,  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        close_fds=True,
    )


def ping_host_ms(host: str) -> int | None:
    if not host:
        return None
    try:
        out = subprocess.check_output(
            ["ping", "-n", "1", "-w", "1500", host],
            text=True,
            timeout=3,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        m = re.search(r"(?:time|temps)[=<]\s*(\d+)\s*ms", out, re.IGNORECASE)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return None


class TunnelController:
    """Manages the sing-box.exe subprocess, Clash API telemetry, and opponent geolocation."""

    def __init__(self, clash_port: int = CLASH_API_PORT):
        self.clash_port = clash_port
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._active_conf_path: Path | None = None
        self._endpoint_host = ""
        self._session_up = 0
        self._session_down = 0
        self._last_error = ""
        self._ip_cache: dict[str, str] = {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def endpoint_host(self) -> str:
        with self._lock:
            return self._endpoint_host

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def start(
        self,
        conf_path: str,
        install_dir: str,
        netplay_dir: str,
        brawlback_dir: str = "",
        *,
        include_launcher: bool = True,
    ) -> tuple[bool, str]:
        self.stop()
        bin_exe = get_bin_dir() / "sing-box.exe"
        if not bin_exe.is_file():
            err = f"sing-box.exe introuvable dans {get_bin_dir()}"
            with self._lock:
                self._last_error = err
            return False, err

        cp = Path(conf_path)
        if not cp.is_file():
            err = "Fichier .conf introuvable. Importe ton profil WireGuard."
            with self._lock:
                self._last_error = err
            return False, err

        try:
            wg = parse_wireguard_conf(cp)
            cfg_dir = get_app_dir() / "runtime"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            log_file = cfg_dir / "sing-box.log"
            cfg_obj = build_singbox_config(
                wg,
                install_dir,
                netplay_dir,
                brawlback_dir,
                include_launcher=include_launcher,
                clash_port=self.clash_port,
                log_file=str(log_file),
            )
            cfg_file = cfg_dir / "sing-box.json"
            cfg_file.write_text(json.dumps(cfg_obj, indent=2), encoding="utf-8")
        except Exception as exc:
            err = str(exc)
            with self._lock:
                self._last_error = err
            return False, err

        # Pre-flight validation using sing-box check
        chk = subprocess.run(
            [str(bin_exe), "check", "-c", str(cfg_file)],
            capture_output=True,
            text=True,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        if chk.returncode != 0:
            err = (chk.stderr or chk.stdout or "Configuration sing-box invalide").strip()
            with self._lock:
                self._last_error = err
            return False, err

        try:
            proc = subprocess.Popen(
                [str(bin_exe), "run", "-c", str(cfg_file)],
                cwd=str(get_bin_dir()),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
        except Exception as exc:
            err = f"Impossible de lancer sing-box : {exc}"
            with self._lock:
                self._last_error = err
            return False, err

        time.sleep(0.9)
        if proc.poll() is not None:
            stderr = (proc.stderr.read() if proc.stderr else "").strip()
            err = stderr or "sing-box s'est arrêté au démarrage (droits Admin requis ?)"
            with self._lock:
                self._last_error = err
            return False, err

        with self._lock:
            self._proc = proc
            self._active_conf_path = cfg_file
            self._endpoint_host = wg.endpoint_host
            self._session_up = 0
            self._session_down = 0
            self._last_error = ""
        return True, ""

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def poll_stats(self) -> dict:
        """Query sing-box Clash API for live tunneled traffic & opponent UDP region."""
        if not self.running:
            return {"up": 0, "down": 0, "opponent": "", "tunneled_conns": 0}
        try:
            with self._opener.open(f"http://{CLASH_API_HOST}:{self.clash_port}/connections", timeout=1.0) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            return {"up": self._session_up, "down": self._session_down, "opponent": "", "tunneled_conns": 0}

        up = int(data.get("uploadTotal") or 0)
        down = int(data.get("downloadTotal") or 0)
        self._session_up = up
        self._session_down = down

        conns = data.get("connections") or []
        tunneled = 0
        best_udp_ip = ""
        best_udp_bytes = 0
        for c in conns:
            chains = c.get("chains") or []
            if "wg-us" not in chains:
                continue
            tunneled += 1
            meta = c.get("metadata") or {}
            if str(meta.get("network") or "").lower() == "udp":
                dst_ip = str(meta.get("destinationIP") or "")
                dst_port = int(meta.get("destinationPort") or 0)
                if not dst_ip or dst_port in (53, 443) or dst_ip == "15.204.242.219":
                    continue
                total_b = int(c.get("upload") or 0) + int(c.get("download") or 0)
                if total_b > best_udp_bytes:
                    best_udp_bytes = total_b
                    best_udp_ip = dst_ip

        opp_label = ""
        if best_udp_ip and best_udp_bytes > 2048:
            opp_label = self._lookup_ip_region(best_udp_ip)

        return {"up": up, "down": down, "opponent": opp_label, "tunneled_conns": tunneled}

    def poll_peers(self, url: str = "http://10.8.0.1:8787/peers") -> list[dict]:
        """Query the private WireGuard-only peer status endpoint (10.8.0.1:8787) if installed on VPS."""
        if not self.running:
            return []
        try:
            with self._opener.open(url, timeout=1.5) as r:
                if r.status != 200:
                    return []
                data = json.loads(r.read().decode("utf-8", "replace"))
                peers = data.get("peers")
                return peers if isinstance(peers, list) else []
        except Exception:
            return []

    def _lookup_ip_region(self, ip: str) -> str:
        if ip in self._ip_cache:
            return self._ip_cache[ip]
        try:
            with self._opener.open(f"https://ipinfo.io/{ip}/json", timeout=3.0) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            cc = str(d.get("country") or "").upper()
            city = str(d.get("city") or "")
            reg = str(d.get("region") or "")
            label = f"{cc} · {city or reg}".strip(" ·") if cc else ip
            self._ip_cache[ip] = label
            return label
        except Exception:
            self._ip_cache[ip] = ip
            return ip
