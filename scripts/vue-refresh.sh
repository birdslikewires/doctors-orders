#!/bin/bash
# Look up Vue links from this machine, then commit and push the cache so the site redeploys with them.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== $(date '+%Y-%m-%d %H:%M')"

git pull --quiet --ff-only
python3 scripts/vue_refresh.py

if [ -n "$(git status --porcelain data/vue-cache.json)" ]; then
  git commit --quiet -m "Update Vue lookup cache" -- data/vue-cache.json
  git push --quiet
  echo "Pushed the updated cache; the site will redeploy in a minute or so."
else
  echo "No new Vue links."
fi
