( set -e -o pipefail
  cd ~
  stop() { print -r -- "STOP: $*"; exit 1; }
  print -r -- "step: fetch the SSHush 1.1.11 block, $(TZ=America/New_York /bin/date '+%Y-%m-%d %H:%M ET')"
  N=block-sshush-1.1.11.zsh
  WANT=5f69cef34a07344d617d56a0207286351c57dcccb3041b5d3cd6705c8203b9ca
  H=david@botmachine
  H=$H.local
  TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}
  if D=$(/usr/bin/mktemp -d "$TMPB/sshush-1.1.11-wrap.XXXXXX"); then :; else stop "could not make a staging folder (mktemp). Nothing changed."; fi
  trap '/bin/rm -rf "$D"' EXIT
  if /usr/bin/scp -q "$H:/Users/Shared/GrokProjects/ops-centre/releases/$N" "$D/$N"; then :; else stop "could not copy $N from BotMachine ($H). Nothing changed."; fi
  GOT=$(/usr/bin/shasum -a 256 "$D/$N" | /usr/bin/awk '{print $1}')
  if [[ $GOT == "$WANT" ]]; then :; else stop "$N does not match its sha256. Nothing changed."; fi
  /bin/zsh -f "$D/$N"
)
