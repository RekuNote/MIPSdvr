"""Control-link regression checks, with kernel mutations in a new netns only.

Run as root in Debian: python3 -B test_host_network_control.py -v
No physical interface or installed runtime is changed by these checks.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tools'))
import host_network as HOST
PID = 424242
NETWORK = dict(device='fixture-wifi', address='192.0.2.7', prefix=24,
               netmask='255.255.255.0', broadcast='192.0.2.255',
               router='192.0.2.1', dns=['192.0.2.53'], mac='02:00:00:00:00:07',
               type='wifi', connection='Synthetic network')


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.session = Path(self.temporary.name)
        (self.session / 'etc').mkdir()

    def test_offline_prepare_protects_first_without_fabricating_dhcp_answer(self):
        events = []
        with mock.patch.object(HOST, 'protect_control_link', side_effect=lambda pid: events.append('protect')) as protect, \
             mock.patch.object(HOST, 'real', side_effect=lambda: events.append('probe') or None), \
             mock.patch.object(HOST, '_apply') as apply, \
             mock.patch('threading.Thread') as thread:
            self.assertIsNone(HOST.prepare(self.session, PID))
        self.assertEqual(events, ['protect', 'probe'])
        protect.assert_called_once_with(PID)
        apply.assert_not_called()
        thread.return_value.start.assert_called_once_with()
        self.assertFalse((self.session / 'etc/opente3-host-network').exists())
        self.assertFalse((self.session / 'etc/opente3-host-network.json').exists())

    def test_online_prepare_also_protects_before_host_address_application(self):
        events = []
        def apply(session, pid, net):
            events.append('apply')
            self.assertEqual((session, pid, net), (self.session, PID, NETWORK))
            return net
        with mock.patch.object(HOST, 'protect_control_link', side_effect=lambda pid: events.append('protect')), \
             mock.patch.object(HOST, 'real', side_effect=lambda: events.append('probe') or NETWORK), \
             mock.patch.object(HOST, '_apply', side_effect=apply), \
             mock.patch('threading.Thread') as thread:
            self.assertIs(HOST.prepare(self.session, PID), NETWORK)
        self.assertEqual(events, ['protect', 'probe', 'apply'])
        thread.assert_not_called()

    def test_late_connection_writes_only_the_real_host_answer(self):
        with mock.patch.object(HOST, 'protect_control_link') as protect, \
             mock.patch.object(HOST, 'real', side_effect=[None, NETWORK]) as real, \
             mock.patch('threading.Thread') as thread, \
             mock.patch.object(HOST.os.path, 'isdir', return_value=True), \
             mock.patch('time.sleep'), \
             mock.patch.object(HOST.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run, \
             mock.patch.object(HOST, 'start_pc_shares'):
            self.assertIsNone(HOST.prepare(self.session, PID))
            self.assertFalse((self.session / 'etc/opente3-host-network').exists())
            later = thread.call_args.kwargs['target']
            later()
            protect.assert_called_once_with(PID)
            self.assertEqual(real.call_count, 2)
        self.assertTrue(run.called)
        answer = (self.session / 'etc/opente3-host-network').read_text()
        self.assertIn('ip_address="192.0.2.7"', answer)
        self.assertIn('subnet_mask="255.255.255.0"', answer)
        self.assertNotIn('ip_address="10.0.2.100"', answer)
        self.assertEqual(json.loads((self.session / 'etc/opente3-host-network.json').read_text()), NETWORK)

    def test_late_wait_stops_if_its_namespace_process_has_gone(self):
        with mock.patch.object(HOST, 'protect_control_link'), \
             mock.patch.object(HOST, 'real', return_value=None) as real, \
             mock.patch('threading.Thread') as thread, \
             mock.patch.object(HOST.os.path, 'isdir', return_value=False), \
             mock.patch('time.sleep'), \
             mock.patch.object(HOST, '_apply') as apply:
            HOST.prepare(self.session, PID)
            thread.call_args.kwargs['target']()
        real.assert_called_once_with()
        apply.assert_not_called()
        self.assertFalse((self.session / 'etc/opente3-host-network').exists())

    def test_critical_failure_aborts_before_external_probe_or_background_wait(self):
        with mock.patch.object(HOST, 'protect_control_link', side_effect=RuntimeError('fixture private link failure')), \
             mock.patch.object(HOST, 'real') as real, \
             mock.patch.object(HOST, '_apply') as apply, \
             mock.patch('threading.Thread') as thread:
            with self.assertRaises(RuntimeError):
                HOST.prepare(self.session, PID)
        real.assert_not_called()
        apply.assert_not_called()
        thread.assert_not_called()
        self.assertEqual(list((self.session / 'etc').iterdir()), [])

    def test_host_probe_exception_happens_after_control_link_is_protected(self):
        events = []
        def failed_probe():
            events.append('probe')
            raise OSError('fixture host probe unavailable')
        with mock.patch.object(HOST, 'protect_control_link', side_effect=lambda pid: events.append('protect')), \
             mock.patch.object(HOST, 'real', side_effect=failed_probe):
            with self.assertRaises(OSError):
                HOST.prepare(self.session, PID)
        self.assertEqual(events, ['protect', 'probe'])


class FailureTests(unittest.TestCase):
    def test_command_failures_cannot_be_swallowed_as_optional_host_status(self):
        errors = (OSError('fixture unavailable'),
                  subprocess.CalledProcessError(2, ['fixture-ip']),
                  subprocess.TimeoutExpired(['fixture-ip'], 10))
        for error in errors:
            with self.subTest(error=type(error).__name__), \
                 mock.patch.object(HOST.subprocess, 'run', side_effect=error):
                with self.assertRaises(RuntimeError) as caught:
                    HOST.protect_control_link(PID)
                self.assertIs(caught.exception.__cause__, error)

    def test_malformed_address_response_fails_closed(self):
        with mock.patch.object(HOST.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout='{')):
            with self.assertRaises(RuntimeError):
                HOST.protect_control_link(PID)

    def test_invalid_private_prefix_is_rejected_before_any_mutation(self):
        for prefix in (-1, 33, '24', True, None):
            with self.subTest(prefix=prefix):
                response = json.dumps([dict(addr_info=[dict(family='inet', local='10.0.2.100',
                                                           prefixlen=prefix, label='eth0')])])
                with mock.patch.object(HOST.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=response)) as run:
                    with self.assertRaises(RuntimeError):
                        HOST.protect_control_link(PID)
                self.assertEqual(run.call_count, 1)


def kernel_worker():
    """Run actual address ioctls, with hard guards before creating an interface."""
    import fcntl
    import socket
    import struct

    check = unittest.TestCase()
    check.assertEqual(os.geteuid(), 0)
    check.assertNotEqual(os.readlink('/proc/self/ns/net'), os.readlink('/proc/1/ns/net'))
    real_run = subprocess.run

    def ip(*args):
        return real_run(['ip', *args], check=True, capture_output=True, text=True, timeout=5).stdout

    check.assertEqual({entry['ifname'] for entry in json.loads(ip('-j', 'link'))}, {'lo'})

    def snapshot():
        entries = json.loads(ip('-j', '-4', 'addr', 'show', 'dev', 'eth0'))
        addresses = [entry for interface in entries for entry in interface.get('addr_info', [])]
        routes = json.loads(ip('-j', '-4', 'route', 'show', 'dev', 'eth0'))
        return dict(addresses=sorted((a['local'], a['prefixlen'], a.get('label')) for a in addresses),
                    routes=sorted((r['dst'], r.get('gateway', ''), r.get('scope', ''), r.get('prefsrc', ''))
                                  for r in routes))

    def create(prefix=24):
        ip('link', 'add', 'eth0', 'type', 'dummy')
        ip('link', 'set', 'eth0', 'up')
        ip('addr', 'add', f'10.0.2.100/{prefix}', 'dev', 'eth0')
        ip('route', 'add', 'default', 'via', '10.0.2.2', 'dev', 'eth0')

    def set_address(value):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            request = struct.pack('16sH2x4s8x', b'eth0', socket.AF_INET, socket.inet_aton(value))
            fcntl.ioctl(sock.fileno(), 0x8916, request)

    def guest_ifconfig_restore():
        set_address('10.0.2.100')
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            mask = struct.pack('16sH2x4s8x', b'eth0', socket.AF_INET, socket.inet_aton('255.255.255.0'))
            fcntl.ioctl(sock.fileno(), 0x891c, mask)
            current = fcntl.ioctl(sock.fileno(), 0x8913, struct.pack('16sh14x', b'eth0', 0))
            flags = struct.unpack_from('h', current, 16)[0] | 1 | 64
            fcntl.ioctl(sock.fileno(), 0x8914, struct.pack('16sh14x', b'eth0', flags))

    def protected():
        state = snapshot()
        check.assertIn(('10.0.2.100', 24, 'eth0:h'), state['addresses'])
        check.assertTrue(any(route[0] == '10.0.2.0/24' for route in state['routes']))
        check.assertTrue(any(route[0] == 'default' and route[1] == '10.0.2.2' for route in state['routes']))
        return state

    prefix = ['nsenter', '--preserve-credentials', '-U', '-n', '-t', str(os.getpid())]
    commands = []
    def enter_current_namespace(command, **options):
        # Only the namespace-entry prefix is intercepted. Real ip commands
        # execute against this disposable namespace and its real kernel.
        check.assertEqual(command[:6], prefix)
        check.assertEqual(command[6], 'ip')
        commands.append(command[6:])
        return real_run(command[6:], **options)

    report = {'isolated_namespace': os.readlink('/proc/self/ns/net'),
              'physical_network_untouched': True, 'ioctl_equivalent_guest_restore': True}
    create()
    try:
        guest_ifconfig_restore()
        set_address('169.254.101.95')
        negative = snapshot()
        check.assertFalse(any(address[0] == '10.0.2.100' for address in negative['addresses']))
        check.assertFalse(any(route[0] == '10.0.2.0/24' for route in negative['routes']))
        report['unprotected_loses_control'] = True
    finally:
        ip('link', 'delete', 'eth0')

    for original_prefix in (24, 16):
        create(original_prefix)
        try:
            ip('addr', 'add', '192.0.2.14/24', 'dev', 'eth0', 'label', 'eth0:keep')
            with mock.patch.object(HOST.subprocess, 'run', side_effect=enter_current_namespace):
                HOST.protect_control_link(os.getpid())
            first = protected()
            check.assertIn(('192.0.2.14', 24, 'eth0:keep'), first['addresses'])
            with mock.patch.object(HOST.subprocess, 'run', side_effect=enter_current_namespace):
                HOST.protect_control_link(os.getpid())
            check.assertEqual(snapshot(), first)
            guest_ifconfig_restore()
            protected()
            set_address('169.254.101.95')
            protected()
            set_address('0.0.0.0')
            protected()
            with mock.patch.object(HOST.subprocess, 'run', side_effect=enter_current_namespace):
                HOST.protect_control_link(os.getpid())
            protected()
        finally:
            ip('link', 'delete', 'eth0')
    report.update(protected_survives_startup_fallback_and_clear=True,
                  unrelated_address_preserved=True, idempotent=True,
                  normalizes_private_prefix=True, helper_ip_commands=len(commands))
    print(json.dumps(report, sort_keys=True))


class KernelTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'linux' and hasattr(os, 'geteuid') and os.geteuid() == 0
                         and shutil.which('unshare') and shutil.which('ip'),
                         'Actual kernel check requires Debian root, iproute2 and unshare')
    def test_actual_unprotected_failure_and_protected_kernel_lifecycle(self):
        result = subprocess.run(['unshare', '--net', sys.executable, '-B', str(Path(__file__).resolve()),
                                 '--kernel-worker'], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report['unprotected_loses_control'])
        self.assertTrue(report['protected_survives_startup_fallback_and_clear'])
        self.assertTrue(report['unrelated_address_preserved'])
        self.assertTrue(report['normalizes_private_prefix'])
        self.assertTrue(report['idempotent'])
        print('KERNEL_RESULT ' + json.dumps(report, sort_keys=True), flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--kernel-worker']:
        kernel_worker()
    else:
        unittest.main()
