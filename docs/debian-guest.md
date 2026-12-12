# Build the Debian guest disk

Build once on a trusted **Debian 13 (trixie) amd64** builder. Give Core the
resulting raw disk. Allocation works offline from that file. Each member gets
a writable copy of the whole OS and can replace any guest file, including the
kernel, dispatcher, package configuration and local operation journal.

## Build host

Use a clean, non-root account with subordinate UID and GID ranges, unprivileged
user namespaces, a readable host kernel for libguestfs, and space for a
temporary package tree, tar archive and sparse disk. Install these Debian
packages on the builder as an administrator.

```sh
apt-get install python3 mmdebstrap uidmap debian-archive-keyring ca-certificates guestfish linux-image-amd64
```

[The builder](../tools/build_debian_guest.py) fetches packages from the
Debian trixie, updates and security repositories over HTTPS with Debian's
archive signature checks. It selects current packages, so different build dates
can produce different bytes. The disk assembly step runs a temporary local
libguestfs appliance with just the new disk attached. Only run the build on
a host where that virtualization is authorized. Neither a running Core nor
model credentials are needed. Use a trusted checkout and keep the output
outside the checkout.

```sh
umask 077
mkdir -p "$HOME/reef-images"
DEBIAN_IMAGE="$HOME/reef-images/trixie-amd64.raw"
python3 -I -B tools/build_debian_guest.py "$DEBIAN_IMAGE"
stat --format=%s "$DEBIAN_IMAGE"
sha256sum "$DEBIAN_IMAGE"
```

The default logical size is 21,474,836,480 bytes (20 GiB). This includes
the partition table, bootloader, OS and filesystem metadata. Available space
reported by `df` will be lower. A different size needs the same `--disk-mb`
value in the builder and Core's `init` command. The output must be a new file.
The builder checks the size and MBR signature before publishing it. It never
starts the installed member OS.

## Contents and first boot

* The base is Debian `minbase` with APT, CA certificates, the amd64 kernel,
  initramfs tools, BIOS GRUB, systemd, udev, D-Bus, kmod and Python 3.
  Debian's normal early boot mounts the writable ext4 root by label. Members
  can install more packages with APT.
* The only REEF files included are the guest dispatcher and its capability
  modules. Core supplies the member ID and scope over QEMU firmware config
  at launch. The template has an empty machine ID, no member-specific
  identity, no model keys and no host filesystem export.
* `systemd-networkd` requests an IPv4 lease on the virtio NIC and
  `systemd-resolved` uses the supplied DNS information. QEMU supplies the
  user-mode NAT and inbound forwarding. Services listening on mapped guest
  ports can be reachable from outside the host. The guest image adds no
  firewall or bandwidth policy.
* `reef-guest.service` runs as guest root with a delegated cgroup. It reads
  `/sys/firmware/qemu_fw_cfg/by_name/opt/reef/member/raw` and serves requests
  on the second serial port (`/dev/ttyS1`). The guest can modify or stop it.
  QMP reporting a running VM can precede readiness of systemd, the dispatcher
  and the network.

## Core host

Transfer the file and independently verify its digest against the builder's
record. Give the Core account a private regular file with no symlinks or
additional hard links. Set `DEBIAN_IMAGE` to its absolute path and `CORE_ROOT` to a new
short private path.

```sh
python3 -B -m reef.core --root "$CORE_ROOT" init --image "$DEBIAN_IMAGE"
```

Core checks the BIOS disk signature and pins the template digest. Keep the file unchanged for further
allocations. Its trust ultimately depends on the build and transfer. Only a
live check can establish boot, serial access and network behavior. See
[Core operations](core-habitats.md) and the
[Linux acceptance procedure](linux-acceptance.md).
