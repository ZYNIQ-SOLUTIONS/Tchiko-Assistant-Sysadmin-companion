# Tchiko Assistant — Deployment & Operations Guide

## Desktop Auto-Start (systemd user service)
Install the desktop entry and enable the user service:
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

## Configuration Validation
Validate `config/settings.json` in CI or before deployment:
```bash
python3 main.py --validate-config
```

## Sandboxing
Enable `permissions.terminal_sandbox: true` in `config/settings.json` (or switch to `proceed-in-sandbox` in Settings) and install `bubblewrap` (`sudo apt install bubblewrap`) or `firejail` so read-only diagnostic commands run inside an isolated read-only mount/PID namespace.
