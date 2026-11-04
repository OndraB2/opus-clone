#!/usr/bin/env bash
# Nasazení / aktualizace na server přes SSH.
#
#   ./scripts/deploy.sh root@1.2.3.4                 # kód + .env + restart (aktualizace)
#   ./scripts/deploy.sh root@1.2.3.4 --gameplay      # + nahrát assets/gameplay (velké, jde navázat)
#   ./scripts/deploy.sh root@1.2.3.4 --data          # + přenést databázi a rozpracovaná videa (jen poprvé!)
#
# Na serveru: /opt/clipper, běží jako Docker Compose služba s restart: always.
set -euo pipefail

HOST="${1:?Použití: $0 user@server [--gameplay] [--data]}"
shift
DIR=/opt/clipper
WITH_GAMEPLAY=0
WITH_DATA=0
for a in "$@"; do
  case "$a" in
    --gameplay) WITH_GAMEPLAY=1 ;;
    --data) WITH_DATA=1 ;;
    *) echo "Neznámý parametr: $a" >&2; exit 1 ;;
  esac
done

cd "$(dirname "$0")/.."
[ -f .env ] || { echo "Chybí .env" >&2; exit 1; }

echo "==> Docker na serveru"
ssh "$HOST" 'command -v docker >/dev/null || (curl -fsSL https://get.docker.com | sh)'
ssh "$HOST" "mkdir -p $DIR/data $DIR/inbox $DIR/assets/gameplay $DIR/assets/music/distilled $DIR/assets/music/stoic"

echo "==> Kód a konfigurace"
# --delete maže na serveru jen soubory, které tu nejsou; vyloučené cesty (data, gameplay, .env) nechá být
rsync -az --delete \
  --exclude .git --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude /.claude --exclude /.impeccable \
  --exclude /data --exclude /inbox --exclude /.env --exclude '*.bak' \
  --exclude '/assets/gameplay/*.mp4' --exclude '/assets/gameplay/*.webm' \
  --exclude '/assets/gameplay/*.mkv' --exclude '/assets/gameplay/*.mov' \
  ./ "$HOST:$DIR/"

echo "==> .env (jen pro roota)"
scp -q .env "$HOST:$DIR/.env"
ssh "$HOST" "chmod 600 $DIR/.env"

if [ "$WITH_GAMEPLAY" = 1 ]; then
  echo "==> Gameplay (navazuje po přerušení)"
  rsync -a --partial --info=progress2 assets/gameplay/ "$HOST:$DIR/assets/gameplay/"
fi

if [ "$WITH_DATA" = 1 ]; then
  echo "==> Data: databáze, rozpracovaná videa, knihy (worker na serveru se na chvíli zastaví)"
  if pgrep -f "clipper worker" >/dev/null; then
    echo "Lokálně běží 'clipper worker' – nejdřív ho zastav, ať neběží dva najednou." >&2; exit 1
  fi
  ssh "$HOST" "cd $DIR && (docker compose stop 2>/dev/null || true)"
  rsync -a --partial --info=progress2 data/clipper.db data/videos data/books "$HOST:$DIR/data/"
fi

echo "==> Build a start"
ssh "$HOST" "cd $DIR && docker compose up -d --build && docker compose ps"
echo
echo "Hotovo. Logy:   ssh $HOST 'cd $DIR && docker compose logs -f --tail 50'"
echo "Stav:          ssh $HOST 'cd $DIR && docker compose exec clipper clipper status'"
