# rtw89-fix

`rtw89-fix` is a Bash tool for Linux laptops where the **Realtek RTL8852BE**
disappears after suspend or idle. It blocks D3cold, a PCI power state the card
can get stuck in. If the card has already disappeared, `--heal` can sometimes
bring it back without a reboot.

**Start with `--check`.** Running `rtw89-fix` without arguments applies the
full fix and can disconnect Wi-Fi.

[Install or update](#install-or-update) · [Check the result](#check-the-result) ·
[Troubleshooting](#troubleshooting) · [Changelog](CHANGELOG.md)

## The card

| | |
|---|---|
| Chip | **Realtek RTL8852BE** |
| Type | Wi-Fi 6 (802.11ax) + Bluetooth combo card |
| PCI IDs | `10ec:b852` (2T2R), `10ec:b85b` (1T1R) |
| Kernel driver | `rtw89` (`rtw89_8852be`, `rtw89_pci`, `rtw89_core`) |

## Is this your problem?

Check the PCI ID while the card is visible:

```bash
lspci -nn | grep -i realtek
```

You are looking for a line containing **`[10ec:b852]`** or **`[10ec:b85b]`**:

```
01:00.0 Network controller [0280]: Realtek Semiconductor Co., Ltd. RTL8852BE PCIe 802.11ax Wireless Network Controller [1T1R] [10ec:b85b]
```

If you see a different Realtek model, such as the RTL8852AE (`10ec:8852`) or
RTL8852CE (`10ec:c852`), this tool isn't for that card. If no card appears,
confirm the ID after a reboot or from an earlier log before trying recovery.

Typical symptoms include a missing interface in `ip link`, a card that stays
`DOWN` after resume, or Wi-Fi that returns only after a reboot. Reloading the
driver alone may not help if the card is stuck in D3cold.

## Install or update

### First install

```bash
git clone https://github.com/Solus-001/rtw89-fix.git
cd rtw89-fix
install -Dm755 rtw89-fix ~/.local/bin/rtw89-fix
~/.local/bin/rtw89-fix --check
```

The examples below assume `~/.local/bin` is on your `PATH`. Run
`command -v rtw89-fix` to see which copy your shell uses. You can also run
`./rtw89-fix --check` directly from the repository.

### Update an existing install

From the directory you cloned, on the `main` branch:

```bash
git pull --ff-only && install -Dm755 rtw89-fix ~/.local/bin/rtw89-fix
~/.local/bin/rtw89-fix --check
```

Pulling alone updates the repository, not the installed copy. Installing the
script doesn't reload the driver or rewrite your settings. If you installed
elsewhere, use that path instead.

### Choose an action

Preview changes without root or a Wi-Fi interruption:

```bash
rtw89-fix --apply --dry-run
rtw89-fix --minimal --dry-run
rtw89-fix --revert --dry-run
```

Any status report in a preview shows the **current** state, not a prediction.
`--heal` has no dry run.

| Goal | Run one command |
|---|---|
| Inspect the card without changing anything | `rtw89-fix --check` |
| Block D3cold and apply driver options | `rtw89-fix --apply` |
| Block D3cold only, or switch from full to minimal | `rtw89-fix --minimal` |
| Try to recover a missing or stuck card now | `rtw89-fix --heal` |
| Undo the managed configuration | `rtw89-fix --revert` |
| Show usage or version | `rtw89-fix --help` or `rtw89-fix --version` |

Run commands that change settings one at a time, preferably from a local
terminal. The script requests `sudo` when needed. If it detects SSH, it asks
for confirmation on an interactive terminal but only warns in non-interactive
sessions. A driver reload or radio cycle can drop your connection.

## Check the result

Run `rtw89-fix --check` after applying the fix and again after a reboot.
The `mode` line describes the installed files. Check the live values separately:

| Field | What to look for |
|---|---|
| `PCI device` | The card's address and either supported PCI ID |
| `driver` and `interface` | A bound driver and an interface belonging to this card, such as `wlp1s0` or `wlan0` |
| `d3cold card` | `0` in both modes |
| `d3cold parent` | `0` if the parent exposes this setting. `n/a` means the parent or its setting wasn't available. |
| `disable_ps_mode`, `disable_aspm_l1ss`, `disable_clkreq` | All `Y` in full mode. Minimal mode doesn't set these options. |
| `link` | With `iw` installed, `Connected to …` means the interface is associated with an access point. |

`--check` reports what it finds. It can exit successfully even when the card
is missing. Likewise, `--apply` can install the files while the card is absent.
Check the live values once the card returns.

## What it does

**Prevention** (default action, `rtw89-fix` or `rtw89-fix --apply`):

- Writes `/etc/udev/rules.d/99-rtw89-d3cold.rules`, which sets
  `d3cold_allowed=0` on the card **and** on the device it hangs off (the
  immediate parent — a PCIe root port, or a bridge on some laptops) at every
  boot. The rule matches `ATTR{vendor}==0x10ec` + `ATTR{device}==0xb852` /
  `0xb85b`, so it survives the bus being renumbered, and it reaches the parent
  through the card's own sysfs path rather than by hardcoding an address.
- Writes `/etc/modprobe.d/rtw89.conf` **in full mode only** (see below):
  - `disable_ps_mode=1` — keeps the firmware out of LPS low-power mode
  - `disable_aspm_l1ss=1`, `disable_clkreq=1` — keeps the PCIe link out of L1ss
  - `softdep … pre: btusb` asks `modprobe` to load `btusb` before the Wi-Fi driver
- Applies the D3cold block immediately, so it's active before your next
  suspend rather than after your next reboot

**Recovery** (`rtw89-fix --heal`) is for a missing or unresponsive card:

1. Blocks D3cold again (it is per-boot state, so this has to be re-applied)
2. Cycles the radio — enough if the card is only stuck in low-power mode
3. If that fails: removes the card from the PCI bus and rescans, forcing the
   kernel to probe it again. If the card has already vanished, it skips the
   removal and tries a rescan. This can drop SSH sessions.
4. Asks NetworkManager to reconnect the card's own interface when available.
   A second adapter cannot stand in for the missing RTL8852BE. The radio
   cycle itself still affects all Wi-Fi adapters.

`--heal` exits nonzero if the card stays absent, the driver fails to rebind,
or no interface returns. A recovered interface does not guarantee association
with an access point.

### Backups and undo

Full mode saves an existing, unmanaged `/etc/modprobe.d/rtw89.conf` as
`/etc/modprobe.d/rtw89.conf.rtw89-fix.bak` before replacing it. Reapplying
full mode keeps that backup. The script writes each new configuration file
to a temporary file before replacing the destination.

Apply stops if it finds an unmanaged udev rule at that path or if making a
backup would overwrite an old one. Inspect the files named in the error
before moving anything. The script treats files whose first line starts with
`# Managed by rtw89-fix.` as its own. It can overwrite edits under that header.

- Switching to `--minimal` restores the original modprobe file if available,
  otherwise removes the managed one. It reloads the driver when dropping
  full-mode options and keeps the D3cold rule.
- `--revert` removes the managed rule and tries to set `d3cold_allowed` to `1`
  on the card and parent. It doesn't save or restore earlier custom values.
  Reverting full mode also restores the modprobe backup if present, reloads
  the driver and cycles the radio when possible.
- Reverting minimal mode skips the driver reload and radio cycle. If neither
  file is managed, `--revert` leaves the configuration and hardware alone.

`--revert` does not uninstall the script.

## Modes: `full` and `--minimal`

| | `--apply` (full, default) | `--apply --minimal` |
|---|---|---|
| `d3cold_allowed=0` on card + parent | yes | **yes** |
| `disable_ps_mode` | yes | no |
| `disable_aspm_l1ss`, `disable_clkreq` | yes | no |
| `softdep … pre: btusb` | yes | no |

`rtw89-fix --minimal` is shorthand for `rtw89-fix --apply --minimal`.

Both modes block D3cold. The author tested the full-mode options together,
so their individual effects are unknown. If full mode makes things worse,
try `--minimal` and compare the results after suspend.

## Development checks

[GitHub Actions](.github/workflows/shellcheck.yml) runs the syntax check,
ShellCheck, a help command and the [sandbox tests](tests/regression.py) on
pushes and pull requests. To run the same checks locally:

```bash
bash -n rtw89-fix
shellcheck rtw89-fix
./rtw89-fix --help
python3 tests/regression.py
```

The sandbox tests require Python 3.10+, Bubblewrap (`bwrap`) and user namespaces.
They use temporary `/etc` and `/sys` trees and stand-ins for system commands.
They cover both PCI IDs, backup and restore failures, missing cards, unrelated
adapters, failed driver rebinds and udev errors. They cannot confirm recovery
on a physically stuck card. Don't run `--heal` on working hardware as a test.

## Tested on

| Machine | CPU | Distro | Kernel | Notes |
|---|---|---|---|---|
| HP 15-fc0000ni | AMD Ryzen 7 7730U | Arch Linux (CachyOS kernel) | 7.2.9-1-cachyos | author's machine; Wi-Fi over iwd/NetworkManager |

On that laptop, the udev rule was installed before reboot. After boot,
`--check` showed `0` for both the card and its parent. This confirms the
block was in place on that machine. It doesn't establish that `--heal` can
recover a card on every laptop.

## Supported distros

The script runs under Bash and uses `modprobe` (kmod) and `udevadm` (udev).
It reads `ID` and `ID_LIKE` from `/etc/os-release` to choose a package manager:

- **Arch-based** — Arch, Manjaro, EndeavourOS, … (uses `pacman`)
- **Fedora-based** — Fedora, RHEL, CentOS, Rocky, Alma, … (uses `dnf`)
- **Ubuntu/Debian-based** — Ubuntu, Debian, Linux Mint, Pop!\_OS, … (uses `apt`)
- **openSUSE-based** — openSUSE Leap/Tumbleweed/MicroOS, SLES (uses `zypper`)

If a required tool is missing, the script suggests packages and offers to
install them in an interactive terminal. `iw` and NetworkManager are optional.
Without NetworkManager, recovery can cycle the radio with `rfkill`. You may
need to reconnect manually.

## Battery life

Blocking D3cold can increase idle power use. Full mode also disables PCIe L1
substates. If battery life suffers, compare `--minimal` with full mode on your
own laptop. The project has no controlled battery measurements.

## Troubleshooting

### Apply or revert reported an error

`--apply` exits nonzero if it detects incomplete live settings on a present
card or if a udev reload or trigger fails. `--revert` also reports failed
restores and rule reloads. Earlier changes may still be in place. Run
`rtw89-fix --check` before retrying. If udev couldn't reload its rules, the
files on disk may differ from the rules in memory. Resolve the reported error
and reload the rules or reboot. If restoring the modprobe backup failed, keep
both files and check their paths and permissions before trying again.

### The card still disappears

1. Compare `--check` with [the expected values](#check-the-result). If either
   D3cold value is `1`, reboot and check again. If the parent shows `n/a`,
   look at `PCI device` and `topology` before concluding the card is absent.
2. If full-mode options still read `N` after reboot, check whether your distro
   bundles `rtw89` in the initramfs. You may need to rebuild it with your
   distro's tool (`dracut`, `mkinitcpio` or `update-initramfs`) and reboot.
3. If the card is stuck, capture the logs below before trying `rtw89-fix --heal`
   locally. If firmware has cut power to the slot, a PCI rescan may not bring
   it back. A reboot may be necessary.
4. If the interface returns but the link stays down, reconnect using your
   network manager. Note whether the failure followed suspend, idle time or a
   dock change.

### What to attach to a bug report

Use the [bug report template](.github/ISSUE_TEMPLATE/bug-report.md). The short
version:

```bash
rtw89-fix --check
lspci -nn | grep -i realtek
uname -r
sudo journalctl -k -b | grep -iE 'rtw89|8852|pci|d3cold|firmware|mac80211' | tail -50
```

Collect logs while the card is missing or from the boot where it failed.
Keep the PCI topology in the report so others can see whether the card sits
behind a root port or a bridge. Redact access point addresses and other
identifying details before posting.

## ⚠️ Use at your own risk

This tool writes to `/etc/modprobe.d/` and `/etc/udev/rules.d/` and can unload
kernel modules. If cycling the radio doesn't help, `--heal` can remove the
card from the PCI bus and rescan the entire bus. Review the [script](rtw89-fix)
before running it as root. The software comes without warranty.

## License

[MIT](LICENSE) — which, fittingly, also says the software is provided
"as is", without warranty.