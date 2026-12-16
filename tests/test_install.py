# SPDX-License-Identifier: MIT
"""Install only into a disposable Klipper tree, without restarting services."""

import contextlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import install

KLIPPER = Path(os.environ.get("KLIPPER_DIR", Path.home() / "klipper"))
ORIGINAL = b"[printer]\r\nkinematics: corexy\r\n\r\n#*# <---------------------- SAVE_CONFIG ---------------------->\r\n#*# [probe]\r\n#*# z_offset = 0.1\r\n"


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.klipper = home / "klipper"
        self.klippy = self.klipper / "klippy"
        self.target = self.klippy / "extras/nonlinear_pa"
        self.target.parent.mkdir(parents=True)
        helper = self.klippy / "chelper"
        helper.mkdir()
        shutil.copyfile(KLIPPER / "klippy/configfile.py", self.klippy / "configfile.py")
        for header in (KLIPPER / "klippy/chelper").glob("*.h"):
            shutil.copyfile(header, helper / header.name)
        self.config = home / "printer_data/config/printer.cfg"
        self.config.parent.mkdir(parents=True)
        self.config.write_bytes(ORIGINAL)

    def invoke(self):
        with contextlib.redirect_stdout(io.StringIO()):
            install.install(self.klipper, self.config)

    def test_build_config_backup_and_repeat(self):
        self.invoke()
        self.assertTrue((self.target / "nonlinear_pa.so").is_file())
        self.assertEqual(
            (self.target / "LICENSE").read_bytes(),
            (install.ROOT / "LICENSE").read_bytes(),
        )
        updated = self.config.read_bytes()
        self.assertTrue(updated.endswith(ORIGINAL))
        for section in (
            b"[nonlinear_pa]",
            b"[gcode_macro NPA_ON]",
            b"[gcode_macro NPA_OFF]",
        ):
            self.assertEqual(updated.count(section), 1)
        self.invoke()
        self.assertEqual(self.config.read_bytes(), updated)
        backups = list(self.config.parent.glob("*.bak"))
        self.assertEqual([p.read_bytes() for p in backups], [ORIGINAL])

    def test_existing_settings_in_wildcard_include_and_symlink(self):
        real = self.config.with_name("config.txt")
        self.config.rename(real)
        self.config.symlink_to(real)
        extra = self.config.parent / "extra"
        extra.mkdir()
        settings = b"[nonlinear_pa]\nsmooth_time: 0.025\nq_min: 1.5\n"
        (extra / "custom.cfg").write_bytes(settings)
        self.config.write_bytes(b"[include extra/*.cfg]\n" + ORIGINAL)
        self.invoke()
        self.assertTrue(self.config.is_symlink())
        self.assertNotIn(b"[nonlinear_pa]", real.read_bytes())
        self.assertIn(b"[gcode_macro NPA_ON]", real.read_bytes())
        self.assertEqual((extra / "custom.cfg").read_bytes(), settings)

    def test_conflicting_macro_keeps_config_and_plugin_untouched(self):
        original = b"[gcode_macro NPA_ON]\ngcode:\n    M400\n" + ORIGINAL
        self.config.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "NPA_ON"):
            self.invoke()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.target.exists())

    def test_different_installation_is_preserved(self):
        self.target.mkdir()
        other = self.target / "__init__.py"
        other.write_text("# existing plugin")
        with self.assertRaisesRegex(ValueError, "incomplete plugin"):
            self.invoke()
        self.assertEqual(other.read_text(), "# existing plugin")
        self.assertEqual(self.config.read_bytes(), ORIGINAL)

    def test_bad_abi_leaves_no_changes(self):
        (self.klippy / "chelper/trapq.h").write_text("different layout")
        with self.assertRaisesRegex(ValueError, "ABI"):
            self.invoke()
        self.assertFalse(self.target.exists())
        self.assertEqual(self.config.read_bytes(), ORIGINAL)
        self.assertEqual(list(self.config.parent.glob("*.bak")), [])

    def test_failed_config_write_rolls_back_install(self):
        with patch("install.write_config", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.invoke()
        self.assertFalse(self.target.exists())
        self.assertEqual(self.config.read_bytes(), ORIGINAL)
