"""Pre-commit smoke check: py_compile, symtable audit, path detection, and real sing-box check."""
from __future__ import annotations

import builtins
import json
from pathlib import Path
import py_compile
import re
import subprocess
import symtable
import tempfile
import zipfile

from core import (
    _decode_cmd_bytes,
    APP_VERSION,
    build_singbox_config,
    detect_brawl_online_paths,
    detect_brawlback_dir,
    get_bin_dir,
    is_autostart_enabled,
    is_matchmaking_process,
    is_matchmaking_running,
    parse_version_num,
    parse_wireguard_conf,
    stage_update_zip,
)

ROOT = Path(__file__).resolve().parent
PY_FILES = [ROOT / "core.py", ROOT / "app.py", ROOT / "build_exe.py", ROOT / "smoke_check.py"]


def _check_compile_and_symtable() -> None:
    builtin_names = set(dir(builtins)) | {"__class__", "__file__", "__name__", "__package__", "__spec__", "__doc__"}
    for f in PY_FILES:
        if not f.is_file():
            continue
        py_compile.compile(str(f), doraise=True)
        src = f.read_text(encoding="utf-8")
        st = symtable.symtable(src, str(f), "exec")
        defined_top = {s.get_name() for s in st.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}

        def _walk(tbl: symtable.SymbolTable) -> None:
            for sym in tbl.get_symbols():
                if sym.is_global() and not sym.is_assigned() and not sym.is_imported():
                    name = sym.get_name()
                    if name not in defined_top and name not in builtin_names:
                        raise AssertionError(f"Unresolved global '{name}' in {f.name} ({tbl.get_name()})")
            for child in tbl.get_children():
                _walk(child)

        _walk(st)
    print("[OK] py_compile + symtable audit passed")


def _check_playback_and_helpers() -> None:
    play_path = r"C:\Users\ice_s\AppData\Roaming\Brawl Online\netplay\emissary-recomp\program\WiiCompiled.exe"
    spec_path = r"C:\Users\ice_s\AppData\Roaming\Brawl Online\netplay\emissary-recomp\playback\program\WiiCompiled.exe"
    bb_path = r"C:\Brawlback Client\Dolphin\brawlback-dolphin-nogui.exe"
    false_pos_root = r"D:\playback\Brawl Online\netplay\emissary-recomp\program\WiiCompiled.exe"

    assert is_matchmaking_process("WiiCompiled.exe", play_path) is True
    assert is_matchmaking_process("WiiCompiled.exe", spec_path) is False
    assert is_matchmaking_process("WiiCompiled.exe", false_pos_root) is True
    assert is_matchmaking_process("brawlback-dolphin-nogui.exe", bb_path) is True
    assert is_matchmaking_process("Brawl Online.exe", r"E:\BrawlOnline\Brawl Online\Brawl Online.exe") is False
    assert is_matchmaking_process("Dolphin.exe", r"C:\Users\test\AppData\Roaming\Brawl Online\netplay\Dolphin.exe") is True
    assert is_matchmaking_process("Dolphin.exe", r"C:\Users\test\AppData\Roaming\Brawl Online\netplay\playback\Dolphin.exe") is False

    # Safe decoding of non-UTF-8 French Windows console bytes (e.g. CP850 0xff NBSP)
    assert isinstance(_decode_cmd_bytes(b"Erreur\xff: introuvable"), str)
    assert isinstance(is_autostart_enabled(), bool)

    # Updater helpers: version parsing + safe zip staging (incl. zip-slip rejection) + Popen flag guard
    assert parse_version_num(APP_VERSION) >= 14
    assert parse_version_num("v15") > parse_version_num("v14")
    assert parse_version_num("invalid") == 0
    core_src = (ROOT / "core.py").read_text(encoding="utf-8")
    assert "0x08000000 | 0x00000008" not in core_src, "Never combine CREATE_NO_WINDOW with DETACHED_PROCESS"
    with tempfile.TemporaryDirectory() as td:
        zpath = Path(td) / "upd.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("BrawlUSCompanion/BrawlUSCompanion.exe", b"exe")
            zf.writestr("BrawlUSCompanion/bin/sing-box.exe", b"sb")
            zf.writestr("BrawlUSCompanion/README.md", b"rd")
        staged = stage_update_zip(zpath, Path(td) / "stage")
        assert (staged / "BrawlUSCompanion.exe").is_file()
        assert (staged / "bin" / "sing-box.exe").is_file()

        bad_zip = Path(td) / "bad.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", b"nope")
        try:
            stage_update_zip(bad_zip, Path(td) / "stage_bad")
            raise AssertionError("Expected zip-slip rejection")
        except ValueError:
            pass
    print(f"[OK] Playback/spectator, schtasks decoding & updater helpers passed (live matchmaking={is_matchmaking_running()})")


