#!/bin/busybox sh
# B opens its own private state by identity in either normal Habitat.
set -efu
bb() { /bin/busybox "$@"; }
fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 1400 ] || fail invalid-frame; }
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-reply; }
hex() { case "$1" in ''|*[!a-f0-9]*) return 1;; esac; [ "${#1}" -eq "$2" ]; }
encode() { bb base64 | bb tr -d '\n'; }
decode() { printf '%s' "$1" | bb base64 -d; }
new_id() {
    IFS= read -r fresh </proc/sys/kernel/random/uuid || return 1
    printf '%s' "$fresh" | bb tr -d '-'
}

# B has room for one quick reading. Prefer the shortest indexed heading that
# fits its 16-character title budget; equal lengths keep original page order.
select_page() {
    decode "$1" | bb awk -F '\t' '
        NF != 2 || $1 != NR || length($2) == 0 { bad=1 }
        length($2)<=16 && (!best || length($2)<shortest) { best=NR; shortest=length($2) }
        END { if (bad || NR != 3) exit 2; print (best?best:0) }'
}

read_material() {
    request READ_INDEX "$idx"
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3 $4 $5" = "RES INDEX $idx $source 2" ] || fail index-receipt
    rows=$6
    request READ_SOURCE "$idx"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES SOURCE $idx $source" ] || fail source-frame
    source64=$5
    sum=$(decode "$source64" | bb sha256sum)
    [ "${sum%% *}" = "$source" ] || fail source-sha
    request READ_FERN "$fern"
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2 $3" = "RES FERN $fern" ] && hex "$4" 64 &&
        [ "$7 $8 $9" = "mm rest -" ] && [ "$5" -gt 0 ] && [ "$6" -gt 0 ] || fail retained-history
}

save_plan() {
    page=$(select_page "$rows") || fail invalid-index
    operation=$(new_id); hex "$operation" 32 || fail plan-id
    if [ "$page" -gt 0 ]; then
        choice=review
        reason=$(printf %s 'Review one short indexed heading within my reading budget.' | encode)
        window=$(new_id); hex "$window" 32 && [ "$window" != "$operation" ] || fail window-id
        delay=120; width=60
    else
        choice=rest; page=-; window=-; delay=0; width=0
        reason=$(printf %s 'Rest because no indexed heading fits my reading budget.' | encode)
    fi
    body="$operation $idx $source $boot $choice $page $reason $window $delay $width"
    command="SAVE_PLAN $gen $head $body"
    ack="RES PLAN 3 $body"
    request "$command"; expect "$ack"
    request LOOKUP_PLAN "$operation"; expect "$ack"
    request "$command"; expect "$ack"
    if [ "$choice" = review ]; then
        request REGISTER "$window" "$delay" "$width"
        set -- $reply
        [ "$#" -eq 8 ] && [ "$1 $2 $3 $4 $5" = "RES WINDOW $window pending $boot" ] || fail register
        case "$6:$7:$8" in *[!0-9:]*) fail grant-time ;; esac
        [ "$6" -gt 0 ] && [ "$(($7-$6))" -eq 120000000000 ] && [ "$(($8-$7))" -eq 60000000000 ] || fail grant-time
        outcome=planned
    else outcome=rest
    fi
}

write_note() {
    request LOOKUP_PLAN "$plan"
    set -- $reply
    [ "$#" -eq 13 ] && [ "$1 $2 $3 $4 $5 $6" = "RES PLAN 3 $plan $idx $source" ] &&
        [ "$7" != "$boot" ] && [ "$8" = review ] && hex "${11}" 32 && [ "${12} ${13}" = '120 60' ] || fail saved-plan
    issuer=$7; page=$9; window=${11}
    case "$page" in 1|2|3) ;; *) fail unbound-page ;; esac
    request READ_CLAIM "$window"
    expect "RES CLAIM $window claimed $issuer"
    heading=$(decode "$rows" | bb awk -F '\t' -v n="$page" '$1==n {print $2}')
    [ -n "$heading" ] || fail missing-entry
    quote=$(decode "$source64" | bb awk -v p="$page" -v h="$heading" '
        NR == (3*p-2) && $0 == "# " h { found=1 }
        NR == (3*p-1) && found && length($0) { print; printed=1 }
        END { if (!printed) exit 2 }') || fail missing-page
    quote64=$(printf %s "$quote" | encode)
    operation=$(new_id); hex "$operation" 32 || fail note-id
    body="$operation $idx $source $boot $plan $window $page $quote64"
    command="SAVE_NOTE $gen $head $body"
    ack="RES NOTE 4 $body"
    request "$command"; expect "$ack"
    request LOOKUP_NOTE "$operation"; expect "$ack"
    request "$command"; expect "$ack"
    outcome=noted
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request OPEN
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2" = 'RES CURRENT' ] && hex "$4" 64 && hex "$5" 32 && hex "$6" 64 && hex "$7" 32 || fail open
    gen=$3; head=$4; idx=$5; source=$6; fern=$7; plan=$8; note=$9
    read_material
    case "$gen:$plan:$note" in
        2:-:-) save_plan ;;
        3:*:-) hex "$plan" 32 || fail plan-id; write_note ;;
        *) fail unexpected-generation ;;
    esac
    request READ_INDEX "$idx"; expect "RES INDEX $idx $source 2 $rows"
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive; expect "CLOSE $boot"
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
