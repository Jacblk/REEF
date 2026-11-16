#!/bin/sh
# Source this file in B's future init. Call b_work_loop with B's kernel boot UUID
# from /proc/sys/kernel/random/boot_id. Set B_BUSYBOX=/bin/busybox inside B.
# Each input is exactly 183 bytes: opcode, trial UUID hex, boot UUID hex,
# uint64 sequence hex, nonce hex, seed hex (zero for W/R), single spaces and LF.
# I initializes once, W advances once, R reports the current state. A distinct
# read nonce authenticates freshness to the verifier. EOF returns to the caller.

b_tool() {
    if [ -n "${B_BUSYBOX:-}" ]; then "$B_BUSYBOX" "$@"; else command "$@"; fi
}

b_hex() {
    [ "${#1}" -eq "$2" ] || return 1
    case $1 in *[!0-9a-f]*) return 1 ;; esac
}

# Binary data goes directly to sha256sum's pipe, never into a shell variable.
b_write_bytes() {
    input=$1
    escaped=
    while [ -n "$input" ]; do
        rest=${input#??}
        pair=${input%"$rest"}
        byte=$((0x$pair))
        escaped="$escaped\\0$((byte / 64))$((byte / 8 % 8))$((byte % 8))"
        input=$rest
    done
    printf '%b' "$escaped"
}

b_work_loop() (
    set -f
    LC_ALL=C
    export LC_ALL
    IFS=' '
    boot=$(printf '%s' "$1" | b_tool tr -d '-') || exit 2
    b_hex "$boot" 32 || exit 2
    zero_seed=0000000000000000000000000000000000000000000000000000000000000000
    trial=
    seq=0
    count=0
    digest=
    frames=0
    lf='
'
    while :; do
        # dd bounds memory even when the sender omits the final newline.
        block=$(b_tool dd bs=1 count=183 2>/dev/null && printf '!') || exit 2
        [ "$block" != '!' ] || exit 0
        block=${block%!}
        if [ "${#block}" -ne 183 ]; then printf 'ERR frame\n'; exit 2; fi
        case $block in *"$lf") block=${block%"$lf"} ;; *) printf 'ERR frame\n'; exit 2 ;; esac
        frames=$((frames + 1))
        if [ "$frames" -gt 4096 ]; then printf 'ERR budget\n'; exit 2; fi
        set -- $block
        if [ "$#" -ne 6 ] || [ "$block" != "$1 $2 $3 $4 $5 $6" ] ||
            ! b_hex "$2" 32 || ! b_hex "$3" 32 || ! b_hex "$4" 16 ||
            ! b_hex "$5" 32 || ! b_hex "$6" 64; then
            printf 'ERR syntax\n'
            continue
        fi
        if [ "$3" != "$boot" ]; then printf 'ERR boot\n'; continue; fi
        case $1 in
            I)
                if [ -n "$trial" ] || [ "$4" != 0000000000000000 ]; then
                    printf 'ERR init\n'; continue
                fi
                sum=$( { printf 'REEF-G2C-B/v1\000'; b_write_bytes "$2$boot$6"; } | b_tool sha256sum) || exit 2
                digest=${sum%% *}
                b_hex "$digest" 64 || exit 2
                trial=$2
                ;;
            W|R)
                if [ "$trial" != "$2" ] || [ "$6" != "$zero_seed" ]; then
                    printf 'ERR context\n'; continue
                fi
                if [ "$1" = W ]; then
                    next=$((seq + 1))
                    if [ "$4" != "$(printf '%016x' "$next")" ]; then
                        printf 'ERR sequence\n'; continue
                    fi
                    sum=$(b_write_bytes "$digest$4$5" | b_tool sha256sum) || exit 2
                    digest=${sum%% *}
                    b_hex "$digest" 64 || exit 2
                    seq=$next
                    count=$((count + 1))
                elif [ "$4" != 0000000000000000 ]; then
                    printf 'ERR query\n'; continue
                fi
                ;;
            *) printf 'ERR opcode\n'; continue ;;
        esac
        printf 'OK %s %s %s %016x %s %d %s\n' "$1" "$trial" "$boot" "$seq" "$5" "$count" "$digest"
    done
)
