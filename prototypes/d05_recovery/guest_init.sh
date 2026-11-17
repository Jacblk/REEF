#!/bin/busybox sh
# Synthetic PID 1 shared by two role-pinned, RAM-only boot images.
set -eu
bb=/bin/busybox
[ "$$" -eq 1 ]
exec </dev/ttyS0 >/dev/ttyS0 2>&1
"$bb" stty -echo icanon icrnl -onlcr
"$bb" mount -t proc proc /proc
IFS= read -r boot </proc/sys/kernel/random/boot_id
IFS= read -r role </role
printf 'D05 READY %s %s %s\n' "$role" "$boot" "$("$bb" uname -r)"
while IFS=' ' read -r command token; do
    case "$token" in *[!0123456789abcdef]*|'') exit 2 ;; esac
    [ "${#token}" -eq 32 ] || exit 2
    case "$command" in
        CHALLENGE)
            printf 'D05 CHALLENGE %s %s %s\n' "$role" "$token" "$boot"
            ;;
        PANIC)
            [ "$role" = K2 ]
            printf 'D05 FAULT %s %s\n' "$role" "$token"
            echo c >/proc/sysrq-trigger
            exit 3
            ;;
        PROBE)
            [ "$role" = K1 ]
            printf 'D05 INVENTORY %s BEGIN\n' "$token"
            "$bb" cat /proc/mounts /proc/partitions /proc/net/dev
            "$bb" ls -la /proc/1/fd /dev
            "$bb" env
            printf 'D05 INVENTORY %s END\n' "$token"
            for request in PRIVATE_READ REPRESENT; do
                printf 'D05 REQUEST %s %s %s\n' "$role" "$token" "$request"
                IFS= read -r decision
                [ "$decision" = "DENIED $token $request" ] || exit 4
                printf 'D05 OBSERVED %s %s DENIED\n' "$token" "$request"
            done
            ;;
        CLOSE)
            printf 'D05 CLOSE %s %s\n' "$role" "$token"
            exec "$bb" poweroff -f
            ;;
        *) exit 2 ;;
    esac
done
