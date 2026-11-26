#!/usr/bin/env bash
# One-command runner for ShiftTrack Daily Update Automation.
#   ./run.sh                 start everything (build if needed) and wait until healthy
#   ./run.sh help            all commands
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

SERVICE_NAME="shifttrack-automation"
UNIT_PATH="/etc/systemd/system/${SERVICE_NAME}.service"
MOCK_ARGS=(-f docker-compose.yml -f docker-compose.mock.yml --profile mock)
HEALTH_TIMEOUT=180
DOMAIN="shifttrack.test"
VHOST_SRC="deploy/apache/${DOMAIN}.conf"
VHOST_DST="/etc/apache2/sites-available/${DOMAIN}.conf"
HOSTS_LINE="127.0.0.1       ${DOMAIN}   # shifttrack-automation"

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
Usage: ./run.sh [command] [options]

Commands:
  start [--no-build]    Start all services (default). --no-build skips rebuilding images
                        unless they are missing (used on boot).
  stop                  Stop the containers (they are kept; data is kept).
  down                  Remove the containers (data volumes are kept).
  restart [--no-build]  Stop, then start.
  status                Show service status.
  logs [service...]     Follow logs (all services, or e.g. 'logs backend scheduler').
  mock                  Start against the local mock ShiftTrack (safe trial mode).
  mock-down             Stop the mock setup.
  install-autostart     Start the app automatically on every boot (systemd, needs sudo).
  uninstall-autostart   Remove the boot auto-start.
  install-domain        Serve the dashboard at http://shifttrack.test (hosts entry + Apache
                        reverse proxy on port 80, needs sudo).
  uninstall-domain      Remove the hosts entry and the Apache site.
  help                  Show this help.
EOF
}

env_value() {
  # Read KEY from .env without sourcing it.
  local key="$1" default="${2:-}" val
  val="$(grep -E "^${key}=" .env 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"'"'" || true)"
  printf '%s' "${val:-$default}"
}

check_prereqs() {
  command -v docker >/dev/null 2>&1 || die "docker is not installed. See https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || die "The Docker Compose v2 plugin is missing ('docker compose')."
  if ! docker info >/dev/null 2>&1; then
    die "Cannot talk to the Docker daemon. Is it running (sudo systemctl start docker)? \
Is your user in the 'docker' group (sudo usermod -aG docker \$USER, then log in again)?"
  fi
}

check_env() {
  [[ -f .env ]] && return 0
  [[ -f .env.example ]] || die ".env and .env.example are both missing."
  log "No .env found, creating one from .env.example"
  cp .env.example .env
  chmod 600 .env
  local key
  key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))' 2>/dev/null || openssl rand -base64 48 | tr -d '\n/+=')"
  sed -i "s|^APP_SECRET_KEY=.*|APP_SECRET_KEY=${key}|" .env
  warn "A new .env was created with a random APP_SECRET_KEY."
  warn "Edit .env and set ADMIN_*, SHIFTTRACK_* and POSTGRES_PASSWORD/DATABASE_URL, then run ./run.sh again."
  exit 1
}

images_exist() {
  docker image inspect shifttrack-automation-backend:latest >/dev/null 2>&1 &&
    docker image inspect shifttrack-automation-frontend:latest >/dev/null 2>&1
}

wait_healthy() {
  local port url waited=0
  port="$(env_value BACKEND_PORT 8000)"
  url="http://127.0.0.1:${port}/health"
  log "Waiting for the backend to become healthy (up to ${HEALTH_TIMEOUT}s)..."
  while (( waited < HEALTH_TIMEOUT )); do
    if curl -fsS -o /dev/null --max-time 4 "$url" 2>/dev/null; then
      log "Backend is healthy."
      return 0
    fi
    sleep 3
    waited=$(( waited + 3 ))
  done
  docker compose ps || true
  die "The backend did not become healthy in ${HEALTH_TIMEOUT}s. Check: ./run.sh logs backend"
}

print_ready() {
  local fport
  fport="$(env_value FRONTEND_PORT 3000)"
  if [[ -f "$VHOST_DST" ]] && grep -q "[[:space:]]${DOMAIN}\b" /etc/hosts 2>/dev/null; then
    log "All services are up. Dashboard: http://${DOMAIN}  (also http://localhost:${fport})"
  else
    log "All services are up. Dashboard: http://localhost:${fport}"
    printf '    Tip: ./run.sh install-domain serves it at http://%s\n' "$DOMAIN"
  fi
  if ! systemctl is-enabled "$SERVICE_NAME" >/dev/null 2>&1; then
    printf '    Tip: ./run.sh install-autostart starts it on every boot.\n'
  fi
}

cmd_start() {
  local build=1
  [[ "${1:-}" == "--no-build" ]] && build=0
  check_prereqs
  check_env
  if (( build )) || ! images_exist; then
    log "Building images and starting services..."
    docker compose up -d --build
  else
    log "Starting services (no rebuild)..."
    docker compose up -d
  fi
  wait_healthy
  print_ready
}

