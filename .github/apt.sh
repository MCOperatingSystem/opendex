#!/bin/bash
# Installs packages on GitHub's Ubuntu. Its own mirror sometimes crawls for half an hour: give it
# four minutes, then go on from Ubuntu's main servers. What's downloaded already is kept.
set -e
for try in 1 2 3; do
  if sudo timeout 240 apt-get update && sudo timeout 240 apt-get install -y --download-only "$@"; then
    exec sudo apt-get install -y "$@"
  fi
  echo "The mirror is too slow (try $try), changing to another"
  sudo grep -rl azure.archive.ubuntu.com /etc/apt | sudo xargs -r sed -i 's/azure\.archive\.ubuntu/archive.ubuntu/g'
done
exit 1
