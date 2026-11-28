#!/usr/bin/env sh
# Play the maze on macOS or Linux. Keys and links are typed hidden and never saved.
#   ./start.sh                 pick the open maze, ask for a model
#   ./start.sh --desk          let your AI agent answer through runs/desk (no key)
#   ./start.sh --world <id>    any option of "python -m gameagent play maze" works
set -eu
cd "$(dirname "$0")"
python=""
for candidate in python3 python; do  # Windows has a "python3" shortcut that only opens the store: test each one
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then python="$candidate"; break; fi
done
[ -n "$python" ] || { echo "Python 3.10 or newer is needed."; exit 1; }

read_hidden() {
    printf '%s' "$1" >&2
    stty -echo 2>/dev/null || true
    IFS= read -r value || value=""
    stty echo 2>/dev/null || true
    printf '\n' >&2
    printf '%s' "$value"
}

model=""
desk=no
for arg in "$@"; do
    case "$arg" in --desk | --model | --model=*) desk=yes ;; esac
done
if [ "$desk" = no ] && [ -z "${GAME_MODEL:-}" ]; then
    printf 'Model name, for example openai:gpt-4.1-mini (Enter to play without a model): '
    IFS= read -r model || model=""
    case "$model" in
        eyJ* | sk-* | *launch_token=*) echo "That looks like a key or a link. Start again and type a model name here."; exit 1 ;;
    esac
fi
if [ -n "$model" ]; then
    case "$model" in *:*) ;; *) model="openai:$model" ;; esac
    case "$model" in
        openai:*)
            if [ -z "${GAME_BASE_URL:-}" ]; then
                printf 'API address (Enter for https://aipipe.org/openai/v1). Do NOT paste your key here: '
                IFS= read -r url || url=""
                [ -n "$url" ] || url="https://aipipe.org/openai/v1"
                case "$url" in http://* | https://*) ;; *) echo "An address starts with https://. Start again."; exit 1 ;; esac
                export GAME_BASE_URL="$url"
            fi
            if [ -z "${GAME_API_KEY:-}" ]; then
                GAME_API_KEY="$(read_hidden 'API key (hidden): ')"
                export GAME_API_KEY
            fi
            ;;
    esac
    set -- --model "$model" "$@"
fi
exec "$python" -m gameagent play maze --inbox runs/inbox.txt "$@"