def _check_config_and_singbox() -> None:
    inst, netp = detect_brawl_online_paths()
    bb = detect_brawlback_dir()
    print(f"[INFO] Detected install_dir={inst!r} | netplay_dir={netp!r} | brawlback_dir={bb!r}")
    assert inst or netp or bb, "Expected at least one Brawl Online / Brawlback directory on this PC"

    sample_conf = """[Interface]
PrivateKey = cGFzc3dvcmRwYXNzd29yZHBhc3N3b3JkcGFzc3dvcmQ=
Address = 10.8.0.2/32
DNS = 1.1.1.1
MTU = 1380

[Peer]
PublicKey = IxzmPZvv/ghNTxvtFE6/5zHVlq69TkKW4XyL4uNCuk4=
Endpoint = 45.63.15.159:51820
AllowedIPs = 0.0.0.0/0
PersistentKeepalive = 25
"""
    netplay_sample = netp or r"C:\Users\test\AppData\Roaming\Brawl Online\netplay"
    play_exe = netplay_sample.rstrip("\\/") + r"\emissary-recomp\program\WiiCompiled.exe"
    spec_exe = netplay_sample.rstrip("\\/") + r"\emissary-recomp\playback\program\WiiCompiled.exe"

    with tempfile.TemporaryDirectory() as td:
        cp = Path(td) / "test.conf"
        cp.write_text(sample_conf, encoding="utf-8")
        wg = parse_wireguard_conf(cp)
        assert wg.endpoint_host == "45.63.15.159" and wg.endpoint_port == 51820

        cfg = build_singbox_config(
            wg,
            inst or r"E:\BrawlOnline\Brawl Online",
            netplay_sample,
            bb or r"C:\Brawlback Client",
            include_launcher=True,
        )
        cfg_mm = build_singbox_config(
            wg,
            inst or r"E:\BrawlOnline\Brawl Online",
            netplay_sample,
            bb or r"C:\Brawlback Client",
            include_launcher=False,
        )

        # Verify bypass rule precedes wg-us / dns-us, MTU >= 1420, direct UDP DNS (no OS loop), gvisor stack, and TUN loop guard
        for label, c, expected_n in (("launcher", cfg, 3), ("matchmaking", cfg_mm, 2)):
            assert c["inbounds"][0]["mtu"] == 1420, f"{label}: tun-in mtu must be 1420, got {c['inbounds'][0]['mtu']}"
            assert c["inbounds"][0]["stack"] == "gvisor", f"{label}: tun-in stack must be gvisor"
            assert c["endpoints"][0]["mtu"] == 1420, f"{label}: wg-us mtu must be 1420, got {c['endpoints'][0]['mtu']}"
            assert c["dns"]["servers"][0]["type"] == "udp" and c["dns"]["servers"][0]["server"] == "1.1.1.1"
            dns_rules = c["dns"]["rules"]
            assert dns_rules[0]["server"] == "dns-local", f"{label}: dns bypass must precede dns-us"
            assert dns_rules[1]["server"] == "dns-us"
            assert len(dns_rules[1]["process_path_regex"]) == expected_n

            route_rules = c["route"]["rules"]
            assert route_rules[0].get("action") == "hijack-dns"
            assert route_rules[1].get("ip_cidr") == ["172.19.0.0/30"] and route_rules[1].get("action") == "reject"
            assert route_rules[4]["outbound"] == "direct", f"{label}: route bypass must precede wg-us"
            assert route_rules[5]["outbound"] == "wg-us"
            assert len(route_rules[5]["process_path_regex"]) == expected_n

            excl_res = [re.compile(rx) for rx in route_rules[4]["process_path_regex"]]
            incl_res = [re.compile(rx) for rx in route_rules[5]["process_path_regex"]]
            assert any(r.search(spec_exe) for r in excl_res), f"{label}: spectator exe not matched by bypass regex"
            assert not any(r.search(play_exe) for r in excl_res), f"{label}: play exe wrongly matched by bypass regex"
            assert any(r.search(play_exe) for r in incl_res), f"{label}: play exe not matched by wg-us regex"

        sb = get_bin_dir() / "sing-box.exe"
        assert sb.is_file(), f"sing-box.exe missing at {sb}"
        for label, c in (("launcher", cfg), ("matchmaking", cfg_mm)):
            out_json = Path(td) / f"sing-box-{label}.json"
            out_json.write_text(json.dumps(c, indent=2), encoding="utf-8")
            res = subprocess.run([str(sb), "check", "-c", str(out_json)], capture_output=True, text=True)
            if res.returncode != 0:
                raise AssertionError(f"sing-box check ({label}) failed:\n{res.stderr}\n{res.stdout}\n{out_json.read_text()}")
    print("[OK] WireGuard parse + playback bypass + real sing-box v1.14.12 config check (both modes) passed")


def main() -> int:
    _check_compile_and_symtable()
    _check_playback_and_helpers()
    _check_config_and_singbox()
    print("[ALL PASS] Brawl Online US Companion smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
