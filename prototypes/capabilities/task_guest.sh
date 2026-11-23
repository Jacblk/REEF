#!/bin/busybox sh
# Byte relay for an explicitly authored supervisor workflow. No model code,
# shell command, path, or permission from a payload is interpreted here.
set -efu
bb() { /bin/busybox "$@"; }
fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 1024 ] || fail invalid-frame; }
hex() { case "$1" in ''|*[!a-f0-9]*) return 1;; esac; [ "${#1}" -eq "$2" ]; }
number() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "${#1}" -le 5 ]; }

read_payload() {
    payload_kind=$1; payload_corr=$2; payload_length=$3; payload_sha=$4; payload_count=$5
    hex "$payload_corr" 32 && hex "$payload_sha" 64 && number "$payload_length" && number "$payload_count" || fail payload-header
    [ "$payload_length" -gt 0 ] && [ "$payload_length" -le 32768 ] &&
        [ "$payload_count" -gt 0 ] && [ "$payload_count" -le 57 ] || fail payload-budget
    payload_body=; payload_index=0
    while [ "$payload_index" -lt "$payload_count" ]; do
        receive; set -- $reply
        [ "$#" -eq 4 ] && [ "$1 $2 $3" = "DATA $payload_corr $payload_index" ] || fail chunk-order
        [ -n "$4" ] && [ "${#4}" -le 768 ] || fail chunk-size
        case "$4" in *[!A-Za-z0-9+/=]*) fail chunk-encoding ;; esac
        payload_body=$payload_body$4
        [ "${#payload_body}" -le 43692 ] || fail payload-budget
        if [ "$payload_kind" = RPC ]; then printf 'G4 %s\n' "$reply"; fi
        payload_index=$((payload_index + 1))
    done
    receive; [ "$reply" = "END $payload_corr" ] || fail payload-end
    decoded=$(printf '%s' "$payload_body" | bb base64 -d) || fail payload-decode
    [ "${#decoded}" -eq "$payload_length" ] || fail payload-length
    calculated=$(printf '%s' "$decoded" | bb sha256sum) || fail payload-hash
    [ "${calculated%% *}" = "$payload_sha" ] || fail payload-digest
    encoded=$(printf '%s' "$decoded" | bb base64 | bb tr -d '\n') || fail payload-reencode
    [ "$encoded" = "$payload_body" ] || fail payload-canonical
    if [ "$payload_kind" = RPC ]; then printf 'G4 END %s\n' "$payload_corr"; fi
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    rpc_count=0
    while :; do
        receive; set -- $reply
        if [ "$#" -eq 2 ] && [ "$1" = FINISH ]; then
            case "$2" in completed|recoverable|waiting|unknown|deferred|declined) outcome=$2 ;;
                *) fail finish-state ;; esac
            break
        fi
        [ "$#" -eq 5 ] && [ "$1" = RPC ] || fail request-header
        rpc_count=$((rpc_count + 1)); [ "$rpc_count" -le 128 ] || fail request-budget
        rpc_corr=$2
        printf 'G4 %s\n' "$reply"
        read_payload "$@"
        receive; set -- $reply
        [ "$#" -eq 5 ] && [ "$1 $2" = "RES $rpc_corr" ] || fail response-header
        read_payload "$@"
        printf 'G4 RECEIVED %s %s %s\n' "$payload_corr" "$payload_length" "$payload_sha"
    done
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive; [ "$reply" = "CLOSE $boot" ] || fail close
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
