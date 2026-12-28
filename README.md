# Brawl Online US Companion

Compagnon Windows **portable (zéro installation)** pour router **uniquement Brawl Online, son Dolphin netplay et Brawlback** via un serveur WireGuard US East (`sing-box` + Wintun intégré).

**Tout le reste du PC** (OBS, Discord, navigateur, Steam, téléchargements…) reste sur la fibre locale directe.

---

## Utilisation (pour toi et tes amis)

1. Place ton fichier **`.conf` WireGuard privé** (ex. `us-east.conf`) dans le même dossier que `BrawlUSCompanion.exe`.
2. Lance **`BrawlUSCompanion.exe`** *(demande les droits Administrateur une seule fois au lancement pour la carte réseau virtuelle Wintun)*.
3. Les **3 dossiers** sont auto-détectés :
   - Dossier d'installation contenant `Brawl Online.exe`
   - `%APPDATA%\Brawl Online\netplay` (le vrai `Dolphin.exe` utilisé en game)
   - Dossier **Brawlback** (`Brawlback Client.exe` + `Dolphin\brawlback-dolphin-nogui.exe` + `Dolphin\Dolphin.exe`)
4. C'est tout !
   - Avec **« Auto (Brawl Online / Brawlback) »** coché, le tunnel **s'active tout seul** dès qu'un des clients tourne et **se coupe tout seul** quand tu les fermes.
   - Fermer la fenêtre (`×`) réduit l'outil dans la zone de notification (à côté de l'horloge).
   - Le tableau de bord affiche en direct : **Ping VPS**, **Tunnel** (nombre de connexions actives), **Conso Session** (`Mo / Go`) et **région de l'adversaire UDP** (`US · Ohio`, `CA · Ontario`, etc.).

> **Important** : ne partage **jamais** ton fichier `.conf` — chaque joueur doit avoir son propre `.conf` unique.

---

## Compiler le dossier portable

```powershell
& "E:\Projets\P+Replay-Manager\.venv\Scripts\python.exe" build_exe.py
```
Génère `dist\BrawlUSCompanion\` (prêt à zipper et envoyer à tes amis, **sans** inclure ton `.conf` privé).
