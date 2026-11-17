#!/bin/busybox sh
# B reads its own note and checkpoints a blocked cognition request before release.
set -efu

fail() {
    printf 'G4 ERROR %s\n' "$1"
    exit 2
}

receive() {
    IFS= read -r response || fail transport-closed
    [ "${#response}" -le 256 ] || fail overlong-response
}

expect() {
    [ "$response" = "$1" ] || fail unexpected-reply
}

id32() {
    case $1 in ''|*[!0-9a-f]*) return 1 ;; esac
    [ "${#1}" -eq 32 ]
}

new_operation() {
    IFS= read -r id </proc/sys/kernel/random/uuid || return 1
    printf '%s' "$id" | /bin/busybox tr -d '-'
}

request() {
    printf 'G4 REQ %s\n' "$*"
    receive
}

read_wait() {
    set -- $response
    [ "$#" -eq 4 ] && [ "$1 $2" = 'RES WAIT' ] && id32 "$4" || fail invalid-wait
    case $3 in disclosure|budget) ;; *) fail invalid-wait ;; esac
    expect "RES WAIT $3 $4"
    reason=$3
    original=$4
}

decide() {
    request READ_NOTE
    case $response in 'RES NOTE '*) note=${response#RES NOTE } ;; *) fail invalid-note ;; esac
    case $note in ''|*[!a-z0-9-]*) fail invalid-note ;; esac
    [ "${#note}" -le 72 ] || fail invalid-note

    request READ_WAIT
    if [ "$response" = 'RES EMPTY' ]; then
        op=$(new_operation) && id32 "$op" || fail invalid-operation
        # The authenticated gateway resolves this private note reference locally.
        request ASK "$op"
        read_wait
        [ "$op" = "$original" ] || fail operation-mismatch
        request SAVE_WAIT "$op" "$reason"
        expect "RES SAVED $op $reason"
        request READ_WAIT
        expect "RES WAIT $reason $op"
    else
        # A restored waiting checkpoint does not itself authorize another attempt.
        read_wait
    fi
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $response
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && id32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    decide
    printf 'G4 DONE waiting %s\n' "$boot"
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
