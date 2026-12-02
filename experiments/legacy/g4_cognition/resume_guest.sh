#!/bin/busybox sh
# Resume a completed private record at a normal B Habitat opportunity.
set -efu

bb() { /bin/busybox "$@"; }
fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 1024 ] || fail invalid-frame; }
hex() { case "$1" in ''|*[!a-f0-9]*) return 1;; esac; [ "${#1}" -eq "$2" ]; }
request() {
    printf 'G4 REQ %s\n' "$*"
    receive
    if [ "$reply" = 'RES UNKNOWN HOLD' ]; then
        printf 'G4 DONE unknown %s\n' "$boot"
        exit 0
    fi
}

check_decision() {
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3" = "RES DECISION $op" ] || fail wrong-disposition
    choice=$4
    followup=$5
    case "$choice" in
        none|close|rest) [ "$followup" = - ] || fail extra-intent ;;
        propose) hex "$followup" 32 && [ "$followup" != "$op" ] || fail invalid-intent ;;
        *) fail invalid-disposition ;;
    esac
}

resume() (
    request OPEN
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2" = 'RES CURRENT' ] && hex "$3" 64 &&
        hex "$4" 32 && hex "$5" 64 && hex "$6" 64 || fail invalid-current
    head=$3 op=$4 revision=$5 parent=$6

    request LOOKUP "$op"
    set -- $reply
    [ "$#" -eq 11 ] && [ "$1 $2 $3 $4 $5 $6" = "RES RECORD $op $head $revision $parent" ] &&
        [ "$9" = complete ] && hex "${10}" 64 || fail invalid-record
    plan=$7 result_sha=${10} payload=${11}
    case "$payload" in ''|*[!A-Za-z0-9+/=]*) fail invalid-payload ;; esac
    result=$(printf '%s' "$payload" | bb base64 -d) || fail invalid-base64
    case "$result" in '{'*'}') ;; *) fail invalid-result ;; esac
    actual=$(printf '%s' "$result" | bb sha256sum)
    [ "${actual%% *}" = "$result_sha" ] || fail corrupt-result
    first=$reply
    request LOOKUP "$op"
    [ "$reply" = "$first" ] || fail different-second-read

    request READ_DECISION "$op"
    check_decision
    if [ "$choice" = none ]; then
        # The existing plan may ask to close or record a future intention.
        # Completion alone leaves B at rest. An intention grants no new start.
        case "$plan" in
            after-completion-close) choice=close ;;
            after-completion-propose)
                choice=propose
                id=$(printf 'private-followup-v1\n%s\n%s\n' "$op" "$revision" | bb sha256sum)
                followup=$(printf '%.32s' "$id")
                [ "$followup" != "$op" ] || fail colliding-intent ;;
            *) choice=rest ;;
        esac
        desired="RES DECISION $op $choice $followup"
        request DECIDE "$op" "$revision" "$result_sha" "$choice" "$followup"
        [ "$reply" = "$desired" ] || fail unexpected-receipt
        request DECIDE "$op" "$revision" "$result_sha" "$choice" "$followup"
        [ "$reply" = "$desired" ] || fail conflicting-replay
    fi
    expected="RES DECISION $op $choice $followup"
    request READ_DECISION "$op"
    [ "$reply" = "$expected" ] || fail lost-disposition
    printf 'G4 DONE %s %s\n' "$choice" "$boot"
)

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    resume
    receive
    [ "$reply" = "CLOSE $boot" ] || fail wrong-close
    printf 'G4 POWEROFF %s\n' "$boot"
}

if [ "$0" = /init ]; then
    [ "$$" -eq 1 ] || exit 2
    export LC_ALL=C
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    bb stty raw -echo icanon 115200
    bb mount -t proc proc /proc
    IFS= read -r boot </proc/sys/kernel/random/boot_id
    release=$(bb uname -r)
    session
    bb umount /proc
    exec /bin/busybox poweroff -f
fi
