#!/usr/bin/env bash

set -euo pipefail

readonly device_url="${1:-http://192.168.0.79}"
# A hue of 85 is pure green on the device's 0-255 HSV scale. Green is
# generally the brightest-looking saturated RGB color to human vision.
readonly hue="${2:-85}"
readonly max_brightness=255

if [[ ! "$hue" =~ ^[0-9]+$ ]] || (( hue < 0 || hue > 255 )); then
  echo "Hue must be an integer from 0 to 255." >&2
  exit 2
fi

curl \
  --fail \
  --silent \
  --show-error \
  --max-time 10 \
  --retry 5 \
  --retry-all-errors \
  --retry-delay 1 \
  --get \
  --data-urlencode "color=${hue}" \
  --data-urlencode "b=${max_brightness}" \
  "${device_url%/}/light"

echo
echo "Light set to maximum brightness (${max_brightness}) with hue ${hue}."
