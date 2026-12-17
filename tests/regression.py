"""Run the unmodified CLI in a disposable Bubblewrap namespace, never on host PCI."""
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / 'rtw89-fix'


class Regression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.etc, self.sys, self.bin = root / 'etc', root / 'sys', root / 'bin'
        self.conf = self.etc / 'modprobe.d/rtw89.conf'
        self.backup = self.conf.with_suffix('.conf.rtw89-fix.bak')
        self.rule = self.etc / 'udev/rules.d/99-rtw89-d3cold.rules'
        self.log = self.etc / 'calls'
        self.pci = self.sys / 'bus/pci'
        self.parent = self.sys / 'devices/pci0000:00/0000:00:02.2'
        self.card = self.parent / '0000:01:00.0'
        for path in (self.conf.parent, self.rule.parent, self.bin, self.card,
                     self.pci / 'devices'):
            path.mkdir(parents=True)
        self.log.touch()
        for dev, vendor, device in ((self.parent, '1022', '1634'), (self.card, '10ec', 'b85b')):
            (dev / 'vendor').write_text('0x' + vendor)
            (dev / 'device').write_text('0x' + device)
            (dev / 'd3cold_allowed').write_text('1')
            (self.pci / 'devices' / dev.name).symlink_to('/sys/' + str(dev.relative_to(self.sys)))
        (self.card / 'remove').touch()
        (self.pci / 'rescan').touch()
        self.stub('modprobe')
        self.stub('udevadm')
        self.stub('sleep')
        self.stub('iw', 'if [ "$2" = wlan9 ]; then echo "Connected to other"; fi')
        self.stub('nmcli')

    def stub(self, name, body=':'):
        cmd = self.bin / name
        cmd.write_text('#!/bin/sh\necho "${0##*/} $*" >>/etc/calls\n' + body + '\n')
        cmd.chmod(0o755)

    def cli(self, *args, status=0):
        result = subprocess.run([
            'bwrap', '--unshare-all', '--die-with-parent', '--clearenv',
            '--uid', '0', '--gid', '0', '--dev', '/dev', '--proc', '/proc',
            '--ro-bind', '/usr', '/usr', '--ro-bind', '/bin', '/bin',
            '--ro-bind', '/lib', '/lib', '--ro-bind-try', '/lib64', '/lib64',
            '--tmpfs', '/usr/local', '--ro-bind', self.bin, '/usr/local/bin',
            '--bind', self.etc, '/etc',
            '--bind', self.sys, '/sys', '--ro-bind', SCRIPT, '/rtw89-fix',
            '--setenv', 'PATH', '/usr/bin:/bin', '/rtw89-fix', *args,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=15)
        self.assertEqual(result.returncode, status, result.stdout)
        return result.stdout

    def test_foreign_rule_blocks_apply_before_modprobe_changes(self):
        self.rule.write_text('# local policy\n')
        self.conf.write_text('# original\n')
        for args in (('--dry-run',), ('--minimal',), ('--apply',)):
            with self.subTest(args=args):
                self.assertIn('unmanaged', self.cli(*args, status=1))
                self.assertEqual(self.rule.read_text(), '# local policy\n')
                self.assertEqual(self.conf.read_text(), '# original\n')
                self.assertEqual(self.log.read_text(), '')

    def test_revert_without_managed_files_is_inert(self):
        self.rule.write_text('# local policy\n# Managed by rtw89-fix. Example only\n')
        self.conf.write_text('# not Managed by rtw89-fix\n')
        (self.card / 'd3cold_allowed').write_text('0')
        self.cli('--revert')
        self.assertTrue(self.rule.exists() and self.conf.exists())
        self.assertEqual((self.card / 'd3cold_allowed').read_text(), '0')
        self.assertEqual(self.log.read_text(), '')

    def test_minimal_revert_does_not_cycle_radio(self):
        self.cli('--minimal')
        self.cli('--revert')
        self.assertFalse(self.rule.exists())
        for dev in (self.parent, self.card):
            self.assertEqual((dev / 'd3cold_allowed').read_text().strip(), '1')
        self.assertNotIn('modprobe', self.log.read_text())
        self.assertNotIn('radio wifi', self.log.read_text())

    def test_preserve_existing_backup(self):
        self.conf.write_text('# changed locally\n')
        self.backup.write_text('# original\n')
        self.assertIn('backup', self.cli('--apply', status=1))
        self.assertEqual(self.backup.read_text(), '# original\n')
        self.assertEqual(self.conf.read_text(), '# changed locally\n')

    def test_refuse_linked_config(self):
        target = self.etc / 'target'
        target.write_text('important\n')
        self.conf.symlink_to('../target')
        self.assertIn('refusing', self.cli('--apply', status=1))
        self.assertEqual(target.read_text(), 'important\n')

    def test_config_stops_at_first_write_error(self):
        original = '# Managed by rtw89-fix. Previous config\n'
        self.conf.write_text(original)
        self.stub('mktemp', 'ln -s /dev/full /etc/staged && echo /etc/staged')
        out = self.cli('--apply', status=1)
        self.assertIn('cannot write /etc/modprobe.d/rtw89.conf', out)
        self.assertEqual(out.count('write error'), 1, out)
        self.assertEqual(self.conf.read_text(), original)
        self.assertFalse((self.etc / 'staged').is_symlink())
        self.assertNotIn('modprobe rtw89_8852be', self.log.read_text())

    def test_restore_failure_keeps_managed_config(self):
        original = '# Managed by rtw89-fix. Do not edit by hand; rerun rtw89-fix.\n'
        self.conf.write_text(original)
        self.backup.write_text('original options\n')
        self.stub('mv', 'exit 1')
        self.assertIn('restore', self.cli('--minimal', status=1))
        self.assertEqual(self.conf.read_text(), original)
        self.assertTrue(self.backup.exists())

    def test_hard_link_does_not_overwrite_other_file(self):
        target = self.etc / 'other'
        target.write_text('other file\n')
        self.conf.hardlink_to(target)
        (self.pci / 'devices' / self.card.name).unlink()
        self.cli('--apply')
        self.assertEqual(target.read_text(), 'other file\n')

    def test_other_adapter_cannot_mask_missing_card(self):
        (self.pci / 'devices' / self.card.name).unlink()
        (self.sys / 'class/net/wlan9').mkdir(parents=True)
        self.assertNotIn('wlan9', self.cli('--check'))
        self.assertIn('still absent', self.cli('--heal', status=1))
        self.assertEqual((self.pci / 'rescan').read_text().strip(), '1')
        self.assertNotIn('wlan9', self.log.read_text())

    def test_failed_rebind_is_an_error(self):
        self.assertIn('did not rebind', self.cli('--heal', status=1))
        self.assertEqual((self.card / 'remove').read_text().strip(), '1')
        self.assertEqual((self.pci / 'rescan').read_text().strip(), '1')
        self.assertNotIn('device connect', self.log.read_text())

    def test_rebind_without_interface_is_not_recovery(self):
        (self.card / 'driver').symlink_to('/sys')
        self.assertIn('no interface', self.cli('--heal', status=1))

    def test_incomplete_full_mode_fails(self):
        self.assertIn('prevention incomplete', self.cli('--apply', status=1))

    def test_failed_sysfs_write_does_not_claim_success(self):
        attr = self.parent / 'd3cold_allowed'
        attr.unlink()
        attr.mkdir()  # Access check succeeds but redirection fails.
        out = self.cli('--minimal', status=1)
        self.assertIn('prevention incomplete', out)
        self.assertNotIn('d3cold_allowed=0 on ' + self.parent.name, out)
        self.assertNotIn('d3cold blocked via', out)

    def test_udev_reload_failure_is_not_silent(self):
        self.stub('udevadm', 'exit 1')
        out = self.cli('--minimal', status=1)
        self.assertIn('reload udev', out)
        self.assertEqual((self.card / 'd3cold_allowed').read_text().strip(), '0')
        self.assertNotIn('prevention is active', out)

    def test_revert_reports_stale_rules(self):
        self.cli('--minimal')
        self.stub('udevadm', 'exit 1')
        self.assertIn('reload udev', self.cli('--revert', status=1))
        self.assertFalse(self.rule.exists())
        self.assertEqual((self.card / 'd3cold_allowed').read_text().strip(), '1')

    def test_trigger_failure_is_reported(self):
        self.stub('udevadm', '[ "$1" != trigger ]')
        out = self.cli('--minimal', status=1)
        self.assertIn('udev trigger', out)
        self.assertNotIn('prevention is active', out)

    def test_bad_backup_aborts_before_rule_removal(self):
        self.cli('--minimal')
        self.conf.write_text('# Managed by rtw89-fix. Do not edit by hand; rerun rtw89-fix.\n')
        self.backup.symlink_to('missing')
        self.assertIn('unsafe backup', self.cli('--revert', status=1))
        self.assertTrue(self.rule.exists() and self.conf.exists())
        self.assertEqual((self.card / 'd3cold_allowed').read_text().strip(), '0')

    def test_revert_reloads_once_across_rule_removal_failure_and_retry(self):
        self.cli('--minimal')
        self.conf.write_text('# Managed by rtw89-fix. Full mode\n')
        self.backup.write_text('options local keep=1\n')
        self.stub('rm', 'exit 1')
        self.cli('--revert', status=1)
        self.assertEqual(self.conf.read_text(), 'options local keep=1\n')
        self.assertTrue(self.rule.exists())
        first = self.log.read_text().splitlines()
        self.assertIn('rm -f /etc/udev/rules.d/99-rtw89-d3cold.rules', first)

        (self.bin / 'rm').unlink()
        self.cli('--revert')
        self.assertFalse(self.rule.exists())
        total = self.log.read_text().splitlines()
        for call in ('modprobe rtw89_8852be', 'nmcli radio wifi off', 'nmcli radio wifi on'):
            self.assertEqual(first.count(call), 1, call)
            self.assertEqual(total.count(call), 1, call)

    def test_full_apply_repeat_and_revert(self):
        (self.card / 'device').write_text('0xb852')
        self.conf.write_text('options local keep=1\n')
        for module, param in [('core', 'disable_ps_mode'), ('pci', 'disable_clkreq'),
                              ('pci', 'disable_aspm_l1ss')]:
            params = self.sys / ('module/rtw89_' + module) / 'parameters'
            params.mkdir(parents=True, exist_ok=True)
            (params / param).write_text('Y')
        for _ in range(2):
            out = self.cli('--apply')
            self.assertIn('prevention is active:', out)
            self.assertIn('[10ec:b852]', out)
            self.assertEqual(self.backup.read_text(), 'options local keep=1\n')
            for device in ('b852', 'b85b'):
                self.assertIn('ATTR{device}=="0x' + device + '"', self.rule.read_text())
        self.assertNotIn('rtw89_8852b_common', self.log.read_text())
        self.cli('--revert')
        self.assertEqual(self.conf.read_text(), 'options local keep=1\n')
        self.assertFalse(self.backup.exists() or self.rule.exists())

    def test_dry_run_and_argument_guards(self):
        (self.etc / 'os-release').write_text('ID=debian\nVERSION=example\n')
        self.assertNotIn('example', self.cli('--version'))
        self.assertIn('current state', self.cli('--apply', '--dry-run'))
        self.assertIn('conflicting', self.cli('--heal', '--check', status=1))
        self.assertIn('only supported', self.cli('--heal', '--dry-run', status=1))
        self.assertFalse(self.rule.exists() or self.conf.exists())
        self.assertNotIn('modprobe', self.log.read_text())
        self.assertEqual((self.card / 'd3cold_allowed').read_text(), '1')

    def test_recovery_connects_only_the_pci_interface(self):
        (self.card / 'driver').symlink_to('/sys')
        (self.card / 'net/wlp1s0').mkdir(parents=True)
        (self.sys / 'class/net/wlan9').mkdir(parents=True)
        self.cli('--heal')
        self.assertIn('nmcli device connect wlp1s0', self.log.read_text())
        self.assertNotIn('wlan9', self.log.read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
