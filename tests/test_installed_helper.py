import os
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sentinel.config import Config, Recovery
from sentinel.helper import (INSTALLED_CONFIG, validate_installed_path,
                             validate_installed_config)


class InstalledHelperTests(unittest.TestCase):
    def test_fixed_runtime_and_owner(self):
        validate_installed_config(Config("example"))
        for config in (Config("example", helper_directory="/tmp/other"),
                       Config("example", helper_owner_uid=1000)):
            with self.assertRaises(ValueError):
                validate_installed_config(config)

    def test_fixed_config_and_root(self):
        with patch("sentinel.helper.os.geteuid", return_value=1000):
            with self.assertRaises(ValueError):
                validate_installed_path(INSTALLED_CONFIG)
        with patch("sentinel.helper.os.geteuid", return_value=0):
            with self.assertRaises(ValueError):
                validate_installed_path(Path("/tmp/agent.toml"))

    def test_config_ancestry_and_file(self):
        directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        file = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)
        def metadata(path):
            return file if path == INSTALLED_CONFIG else directory
        with patch("sentinel.helper.os.geteuid", return_value=0), \
             patch("pathlib.Path.lstat", autospec=True, side_effect=metadata):
            validate_installed_path(INSTALLED_CONFIG)
            for mode in (stat.S_IFLNK | 0o777, stat.S_IFDIR | 0o775):
                directory.st_mode = mode
                with self.assertRaises(ValueError):
                    validate_installed_path(INSTALLED_CONFIG)
            directory.st_mode = stat.S_IFDIR | 0o755
            file.st_mode = stat.S_IFREG | 0o666
            with self.assertRaises(ValueError):
                validate_installed_path(INSTALLED_CONFIG)
            file.st_mode = stat.S_IFREG | 0o644
            file.st_uid = 1000
            with self.assertRaises(ValueError):
                validate_installed_path(INSTALLED_CONFIG)

    def test_recovery_requires_trusted_ancestry(self):
        config = Config("example", recovery=Recovery(
            enabled=True, state_directory="/var/lib/example"))
        directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        with patch("pathlib.Path.lstat", return_value=directory):
            validate_installed_config(config)
            directory.st_uid = 1000
            with self.assertRaises(ValueError):
                validate_installed_config(config)
        for path in ("/", "/var/../tmp/example"):
            with self.assertRaises(ValueError):
                validate_installed_config(Config("example", recovery=Recovery(
                    enabled=True, state_directory=path)))
