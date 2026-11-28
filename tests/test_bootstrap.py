"""Dependency setup tests use disposable environments and never download packages."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import venv

from tools import bootstrap as B


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cloudsport space 中文 ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root/'requirements.txt').write_text('requests\n')
        (self.root/'requirements-face.txt').write_text('-r requirements.txt\nnumpy\n')
        self.installs = []
        self.run = subprocess.run

    def fake_install(self, args, **kwargs):
        if args[1:4] == ['-m', 'pip', 'install']:
            self.installs.append(args)
            return subprocess.CompletedProcess(args, 0)
        return self.run(args, **kwargs)

    def make_environment(self):
        directory = self.root/'.venv'
        venv.EnvBuilder(with_pip=False).create(directory)
        return directory

    def test_local_environment_handles_spaces_and_unicode(self):
        directory = self.make_environment()
        self.assertTrue(B.valid_environment(B.environment_python(directory), directory))
        self.assertFalse(B.valid_environment(B.environment_python(directory), self.root/'other'))

    def test_check_only_does_not_create_environment(self):
        with self.assertRaises(RuntimeError):
            B.prepare(self.root, check_only=True)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ['requirements-face.txt', 'requirements.txt'])

    def test_broken_copy_is_preserved_and_replaced(self):
        directory = self.root/'.venv'; directory.mkdir()
        (directory/'pyvenv.cfg').write_text('home = C:\\missing-person\\Python\n')
        (directory/'keep.txt').write_text('old environment')
        # Creating a Python-only venv avoids even a local pip bootstrap in this test.
        builder = venv.EnvBuilder(with_pip=False)
        with patch.object(B.venv, 'EnvBuilder', return_value=builder), \
             patch.object(B, 'dependency_check', return_value=True), \
             patch.object(B.subprocess, 'run', side_effect=self.fake_install):
            python = B.prepare(self.root)
        self.assertTrue(B.valid_environment(python, directory))
        backups = list(self.root.glob('.venv.backup-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0]/'keep.txt').read_text(), 'old environment')
        self.assertEqual(len(self.installs), 1)

    def test_cached_setup_is_offline_but_changed_requirements_reinstall(self):
        self.make_environment()
        with patch.object(B, 'dependency_check', return_value=True), \
             patch.object(B.subprocess, 'run', side_effect=self.fake_install):
            B.prepare(self.root, 'face')
            B.prepare(self.root, 'core')
            B.prepare(self.root, 'face', check_only=True)
            self.assertEqual(len(self.installs), 1)
            (self.root/'requirements.txt').write_text('requests\ntqdm\n')
            B.prepare(self.root, 'face')
        self.assertEqual(len(self.installs), 2)

    def test_install_failure_does_not_mark_environment_ready(self):
        self.make_environment()
        def fail(args, **kwargs):
            if args[1:4] == ['-m', 'pip', 'install']:
                raise subprocess.CalledProcessError(1, args)
            return self.run(args, **kwargs)
        with patch.object(B, 'dependency_check', return_value=False), \
             patch.object(B.subprocess, 'run', side_effect=fail):
            with self.assertRaises(subprocess.CalledProcessError):
                B.prepare(self.root)
        self.assertFalse((self.root/'.venv/.cloudsport-dependencies.json').exists())


if __name__ == '__main__':
    unittest.main()
