( set -e -o pipefail
  cd ~
  stop() { print -r -- "STOP: $*"; exit 1; }
  print -r -- "step: fetch the SSHush 1.1.9 block, $(TZ=America/New_York /bin/date '+%Y-%m-%d %H:%M ET')"
  N=block-sshush-1.1.9.zsh
  WANT=127532f9a989b3f07c2a00f33c2364fe1be79a8cbaf65372a1387229a9117daa
  H=david@botmachine
  H=$H.local
  TMPB=${TMPDIR:-/tmp}; TMPB=${TMPB%/}
  if D=$(/usr/bin/mktemp -d "$TMPB/ops-s29-sshush-wrap.XXXXXX"); then :; else stop "could not make a staging folder (mktemp). Nothing changed."; fi
  trap '/bin/rm -rf "$D"' EXIT
  if /usr/bin/scp -q "$H:/Users/Shared/GrokProjects/ops-centre/releases/$N" "$D/$N"; then :; else stop "could not copy $N from BotMachine ($H). Nothing changed."; fi
  GOT=$(/usr/bin/shasum -a 256 "$D/$N" | /usr/bin/awk '{print $1}')
  if [[ $GOT == "$WANT" ]]; then :; else stop "$N does not match its sha256. Nothing changed."; fi
  /bin/zsh -f "$D/$N"
)
