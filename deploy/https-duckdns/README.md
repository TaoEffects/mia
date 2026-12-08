# HTTPS local pour Mia (DuckDNS + Caddy + Let's Encrypt DNS-01)

> **Pourquoi HTTPS en plus du HMAC de Mia.bridge ?**
> La signature HMAC-SHA256 (`X-Mia-Bridge-Sig` + horodatage) **authentifie** chaque requête et bloque le rejeu, mais **ne chiffre pas le contenu** (fichiers, prompts, sorties) sur le Wi-Fi domestique. Activer HTTPS via Caddy + Let's Encrypt DNS-01 chiffre l'intégralité du trafic (navigateurs + Mia.bridge) sans exposer aucun port sur Internet et sans installer de certificat sur les appareils clients.

## Prérequis réseau
- Routeur / box Internet autorisant la résolution DNS vers une IP RFC1918 (pas de filtrage DNS rebinding sur le sous-domaine choisi).
- Port `443` libre sur l'interface LAN du serveur Linux (par exemple `192.168.1.42`).
- `http://mia.local:3000` (ou `http://<IP_LAN>:3000`) reste inchangé comme accès HTTP de secours hors ligne.

## Procédure d'activation (Linux)

### 1. Créer le sous-domaine DuckDNS
1. Créer un sous-domaine sur https://www.duckdns.org (ex. `mia-home.duckdns.org`).
2. Définir son IPv4 sur l'IP LAN fixe de votre serveur (ex. `192.168.1.42`).
3. Copier le **token DuckDNS**.
4. Dans votre routeur, fixer un bail DHCP statique pour le serveur.

### 2. Installer Caddy avec le plugin DNS-01 DuckDNS
```bash
curl -fL "https://caddyserver.com/api/download?os=linux&arch=amd64&p=github.com%2Fcaddy-dns%2Fduckdns" -o /tmp/caddy
sudo install -m 755 /tmp/caddy /usr/local/bin/caddy
rm -f /tmp/caddy
/usr/local/bin/caddy list-modules | grep duckdns
```

### 3. Configurer `/etc/caddy/Caddyfile` et `/etc/caddy/env`
```bash
sudo mkdir -p /etc/caddy
sudo cp deploy/https-duckdns/Caddyfile.example /etc/caddy/Caddyfile

sudo tee /etc/caddy/env >/dev/null << 'EOF'
MIA_DUCKDNS_DOMAIN=mia-home.duckdns.org
MIA_LAN_IP=192.168.1.42
DUCKDNS_TOKEN=REMPLACER_PAR_VOTRE_TOKEN_DUCKDNS
EOF
sudo chmod 600 /etc/caddy/env
```

### 4. Créer et activer le service systemd `caddy.service`
```bash
sudo tee /etc/systemd/system/caddy.service >/dev/null << 'EOF'
[Unit]
Description=Caddy HTTPS local pour Mia (DuckDNS DNS-01)
After=network-online.target mia.service
Wants=network-online.target

[Service]
Type=notify
EnvironmentFile=/etc/caddy/env
ExecStart=/usr/local/bin/caddy run --environ --config /etc/caddy/Caddyfile
ExecReload=/usr/local/bin/caddy reload --config /etc/caddy/Caddyfile
Restart=on-failure
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now caddy
sudo journalctl -u caddy -n 30 --no-pager
```

### 5. Vérifier
- Depuis un appareil sur le Wi-Fi local : ouvrir `https://mia-home.duckdns.org` → cadenas Let's Encrypt valide, zéro port exposé sur Internet.
- Activer `MIA_SECURE_COOKIES=1` dans la configuration de Mia si tous les clients passent par HTTPS.
- Sur **Mia.bridge** : jumeler avec `https://mia-home.duckdns.org` pour un transport à la fois **chiffré TLS** et **authentifié HMAC**.
