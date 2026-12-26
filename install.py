# SPDX-License-Identifier: MIT
"""Install or update NPA on the Klipper host."""

import argparse
import configparser
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
from textwrap import indent
from time import strftime

from nonlinear_pa import build

ROOT = Path(__file__).resolve().parent
SOURCES = ("__init__.py", "build.py", "calibration.py", "nonlinear_pa.c")


def updated_config(klippy, config, original, *, upgrading):
    # Let Klipper resolve includes, but only add sections to printer.cfg.
    reader = runpy.run_path(str(klippy / "configfile.py"))["ConfigFileReader"]()
    parsed = reader.build_fileconfig_with_includes(original.decode(), str(config))
    sections = {s.lower(): s for s in parsed.sections()}
    additions = []
    if "nonlinear_pa" not in sections:
        additions.append("[nonlinear_pa]\nsmooth_time: 0.040")
    elif not parsed.has_option(sections["nonlinear_pa"], "smooth_time"):
        raise ValueError("Existing [nonlinear_pa] needs smooth_time in seconds")

    macros = ROOT / "examples/npa_macros.cfg"
    expected = reader.build_fileconfig(macros.read_text(), str(macros))
    for section in expected.sections():
        installed = sections.get(section.lower())
        command = expected.get(section, "gcode").strip()
        if installed is not None:
            current = parsed.get(installed, "gcode", fallback="").strip()
            if current == command:
                continue
            if not upgrading or "nonlinear_pa" not in sections:
                raise ValueError(
                    f"Existing [{installed}] differs. Keeping it unchanged."
                )
            print(f"Keeping existing [{installed}] in the printer configuration.")
            continue
        description = expected.get(section, "description")
        body = indent(command, "    ")
        additions.append(f"[{section}]\ndescription: {description}\ngcode:\n{body}")

    if not additions:
        return original
    # Keep all original bytes, including Klipper's SAVE_CONFIG footer.
    prefix = "\n\n".join(additions) + "\n\n"
    if b"\r\n" in original:
        prefix = prefix.replace("\n", "\r\n")
    updated = prefix.encode() + original
    reader.build_fileconfig_with_includes(updated.decode(), str(config))
    return updated


def existing_installation(target, files):
    module = target.with_suffix(".py")
    if target.is_symlink() or module.is_symlink() or module.exists():
        raise ValueError(
            "Existing nonlinear_pa link or module. Use manual installation."
        )
    if not target.exists():
        return False
    expected = set(files) | {build.LIB.name}
    # Versions before NPA_CALIBRATE shipped without calibration.py.
    present = {p.name for p in target.iterdir()} if target.is_dir() else set()
    required = expected - {"calibration.py"}
    if not required <= present or any(
        (target / name).is_symlink() or not (target / name).is_file()
        for name in expected & present
    ):
        raise ValueError(
            f"Different or incomplete plugin in {target}. Check it before updating."
        )
    cache = target / "__pycache__"
    if cache.is_dir() and not cache.is_symlink():
        expected.add(cache.name)
    unexpected = present - expected
    if unexpected:
        raise ValueError(
            f"Unexpected files in {target}: {', '.join(sorted(unexpected))}"
        )
    return True


def backup_if_changed(target, stage, files, backups):
    # Compiler output alone can vary between identical builds.
    if all(
        (target / name).is_file()
        and (target / name).read_bytes() == (stage / name).read_bytes()
        for name in files
    ):
        return
    backups.mkdir(mode=0o700, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=backups, prefix=strftime("%Y%m%d-%H%M%S-")))
    backup = folder / target.name
    shutil.copytree(target, backup, symlinks=True)
    print(f"Plugin backup: {backup}")


def install(klipper, config):
    klipper = klipper.expanduser().absolute()
    klippy = klipper / "klippy"
    target = klippy / "extras/nonlinear_pa"
    config = config.expanduser().absolute()
    if not target.parent.is_dir():
        raise ValueError(f"Missing Klipper directory: {target.parent}")
    files = {name: ROOT / "nonlinear_pa" / name for name in SOURCES}
    files["LICENSE"] = ROOT / "LICENSE"
    upgrading = existing_installation(target, files)
    original = config.read_bytes()
    updated = updated_config(klippy, config, original, upgrading=upgrading)

    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / target.name
        stage.mkdir()
        for name, src in files.items():
            shutil.copyfile(src, stage / name)
        build.build(klippy / "chelper", stage / build.LIB.name)

        if upgrading:
            backup_if_changed(
                target, stage, files, klipper.parent / "klipper-npa-backups"
            )

        # Both renames stay on the extras filesystem. Keep the previous
        # directory available for rollback until the config write succeeds.
        previous = Path(tmp) / "previous"
        try:
            if upgrading:
                target.rename(previous)
            stage.rename(target)
            if updated != original:
                write_config(config, original, updated)
        except BaseException:
            if not stage.exists():
                target.rename(stage)
            if previous.exists():
                previous.rename(target)
            raise
    action = "updated" if upgrading else "installed"
    print(f"NPA {action} in {target}. After restarting Klipper, run SET_NONLINEAR_PA.")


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
        ) as saved:
            saved.write(original)
        print(f"Config backup: {saved.name}")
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
