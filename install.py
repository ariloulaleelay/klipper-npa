# SPDX-License-Identifier: MIT
"""Install or update NPA on the Klipper host."""

import argparse
import configparser
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
from textwrap import indent
from time import strftime

from nonlinear_pa import build

ROOT = Path(__file__).resolve().parent
SOURCES = ("__init__.py", "build.py", "nonlinear_pa.c")


# Only the command bodies shipped by the previous installer are replaceable.
OLD_MACROS = {
    "gcode_macro npa_on": "M400\nSET_NONLINEAR_PA ENABLE=1 {rawparams}",
    "gcode_macro npa_off": "M400\nSET_NONLINEAR_PA ENABLE=0",
    "gcode_macro npa_tower": (
        "M400\nSET_NONLINEAR_PA ENABLE=0\n"
        "SET_NONLINEAR_PA ENABLE=1 ALPHA={params.ALPHA} Q_MIN=1 SMOOTH_TIME=0.040"
    ),
}
OLD_COMMAND = re.compile(r"(?im)^[ \t]*SET_NONLINEAR_PA[ \t]+[^;#\n]*\bENABLE\s*=")


def migrate_macros(data, replacements):
    # Preserve the surrounding text, including comments and SAVE_CONFIG.
    lines = data.decode().splitlines(keepends=True)
    section = None
    for i, line in enumerate(lines):
        header = configparser.RawConfigParser.SECTCRE.match(line)
        if header:
            section = header["header"].lower()
        if section not in replacements or line.strip().lower() not in (
            "gcode:",
            "gcode=",
        ):
            continue
        old = OLD_MACROS[section].splitlines()
        body = lines[i + 1 : i + 1 + len(old)]
        if [row.strip() for row in body] != old:
            continue
        newline = "\r\n" if line.endswith("\r\n") else "\n"
        prefix = body[0][: len(body[0]) - len(body[0].lstrip())]
        ending = body[-1][len(body[-1].rstrip("\r\n")) :]
        new = indent(replacements[section], prefix).replace("\n", newline)
        lines[i + 1 : i + 1 + len(old)] = [new + ending]
    return "".join(lines).encode()


def config_updates(klippy, config, *, upgrading=False):
    # Use Klipper's own include resolution for both the original and the
    # proposed configuration. Keep each file's original bytes for rollback.
    reader = runpy.run_path(str(klippy / "configfile.py"))["ConfigFileReader"]()
    originals, updates = {}, {}

    def read_config(filename):
        path = Path(filename).resolve(strict=True)
        if path not in originals:
            originals[path] = path.read_bytes()
        return updates.get(path, originals[path]).decode().replace("\r\n", "\n")

    reader.read_config_file = read_config
    parsed = reader.build_fileconfig_with_includes(read_config(config), str(config))
    sections = {s.lower(): s for s in parsed.sections()}
    additions = []
    if "nonlinear_pa" not in sections:
        additions.append("[nonlinear_pa]\nsmooth_time: 0.040")
    elif not parsed.has_option(sections["nonlinear_pa"], "smooth_time"):
        raise ValueError("Existing [nonlinear_pa] needs smooth_time in seconds")

    replacements = {}
    for filename in ("npa_macros.cfg", "npa_tower.cfg"):
        macros = (ROOT / "examples" / filename).read_text()
        expected = reader.build_fileconfig(macros, filename)
        for section in expected.sections():
            key = section.lower()
            installed = sections.get(key)
            command = expected.get(section, "gcode").strip()
            if installed is None:
                if filename == "npa_tower.cfg":
                    continue
                description = expected.get(section, "description")
                body = indent(command, "    ")
                additions.append(
                    f"[{section}]\ndescription: {description}\ngcode:\n{body}"
                )
                continue
            current = parsed.get(installed, "gcode", fallback="").strip()
            if current == OLD_MACROS.get(key):
                replacements[key] = command
            elif current != command and filename != "npa_tower.cfg":
                if not (
                    upgrading and "nonlinear_pa" in sections
                ) and not OLD_COMMAND.search(current):
                    raise ValueError(
                        f"Existing [{installed}] differs. Keeping it unchanged."
                    )
                print(f"Keeping existing [{installed}] in the printer configuration.")

    if replacements:
        for path, data in originals.items():
            updated = migrate_macros(data, replacements)
            if updated != data:
                updates[path] = updated

    if additions:
        path = config.resolve(strict=True)
        prefix = "\n\n".join(additions) + "\n\n"
        if b"\r\n" in originals[path]:
            prefix = prefix.replace("\n", "\r\n")
        updates[path] = prefix.encode() + updates.get(path, originals[path])

    final = reader.build_fileconfig_with_includes(read_config(config), str(config))
    for section in final.sections():
        gcode = final.get(section, "gcode", fallback="")
        if OLD_COMMAND.search(gcode):
            print(
                f"WARNING: [{section}] still uses SET_NONLINEAR_PA with ENABLE. "
                "Remove ENABLE=1 or replace ENABLE=0 with ALPHA=0 before using it."
            )
    return [(path, originals[path], data) for path, data in updates.items()]


def existing_installation(target, files):
    module = target.with_suffix(".py")
    if target.is_symlink() or module.is_symlink() or module.exists():
        raise ValueError(
            "Existing nonlinear_pa link or module. Use manual installation."
        )
    if not target.exists():
        return False
    expected = set(files) | {build.LIB.name}
    if not target.is_dir() or any(
        (target / name).is_symlink() or not (target / name).is_file()
        for name in expected
    ):
        raise ValueError(
            f"Different or incomplete plugin in {target}. Check it before updating."
        )
    cache = target / "__pycache__"
    if cache.is_dir() and not cache.is_symlink():
        expected.add(cache.name)
    unexpected = {p.name for p in target.iterdir()} - expected
    if unexpected:
        raise ValueError(
            f"Unexpected files in {target}: {', '.join(sorted(unexpected))}"
        )
    return True


def backup_if_changed(target, stage, files, backups):
    # Compiler output alone can vary between identical builds.
    if all(
        (target / name).read_bytes() == (stage / name).read_bytes() for name in files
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
    updates = config_updates(klippy, config, upgrading=upgrading)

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
        written = []
        try:
            if upgrading:
                target.rename(previous)
            stage.rename(target)
            for path, original, updated in updates:
                write_config(path, original, updated)
                written.append((path, original, updated))
        except BaseException:
            if not stage.exists():
                target.rename(stage)
            if previous.exists():
                previous.rename(target)
            for path, original, updated in reversed(written):
                write_config(path, updated, original, backup=False)
            raise
    action = "updated" if upgrading else "installed"
    print(f"NPA {action} in {target}. After restarting Klipper, run SET_NONLINEAR_PA.")


def write_config(config, original, updated, *, backup=True):
    # Follow a printer.cfg symlink without replacing the link itself.
    path = config.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / path.name
        new.write_bytes(updated)
        shutil.copymode(path, new)
        if path.read_bytes() != original:
            raise ValueError(f"{path} changed during installation. Please retry.")
        if backup:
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
