"""Offline tests of the exact native sandbox functions; no root, systemd, or D-Bus."""
import ast
import os
import re
import secrets
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_native_runners import (
    NATIVE, SafetyError, UploadHelperSequence, attempt_owned_stops,
    get_diagnostic_context, set_diagnostic_context, set_secondary_diagnostic,
)

C, H = 'homelab-sentinel-oss.service', 'homelab-sentinel-oss-helper.service'
A, B = '12' * 16, '34' * 16
SENDER = ':1.23'


def functions():
    # Do not import the privileged entrypoint or bypass its guard. Compile only
    # the definitions under test; all system-manager and host I/O is synthetic.
    src = (NATIVE / 'sandbox_runner.py').read_text()
    names = {'UnitReferences', 'wait_inactive_success', 'run_oneshot', '_run_oneshot',
             'start_upload_and_probe', '_start_upload_and_probe'}
    tree = ast.parse(src)
    tree.body = [node for node in tree.body if getattr(node, 'name', None) in names or (
        isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == '_EXIT_FIELDS')]
    ns = dict(globals())
    exec(compile(tree, 'sandbox-definition-fixture', 'exec'), ns)
    return ns


class Bus:
    def __init__(self):
        self.held = set()
        self.calls = []
        self.connected = True
        self.fail_on = None
        self.fail_unref = False
        self.manager_pid = 1

    def get_unique_name(self):
        return SENDER

    def get_is_connected(self):
        return self.connected

    def call_blocking(self, destination, path, interface, method, signature, args, timeout):
        if timeout <= 0 or timeout > 5:
            raise AssertionError('unbounded D-Bus call')
        self.calls.append((method, *args))
        if destination == 'org.freedesktop.DBus':
            if method == 'GetNameOwner' and args == ('org.freedesktop.systemd1',):
                return ':1.0'
            if method == 'GetConnectionUnixProcessID' and args == (':1.0',):
                return self.manager_pid
        elif destination == ':1.0':
            unit = args[0]
            if method == 'RefUnit':
                if unit == self.fail_on:
                    raise SafetyError('ref disallowed')
                self.held.add(unit)
                return
            if method == 'GetUnit':
                return '/' + unit
            if method == 'Get' and args[0] == 'org.freedesktop.systemd1.Unit':
                if args[1] == 'Id':
                    return path[1:]
                if args[1] == 'Refs':
                    return [SENDER] if path[1:] in self.held else []
            if method == 'UnrefUnit':
                self.held.remove(unit)
                if self.fail_unref:
                    raise SafetyError('ambiguous unref')
                return
        raise AssertionError((destination, path, method, signature, args))

    def close(self):
        self.calls.append(('CLOSE',))
        self.connected = False
        self.held.clear()


def snapshot(unit=C):
    return dict(Id=unit, Refs=SENDER, InvocationID=A if unit == C else B,
                ActiveState='inactive', SubState='dead', MainPID='0', Result='success',
                ExecMainPID='101' if unit == C else '102', ExecMainCode='1', ExecMainStatus='0',
                ExecMainStartTimestampMonotonic='50', ExecMainExitTimestampMonotonic='60',
                InactiveEnterTimestampMonotonic='60')


def output(fields):
    return SimpleNamespace(stdout=''.join(f'{k}={v}\n' for k, v in fields.items()))


