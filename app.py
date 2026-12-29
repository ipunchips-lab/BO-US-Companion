"""Brawl Online US Companion — Portable PySide6 tray app (sing-box + Wintun)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from core import (
    APP_NAME,
    APP_VERSION,
    TunnelController,
    check_disabled_ipv6_adapters,
    check_latest_release,
    detect_brawl_online_paths,
    detect_brawlback_dir,
    download_and_stage_update,
    enable_ipv6_binding,
    is_admin,
    is_autostart_enabled,
    is_game_client_running,
    launch_self_updater,
    load_settings,
    ping_host_ms,
    relaunch_as_admin,
    save_settings,
    set_autostart_enabled,
)

STYLE = """
QWidget#Root {
    background-color: #0b1017;
    color: #eef3f7;
    font-family: "Segoe UI", sans-serif;
}
QFrame#HeaderCard, QFrame#PanelCard {
    background-color: #10161f;
    border: 1px solid #202b3a;
    border-radius: 12px;
}
QFrame#KpiBox {
    background-color: #141b25;
    border: 1px solid #202b3a;
    border-radius: 9px;
}
QLabel#BadgePPlus {
    background-color: #ccf782;
    color: #101912;
    font-size: 10px;
    font-weight: 900;
    padding: 2px 6px;
    border-radius: 4px;
}
QLabel#TitleLbl {
    font-size: 15px;
    font-weight: 800;
    color: #f4f8fb;
}
QLabel#StatusLbl {
    font-size: 11px;
    font-weight: 900;
    letter-spacing: 0.6px;
    padding: 4px 10px;
    border-radius: 99px;
    color: #9cc7f0;
    background-color: #162231;
    border: 1px solid #35506d;
}
QLabel#StateBanner {
    font-size: 11.5px;
    font-weight: 700;
    padding: 6px 10px;
    border-radius: 8px;
    color: #b7c8da;
    background-color: #141d29;
    border: 1px solid #243347;
}
QLabel#KpiKey {
    font-size: 9.5px;
    font-weight: 800;
    color: #889bb0;
    letter-spacing: 0.6px;
}
QLabel#KpiVal {
    font-size: 15px;
    font-weight: 800;
    color: #f4f8fb;
}
QLabel#FieldLbl {
    font-size: 10.5px;
    font-weight: 700;
    color: #889bb0;
}
QLabel#HintLbl {
    font-size: 10.5px;
    color: #6f8299;
}
QLineEdit, QComboBox {
    background-color: #0a101d;
    border: 1px solid #202b3a;
    border-radius: 7px;
    color: #d6e4d2;
    padding: 4px 8px;
    min-height: 22px;
    font-size: 11.5px;
}
QComboBox QAbstractItemView {
    background-color: #10161f;
    color: #d6e4d2;
    selection-background-color: #1f3325;
}
QPushButton {
    background-color: #182640;
    color: #eef3f7;
    border: 1px solid #2b4166;
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 700;
}
QPushButton:hover {
    background-color: #213457;
}
QPushButton#ToggleOn {
    background-color: #ccf782;
    color: #101912;
    border-color: #ccf782;
    font-weight: 800;
    font-size: 13px;
    padding: 10px 14px;
}
QPushButton#ToggleOn:hover {
    background-color: #dcff9e;
}
QPushButton#ToggleOff {
    background-color: #3b1924;
    color: #ff9aa7;
    border-color: #793147;
    font-weight: 800;
    font-size: 13px;
    padding: 10px 14px;
}
QPushButton#ToggleOff:hover {
    background-color: #4c2130;
}
QPushButton#SmallBtn {
    padding: 5px 9px;
    font-size: 11px;
}
QCheckBox {
    color: #d6e4d2;
    font-size: 11.5px;
    font-weight: 600;
    spacing: 7px;
}
"""


def _make_tray_icon(color_hex: str) -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#10161f"))
    p.setPen(QColor(color_hex))
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)
    p.setBrush(QColor(color_hex))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(18, 18, 28, 28)
    p.end()
    return QIcon(pm)


def _fmt_bytes(b: int) -> str:
    if b < 1024 * 1024:
        return f"{b / 1024:.0f} Ko"
    if b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.1f} Mo"
    return f"{b / (1024 * 1024 * 1024):.2f} Go"


class CompanionWindow(QWidget):
    stats_ready = Signal(dict)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle(APP_NAME)
        self.setFixedSize(460, 682)

        self.settings = load_settings()
        self.ctrl = TunnelController()
        self._quitting = False
        self._last_bo_running = False
        self._last_launcher_running = False
        self._busy = False
        self._admin_prompted = False
        self._ipv6_prompted = False
        self._manual_override: bool | None = None
        self._last_ping_at = 0.0
        self._last_ping_ms: int | None = None
        self._last_peers_at = 0.0
        self._last_peers: list[dict] = []
        self._poll_active = False
        self._update_info: dict | None = None
        self._updating = False

        self.icon_idle = _make_tray_icon("#889bb0")
        self.icon_wait = _make_tray_icon("#77baf2")
        self.icon_conn = _make_tray_icon("#f7d57e")
        self.icon_on = _make_tray_icon("#ccf782")
        self.icon_err = _make_tray_icon("#ff7a8a")

        self.setWindowIcon(self.icon_idle)
        self.setStyleSheet(STYLE)
        self._build_ui()
        self._build_tray()
        self._load_fields()
        self.stats_ready.connect(self._apply_poll_stats)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._update_status_ui()
        # Silent background update check (does not block UI or pop dialogs)
        QTimer.singleShot(3500, lambda: self._check_updates(manual=False))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Header card
        self.hdr_card = QFrame()
        self.hdr_card.setObjectName("HeaderCard")
        hl = QVBoxLayout(self.hdr_card)
        hl.setContentsMargins(14, 12, 14, 12)
        hl.setSpacing(8)

        top = QHBoxLayout()
        badge = QLabel("BO")
        badge.setObjectName("BadgePPlus")
        top.addWidget(badge)
        title = QLabel("US East Companion")
        title.setObjectName("TitleLbl")
        top.addWidget(title)
        ver_lbl = QLabel(APP_VERSION)
        ver_lbl.setStyleSheet("color: #6f8299; font-size: 10.5px; font-weight: 700; padding-top: 2px;")
        top.addWidget(ver_lbl)
        top.addStretch(1)
        self.status_lbl = QLabel("○ ARRÊTÉ")
        self.status_lbl.setObjectName("StatusLbl")
        top.addWidget(self.status_lbl)
        hl.addLayout(top)

        self.state_banner = QLabel("ARRÊTÉ — Trafic 100 % sur ta fibre locale")
        self.state_banner.setObjectName("StateBanner")
        hl.addWidget(self.state_banner)

        kpis = QHBoxLayout()
        kpis.setSpacing(6)
        self.kpi_ping = self._make_kpi(kpis, "PING VPS", "—")
        self.kpi_conns = self._make_kpi(kpis, "TUNNEL", "0")
        self.kpi_data = self._make_kpi(kpis, "SESSION", "0 Ko")
        self.kpi_opp = self._make_kpi(kpis, "ADVERSAIRE", "—")
        hl.addLayout(kpis)

        self.peers_lbl = QLabel("Amis connectés : —")
        self.peers_lbl.setObjectName("HintLbl")
        self.peers_lbl.setWordWrap(True)
        hl.addWidget(self.peers_lbl)

        self.toggle_btn = QPushButton("Activer le tunnel US East")
        self.toggle_btn.setObjectName("ToggleOn")
        self.toggle_btn.clicked.connect(self._on_toggle_clicked)
        hl.addWidget(self.toggle_btn)

        actions = QHBoxLayout()
        self.auto_chk = QCheckBox("Auto :")
        self.auto_chk.setChecked(bool(self.settings.get("auto_tunnel", True)))
        self.auto_chk.toggled.connect(self._on_auto_toggled)
        actions.addWidget(self.auto_chk)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Matchmaking / En jeu (WiiCompiled)", "matchmaking")
        self.mode_combo.addItem("Launcher ouvert (BO / Brawlback)", "launcher")
        cur_mode = str(self.settings.get("auto_mode") or "matchmaking")
        self.mode_combo.setCurrentIndex(1 if cur_mode == "launcher" else 0)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        actions.addWidget(self.mode_combo, 1)
        launch_btn = QPushButton("Lancer BO")
        launch_btn.setObjectName("SmallBtn")
        launch_btn.clicked.connect(self._launch_brawl_online)
        actions.addWidget(launch_btn)
        hl.addLayout(actions)
        root.addWidget(self.hdr_card)

        # Config card
        cfg = QFrame()
        cfg.setObjectName("PanelCard")
        cl = QVBoxLayout(cfg)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(7)

        self.conf_edit = self._make_path_row(cl, "Profil WireGuard (.conf)", self._pick_conf)
        self.install_edit = self._make_path_row(cl, "Dossier Brawl Online (Brawl Online.exe)", self._pick_install_dir)
        self.netplay_edit = self._make_path_row(cl, "Dossier Netplay BO (AppData\\Roaming\\...\\netplay)", self._pick_netplay_dir)
        self.brawlback_edit = self._make_path_row(cl, "Dossier Brawlback (Brawlback Client.exe + Dolphin)", self._pick_brawlback_dir)

        row_b = QHBoxLayout()
        row_b.setSpacing(6)
        auto_det_btn = QPushButton("Auto-détecter dossiers")
        auto_det_btn.setObjectName("SmallBtn")
        auto_det_btn.clicked.connect(self._redetect_paths)
        row_b.addWidget(auto_det_btn)
        self.update_btn = QPushButton("MàJ")
        self.update_btn.setObjectName("SmallBtn")
        self.update_btn.setToolTip(f"Vérifier les mises à jour GitHub (actuelle : {APP_VERSION})")
        self.update_btn.clicked.connect(self._on_update_clicked)
        row_b.addWidget(self.update_btn)
        row_b.addStretch(1)
        admin_txt = "Admin OK" if is_admin() else "⚠ Non admin"
        self.admin_lbl = QLabel(admin_txt)
        self.admin_lbl.setObjectName("HintLbl")
        self.admin_lbl.setStyleSheet(f"color: {'#5ce6a0' if is_admin() else '#f7d57e'}; font-weight: 700; font-size: 10.5px;")
        row_b.addWidget(self.admin_lbl)
        cl.addLayout(row_b)

        self.open_bo_chk = QCheckBox("Ouvrir avec Brawl Online (veille discrète au démarrage Windows)")
        self.open_bo_chk.setChecked(bool(self.settings.get("open_with_bo", False)) or is_autostart_enabled())
        self.open_bo_chk.toggled.connect(self._on_open_with_bo_toggled)
        cl.addWidget(self.open_bo_chk)
        root.addWidget(cfg)

        self.hint_lbl = QLabel(
            "Seuls le matchmaking/jeu et Brawlback passent par le tunnel US.\n"
            "Spectateur, OBS, Discord, navigateur et Steam restent en direct."
        )
        self.hint_lbl.setObjectName("HintLbl")
        self.hint_lbl.setWordWrap(True)
        root.addWidget(self.hint_lbl)
        root.addStretch(1)

    def _make_kpi(self, layout: QHBoxLayout, key: str, val: str) -> QLabel:
        box = QFrame()
        box.setObjectName("KpiBox")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 7, 10, 7)
        bl.setSpacing(2)
        kl = QLabel(key)
        kl.setObjectName("KpiKey")
        vl = QLabel(val)
        vl.setObjectName("KpiVal")
        bl.addWidget(kl)
        bl.addWidget(vl)
        layout.addWidget(box, 1)
        return vl

    def _make_path_row(self, parent: QVBoxLayout, label: str, handler) -> QLineEdit:
        lbl = QLabel(label)
        lbl.setObjectName("FieldLbl")
        parent.addWidget(lbl)
        row = QHBoxLayout()
        row.setSpacing(6)
        edit = QLineEdit()
        edit.editingFinished.connect(self._save_from_fields)
        row.addWidget(edit, 1)
        btn = QPushButton("…")
        btn.setObjectName("SmallBtn")
        btn.setFixedWidth(34)
        btn.clicked.connect(handler)
        row.addWidget(btn)
        parent.addLayout(row)
        return edit

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.icon_idle, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        act_open = QAction("Ouvrir", self)
        act_open.triggered.connect(self._show_window)
        self.act_toggle = QAction("Activer le tunnel US East", self)
        self.act_toggle.triggered.connect(self._on_toggle_clicked)
        act_launch = QAction("Lancer Brawl Online", self)
        act_launch.triggered.connect(self._launch_brawl_online)
        act_quit = QAction("Quitter", self)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_open)
        menu.addAction(self.act_toggle)
        menu.addAction(act_launch)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _load_fields(self) -> None:
        self.conf_edit.setText(str(self.settings.get("conf_path") or ""))
        self.install_edit.setText(str(self.settings.get("install_dir") or ""))
        self.netplay_edit.setText(str(self.settings.get("netplay_dir") or ""))
        self.brawlback_edit.setText(str(self.settings.get("brawlback_dir") or ""))

    def _save_from_fields(self) -> None:
        self.settings["conf_path"] = self.conf_edit.text().strip()
        self.settings["install_dir"] = self.install_edit.text().strip()
        self.settings["netplay_dir"] = self.netplay_edit.text().strip()
        self.settings["brawlback_dir"] = self.brawlback_edit.text().strip()
        self.settings["auto_tunnel"] = bool(self.auto_chk.isChecked())
        self.settings["auto_mode"] = str(self.mode_combo.currentData() or "matchmaking")
        self.settings["open_with_bo"] = bool(self.open_bo_chk.isChecked())
        save_settings(self.settings)

    def _pick_conf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choisir un fichier WireGuard", "", "WireGuard (*.conf)")
        if path:
            self.conf_edit.setText(path)
            self._save_from_fields()

    def _pick_install_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier contenant Brawl Online.exe")
        if d:
            self.install_edit.setText(d)
            self._save_from_fields()

    def _pick_netplay_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier netplay contenant Dolphin.exe")
        if d:
            self.netplay_edit.setText(d)
            self._save_from_fields()

    def _pick_brawlback_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier contenant Brawlback Client.exe")
        if d:
            self.brawlback_edit.setText(d)
            self._save_from_fields()

    def _redetect_paths(self) -> None:
        inst, netp = detect_brawl_online_paths()
        bb = detect_brawlback_dir()
        if inst:
            self.install_edit.setText(inst)
        if netp:
            self.netplay_edit.setText(netp)
        if bb:
            self.brawlback_edit.setText(bb)
        self._save_from_fields()
        self.hint_lbl.setText(
            f"Détecté : {'BO' if inst else 'BO -'} · {'Netplay' if netp else 'Netplay -'} · {'Brawlback' if bb else 'Brawlback -'}"
        )

    def _check_updates(self, manual: bool = False) -> None:
        if self._updating:
            return
        if manual:
            self.update_btn.setEnabled(False)
            self.update_btn.setText("…")

        def _worker() -> None:
            try:
                info = check_latest_release()
                self.stats_ready.emit({"event": "update_check", "ok": True, "manual": manual, "info": info})
            except Exception as exc:
                self.stats_ready.emit({"event": "update_check", "ok": False, "manual": manual, "err": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_clicked(self) -> None:
        if self._updating:
            return
        if not self._update_info or not self._update_info.get("is_newer"):
            self._check_updates(manual=True)
            return
        info = self._update_info
        tag = info["tag"]
        notes = (info.get("notes") or "").strip()
        if len(notes) > 350:
            notes = notes[:350] + "…"
        body = (
            f"Mettre à jour vers {tag} maintenant ?\n\n"
            f"{notes}\n\n"
            "Ton fichier .conf et ta configuration seront conservés."
        )
        res = QMessageBox.question(self, f"Mise à jour {tag}", body)
        if res != QMessageBox.StandardButton.Yes:
            return
        if not getattr(sys, "frozen", False):
            QMessageBox.information(self, f"Mise à jour {tag}", f"Mode sources : télécharge {info['html_url']}")
            return
        self._updating = True
        self._manual_override = False
        self.ctrl.stop()
        self.update_btn.setEnabled(False)
        self.update_btn.setText("0 %")
        self.hint_lbl.setText(f"Téléchargement de {tag}…")
        self.hint_lbl.setStyleSheet("color: #f7d57e; font-size: 10.5px;")
        zip_url = info["zip_url"]

        def _worker() -> None:
            try:
                staging_dir = download_and_stage_update(
                    zip_url,
                    progress_cb=lambda pct: self.stats_ready.emit({"event": "update_prog", "pct": pct}),
                )
                self.stats_ready.emit({"event": "update_ready", "ok": True, "staging_dir": str(staging_dir)})
            except Exception as exc:
                self.stats_ready.emit({"event": "update_ready", "ok": False, "err": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_auto_toggled(self, checked: bool) -> None:
        self._manual_override = None
        self._save_from_fields()
        self._update_status_ui()

    def _on_open_with_bo_toggled(self, checked: bool) -> None:
        ok, err = set_autostart_enabled(bool(checked))
        if not ok:
            self.open_bo_chk.blockSignals(True)
            self.open_bo_chk.setChecked(not checked)
            self.open_bo_chk.blockSignals(False)
            self.hint_lbl.setText(f"Démarrage auto : {err}")
            self.hint_lbl.setStyleSheet("color: #f7d57e; font-size: 10.5px;")
            return
        self._save_from_fields()
        if checked:
            self.hint_lbl.setText("Activé : le compagnon s'ouvrira avec Brawl Online (0 popup UAC).")
            self.hint_lbl.setStyleSheet("color: #5ce6a0; font-size: 10.5px;")
        else:
            self.hint_lbl.setText("Désactivé : tâche de démarrage automatique supprimée.")
            self.hint_lbl.setStyleSheet("color: #6f8299; font-size: 10.5px;")

    def _on_mode_changed(self, idx: int) -> None:
        self._manual_override = None
        self._save_from_fields()
        if self.ctrl.running:
            # Restart tunnel cleanly with the new launcher/matchmaking routing scope
            self._start_tunnel()
        else:
            self._update_status_ui()

    def _on_toggle_clicked(self) -> None:
        if self.ctrl.running:
            self._manual_override = False
            self._stop_tunnel()
        else:
            self._manual_override = True
            self._start_tunnel()

    def _start_tunnel(self) -> None:
        if self._busy:
            return
        self._save_from_fields()
        if not is_admin():
            if self._admin_prompted:
                self.hint_lbl.setText("Droits Administrateur requis : relance l'appli en Administrateur.")
                self.hint_lbl.setStyleSheet("color: #f7d57e; font-size: 10.5px;")
                return
            self._admin_prompted = True
            self._timer.stop()
            res = QMessageBox.question(
                self,
                "Droits Administrateur requis",
                "Créer la carte virtuelle Wintun et router uniquement Brawl Online nécessite les droits Administrateur.\n\nRelancer en Administrateur maintenant ?",
            )
            if res == QMessageBox.StandardButton.Yes and relaunch_as_admin():
                self._quit_app()
                return
            self.auto_chk.setChecked(False)
            self._timer.start()
            return
        if not self._ipv6_prompted:
            disabled_v6 = check_disabled_ipv6_adapters()
            if disabled_v6:
                self._ipv6_prompted = True
                self._timer.stop()
                names_s = ", ".join(disabled_v6)
                res = QMessageBox.question(
                    self,
                    "IPv6 désactivé sur ta carte réseau",
                    f"TCP/IPv6 est désactivé sur : {names_s}.\n"
                    "Sans lui, sing-box (WireGuard) échoue avec « Can't reach the server » dans Dolphin.\n\n"
                    "L'activer automatiquement maintenant ?",
                )
                if res == QMessageBox.StandardButton.Yes:
                    enable_ipv6_binding(disabled_v6)
                self._timer.start()
        self._busy = True
        self.hdr_card.setStyleSheet("QFrame#HeaderCard { background-color: #151812; border: 2px solid #b5973b; border-radius: 12px; }")
        self.status_lbl.setText("● CONNEXION…")
        self.status_lbl.setStyleSheet("color: #f7d57e; background-color: #2b2412; border: 1px solid #b5973b; border-radius: 99px; padding: 4px 10px; font-weight: 900; font-size: 11px;")
        self.state_banner.setText("CONNEXION EN COURS — Démarrage du tunnel US East…")
        self.state_banner.setStyleSheet("color: #f7d57e; background-color: #241f12; border: 1px solid #6e5b27; border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 11.5px;")
        self.tray.setIcon(self.icon_conn)
        self.toggle_btn.setEnabled(False)

        conf_path = self.settings["conf_path"]
        inst = self.settings["install_dir"]
        netp = self.settings["netplay_dir"]
        bb = self.settings.get("brawlback_dir", "")
        include_launcher = (self.settings.get("auto_mode") == "launcher")

        def _worker() -> None:
            ok, err = self.ctrl.start(conf_path, inst, netp, bb, include_launcher=include_launcher)
            self._busy = False
            self.stats_ready.emit({"event": "start", "ok": ok, "err": err})

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_tunnel(self) -> None:
        self.ctrl.stop()
        self._last_ping_ms = None
        self._update_status_ui()

    def _launch_brawl_online(self) -> None:
        inst = Path(self.install_edit.text().strip())
        exe = inst / "Brawl Online.exe"
        if not exe.is_file():
            QMessageBox.warning(self, APP_NAME, f"Introuvable : {exe}")
            return
        if not self.ctrl.running and self.auto_chk.isChecked() and self.settings.get("auto_mode") == "launcher":
            self._manual_override = None
            self._start_tunnel()
        try:
            subprocess.Popen([str(exe)], cwd=str(inst))
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))

    def _tick(self) -> None:
        if self._busy or self._poll_active or self._updating:
            return
        self._poll_active = True

        def _poll() -> None:
            mode = str(self.settings.get("auto_mode") or "matchmaking")
            bo_up = is_game_client_running(mode)
            launcher_up = is_game_client_running("launcher")
            stats = self.ctrl.poll_stats() if self.ctrl.running else {}
            now = time.monotonic()
            ping_ms = self._last_ping_ms
            if self.ctrl.running and self.ctrl.endpoint_host and (now - self._last_ping_at) >= 5.0:
                self._last_ping_at = now
                ping_ms = ping_host_ms(self.ctrl.endpoint_host)
            peers = self._last_peers
            if self.ctrl.running and (now - self._last_peers_at) >= 8.0:
                self._last_peers_at = now
                peers = self.ctrl.poll_peers()
            self.stats_ready.emit({
                "event": "poll",
                "bo_up": bo_up,
                "launcher_up": launcher_up,
                "stats": stats,
                "ping_ms": ping_ms,
                "peers": peers,
            })

        threading.Thread(target=_poll, daemon=True).start()

    def _apply_poll_stats(self, payload: dict) -> None:
        ev = payload.get("event")
        if ev == "update_check":
            self.update_btn.setEnabled(True)
            if not payload.get("ok"):
                self.update_btn.setText("MàJ")
                if payload.get("manual"):
                    self.hint_lbl.setText(f"Vérification MàJ impossible : {str(payload.get('err') or '')[:90]}")
                    self.hint_lbl.setStyleSheet("color: #f7d57e; font-size: 10.5px;")
                return
            info = payload["info"]
            self._update_info = info
            if info.get("is_newer"):
                tag = info["tag"]
                self.update_btn.setText(f"▲ MàJ {tag}")
                self.update_btn.setStyleSheet(
                    "background-color: #1e311d; color: #ccf782; border: 1px solid #8bbd4d; "
                    "border-radius: 8px; padding: 5px 9px; font-size: 11px; font-weight: 800;"
                )
                self.hint_lbl.setText(f"Nouvelle version {tag} disponible — clique « MàJ {tag} ».")
                self.hint_lbl.setStyleSheet("color: #ccf782; font-size: 10.5px;")
            else:
                self.update_btn.setText("MàJ")
                self.update_btn.setStyleSheet("")
                if payload.get("manual"):
                    self.hint_lbl.setText(f"Tu es déjà à jour ({APP_VERSION}).")
                    self.hint_lbl.setStyleSheet("color: #5ce6a0; font-size: 10.5px;")
            return

        if ev == "update_prog":
            self.update_btn.setText(f"{int(payload.get('pct') or 0)} %")
            return

        if ev == "update_ready":
            if not payload.get("ok"):
                self._updating = False
                self.update_btn.setEnabled(True)
                self.update_btn.setText("MàJ")
                self.hint_lbl.setText(f"Échec MàJ : {str(payload.get('err') or '')[:100]}")
                self.hint_lbl.setStyleSheet("color: #ff7a8a; font-size: 10.5px;")
                return
            try:
                launch_self_updater(Path(payload["staging_dir"]))
            except Exception as exc:
                self._updating = False
                self.update_btn.setEnabled(True)
                self.hint_lbl.setText(f"Échec lancement MàJ : {str(exc)[:100]}")
                self.hint_lbl.setStyleSheet("color: #ff7a8a; font-size: 10.5px;")
                return
            self._quit_app()
            return

        if ev == "start":
            self.toggle_btn.setEnabled(True)
            if not payload.get("ok"):
                err = str(payload.get("err") or "Erreur inconnue")
                self.hint_lbl.setText(f"Erreur : {err[:140]}")
                self.hint_lbl.setStyleSheet("color: #ff7a8a; font-size: 10.5px;")
                self.hdr_card.setStyleSheet("QFrame#HeaderCard { background-color: #1b1116; border: 2px solid #a83c52; border-radius: 12px; }")
                self.status_lbl.setText("▲ ERREUR")
                self.status_lbl.setStyleSheet("color: #ff9aa7; background-color: #361722; border: 1px solid #a83c52; border-radius: 99px; padding: 4px 10px; font-weight: 900; font-size: 11px;")
                self.state_banner.setText("ERREUR — Impossible de démarrer le tunnel (voir ci-dessous)")
                self.state_banner.setStyleSheet("color: #ff9aa7; background-color: #2a131b; border: 1px solid #6e2937; border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 11.5px;")
                self.tray.setIcon(self.icon_err)
                self.toggle_btn.setEnabled(True)
                return
            else:
                scope_lbl = "Brawl Online + netplay + Brawlback" if self.settings.get("auto_mode") == "launcher" else "Matchmaking / Dolphin (launcher & chat en direct FR)"
                self.hint_lbl.setText(f"Tunnel actif : {scope_lbl}.")
                self.hint_lbl.setStyleSheet("color: #5ce6a0; font-size: 10.5px;")
            self._update_status_ui()
            return

        self._poll_active = False
        bo_up = bool(payload.get("bo_up"))
        launcher_up = bool(payload.get("launcher_up"))
        stats = payload.get("stats") or {}
        self._last_ping_ms = payload.get("ping_ms")

        if launcher_up != self._last_launcher_running:
            self._last_launcher_running = launcher_up
            if self.open_bo_chk.isChecked():
                if launcher_up:
                    self._show_window()
                elif not self._quitting and self.tray.isVisible():
                    self.hide()

        if bo_up != self._last_bo_running:
            self._last_bo_running = bo_up
            self._manual_override = None

        if self.auto_chk.isChecked() and self._manual_override is None:
            if bo_up and not self.ctrl.running:
                self._start_tunnel()
                return
            if not bo_up and self.ctrl.running:
                self._stop_tunnel()
                return

        if self.ctrl.running:
            self.kpi_ping.setText(f"{self._last_ping_ms} ms" if self._last_ping_ms is not None else "—")
            self.kpi_conns.setText(str(int(stats.get("tunneled_conns") or 0)))
            total = int(stats.get("up") or 0) + int(stats.get("down") or 0)
            self.kpi_data.setText(_fmt_bytes(total))
            opp = str(stats.get("opponent") or "")
            self.kpi_opp.setText(opp or "En file")
            peers = payload.get("peers") or []
            self._last_peers = peers
            if peers:
                online_n = sum(1 for p in peers if p.get("online"))
                parts = [f"{'●' if p.get('online') else '○'} {p.get('name', '?')}" for p in peers]
                self.peers_lbl.setText(f"Amis en ligne ({online_n}/{len(peers)}) : " + "  ".join(parts))
                self.peers_lbl.setStyleSheet("color: #ccf782; font-size: 10.5px; font-weight: 600;")
            else:
                self.peers_lbl.setText("Amis en ligne : service VPS non installé")
                self.peers_lbl.setStyleSheet("color: #6f8299; font-size: 10.5px;")
        else:
            self.kpi_ping.setText("—")
            self.kpi_conns.setText("0")
            self.kpi_data.setText("0 Ko")
            self.kpi_opp.setText("—")
            self.peers_lbl.setText("Amis en ligne : —")
            self.peers_lbl.setStyleSheet("color: #6f8299; font-size: 10.5px;")
        self._update_status_ui()

    def _update_status_ui(self) -> None:
        if self.ctrl.running:
            self.hdr_card.setStyleSheet("QFrame#HeaderCard { background-color: #111b16; border: 2px solid #96c954; border-radius: 12px; }")
            self.status_lbl.setText("● ACTIF · US EAST")
            self.status_lbl.setStyleSheet("color: #ccf782; background-color: #1e311d; border: 1px solid #8bbd4d; border-radius: 99px; padding: 4px 10px; font-weight: 900; font-size: 11px;")
            scope = "moteur de jeu + launcher" if self.settings.get("auto_mode") == "launcher" else "moteur de jeu (chat en direct FR)"
            self.state_banner.setText(f"TUNNEL US ACTIF — Routage : {scope}")
            self.state_banner.setStyleSheet("color: #dcfca8; background-color: #182a19; border: 1px solid #3f6e33; border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 11.5px;")
            self.toggle_btn.setText("Couper le tunnel US East")
            self.toggle_btn.setObjectName("ToggleOff")
            self.act_toggle.setText("Couper le tunnel US East")
            self.tray.setIcon(self.icon_on)
            ping_s = f"{self._last_ping_ms} ms" if self._last_ping_ms is not None else "..."
            self.tray.setToolTip(f"{APP_NAME} — ACTIF ({ping_s})")
        elif self.auto_chk.isChecked():
            is_mm = (self.settings.get("auto_mode") != "launcher")
            self.hdr_card.setStyleSheet("QFrame#HeaderCard { background-color: #101824; border: 1.5px solid #35506d; border-radius: 12px; }")
            self.status_lbl.setText("● EN ATTENTE (MATCH)" if is_mm else "● EN ATTENTE (BO)")
            self.status_lbl.setStyleSheet("color: #9cc7f0; background-color: #162638; border: 1px solid #3f6287; border-radius: 99px; padding: 4px 10px; font-weight: 900; font-size: 11px;")
            self.state_banner.setText(
                "EN ATTENTE — Lance une file pour activer le tunnel US"
                if is_mm
                else "EN ATTENTE — Ouvre Brawl Online ou Brawlback"
            )
            self.state_banner.setStyleSheet("color: #b8d3ed; background-color: #14202e; border: 1px solid #2b415a; border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 11px;")
            self.toggle_btn.setText("Forcer l'activation du tunnel US East")
            self.toggle_btn.setObjectName("ToggleOn")
            self.act_toggle.setText("Activer le tunnel US East")
            self.tray.setIcon(self.icon_wait)
            self.tray.setToolTip(f"{APP_NAME} — En attente {'de la file' if is_mm else 'du launcher'}")
        else:
            self.hdr_card.setStyleSheet("QFrame#HeaderCard { background-color: #10161f; border: 1px solid #202b3a; border-radius: 12px; }")
            self.status_lbl.setText("○ ARRÊTÉ")
            self.status_lbl.setStyleSheet("color: #90a2b6; background-color: #18202b; border: 1px solid #2c394a; border-radius: 99px; padding: 4px 10px; font-weight: 900; font-size: 11px;")
            self.state_banner.setText("ARRÊTÉ — Trafic 100 % sur ta fibre locale (auto off)")
            self.state_banner.setStyleSheet("color: #90a2b6; background-color: #141a24; border: 1px solid #232f3f; border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 11.5px;")
            self.toggle_btn.setText("Activer le tunnel US East")
            self.toggle_btn.setObjectName("ToggleOn")
            self.act_toggle.setText("Activer le tunnel US East")
            self.tray.setIcon(self.icon_idle)
            self.tray.setToolTip(f"{APP_NAME} — Arrêté")
        self.toggle_btn.style().unpolish(self.toggle_btn)
        self.toggle_btn.style().polish(self.toggle_btn)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_window()

    def _show_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if not self._quitting and self.tray.isVisible():
            event.ignore()
            self.hide()
            return
        self.ctrl.stop()
        super().closeEvent(event)

    def _quit_app(self) -> None:
        self._quitting = True
        self._timer.stop()
        self.ctrl.stop()
        self.tray.hide()
        QApplication.quit()


def _acquire_single_instance():
    """Prevent stacking multiple instances of BrawlUSCompanion on Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\BrawlUSCompanion_SingleInstance_v1")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return False
    return handle


def main() -> int:
    mutex = _acquire_single_instance()
    if mutex is False:
        return 0
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = CompanionWindow()
    if "--minimized" not in sys.argv:
        win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
