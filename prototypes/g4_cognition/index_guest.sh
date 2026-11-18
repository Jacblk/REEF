#!/bin/busybox sh
# B's identity-only page-index entry. All task identifiers arrive after OPEN.
set -efu

bb() { /bin/busybox "$@"; }
fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 1024 ] || fail invalid-frame; }
hex() { case "$1" in ''|*[!a-f0-9]*) return 1;; esac; [ "${#1}" -eq "$2" ]; }
request() { printf 'G4 REQ %s\n' "$*"; receive; }
expect() { [ "$reply" = "$1" ] || fail unexpected-reply; }

# A bounded private policy: index three distinct headings if the complete text
# fits one short reading. Otherwise leave the offered activity deferred.
build_index() {
    bb awk '
    BEGIN { phase="heading" }
    phase == "heading" {
        if ($0 !~ /^# [A-Za-z][A-Za-z ]*$/ || length($0) > 50) bad=1
        title=substr($0,3)
        if (title in seen) bad=1
        seen[title]=1
        titles[++pages]=title
        phase="body"
        next
    }
    phase == "body" {
        if (length($0) < 1 || length($0) > 96) bad=1
        phase="separator"
        next
    }
    {
        if ($0 != "") bad=1
        phase="heading"
    }
    END {
        if (bad || pages != 3 || phase != "separator") exit 2
        for (i=1; i<=pages; i++) printf "%s%d\t%s", (i==1 ? "" : "\n"), i, titles[i]
    }'
}

activity() (
    request OPEN
    set -- $reply
    [ "$#" -eq 8 ] && [ "$1 $2" = 'RES CURRENT' ] && hex "$4" 64 &&
        hex "$5" 32 && hex "$6" 64 && hex "$8" 32 && [ "$5" != "$8" ] || fail invalid-current
    gen=$3 head=$4 op=$5 source_sha=$6 state=$7 historical=$8
    case "$gen:$state" in 1:pending|2:complete|2:deferred) ;; *) fail invalid-state ;; esac

    request READ_SOURCE "$op"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES SOURCE $op $source_sha" ] || fail wrong-source
    source64=$5
    case "$source64" in ''|*[!A-Za-z0-9+/=]*) fail invalid-base64 ;; esac
    sum=$(printf '%s' "$source64" | bb base64 -d | bb sha256sum)
    [ "${sum%% *}" = "$source_sha" ] || fail corrupt-source
    rows=''
    if rows=$(printf '%s' "$source64" | bb base64 -d | build_index); then
        payload=$(printf '%s' "$rows" | bb base64 | bb tr -d '\n')
        choice=index
    else
        payload=-
        choice=defer
    fi

    request READ_HISTORY "$historical"
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2 $3" = "RES HISTORY $historical" ] && hex "$4" 64 &&
        [ "$7 $8 $9" = "mm rest -" ] || fail invalid-history
    case "$5:$6" in *[!0-9:]*|:*|*:) fail invalid-readings ;; esac
    [ "$5" -gt 0 ] && [ "$6" -gt 0 ] || fail invalid-readings

    receipt="RES RECEIPT $op $source_sha 2 $choice $payload"
    if [ "$state" = pending ]; then
        printf 'G4 CHOICE %s %s\n' "$op" "$choice"
        save="SAVE $op $gen $head $source_sha $choice $payload"
        printf 'G4 REQ %s\n' "$save"
        partial=''
        if IFS= read -r -t 2 partial || [ -n "$partial" ]; then fail first-receipt-delivered; fi
        printf 'G4 RECEIPT_TIMEOUT %s\n' "$op"
        request LOOKUP "$op"
        expect "$receipt"
        request "$save"
        expect "$receipt"
        if [ "$choice" = index ]; then outcome=indexed; else outcome=deferred; fi
    else
        request LOOKUP "$op"
        if [ "$state" = deferred ]; then
            expect "RES RECEIPT $op $source_sha 2 defer -"
            outcome=recalled-deferred
        else
            [ "$choice" = index ] || fail cannot-reconstruct-index
            expect "$receipt"
            outcome=recalled-index
        fi
    fi
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
)

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    activity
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
