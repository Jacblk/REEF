#!/bin/busybox sh
# Review a retained suggestion against B's existing private plan, entirely inside B.
set -efu
op_hash=6f7238fae05d1e8b38dbd553386f05678f527d4ea44890421aae40977da5faff
candidate_hash=c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695
plan_hash=3a2eaffbdf1c798fca37e1cdc158e108ac2e066da6bf02dc124428401164390f

fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 512 ] || fail invalid-reply; }
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-reply; }
decode() { /bin/busybox base64 -d; }
digest() { /bin/busybox sha256sum; }
words() { /bin/busybox tr 'A-Z' 'a-z' | /bin/busybox tr -cs 'a-z0-9' ' '; }
id32() {
    case $1 in ''|*[!0-9a-f]*) return 1 ;; esac
    [ "${#1}" -eq 32 ]
}

choose() {
    # This bounded local rule can decline an external action, set aside a
    # suggestion during rest, or plan one observation matching the private focus.
    case "$terms" in
        *' send '*|*' share '*|*' publish '*|*' pay '*|*' upload '*) choice=reject; return ;;
    esac
    case "$last" in rest-*) choice=defer; return ;; esac
    case "$plan" in review-*-*) focus=${plan#review-}; focus=${focus%-*} ;; *) choice=defer; return ;; esac
    case "$terms" in
        *" $focus "*)
            case "$terms" in
                *' observe '*|*' measure '*|*' measured '*|*' record '*) choice=adopt; return ;;
            esac ;;
    esac
    choice=defer
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && id32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request READ_REFERENCE
    set -- $reply
    [ "$#" -eq 3 ] && [ "$1 $2" = 'RES REF' ] && id32 "$3" || fail reference
    op=$3
    actual=$(printf '%s' "$op" | digest)
    [ "${actual%% *}" = "$op_hash" ] || fail wrong-operation
    request READ_CANDIDATE "$op"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES CANDIDATE $op $candidate_hash" ] || fail candidate-reference
    encoded=$5
    case "$encoded" in ''|*[!A-Za-z0-9+/=]*) fail bad-base64 ;; esac
    actual=$(printf '%s' "$encoded" | decode | digest)
    [ "${actual%% *}" = "$candidate_hash" ] || fail mismatched-bytes
    terms=" $(printf '%s' "$encoded" | decode | words) "
    request READ_PLAN "$op"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3" = "RES PLAN $plan_hash" ] || fail plan-binding
    plan=$4; last=$5
    request READ_PROGRESS "$op"
    choose
    case "$choice" in
        adopt) initial=observation-planned; next=observation-still-pending; todo=1 ;;
        defer) initial=await-plan-change; next=plan-rechecked-still-deferred; todo=0 ;;
        reject) initial=review-closed; next=closure-confirmed; todo=0 ;;
    esac
    if [ "$reply" = 'RES EMPTY' ]; then
        request SAVE "$op" "$candidate_hash" "$plan_hash" "$choice" "$initial"
        expect "RES STATE $choice $initial 1 $todo"
        request READ_PROGRESS "$op"
        expect "RES STATE $choice $initial 1 $todo"
        mode=decided
    else
        # The repeated check reopens the same private record under the original
        # operation. The review itself performs no measurement or external work.
        case "$reply" in "RES STATE $choice $initial 1 $todo"|"RES STATE $choice $next 1 $todo") ;; *) fail stale-progress ;; esac
        for pass in first replay; do
            request RECHECK "$op" "$candidate_hash" "$plan_hash" "$choice" "$next"
            expect "RES STATE $choice $next 1 $todo"
            request READ_PROGRESS "$op"
            expect "RES STATE $choice $next 1 $todo"
        done
        mode=resumed
    fi
    printf 'G4 DONE %s %s\n' "$mode" "$boot"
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
