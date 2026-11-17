#!/bin/busybox sh
# Ask once, inspect the returned bytes and keep the answer as an unadopted candidate.
set -efu
note_sha256=bee006345d971551a0cd92e99690e3f6c5d9e737b3b6492e77e3f069c404a240

fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() {
    IFS= read -r reply && [ "${#reply}" -le 512 ] || fail invalid-response
}
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-response; }
id32() {
    case $1 in ''|*[!0-9a-f]*) return 1 ;; esac
    [ "${#1}" -eq 32 ]
}
new_operation() { /bin/busybox tr -d '\n-' </proc/sys/kernel/random/uuid; }
digest_note() { /bin/busybox sha256sum; }
digest_b64() { /bin/busybox base64 -d | /bin/busybox sha256sum; }

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && id32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request READ_NOTE
    case $reply in 'RES NOTE '*) note=${reply#RES NOTE } ;; *) fail invalid-note ;; esac
    actual=$(printf '%s' "$note" | digest_note)
    [ "${actual%% *}" = "$note_sha256" ] || fail wrong-note
    request READ_PROGRESS
    expect 'RES EMPTY'
    op=$(new_operation) && id32 "$op" || fail invalid-operation
    request ASK "$op"
    if [ "$reply" = "RES UNKNOWN $op" ]; then
        state=unknown
        digest=none
    else
        set -- $reply
        [ "$#" -eq 5 ] && [ "$1 $2 $3" = "RES CANDIDATE $op" ] || fail wrong-candidate
        digest=$4
        chunks=$5
        case $digest in ''|*[!0-9a-f]*) fail invalid-digest ;; esac
        case $chunks in ''|*[!0-9]*|0*) fail invalid-length ;; esac
        [ "${#digest}" -eq 64 ] && [ "$chunks" -le 48 ] || fail invalid-length
        i=0
        data=
        while [ "$i" -lt "$chunks" ]; do
            request READ_PART "$op" "$i"
            set -- $reply
            [ "$#" -eq 4 ] && [ "$1 $2 $3" = "RES PART $i" ] || fail wrong-part
            case $4 in ''|*[!A-Za-z0-9+/=]*) fail invalid-encoding ;; esac
            data=$data$4
            i=$((i + 1))
        done
        actual=$(printf '%s' "$data" | digest_b64)
        [ "${actual%% *}" = "$digest" ] || fail candidate-changed
        state=candidate
    fi
    request SAVE "$op" "$state" "$digest"
    expect "RES SAVED $op $state $digest"
    request READ_PROGRESS
    expect "RES PROGRESS $op $state $digest"
    printf 'G4 DONE %s %s\n' "$state" "$boot"
    receive
    expect "CLOSE $boot"
    printf 'G4 POWEROFF %s\n' "$boot"
}

if [ "$0" = /init ]; then
    [ "$$" -eq 1 ] || exit 2
    export LC_ALL=C
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    /bin/busybox stty raw -echo icanon 115200
    /bin/busybox mount -t proc proc /proc
    IFS= read -r boot </proc/sys/kernel/random/boot_id
    release=$(/bin/busybox uname -r)
    session
    /bin/busybox umount /proc
    exec /bin/busybox poweroff -f
fi
