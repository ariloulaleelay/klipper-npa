# SPDX-License-Identifier: MIT
"""Install NPA and its print macros on the Klipper host between print jobs."""

import argparse
import configparser
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
from textwrap import indent

from nonlinear_pa import build

ROOT = Path(__file__).resolve().parent
SOURCES = ("__init__.py", "build.py", "nonlinear_pa.c")


def updated_config(klippy, config, original):
    # Ask the host's Klipper to resolve nested includes and wildcards.
    reader = runpy.run_path(str(klippy / "configfile.py"))["ConfigFileReader"]()
    parsed = reader.build_fileconfig_with_includes(original.decode(), str(config))
    sections = {s.lower(): s for s in parsed.sections()}
    additions = []
    if "nonlinear_pa" not in sections:
        additions.append("[nonlinear_pa]\nsmooth_time: 0.040")
    elif not parsed.has_option(sections["nonlinear_pa"], "smooth_time"):
        raise ValueError("Existing [nonlinear_pa] needs smooth_time in seconds")

    macros = (ROOT / "examples/npa_macros.cfg").read_text()
    expected = reader.build_fileconfig(macros, "npa_macros.cfg")
    for section in expected.sections():
        installed = sections.get(section.lower())
        command = expected.get(section, "gcode")
        if installed is not None:
            if parsed.get(installed, "gcode", fallback=None) != command:
                raise ValueError(
                    f"Existing [{installed}] differs. Keeping it unchanged."
                )
        else:
            description = expected.get(section, "description")
            body = indent(command.strip(), "    ")
            additions.append(f"[{section}]\ndescription: {description}\ngcode:\n{body}")

    if not additions:
        return original
    # Klipper owns the SAVE_CONFIG footer. Preserve all original bytes.
    prefix = "\n\n".join(additions) + "\n\n"
    if b"\r\n" in original:
        prefix = prefix.replace("\n", "\r\n")
    result = prefix.encode() + original
    reader.build_fileconfig_with_includes(result.decode(), str(config))
    return result


def install(klipper, config):
    klippy = klipper.expanduser() / "klippy"
    target = klippy / "extras/nonlinear_pa"
    config = config.expanduser().absolute()
    if not (klippy / "extras").is_dir():
        raise ValueError(f"Missing Klipper directory: {klippy}/extras")
    original = config.read_bytes()
    updated = updated_config(klippy, config, original)
    files = {name: ROOT / "nonlinear_pa" / name for name in SOURCES}
    files["LICENSE"] = ROOT / "LICENSE"
    if target.is_symlink() or (target.parent / "nonlinear_pa.py").exists():
        raise ValueError(
            "Existing nonlinear_pa link or module. Use manual installation."
        )
    exists = target.exists()
    if exists and not (
        (target / build.LIB.name).is_file()
        and all(
            (target / name).is_file()
            and (target / name).read_bytes() == src.read_bytes()
            for name, src in files.items()
        )
    ):
        raise ValueError(
            f"Different or incomplete plugin in {target}. Back it up before updating."
        )

    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / target.name
        stage.mkdir()
        for name, src in files.items():
            shutil.copyfile(src, stage / name)
        build.build(klippy / "chelper", stage / build.LIB.name)
        if not exists:
            stage.rename(target)
        if original != updated:
            try:
                write_config(config, original, updated)
            except Exception:
                if not exists:
                    target.rename(stage)
                raise
    print(f"NPA installed in {target}. After restarting Klipper, run SET_NONLINEAR_PA.")


def write_config(config, original, updated):
    # Follow a printer.cfg symlink without replacing the link itself.
    path = config.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / path.name
        new.write_bytes(updated)
        shutil.copymode(path, new)
        if path.read_bytes() != original:
            raise ValueError(f"{path} changed during installation. Please retry.")
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.name + ".npa-", suffix=".bak", delete=False
        ) as backup:
            backup.write(original)
        print(f"Config backup: {backup.name}")
        os.replace(new, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--klipper", type=Path, default=Path.home() / "klipper")
    parser.add_argument(
        "--config", type=Path, default=Path.home() / "printer_data/config/printer.cfg"
    )
    args = parser.parse_args()
    try:
        install(args.klipper, args.config)
    except (
        OSError,
        ValueError,
        configparser.Error,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(1, f"NPA installation failed: {exc}\n")
