#!/bin/sh
# Connect brotty's own Telegram bot. Run in your own terminal (the token is read without echo and
# never printed). Before running: create the bot with @BotFather (/newbot), then send it /start.
set -e
F="$HOME/.config/brotty/telegram.env"
mkdir -p "$(dirname "$F")"
printf 'Bot token from @BotFather: '; stty -echo; read -r TOKEN; stty echo; echo
# Nothing else polls this bot, so the /start you sent is waiting in its updates.
CHAT=$(curl -s "https://api.telegram.org/bot$TOKEN/getUpdates" | python3 -c '
import json, sys
d = json.load(sys.stdin)
chats = [u["message"]["chat"]["id"] for u in d.get("result", []) if "message" in u]
print(chats[-1] if chats else "")')
if [ -z "$CHAT" ]; then echo "No message found. Send /start to your new bot in Telegram, then run this again."; exit 1; fi
umask 077; printf 'BOT_TOKEN=%s\nCHAT_ID=%s\n' "$TOKEN" "$CHAT" > "$F"; chmod 600 "$F"
curl -s "https://api.telegram.org/bot$TOKEN/sendMessage" --data-urlencode "chat_id=$CHAT" \
  --data-urlencode "text=brotty is connected. Alerts for your Claude Code sessions and agents will arrive here." \
  | python3 -c 'import json,sys; print("Test message sent." if json.load(sys.stdin).get("ok") else "Sending failed; check the token.")'
