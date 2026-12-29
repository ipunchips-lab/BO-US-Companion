"""Build portable dist/BrawlUSCompanion/ folder containing BrawlUSCompanion.exe + bin/sing-box.exe."""
from __future__ import annotations

from pathlib import Path
import shutil
import ssl
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main() -> int:
    dist_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist" / "BrawlUSCompanion"
    dist_dir.mkdir(parents=True, exist_ok=True)
    # Preserve user .conf and companion_config.json if present
    exe_path = dist_dir / "BrawlUSCompanion.exe"
    if exe_path.is_file():
        exe_path.unlink()

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        "--uac-admin",
        "--name",
        "BrawlUSCompanion",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
    ]
    rejected_pem = Path(ssl.__file__).resolve().with_name("codex-rejected-cas.pem")
    if rejected_pem.is_file():
        sep = ";" if sys.platform == "win32" else ":"
        cmd.extend(["--add-data", f"{rejected_pem}{sep}."])
    cmd.append(str(ROOT / "app.py"))
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    # Copy sing-box binary (portable, zero install required for friends!)
    src_bin = ROOT / "bin"
    dst_bin = dist_dir / "bin"
    dst_bin.mkdir(parents=True, exist_ok=True)
    for fname in ("sing-box.exe", "libcronet.dll"):
        src = src_bin / fname
        if src.is_file():
            shutil.copy2(src, dst_bin / fname)

    readme = ROOT / "README.md"
    if readme.is_file():
        shutil.copy2(readme, dist_dir / "README.md")

    total_mb = sum(p.stat().st_size for p in dist_dir.rglob("*") if p.is_file()) / (1024 * 1024)
    print(f"[OK] Portable package ready: {dist_dir} ({total_mb:.1f} Mo)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
