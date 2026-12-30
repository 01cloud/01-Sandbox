#!/bin/sh
# Writes the container's environment variables into env-config.js, which the site
# loads in the browser. The nginx image runs this script at every start.
#
# Everything in that file is public. Never add secrets to this list, such as
# VITE_GOOGLE_CHAT_WEBHOOK_URL.
set -eu

VARS="
VITE_AUTH0_DOMAIN
VITE_AUTH0_CLIENT_ID
VITE_AUTH0_AUDIENCE
VITE_API_BASE_URL
VITE_RECAPTCHA_SITE_KEY
VITE_ENABLE_DEV_MODE
VITE_DASHBOARD_BACKENDS_JSON
"

{
  echo "window._env_ = {"
  for name in $VARS; do
    # Escape backslashes and quotes, so a value can't break the JavaScript
    value=$(printenv "$name" | tr '\r\n' '  ' | sed 's/\\/\\\\/g; s/"/\\"/g; s/ *$//') || value=""
    echo "  $name: \"$value\","
  done
  echo "};"
} > /tmp/env-config.js

for name in VITE_AUTH0_DOMAIN VITE_AUTH0_CLIENT_ID VITE_API_BASE_URL; do
  [ -n "$(printenv "$name")" ] || echo "40-env-config.sh: WARNING: $name is not set" >&2
done
echo "40-env-config.sh: wrote /tmp/env-config.js"
