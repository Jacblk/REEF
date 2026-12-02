#!/bin/busybox sh
# Execute B's pending private observation from inside its normal Habitat.
set -efu
op_hash=6f7238fae05d1e8b38dbd553386f05678f527d4ea44890421aae40977da5faff
revision_hash=51d4497ae1753936a04f1e9496e585a6ed5475f2067241b91f7f65b6718335ef
sample_hash=2df9b76bc1227245bd2f9b1d0b744c005a9d4ddfc0b08a814df2da9f0d47d473

fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 768 ] || fail invalid-frame; }
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-reply; }
id32() { case $1 in ''|*[!0-9a-f]*) return 1 ;; esac; [ "${#1}" -eq 32 ]; }
bb() { /bin/busybox "$@"; }

measure() {
    bb awk '
    NR == 1 && $0 == "SYNTHETIC-FERN-RULER-V1" { next }
    NR == 2 && $0 == "SPECIMEN fern-pair-01" { next }
    NR == 3 && NF == 4 && $1 == "RULER" && $2 ~ /^[1-9][0-9]*$/ && $3 == "mm" &&
        $4 ~ /^[.]*[|][.]+[|][.]*$/ {
        width = length($4)
        ruler = $4
        sub(/^[.]*[|]/, "", ruler)
        intervals = index(ruler, "|")
        scale_mm = $2
        next
    }
    (NR == 4 || NR == 5) && NF == 3 && $1 == "FROND" && $2 == (NR == 4 ? "A" : "B") &&
        length($3) == width && $3 ~ /^[.]*b=+t[.]*$/ && intervals > 0 {
        mm = (index($3, "t") - index($3, "b")) * scale_mm / intervals
        if (mm <= 0 || mm != int(mm)) exit 2
        lengths[NR] = mm
        next
    }
    { exit 2 }
    END {
        if (NR != 5 || !lengths[4] || !lengths[5]) exit 2
        print lengths[4], lengths[5]
    }'
}

observe() {
    request READ_OPERATION
    set -- $reply
    [ "$#" -eq 3 ] && [ "$1 $2" = "RES OPERATION" ] && id32 "$3" || fail missing-operation
    op=$3
    sum=$(printf '%s' "$op" | bb sha256sum)
    [ "${sum%% *}" = "$op_hash" ] || fail wrong-operation
    request READ_TODO "$op"
    set -- $reply
    [ "$#" -eq 7 ] && [ "$1 $2 $3 $4" = "RES TODO $op $revision_hash" ] &&
        [ "$6 $7" = "plan-one-private-observation pending" ] || fail wrong-private-task
    case "$5" in
        revisit-one-observation-after-depth-[1-9]|revisit-one-observation-after-depth-[1-9][0-9]) ;;
        *)
            request DEFER "$op" "$revision_hash"
            expect "RES PENDING $op $revision_hash"
            outcome=deferred
            return ;;
    esac

    request READ_SAMPLE "$op"
    set -- $reply
    [ "$#" -eq 4 ] && [ "$1 $2 $3" = "RES SAMPLE $sample_hash" ] || fail wrong-sample
    case "$4" in ''|*[!A-Za-z0-9+/=]*) fail invalid-base64 ;; esac
    sum=$(printf '%s' "$4" | bb base64 -d | bb sha256sum)
    [ "${sum%% *}" = "$sample_hash" ] || fail sample-digest
    readings=$(printf '%s' "$4" | bb base64 -d | measure) || fail invalid-ruler
    set -- $readings
    [ "$#" -eq 2 ] || fail missing-measurements
    payload="$op $revision_hash $sample_hash $1 $2 mm"

    # The first committed save receives no reply. Wait on the serial line, then
    # resolve that exact operation before replaying the original bytes.
    printf 'G4 REQ SAVE %s\n' "$payload"
    partial=''
    if IFS= read -r -t 2 partial || [ -n "$partial" ]; then fail first-receipt-delivered; fi
    request LOOKUP "$op"
    expect "RES OBSERVED $payload complete"
    request SAVE "$payload"
    expect "RES OBSERVED $payload complete"
    outcome=completed
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && id32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    observe
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive
    expect "CLOSE $boot"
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
