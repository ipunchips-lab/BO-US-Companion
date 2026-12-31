# Brawl Online US Companion

Compagnon Windows **portable (zéro installation)** pour router **uniquement Brawl Online, son Dolphin netplay et Brawlback** via un serveur WireGuard US East (`sing-box` + Wintun intégré).

**Tout le reste du PC** (OBS, Discord, navigateur, Steam, téléchargements…) reste sur la fibre locale directe.

> **Téléchargement direct (Windows 64 bits)** : [BrawlUSCompanion-v14.zip](https://github.com/ipunchips-lab/BO-US-Companion/releases/download/v14/BrawlUSCompanion-v14.zip) *(ou [page Releases](https://github.com/ipunchips-lab/BO-US-Companion/releases))*
> *(À partir de **`v14`**, le bouton **`MàJ`** remplace proprement l'exécutable sur place en conservant ton `.conf` et tes réglages — les versions `v12`/`v13` avaient un bug Windows sur le script de remplacement.)*

---

## 1. Installation rapide (version portable)

Aucune installation de WireSock ni du client WireGuard officiel n'est nécessaire.

### Prérequis
- Windows 10 / 11 (64 bits)
- Un fichier **`.conf` WireGuard personnel et unique** (ne jamais partager le même `.conf` entre deux PC connectés en même temps)
- **Désactiver/fermer WireSock ou tout autre VPN** avant d'utiliser le compagnon (pour éviter deux cartes virtuelles simultanées)

### Étapes
1. Dézippe le dossier portable **`BrawlUSCompanion`** où tu veux sur ton PC (ex. `C:\BrawlUSCompanion\`).
2. Place ton fichier **`.conf` WireGuard privé** (ex. `us-east.conf`) dans ce même dossier (ou sélectionne-le plus tard via le bouton **`…`**).
3. Lance **`BrawlUSCompanion.exe`**.
   - Windows affiche **une seule fois** la demande de droits **Administrateur** (requis pour créer la carte virtuelle Wintun et router par processus).
4. Vérifie que les **3 dossiers** sont bien détectés automatiquement :
   - Dossier d'installation contenant **`Brawl Online.exe`**
   - **`%APPDATA%\Brawl Online\netplay`** (contient `emissary-recomp\program\WiiCompiled.exe` et `Dolphin.exe`)
   - Dossier **Brawlback** (si installé : `Brawlback Client.exe` + `Dolphin\brawlback-dolphin-nogui.exe` + `Dolphin\Dolphin.exe`)
   *(Si un dossier est vide, clique sur **`Auto-détecter dossiers`** ou sélectionne-le avec **`…`**.)*
5. Laisse **« Auto : Matchmaking / En jeu (WiiCompiled) »** sélectionné :
   - **En veille dans le launcher** → le tunnel reste coupé (`0` octet sur le VPS, **chat du launcher intact** sur ta fibre directe).
   - **Dès que tu entres en file / match** (`emissary-recomp\program\WiiCompiled.exe`, `Dolphin.exe` ou `brawlback-dolphin-nogui.exe`) → le tunnel s'active **tout seul** sur le moteur de jeu uniquement, puis se coupe dès la fin de la session.
   - **Mode Spectateur / Playback exclu** (`emissary-recomp\playback\program\WiiCompiled.exe`) → n'active **pas** le tunnel et passe explicitement en direct sur ta fibre (zéro consommation VPS).
   - *(Tu peux basculer sur **`Launcher ouvert (BO / Brawlback)`** dans le menu déroulant si tu préfères l'ancien mode.)*
   - Fermer la fenêtre (`×`) réduit simplement l'icône près de l'horloge.

### Dépannage rapide
| Symptôme | Solution |
|---|---|
| Google / navigateur / client BO lents sous **Windows 10** quand le tunnel est actif | Mets à jour en **`v13+`** (corrige la boucle DNS `type: local`, passe la stack TUN en `gvisor` sans erreurs TCP `WSAEINVAL`, et bloque les boucles `172.19.0.0/30`). Si besoin, désactive aussi Teredo en PowerShell Admin : `netsh interface teredo set state disabled` puis `ipconfig /flushdns`. |
| `Lost connection to the mm server` en **Ranked** (alors qu'Unranked marche) | Les paquets ENet Ranked font `1392` octets UDP (`1420` octets IPv4) : assure-toi que le compagnon est en **`v11+`** (force `MTU = 1420` automatiquement) et que `wg0` côté VPS est aussi en **`MTU = 1420`** (`ip link set dev wg0 mtu 1420`). |
| `Can't reach the server` dans Dolphin | Réactive la couche TCP/IPv6 sur ta carte réseau (PowerShell **Admin**) : `Enable-NetAdapterBinding -Name "Ethernet" -ComponentID ms_tcpip6` *(remplace `"Ethernet"` par `"Wi-Fi"` si besoin)*, puis relance le compagnon. |
| Chat absent dans Brawl Online | Ferme complètement Brawl Online puis relance-le pendant que le compagnon est sur **`● US EAST ACTIF`**. |
| `TUNNEL : 0` alors que BO tourne | Même chose : ferme et relance Brawl Online une fois. |
| `Amis en ligne : service VPS non installé` | Optionnel — voir la section **3** ci-dessous. |

> **Important** : ne partage **jamais** ton fichier `.conf` (il contient ta clé privée WireGuard).

---

## 2. Installation depuis les sources & compilation (dev)

```powershell
# 1. Créer un venv Python 3.12+ et installer les dépendances
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install PySide6 pyinstaller

# 2. Télécharger sing-box Windows amd64 (v1.14+)
#    https://github.com/SagerNet/sing-box/releases/latest
#    Extraire sing-box.exe (et libcronet.dll) dans .\bin\

# 3. Vérifier la syntaxe, symtable, détection et config sing-box réelle
.\.venv\Scripts\python.exe smoke_check.py

# 4. Compiler le dossier portable dist\BrawlUSCompanion\
.\.venv\Scripts\python.exe build_exe.py
```

Le dossier **`dist\BrawlUSCompanion\`** est prêt à zipper et partager (vérifie qu'aucun `.conf` ni `companion_config.json` ne s'y trouve avant envoi).

---

## 3. Service optionnel « Amis en ligne » sur le VPS WireGuard

Pour afficher la ligne **`Amis en ligne (X/Y) : ● iPunch  ● kazeol  ○ ...`** directement dans le compagnon, installe ce petit serveur HTTP **strictement interne au VPN (`10.8.0.1:8787`, inaccessible depuis Internet)** sur ton VPS Linux WireGuard :

```bash
cat > /usr/local/bin/wg-status.py <<'EOF'
#!/usr/bin/env python3
from http.server import BaseHTTPRequestHandler, HTTPServer
import json, subprocess, time

def get_peer_names():
    names = {}
    cur_comment = ""
    with open("/etc/wireguard/wg0.conf", "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s.startswith("[Peer]"):
                cur_comment = ""
            elif s.startswith("#"):
                cur_comment = s.lstrip("#").strip()
            elif s.lower().startswith("publickey"):
                pk = s.split("=", 1)[1].strip()
                names[pk] = cur_comment or "iPunch"
    return names

def read_peers():
    names = get_peer_names()
    now = time.time()
    out = subprocess.check_output(["wg", "show", "wg0", "dump"], text=True)
    peers = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 8:
            continue
        pk, _, _, allowed, hs, rx, tx, _ = parts[:8]
        hs_i = int(hs or 0)
        age = int(now - hs_i) if hs_i > 0 else None
        ip = allowed.split("/", 1)[0]
        label = names.get(pk) or ip
        peers.append({
            "name": label,
            "ip": ip,
            "online": bool(age is not None and age <= 180),
            "last_seen_sec": age,
            "rx_mb": round(int(rx or 0) / (1024 * 1024), 1),
            "tx_mb": round(int(tx or 0) / (1024 * 1024), 1),
        })
    return {"peers": peers, "online": sum(1 for p in peers if p["online"]), "total": len(peers)}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): return
    def do_GET(self):
        if self.path != "/peers":
            self.send_response(404); self.end_headers(); return
        body = json.dumps(read_peers()).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(("10.8.0.1", 8787), H).serve_forever()
EOF

chmod +x /usr/local/bin/wg-status.py

cat > /etc/systemd/system/wg-status.service <<'EOF'
[Unit]
Description=WireGuard internal peer status (10.8.0.1:8787)
After=wg-quick@wg0.service

[Service]
ExecStart=/usr/bin/python3 /usr/local/bin/wg-status.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow in on wg0 to 10.8.0.1 port 8787 proto tcp
fi

systemctl daemon-reload
systemctl enable --now wg-status.service
```
