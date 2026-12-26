#!/usr/bin/env bash
# Sets the provider keys on the server without showing them, then restarts the services that use them.
# Each key is saved as soon as it is accepted. Pressing Enter on an empty line keeps a key that is already saved.
set -euo pipefail
[ "$(id -u)" = 0 ] || exec sudo "$0"
cd "${NEXUS_DIR:-/opt/tomato-nexus}"
ask() {  # name, variable, pattern, start of a key; the key is not shown and does not reach the shell history
  local v half why note=""
  grep -q "^$2=." .env && note=", or only Enter to keep the saved one"
  while :; do
    read -rsp "Paste the $1 key and press Enter (nothing will appear$note): " v; echo
    v="${v//[[:space:]]/}"
    half="${v:0:$((${#v} / 2))}"; [ "$v" = "$half$half" ] && v="$half"  # pasted twice
    [ -z "$v" ] && [ -n "$note" ] && { echo "Kept the saved $1 key."; return; }
    if [[ "$v" =~ $3 ]]; then  # finds the key inside a pasted NAME=key line or quotation marks
      env "$2=${BASH_REMATCH[0]}" ./deploy/setup.sh >/dev/null
      echo "The $1 key is saved."; return
    fi
    case "$v" in
      "") why="Nothing was pasted. Copy the key again, click here and press Ctrl+V." ;;
      *gsk_*|*AIza*|*AQ.*) why="That is a key, but not a complete $1 key. Copy it again with the copy button." ;;
      *xai-*) why="That is a key for Grok from xAI. This needs Groq, from console.groq.com." ;;
      *postgres*) why="That is the database address." ;;
      *'*'*|*•*) why="The key was hidden when you copied it. Show it first, then copy it." ;;
      *) why="A $1 key starts with $4. This text has ${#v} characters and does not contain that." ;;
    esac
    echo "$why Try again."
  done
}
ask Gemini GEMINI_API_KEY '(AIza|AQ\.)[A-Za-z0-9._-]{20,}' 'AIza or AQ.'
ask Groq GROQ_API_KEY 'gsk_[A-Za-z0-9]{20,}' 'gsk_'
grep -q '^FIRST_EVALUATION=' .env || echo 'FIRST_EVALUATION=true' >> .env  # the reference comparison, once
echo "Keys saved. Restarting, which takes about a minute."
docker compose up -d --no-build --wait --wait-timeout 300 web gateway control agent worker backup autoheal
echo "DONE. Both providers are set."
