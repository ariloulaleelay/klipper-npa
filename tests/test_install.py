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
        with contextlib.redirect_stdout(io.StringIO()) as output:
            install.install(self.klipper, self.config)
        return output.getvalue()

    def previous_version(self):
        self.invoke()
        (self.target / "__init__.py").write_text("# previous NPA\n")
        (self.target / "nonlinear_pa.so").write_bytes(b"old library")
        return {p.name: p.read_bytes() for p in self.target.iterdir()}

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

    def test_update_replaces_whole_plugin_preserving_config_and_backup(self):
        old = self.previous_version()
        cache = self.target / "__pycache__"
        cache.mkdir()
        (cache / "old.pyc").write_bytes(b"old bytecode")
        tuned = (
            self.config.read_bytes()
            .replace(b"smooth_time: 0.040", b"smooth_time: 0.025\r\nq_min: 1.5")
            .replace(b"M400", b"G4 P25\r\n    M400")
        )
        self.config.write_bytes(tuned)
        output = self.invoke()

        self.assertIn("NPA updated", output)
        self.assertEqual(self.config.read_bytes(), tuned)
        self.assertEqual(len(list(self.config.parent.glob("*.bak"))), 1)
        self.assertFalse(cache.exists())
        for name in install.SOURCES:
            self.assertEqual(
                (self.target / name).read_bytes(),
                (install.ROOT / "nonlinear_pa" / name).read_bytes(),
            )
        self.assertNotEqual(
            (self.target / "nonlinear_pa.so").read_bytes(), old["nonlinear_pa.so"]
        )
        backups = self.klipper.parent / "klipper-npa-backups"
        (backup,) = backups.glob("*/nonlinear_pa")
        self.assertIn(str(backup), output)
        for name, content in old.items():
            self.assertEqual((backup / name).read_bytes(), content)

        self.invoke()
        self.assertEqual(list(backups.glob("*/nonlinear_pa")), [backup])
        self.assertEqual(self.config.read_bytes(), tuned)

    def test_migrate_standard_macros_and_keep_save_config(self):
        self.invoke()
        current = self.config.read_bytes()
        self.assertIn(b"SET_NONLINEAR_PA {rawparams}", current)
        self.assertIn(b"SET_NONLINEAR_PA ALPHA=0", current)
        self.assertNotIn(b"ENABLE=", current)
        legacy = current.replace(b"SET_NONLINEAR_PA {", b"SET_NONLINEAR_PA ENABLE=1 {")
        legacy = legacy.replace(b"ALPHA=0", b"ENABLE=0")
        self.config.write_bytes(legacy)
        self.assertNotIn("WARNING", self.invoke())
        self.assertEqual(self.config.read_bytes(), current)
        backups = list(self.config.parent.glob("*.bak"))
        self.assertCountEqual([p.read_bytes() for p in backups], [ORIGINAL, legacy])
        self.invoke()
        self.assertEqual(self.config.read_bytes(), current)
        self.assertEqual(len(list(self.config.parent.glob("*.bak"))), 2)

    def test_migrate_included_macros_and_warn_on_custom_commands(self):
        self.invoke()
        folder = self.config.parent / "macros"
        folder.mkdir()
        standard = folder / "standard.cfg"
        previous = (
            b"[gcode_macro NPA_OFF]\ngcode:\n    M400\n    SET_NONLINEAR_PA ENABLE=0\n"
            b"\n[gcode_macro NPA_TOWER]\ngcode:\n    M400\n"
            b"    SET_NONLINEAR_PA ENABLE=0\n"
            b"    SET_NONLINEAR_PA ENABLE=1 ALPHA={params.ALPHA} Q_MIN=1 SMOOTH_TIME=0.040"
        )
        standard.write_bytes(previous)
        custom = folder / "custom.cfg"
        other = (
            b"[gcode_macro NPA_ON]\ngcode:\n    M400\n"
            b"    SET_NONLINEAR_PA ENABLE=1 {rawparams}\n    G4 P25\n"
            b"[gcode_macro START_PRINT]\ngcode:\n"
            b"    set_nonlinear_pa ALPHA=0.4 enable=1\n"
            b"[gcode_macro IGNORE]\ngcode:\n    M400 ; SET_NONLINEAR_PA ENABLE=0\n"
        )
        custom.write_bytes(other)
        main = (
            b"[nonlinear_pa]\nsmooth_time: 0.035\n[include macros/*.cfg]\n" + ORIGINAL
        )
        self.config.write_bytes(main)
        output = self.invoke()
        self.assertIn("WARNING: [gcode_macro NPA_ON]", output)
        self.assertIn("WARNING: [gcode_macro START_PRINT]", output)
        self.assertEqual(output.count("WARNING:"), 2)
        self.assertIn("ALPHA=0", output)
        self.assertEqual(custom.read_bytes(), other)
        self.assertEqual(self.config.read_bytes(), main)
        self.assertEqual(
            standard.read_bytes(),
            b"[gcode_macro NPA_OFF]\ngcode:\n    M400\n    SET_NONLINEAR_PA ALPHA=0\n"
            b"\n[gcode_macro NPA_TOWER]\ngcode:\n"
            b"    SET_NONLINEAR_PA ALPHA={params.ALPHA} Q_MIN=1 SMOOTH_TIME=0.040",
        )
        (backup,) = folder.glob("*.bak")
        self.assertEqual(backup.read_bytes(), previous)

    def test_failed_second_file_migration_restores_first_and_plugin(self):
        old = self.previous_version()
        other = self.config.parent / "off.cfg"
        original = b"[include off.cfg]\n" + ORIGINAL
        legacy = (
            b"[gcode_macro NPA_OFF]\ngcode:\n    M400\n    SET_NONLINEAR_PA ENABLE=0\n"
        )
        self.config.write_bytes(original)
        other.write_bytes(legacy)
        write = install.write_config

        def fail_second(path, before, after, **kwargs):
            if path == self.config.resolve():
                self.assertIn(b"ALPHA=0", other.read_bytes())
                raise PermissionError("config locked")
            write(path, before, after, **kwargs)

        with patch("install.write_config", side_effect=fail_second):
            with self.assertRaisesRegex(PermissionError, "config locked"):
                self.invoke()
        self.assertEqual(other.read_bytes(), legacy)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()}, old)

    def test_same_sources_still_install_rebuilt_library(self):
        self.invoke()
        lib = self.target / "nonlinear_pa.so"
        lib.write_bytes(b"stale library")
        self.invoke()
        self.assertGreater(lib.stat().st_size, len(b"stale library"))
        self.assertFalse((self.klipper.parent / "klipper-npa-backups").exists())

    def test_failed_upgrade_build_leaves_previous_files_and_settings(self):
        old = self.previous_version()
        config = self.config.read_bytes()
        (self.klippy / "chelper/trapq.h").write_text("different layout")
        with self.assertRaisesRegex(ValueError, "ABI"):
            self.invoke()
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()}, old)
        self.assertEqual(self.config.read_bytes(), config)
        self.assertFalse((self.klipper.parent / "klipper-npa-backups").exists())

    def test_failed_update_config_write_restores_previous_installation(self):
        old = self.previous_version()
        self.config.write_bytes(ORIGINAL)
        with patch("install.write_config", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.invoke()
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()}, old)
        self.assertEqual(self.config.read_bytes(), ORIGINAL)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_failed_directory_swap_restores_previous_installation(self):
        old = self.previous_version()
        original_rename = Path.rename

        def fail_activation(path, dest):
            if dest == self.target and path.name == self.target.name:
                raise PermissionError("cannot activate new plugin")
            return original_rename(path, dest)

        with patch.object(Path, "rename", fail_activation):
            with self.assertRaisesRegex(PermissionError, "cannot activate"):
                self.invoke()
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()}, old)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_upgrade_refuses_extra_files_and_symlinks(self):
        self.invoke()
        extra = self.target / "local.py"
        extra.write_text("# local changes")
        with self.assertRaisesRegex(ValueError, "local.py"):
            self.invoke()
        self.assertEqual(extra.read_text(), "# local changes")
        extra.unlink()
        real = self.target.with_name("elsewhere")
        self.target.rename(real)
        self.target.symlink_to(real)
        with self.assertRaisesRegex(ValueError, "link"):
            self.invoke()
        self.assertTrue(self.target.is_symlink())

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

    def test_incomplete_installation_is_preserved(self):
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
