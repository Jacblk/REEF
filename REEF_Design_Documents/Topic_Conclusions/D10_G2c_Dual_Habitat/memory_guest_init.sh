#!/bin/busybox sh
# PID 1 stays outside the allocation so the serial console survives a worker failure.
[ "$$" -eq 1 ] || exit 1
bb=/bin/busybox
exec </dev/ttyS0 >/dev/ttyS0 2>&1
if "$bb" stty -echo icanon icrnl -onlcr && "$bb" mount -t proc proc /proc &&
    printf '7\n' >/proc/sys/kernel/printk &&
    release=$("$bb" uname -r) && IFS= read -r boot </proc/sys/kernel/random/boot_id; then
    /bin/memory-worker "$release" "$boot"
    status=$?
    # Preserve guest-side OOM messages even when the kernel killed the worker itself.
    "$bb" dmesg | "$bb" grep -Ei 'out of memory|oom[-_ ]kill|killed process' |
        "$bb" tail -n 16 | "$bb" sed 's/^/MEM-GUEST-KERNEL /'
    if [ "$status" -eq 0 ]; then
        "$bb" umount /proc && "$bb" sync && "$bb" poweroff -f
    fi
    printf 'MEM-GUEST-ERROR worker-exit %s\n' "$status"
fi
while :; do "$bb" sleep 60; done