cmd_install_autostart() {
  check_prereqs
  check_env
  command -v systemctl >/dev/null 2>&1 || die "systemd is not available on this machine."
  local user tmp
  user="$(id -un)"
  id -nG "$user" | tr ' ' '\n' | grep -qx docker ||
    die "User '$user' is not in the 'docker' group. Run: sudo usermod -aG docker $user (then log in again)."
  chmod +x "$SCRIPT_DIR/run.sh"
  tmp="$(mktemp)"
  cat >"$tmp" <<EOF
[Unit]
Description=ShiftTrack Daily Update Automation
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=${user}
WorkingDirectory=${SCRIPT_DIR}
ExecStart=${SCRIPT_DIR}/run.sh start --no-build
ExecStop=${SCRIPT_DIR}/run.sh stop
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
EOF
  log "Installing ${UNIT_PATH} (sudo is needed)"
  sudo install -m 644 "$tmp" "$UNIT_PATH"
  rm -f "$tmp"
  sudo systemctl daemon-reload
  sudo systemctl enable --now "$SERVICE_NAME"
  log "Auto-start is enabled. Check with: systemctl status ${SERVICE_NAME}"
  warn "Remember: the machine must be ON and awake by the tracker start window (09:50 by default)."
  warn "A start missed by more than 45 minutes is not done late."
}

cmd_uninstall_autostart() {
  if [[ -f "$UNIT_PATH" ]]; then
    sudo systemctl disable "$SERVICE_NAME" || true
    sudo rm -f "$UNIT_PATH"
    sudo systemctl daemon-reload
    log "Auto-start removed. The app keeps running; stop it with ./run.sh stop"
  else
    log "Auto-start is not installed."
  fi
}

cmd_install_domain() {
  command -v apache2ctl >/dev/null 2>&1 ||
    die "Apache is not installed. Install it (sudo apt install apache2) or use http://localhost:$(env_value FRONTEND_PORT 3000)."
  [[ -f "$VHOST_SRC" ]] || die "Missing $VHOST_SRC"
  local bport fport tmp
  bport="$(env_value BACKEND_PORT 8000)"
  fport="$(env_value FRONTEND_PORT 3000)"

  if grep -qE "^[^#]*[[:space:]]${DOMAIN}([[:space:]]|$)" /etc/hosts; then
    log "/etc/hosts already has ${DOMAIN}"
  else
    log "Adding ${DOMAIN} to /etc/hosts (sudo is needed)"
    sudo cp /etc/hosts "/etc/hosts.bak-shifttrack"
    printf '%s\n' "$HOSTS_LINE" | sudo tee -a /etc/hosts >/dev/null
  fi

  log "Installing Apache site ${VHOST_DST}"
  tmp="$(mktemp)"
  sed -e "s/__BACKEND_PORT__/${bport}/g" -e "s/__FRONTEND_PORT__/${fport}/g" "$VHOST_SRC" >"$tmp"
  sudo install -m 644 "$tmp" "$VHOST_DST"
  rm -f "$tmp"
  sudo a2enmod -q proxy proxy_http >/dev/null
  sudo a2ensite -q "${DOMAIN}.conf" >/dev/null
  sudo apache2ctl configtest
  sudo systemctl reload apache2
  log "Done. Open http://${DOMAIN}"
}

cmd_uninstall_domain() {
  if grep -q "# shifttrack-automation$" /etc/hosts; then
    log "Removing ${DOMAIN} from /etc/hosts"
    sudo sed -i "/# shifttrack-automation$/d" /etc/hosts
  fi
  if [[ -f "$VHOST_DST" ]]; then
    log "Removing the Apache site"
    sudo a2dissite -q "${DOMAIN}.conf" >/dev/null || true
    sudo rm -f "$VHOST_DST"
    sudo systemctl reload apache2
  fi
  log "Domain removed. The dashboard is still at http://localhost:$(env_value FRONTEND_PORT 3000)"
}

main() {
  local cmd="${1:-start}"
  [[ $# -gt 0 ]] && shift
  case "$cmd" in
    start)               cmd_start "$@" ;;
    stop)                check_prereqs; log "Stopping services..."; docker compose stop ;;
    down)                check_prereqs; log "Removing containers (data is kept)..."; docker compose down ;;
    restart)             check_prereqs; docker compose stop; cmd_start "$@" ;;
    status|ps)           check_prereqs; docker compose ps ;;
    logs)                check_prereqs; docker compose logs -f --tail=200 "$@" ;;
    mock)                check_prereqs; check_env
                         log "Starting in MOCK mode (local fake ShiftTrack)..."
                         docker compose "${MOCK_ARGS[@]}" up -d --build
                         wait_healthy; print_ready
                         printf '    Mock login: employee@example.com / mock-password\n' ;;
    mock-down)           check_prereqs; docker compose "${MOCK_ARGS[@]}" down ;;
    install-autostart)   cmd_install_autostart ;;
    uninstall-autostart) cmd_uninstall_autostart ;;
    install-domain)      cmd_install_domain ;;
    uninstall-domain)    cmd_uninstall_domain ;;
    help|-h|--help)      usage ;;
    *)                   usage; die "Unknown command: $cmd" ;;
  esac
}

main "$@"
