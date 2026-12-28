"""Pre-commit smoke check: py_compile, symtable audit, path detection, and real sing-box check."""
from __future__ import annotations

import builtins
import json
from pathlib import Path
import py_compile
import subprocess
import symtable
import tempfile

from core import (
    build_singbox_config,
    detect_brawl_online_paths,
    detect_brawlback_dir,
    get_bin_dir,
    parse_wireguard_conf,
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
    with tempfile.TemporaryDirectory() as td:
        cp = Path(td) / "test.conf"
        cp.write_text(sample_conf, encoding="utf-8")
        wg = parse_wireguard_conf(cp)
        assert wg.endpoint_host == "45.63.15.159" and wg.endpoint_port == 51820

        cfg = build_singbox_config(
            wg,
            inst or r"E:\BrawlOnline\Brawl Online",
            netp or r"C:\Users\test\AppData\Roaming\Brawl Online\netplay",
            bb or r"C:\Brawlback Client",
            include_launcher=True,
        )
        assert len(cfg["route"]["rules"][3]["process_path_regex"]) == 3
        cfg_mm = build_singbox_config(
            wg,
            inst or r"E:\BrawlOnline\Brawl Online",
            netp or r"C:\Users\test\AppData\Roaming\Brawl Online\netplay",
            bb or r"C:\Brawlback Client",
            include_launcher=False,
        )
        assert len(cfg_mm["route"]["rules"][3]["process_path_regex"]) == 2
        out_json = Path(td) / "sing-box.json"
        out_json.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        sb = get_bin_dir() / "sing-box.exe"
        assert sb.is_file(), f"sing-box.exe missing at {sb}"
        res = subprocess.run([str(sb), "check", "-c", str(out_json)], capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"sing-box check failed:\n{res.stderr}\n{res.stdout}\n{out_json.read_text()}")
    print("[OK] WireGuard parse + real sing-box v1.14.12 config check passed")


def main() -> int:
    _check_compile_and_symtable()
    _check_config_and_singbox()
    print("[ALL PASS] Brawl Online US Companion smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
