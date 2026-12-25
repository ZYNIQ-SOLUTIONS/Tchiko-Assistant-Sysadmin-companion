# Tchiko Assistant — Deployment & Operations Guide

## Live Mode servers
Desktop Live Mode is separate from the headless Tchiko RC container. On a GPU host, start the local servers as described in [`LIVE_MODE.md`](LIVE_MODE.md), or let `./run_tchiko.sh` start them when vLLM, an NVIDIA GPU, and cached weights are already present.

## Desktop Auto-Start (systemd user service)
Install the desktop entry, Tchiko BoopFace icon, and enable the user service:
```bash
make install-desktop
mkdir -p ~/.config/systemd/user
sed "s|%h/Desktop/Tchiko-Assistant-Sysadmin-companion|$(pwd)|g" tchiko.service > ~/.config/systemd/user/tchiko.service
systemctl --user daemon-reload
systemctl --user enable --now tchiko.service
```

To also auto-start via XDG autostart on login:
```bash
mkdir -p ~/.config/autostart
cp ~/.local/share/applications/Tchiko-Assistant.desktop ~/.config/autostart/
```

## Headless Server / Container Mode (Tchiko RC)
Run Tchiko RC without a GTK display on any Linux server or container:
```bash
python3 main.py --remote --rc-port 8765 --rc-public-url https://ops.example.com:8765
```

### Custom / Let's Encrypt TLS Certificates
Pass `--rc-tls-cert` and `--rc-tls-key` (or set `TCHIKO_RC_TLS_CERT` and `TCHIKO_RC_TLS_KEY`):
```bash
TCHIKO_RC_TLS_CERT=/etc/letsencrypt/live/ops.example.com/fullchain.pem \
TCHIKO_RC_TLS_KEY=/etc/letsencrypt/live/ops.example.com/privkey.pem \
python3 main.py --remote --rc-public-url https://ops.example.com:8765
```

### Docker Compose
```bash
TCHIKO_RC_PUBLIC_URL=https://my-host:8765 GEMINI_API_KEY=... docker compose up -d
```

### Add Tchiko RC to a phone home screen
Open the paired Tchiko RC URL in the phone browser over HTTPS, then:
- **Android Chrome**: use the install card, or the browser menu **Install app** / **Add to Home screen**.
- **iPhone or iPad Safari**: tap Share, then **Add to Home Screen**.

The home-screen icon is the Tchiko mark. The installed app opens in standalone mode.

## Outside-Network Access via Cloudflare Tunnel (Tchiko RC)
Tchiko RC supports **Cloudflare Tunnel (`cloudflared`)** out of the box so you can securely control your desktop or server from anywhere outside your local Wi-Fi — with zero port forwarding, zero firewall changes, browser-trusted HTTPS/WSS at the Cloudflare edge, and Tchiko's own end-to-end ECDH P-256 + AES-256-GCM encryption on top.

### 1. Install `cloudflared` (no `sudo` required)
```bash
python3 main.py --rc-tunnel-install
# or: make install-cloudflared
```
You can also click **Install cloudflared** directly inside the desktop **Tchiko RC** pairing window.

### 2. Quick Tunnel (Free, Zero Cloudflare Account Required)
- **Desktop**: Open **Tchiko RC** and toggle **Cloudflare Tunnel · Outside Network** ON. The QR code and One-Step Link automatically switch to the public `https://<slug>.trycloudflare.com` URL.
- **Headless CLI**:
  ```bash
  python3 main.py --remote --rc-tunnel
  # or: make remote-tunnel
  ```

### 3. Named Tunnel (Persistent Custom Domain via Cloudflare Zero Trust)
Create a tunnel in the Cloudflare Zero Trust dashboard, point its Public Hostname (e.g. `https://rc.example.com`) to:
- **Service Type**: `HTTP`
- **URL**: `localhost:8766` (Tchiko RC runs a fixed loopback-only HTTP bridge on `127.0.0.1:8766` specifically for Cloudflare Tunnel — no changing LAN IPs and no TLS-verify 502 errors!)

Then paste your tunnel token in **Settings → Tchiko RC** (or run via CLI):
```bash
CLOUDFLARE_TUNNEL_TOKEN=<your-token> \
python3 main.py --remote --rc-public-url https://rc.example.com
```
You can also persist `remote.cloudflare_tunnel` settings in `config/settings.json`.

### 4. Docker Compose with Cloudflare Tunnel Sidecar
```bash
# Quick tunnel (check logs for the https://*.trycloudflare.com URL):
docker compose --profile tunnel up -d
docker compose logs -f cloudflared

# Named tunnel (custom domain):
CLOUDFLARE_TUNNEL_TOKEN=<your-token> \
TCHIKO_RC_PUBLIC_URL=https://rc.example.com \
docker compose --profile tunnel up -d
```

## Configuration Validation
Validate `config/settings.json` in CI or before deployment:
```bash
python3 main.py --validate-config
```

## Sandboxing
Enable `permissions.terminal_sandbox: true` in `config/settings.json` (or switch to `proceed-in-sandbox` in Settings) and install `bubblewrap` (`sudo apt install bubblewrap`) or `firejail` so read-only diagnostic commands run inside an isolated read-only mount/PID namespace.
