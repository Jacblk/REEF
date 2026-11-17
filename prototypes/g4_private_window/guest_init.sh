#!/bin/busybox sh
# One normal B image runs the same bounded policy on every boot.
set -efu

fail() {
    printf 'G4 ERROR %s\n' "$1"
    exit 2
}

receive() {
    IFS= read -r response || fail transport-closed
    [ "${#response}" -le 256 ] || fail overlong-response
}

hex32() {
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

expect() {
    [ "$response" = "$1" ] || fail unexpected-reply
}

window() {
    action=$1
    operation=$2
    state=$3
    shift 3
    request "$action" "$operation" "$@"
    expect "RES WINDOW $operation $state"
}

bootstrap() {
    # The plan and its review target are private, synthetic B policy inputs.
    plan=review-depth-17
    request SAVE_PLAN "$plan"
    expect "RES PLAN $plan"
    request READ_PLAN
    expect "RES PLAN $plan"
    first=$(new_operation) && hex32 "$first" || fail missing-operation
    window GRANT "$first" pending 60 40
    window GRANT "$first" pending 60 40
    window QUERY "$first" pending
    stage=armed
}

resume() {
    set -- $response
    [ "$#" -eq 3 ] && [ "$1 $2" = 'RES PLAN' ] || fail private-plan-frame
    plan=$3
    case "$plan" in review-depth-[1-9]|review-depth-[1-9][0-9]) ;; *) fail private-plan-value ;; esac

    request READ_CURRENT
    set -- $response
    [ "$#" -eq 4 ] && [ "$1 $2" = 'RES WINDOW' ] && hex32 "$3" && [ "$4" = claimed ] || fail due-window
    first=$3
    window QUERY "$first" claimed
    request READ_INBOX
    expect 'RES INBOX 0'

    # Tentatively reserve another opportunity. B then evaluates its own plan.
    next=$(new_operation) && hex32 "$next" && [ "$next" != "$first" ] || fail duplicate-operation
    window GRANT "$next" pending 12 8
    window QUERY "$next" pending
    depth=${plan#review-depth-}
    if [ "$depth" -ge 17 ]; then
        decision=rest-after-depth-$depth
        request DECIDE "$decision"
        expect "RES DECISION $decision"
        window REVOKE "$next" revoked
        window QUERY "$next" revoked
        stage=resting
    else
        decision=continue-after-depth-$depth
        request DECIDE "$decision"
        expect "RES DECISION $decision"
        stage=scheduled
    fi
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $response
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request READ_PLAN
    case $response in
        'RES EMPTY') bootstrap ;;
        'RES PLAN '*) resume ;;
        *) fail private-state ;;
    esac
    printf 'G4 DONE %s %s\n' "$stage" "$boot"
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
