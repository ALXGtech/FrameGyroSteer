#!/bin/sh
set -eu
kit=$HOME/.local/share/FrameGyroSteer/maintenance.zip
case ${0##*/} in
 Install.sh) cd -- "$(dirname -- "$0")"; sha256sum --strict -c SHA256SUMS; kit=$PWD/maintenance.zip
   case $#:${1-} in 0:) set -- install;; 1:status|1:recover) ;; *) exit 2;; esac;;
 boot.sh) kit=$HOME/.fgs-rc5-request/maintenance.zip; set -- boot;;
 Remove.sh) case $#:${1-} in 0:) printf 'Keep profiles and remove FrameGyroSteer? Type REMOVE: '; read -r answer && [ "$answer" = REMOVE ] || exit 1; set -- uninstall;; 1:verify|1:recover|1:status) ;; *) exit 2;; esac;;
 *) exit 2;;
esac
t=$(mktemp -d)
trap 'rm -rf -- "$t"' EXIT
trap 'exit 1' HUP INT TERM
cp -- "$kit" "$t/maintenance.zip"
(cd "$t" && echo 'cf274a8ae9f27dfe145abe2e1771350420cfe6291fb3d93ca059d3501e5dcf4c  maintenance.zip' | sha256sum -c - && unzip -q maintenance.zip)
unset LD_PRELOAD LD_LIBRARY_PATH PYTHONPATH PYTHONHOME
exec_cmd=/usr/bin/python3.14
"$exec_cmd" -I -B -S "$t/boot_request.py" "$1"