class NativeExitProof(unittest.TestCase):
    def setUp(self):
        self.ns = functions()
        self.bus = Bus()
        self.open = Mock(return_value=self.bus)
        module = SimpleNamespace(BusConnection=self.open)
        modules = patch.dict(sys.modules, {'dbus': SimpleNamespace(bus=module), 'dbus.bus': module})
        modules.start()
        self.addCleanup(modules.stop)

    def test_exact_ref_same_sender_and_reverse_release(self):
        with patch.dict(os.environ, {'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/bogus'}):
            with self.ns['UnitReferences']() as refs:
                refs.hold(C, H)
                self.assertEqual(self.bus.held, {C, H})
                with self.assertRaises(SafetyError):
                    refs.hold(C)
                with self.assertRaises(SafetyError):
                    refs.hold('other.service')
        self.open.assert_called_once_with('unix:path=/run/dbus/system_bus_socket')
        self.assertEqual(self.bus.calls[-3:], [('UnrefUnit', H), ('UnrefUnit', C), ('CLOSE',)])

    def test_wrong_manager_before_reference(self):
        self.bus.manager_pid = 23
        with self.assertRaises(SafetyError), self.ns['UnitReferences']():
            self.fail('unexpected manager accepted')
        self.assertFalse(self.bus.connected)
        self.assertFalse(any(c[0] == 'RefUnit' for c in self.bus.calls))

    def test_partial_ref_released_and_primary_error_preserved(self):
        self.bus.fail_on = H
        self.bus.fail_unref = True
        set_diagnostic_context('START', 'START_REQUEST')
        with self.assertRaisesRegex(SafetyError, 'ref disallowed'), self.ns['UnitReferences']() as refs:
            refs.hold(C, H)
        self.assertEqual(self.bus.calls[-2:], [('UnrefUnit', C), ('CLOSE',)])
        self.assertEqual(get_diagnostic_context(), ('START', 'START_REQUEST', ('CLEANUP', 'OTHER')))

    def test_unref_failure_after_success_holds(self):
        self.bus.fail_unref = True
        with self.assertRaises(SafetyError), self.ns['UnitReferences']() as refs:
            refs.hold(C)
        self.assertFalse(self.bus.connected)

    def run_proof(self, fields, *, pid=101, invocation=A, timeout=1, extra=''):
        refs = SimpleNamespace(units=[C], bus=self.bus, sender=SENDER)
        response = output(fields)
        response.stdout += extra
        cmd = Mock(return_value=response)
        self.ns['systemctl'] = cmd
        self.ns['wait_inactive_success'](refs, C, pid, invocation, timeout=timeout)
        self.assertEqual(cmd.call_count, 1)
        self.assertEqual(cmd.call_args.args, ('show', '--all', '--property=' + ','.join(self.ns['_EXIT_FIELDS']), C))
        self.assertLessEqual(cmd.call_args.kwargs['timeout'], timeout)

    def test_atomic_completion_and_equal_exit_inactive_timestamps(self):
        self.run_proof(snapshot())

    def test_every_field_is_required(self):
        for name in snapshot():
            with self.subTest(name=name), self.assertRaises(SafetyError):
                self.run_proof({k: v for k, v in snapshot().items() if k != name})

    def test_wrong_unit_execution_identity_exit_times_or_gc_defaults_hold(self):
        invalid = [dict(Id=H), dict(Refs=':1.234'), dict(InvocationID=B), dict(InvocationID=''),
                   dict(ExecMainCode='0'), dict(ExecMainCode='2'), dict(ExecMainStatus='9'),
                   dict(ExecMainPID='102'), dict(MainPID='101'), dict(Result='exit-code'),
                   dict(ActiveState='failed'), dict(SubState='running'),
                   dict(ExecMainStartTimestampMonotonic='0'), dict(ExecMainExitTimestampMonotonic='49'),
                   dict(InactiveEnterTimestampMonotonic='59'), dict(InactiveEnterTimestampMonotonic='nan'),
                   dict(Refs='', InvocationID='', MainPID='0', ExecMainPID='0', ExecMainCode='0',
                        ExecMainStatus='0', Result='success', ExecMainStartTimestampMonotonic='0',
                        ExecMainExitTimestampMonotonic='0', InactiveEnterTimestampMonotonic='0')]
        for changed in invalid:
            with self.subTest(changed=changed), self.assertRaises(SafetyError):
                self.run_proof(snapshot() | changed)
        for extra in ('Id=' + C + '\n', 'unexpected=x\n', 'malformed\n'):
            with self.subTest(extra=extra), self.assertRaises(SafetyError):
                self.run_proof(snapshot(), extra=extra)
        for bad in ('', '0' * 32, 'not-an-invocation'):
            with self.subTest(bad=bad), self.assertRaises(SafetyError):
                self.run_proof(snapshot(), invocation=bad)

    def test_disconnected_or_timeout_or_foreign_active_pid_holds(self):
        self.bus.connected = False
        with self.assertRaises(SafetyError):
            self.run_proof(snapshot())
        self.bus.connected = True
        with self.assertRaises(SafetyError):
            self.run_proof(snapshot() | dict(ActiveState='active', MainPID='555'))
        with self.assertRaises(SafetyError):
            self.run_proof(snapshot() | dict(ActiveState='activating', MainPID='101'), timeout=0.005)

    def test_real_call_paths_hold_through_all_reports_and_owned_stops(self):
        for mode, failure in [('local', False), ('helper', False), ('upload', False),
                              ('local', True), ('upload', True)]:
            with self.subTest(mode=mode, failure=failure):
                self.bus = Bus(); self.open.return_value = self.bus
                two = mode == 'upload'
                units = {C, H} if two else {H if mode == 'helper' else C}
                seen, stopped = [], []
                def run(cmd, *args, **kwargs):
                    if cmd == 'daemon-reload': return
                    self.assertEqual(self.bus.held, units)
                    if cmd == 'start': return
                    self.assertEqual(cmd, 'show')
                    fields = snapshot(args[-1])
                    if failure: fields['ExecMainStatus'] = '5'
                    return output(fields)
                def stop(unit, pid, invocation):
                    self.assertEqual(self.bus.held, units)
                    stopped.append(unit)
                def report(server, unit, role, nonce, phase, checks, pid, invocation):
                    self.assertEqual(self.bus.held, units)
                    seen.append((role, phase))
                    return Mock(), {}, pid, invocation, 'group'
                def identity(unit, **_):
                    return (101, A, 'group') if unit == C else (102, B, 'group')
                listener = Mock(), Path('/fixture/socket'), 'snapshot'
                fixture_socket = Mock(); fixture_socket.socket.return_value.getsockname.return_value = ('127.0.0.1', 42)
                self.ns.update(systemctl=run, stop_own_invocation=stop, authenticate_report=report,
                    wait_live_invocation=identity, current_invocation=identity,
                    result_listener=lambda: listener, result_listener_pair=lambda: (listener, listener),
                    socket=fixture_socket, EXPECTED={r: set() for r in ('local', 'helper', 'upload', 'helper-upload')},
                    install_override=lambda *a: (Path('/fixture/drop-in'), 'snapshot', []),
                    **{n:Mock() for n in ('assert_override_only','assert_loaded_probe','assert_host_tmp_control',
                             'send_ack','remove_result_socket','assert_credential_host_control','tcp_nonce_gate')})
                def probe():
                    if two:
                        self.ns['start_upload_and_probe'](C,H,'canary',('tmp',()),1,b'synthetic',{}, {})
                    else:
                        self.ns['run_oneshot'](next(iter(units)),mode,'canary',('tmp',()),1,{})
                if failure:
                    with self.assertRaises(SafetyError): probe()
                    self.assertEqual(stopped, [H,C] if two else list(units))
                else:
                    probe()
                    self.assertEqual(seen, [('upload','ready'),('helper-upload','final'),('upload','final')]
                                     if two else [(mode,'final')])
                self.assertEqual(self.bus.held, set())
                self.assertFalse(self.bus.connected)
