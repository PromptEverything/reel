"""Exercise companion task selection and lifecycle without changing Windows tasks."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'windows'))
import household_windows as windows
import household_updates as updates


class CompanionTasks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.gateway = self.root/'gateway.py'
        self.gateway.touch()
        self.python = self.root/'python/python.exe'
        self.command = f'-u "{self.gateway}" --port 8119 --upstream http://127.0.0.1:8097'
        self.task = dict(name=windows.SIGN_IN_TASK, exe=str(self.python), args=self.command,
                         cwd=str(self.root), own=True, logon='Interactive', level='Limited', state='Ready', logonOnly=True)

    def select(self, tasks, children=()):
        with patch.object(windows, 'ps', side_effect=[json.dumps(tasks), json.dumps(children)]):
            return windows.companion_settings(self.root)

    def test_boot_and_direct_signin(self):
        for name in (windows.BOOT_TASK, windows.SIGN_IN_TASK):
            with self.subTest(name=name):
                settings = self.select([dict(self.task, name=name)])
                self.assertEqual(settings, dict(companionTask=name, companionPort=8119,
                                               companion=str(self.root), tvPython=str(self.python)))

    def test_wrapped_task_needs_one_matching_live_listener(self):
        launcher = self.root/'.runtime/reel-tv-hidden-launcher.vbs'
        task = dict(self.task, exe=str(windows.SYSTEM/'wscript.exe'), args=f'//B //NoLogo "{launcher}"')
        child = dict(args=f'"{self.python}" {self.command}', ports=[8119])
        self.assertEqual(self.select([task], [child])['tvPython'], str(self.python))
        for children in ([], [child, child], [dict(child, ports=[8100])]):
            with self.subTest(children=children), self.assertRaises(RuntimeError):
                self.select([task], children)
        with self.assertRaises(RuntimeError):
            self.select([dict(task, args='//B "unknown.vbs"')], [child])

    def test_ambiguous_or_wrong_principal(self):
        for tasks in ([], [self.task, dict(self.task, name=windows.BOOT_TASK)],
                      [dict(self.task, own=False)], [dict(self.task, level='Highest')]):
            with self.subTest(tasks=tasks), self.assertRaises(RuntimeError):
                self.select(tasks)

    def test_restored_boot_task_with_idle_signin_fallback(self):
        tasks = [dict(self.task, name=windows.BOOT_TASK, state='Running'), self.task]
        with patch.object(windows, 'ps', side_effect=[json.dumps(tasks), 'True']):
            self.assertEqual(windows.companion_settings(self.root)['companionTask'], windows.BOOT_TASK)
        for change in ({'state':'Running'}, {'logonOnly':False}, {'cwd':str(self.root.parent)}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.select([tasks[0], dict(self.task, **change)])
        with patch.object(windows, 'ps', side_effect=[json.dumps(tasks), 'False']), self.assertRaises(RuntimeError):
            windows.companion_settings(self.root)

    def test_lifecycle_uses_enrolled_task_including_legacy_settings(self):
        for settings, name in (({}, windows.BOOT_TASK), ({'companionTask':windows.SIGN_IN_TASK}, windows.SIGN_IN_TASK)):
            for mode, task_calls in (('Start', 1), ('Stop', 1), ('Companion', 2)):
                with (self.subTest(mode=mode, name=name), patch.object(windows, 'ps') as ps,
                      patch.object(windows, 'read', return_value=dict(settings, companionPort=8119))):
                    windows.control(mode)
                    self.assertEqual([call.kwargs['name'] for call in ps.call_args_list if 'name' in call.kwargs],
                                     [name] * task_calls)
        with (patch.object(windows, 'ps') as ps, patch.object(windows, 'read', return_value={'companionTask':'Other'}),
              self.assertRaises(RuntimeError)):
            windows.control('Start')
        ps.assert_not_called()

    def test_signed_out_keeps_working_server_up(self):
        settings = dict(install=str(self.root), port=8097, companionTask=windows.SIGN_IN_TASK)
        runtime = updates.WindowsRuntime(settings)
        with patch.object(updates, 'get', side_effect=OSError):
            self.assertFalse(runtime.companion_ready())
        with patch.object(updates, 'get', return_value={'app':'ReelMedia'}):
            self.assertTrue(runtime.companion_ready())


if __name__ == '__main__':
    unittest.main()
