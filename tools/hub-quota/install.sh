#!/bin/sh
set -eu
cd "$(dirname "$0")"
case "$(hostname -s)" in
    m6) source_id=cliproxy-127.0.0.1-8317 ;;
    m6-2) source_id=cliproxy-m6.royal-burbot.ts.net-8317 ;;
    *) echo "Run only on a subscription hub" >&2; exit 1 ;;
esac
id=$(printf %s "$source_id" | base64 | tr -d '=\n')
source_file=".t3/userdata/secrets/usage-limit-source-$id.bin"
test -r "$HOME/$source_file"
dest="$HOME/cliproxyapi/hub-quota"
units="$HOME/.config/systemd/user"
install -Dm700 recover.py "$dest/recover.py"
systemd-run --user --quiet --pipe --wait -p "LoadCredential=management:$HOME/$source_file" \
    -p StateDirectory=hub-quota -p StateDirectoryMode=0700 /usr/bin/python3 "$dest/recover.py" --check
install -m644 hub-quota.timer hub-quota.service "$units/"
printf 'LoadCredential=management:%%h/%s\n' "$source_file" >> "$units/hub-quota.service"
systemctl --user daemon-reload
systemctl --user enable --now hub-quota.timer
systemctl --user start hub-quota.service
systemctl --user is-active hub-quota.timer
