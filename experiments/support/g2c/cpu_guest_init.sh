#!/bin/busybox sh
# Run as PID 1 in the disposable A guest. The offline adapter calls cpu_serve only.

cpu_hex32() {
    case $1 in ''|*[!0123456789abcdef]*) return 1 ;; esac
    [ "${#1}" -eq 32 ]
}

cpu_clock() {
    # /proc/uptime on the bound Linux guest reports centiseconds since boot.
    read -r uptime ignored </proc/uptime || return 1
    seconds=${uptime%.*}
    frac=${uptime#*.}
    [ "${#frac}" -eq 2 ] || return 1
    wall_cs=$((seconds * 100 + 1$frac - 100))
}

cpu_usage() {
    # This ash builtin opens the stat file for the executing thread. Fields 14
    # and 15 are user and system clock ticks; x86-64 Linux exports 100 ticks/s.
    IFS= read -r statline </proc/thread-self/stat || return 1
    fields=${statline##*) }
    set -- $fields
    [ "$#" -ge 13 ] || return 1
    thread_cs=$((${12} + ${13}))
}

cpu_load() {
    mode=$1
    printf 'CPU-ACK %s %s %s %s\n' "$trial" "$boot" "$nonce" "$mode"
    cpu_clock && cpu_usage || return 1
    start=$wall_cs
    cpu_start=$thread_cs
    cycle=$start
    burst_start=$thread_cs
    next_progress=100
    batches=0
    while :; do
        # One thread does arithmetic in both modes. Only low mode sleeps.
        i=0
        while [ "$i" -lt 64 ]; do i=$((i + 1)); done
        batches=$((batches + 1))
        cpu_clock && cpu_usage || return 1
        elapsed=$((wall_cs - start))
        used=$((thread_cs - cpu_start))
        [ "$elapsed" -lt 1900 ] || break
        if [ "$elapsed" -ge "$next_progress" ]; then
            printf 'CPU-PROGRESS %s %s %s %s %s %s %s\n' "$trial" "$boot" "$nonce" "$mode" "$elapsed" "$used" "$batches"
            next_progress=$(((elapsed / 100 + 1) * 100))
        fi
        if [ "$mode" = low ] && [ "$((thread_cs - burst_start))" -ge 1 ]; then
            remaining=$((cycle + 10 - wall_cs))
            if [ "$remaining" -gt 0 ]; then
                case $remaining in
                    10) pause=0.10 ;;
                    [1-9]) pause=0.0$remaining ;;
                    *) return 1 ;;
                esac
                "$bb" sleep "$pause" || return 1
            fi
            cpu_clock && cpu_usage || return 1
            cycle=$wall_cs
            burst_start=$thread_cs
        fi
    done
    printf 'CPU-END %s %s %s %s %s %s %s\n' "$trial" "$boot" "$nonce" "$mode" "$elapsed" "$used" "$batches"
}

cpu_serve() {
    release=$1
    boot=$2
    printf 'G2B-READY\n'
    IFS= read -r line || return 1
    boot_nonce=${line#CHALLENGE }
    [ "$line" = "CHALLENGE $boot_nonce" ] && cpu_hex32 "$boot_nonce" || return 1
    printf 'G2B-REPLY %s %s %s\n' "$boot_nonce" "$release" "$boot"
    trial=
    stage=caps
    used_nonces=" $boot_nonce "
    while IFS= read -r line; do
        if [ "$line" = "POWEROFF $boot_nonce" ]; then
            printf 'G2B-POWEROFF %s\n' "$boot_nonce"
            return 0
        fi
        # Globbing is disabled by both entry points. Commands advance once.
        set -- $line
        [ "$#" -ge 4 ] && cpu_hex32 "$2" && [ "$3" = "$boot" ] && cpu_hex32 "$4" || return 1
        nonce=$4
        case "$used_nonces" in *" $nonce "*) return 1 ;; esac
        case "$stage:$1" in
            caps:CAPS)
                [ "$#" = 4 ] && [ "$line" = "CAPS $2 $boot $nonce" ] || return 1
                trial=$2
                printf 'CPU-CAPS %s %s %s low busy 19 20\n' "$trial" "$boot" "$nonce"
                stage=low ;;
            low:RUN|busy:RUN)
                [ "$#" = 5 ] && [ "$2" = "$trial" ] && [ "$5" = "$stage" ] &&
                    [ "$line" = "RUN $trial $boot $nonce $stage" ] || return 1
                cpu_load "$stage" || return 1
                if [ "$stage" = low ]; then stage=busy; else stage=health; fi ;;
            health:HEALTH)
                [ "$#" = 4 ] && [ "$line" = "HEALTH $trial $boot $nonce" ] || return 1
                printf 'CPU-HEALTH %s %s %s\n' "$trial" "$boot" "$nonce"
                stage=done ;;
            *) return 1 ;;
        esac
        used_nonces="$used_nonces$nonce "
    done
    return 1
}

if [ "$0" = /init ]; then
    [ "$$" -eq 1 ] || exit 1
    set -f
    bb=/bin/busybox
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    "$bb" stty -echo icanon icrnl -onlcr && "$bb" mount -t proc proc /proc &&
        release=$("$bb" uname -r) && IFS= read -r boot </proc/sys/kernel/random/boot_id &&
        cpu_serve "$release" "$boot" && "$bb" umount /proc && "$bb" sync && "$bb" poweroff -f
    # Keep the guest alive for the registered A-only rescue on protocol failure.
    printf 'CPU-ERROR guest protocol or closeout failed\n'
    while :; do "$bb" sleep 60; done
fi
