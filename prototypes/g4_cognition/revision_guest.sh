#!/bin/busybox sh
# B revises its bounded plan in one normal Habitat and reviews it in its next one.
set -efu
op_hash=6f7238fae05d1e8b38dbd553386f05678f527d4ea44890421aae40977da5faff
candidate_hash=c15c69c811b6d8fc3d5ee505928932efb6ba0dacd5543e8b077d52c1c5f31695
parent_hash=3a2eaffbdf1c798fca37e1cdc158e108ac2e066da6bf02dc124428401164390f
history_hash=ab8dc1c6a9ea1e1a347c5d0c2e1c1c2be91f36bf153679b2ecc0bc70007b6e7c

fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 768 ] || fail invalid-reply; }
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-reply; }
id32() { case $1 in ''|*[!0-9a-f]*) return 1 ;; esac; [ "${#1}" -eq 32 ]; }
digest() { /bin/busybox sha256sum; }
decode() { /bin/busybox base64 -d; }
words() { /bin/busybox tr 'A-Z' 'a-z' | /bin/busybox tr -cs 'a-z0-9' ' '; }
new_operation() {
    IFS= read -r id </proc/sys/kernel/random/uuid || return 1
    printf '%s' "$id" | /bin/busybox tr -d '-'
}

read_history() {
    request READ_HISTORY
    set -- $reply
    [ "$#" -eq 10 ] && [ "$1 $2" = 'RES HISTORY' ] && id32 "$3" || fail history-frame
    op=$3; prior_plan=$7; rest=$8
    actual=$(printf '%s' "$op" | digest)
    [ "${actual%% *}" = "$op_hash" ] && [ "$4 $5 $6" = "$candidate_hash $parent_hash $history_hash" ] ||
        fail wrong-history
    [ "$9 ${10}" = 'defer plan-rechecked-still-deferred' ] || fail missing-deferral
    case "$prior_plan" in review-depth-[1-9]|review-depth-[1-9][0-9]) depth=${prior_plan#review-depth-} ;;
        *) fail prior-plan ;; esac
    [ "$rest" = "rest-after-depth-$depth" ] || fail inconsistent-private-history
}

revision_digest() {
    sum=$(printf '%s\n' "$parent_hash" "$history_hash" "$op" "$candidate_hash" "$prior_plan" "$plan" \
        "$reason" "$window" "$delay" "$width" "$issuer" | digest)
    printf '%s' "${sum%% *}"
}

revise() {
    # The outstanding private deferral and the depth at which B rested select this bounded next focus.
    plan=revisit-one-observation-after-depth-$depth
    reason=rest-at-depth-$depth-left-one-review-deferred
    window=$(new_operation) && id32 "$window" && [ "$window" != "$op" ] || fail window-operation
    delay=120; width=60; issuer=$boot
    revision=$(revision_digest)
    request REVISE "$op" "$parent_hash" "$history_hash" "$candidate_hash" "$plan" "$reason" \
        "$window" "$delay" "$width" "$revision"
    expect "RES SAVED $revision"
    request REGISTER "$window" "$delay" "$width"
    expect "RES WINDOW $window pending"
    request LOOKUP "$window"
    set -- $reply
    [ "$#" -eq 8 ] && [ "$1 $2 $3 $4 $5" = "RES RECEIPT $window $revision pending" ] || fail receipt
    case "$6:$7:$8" in *[!0-9:]*) fail receipt-time ;; esac
    [ "$6" -gt 0 ] && [ "$(($7 - $6))" -eq "$((delay * 1000000000))" ] &&
        [ "$(($8 - $7))" -eq "$((width * 1000000000))" ] || fail receipt-terms
    request CONFIRM "$window" "$revision" pending "$6" "$7" "$8"
    expect "RES CONFIRMED $window $revision"
    mode=registered
}

review() {
    request READ_REVISION "$op"
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2" = 'RES REVISION' ] && id32 "$6" || fail revision-frame
    revision=$3; plan=$4; reason=$5; window=$6; delay=$7; width=$8; issuer=$9
    [ "$(revision_digest)" = "$revision" ] && [ "$issuer" != "$boot" ] || fail stale-revision
    request READ_CLAIM "$window"
    expect "RES CLAIM $window claimed $issuer"
    request READ_CANDIDATE "$op"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES CANDIDATE $op $candidate_hash" ] || fail candidate-frame
    case "$5" in ''|*[!A-Za-z0-9+/=]*) fail candidate-encoding ;; esac
    actual=$(printf '%s' "$5" | decode | digest)
    [ "${actual%% *}" = "$candidate_hash" ] || fail candidate-digest
    terms=" $(printf '%s' "$5" | decode | words) "

    choice=defer; progress=await-next-private-review; todo=0
    case "$terms" in
        *' send '*|*' share '*|*' publish '*|*' pay '*|*' upload '*) choice=reject; progress=candidate-review-closed ;;
        *' observe '*|*' measure '*|*' measured '*|*' record '*)
            if [ "$plan" = "revisit-one-observation-after-depth-$depth" ]; then
                choice=adopt; progress=one-private-observation-planned; todo=1
            fi ;;
    esac
    for pass in initial replay; do
        request REVIEW "$op" "$revision" "$candidate_hash" "$choice" "$progress"
        expect "RES REVIEWED $revision $choice $progress $todo"
    done
    request READ_REVIEW "$op"
    expect "RES REVIEWED $revision $choice $progress $todo"
    mode=reviewed
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && id32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request READ_MODE
    case "$reply" in 'RES MODE revise') read_history; revise ;; 'RES MODE due') read_history; review ;;
        *) fail mode ;; esac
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
