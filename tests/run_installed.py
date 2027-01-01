"""Executa a validação do pacote em um perfil descartável do QGIS Desktop."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--qgis", default="qgis", help="Executável do QGIS Desktop")
    parser.add_argument("--upgrade-from", type=Path, help="Pacote oficial do FGI 4.0.2")
    args = parser.parse_args()
    script = Path(__file__).resolve().with_name("installed.py")
    with TemporaryDirectory(prefix="fgi-") as temp:
        root = Path(temp).resolve() / "São João - Inspeção"
        root.mkdir()
        shutil.copyfile(args.package, root / "Instalação FGI.zip")
        if args.upgrade_from:
            previous = root / "FGI 4.0.2.zip"
            shutil.copyfile(args.upgrade_from, previous)
            digest = hashlib.sha256(previous.read_bytes()).hexdigest()
            if digest != "6fda435aeba7d7d20e6d7c844f6f9697b70d61e5e3976a108071fd6338f81d6c":
                raise ValueError("O pacote anterior não corresponde à versão 4.0.2 do portal do QGIS.")
        settings = root / "settings.ini"
        settings.write_text(
            "[fonts]\ndownloadMissingFonts=false\n[core]\nhttpsfeedqgisorg\\disabled=true\n",
            encoding="utf-8",
        )
        child = os.environ.copy()
        child.update(FGI_TEST_ROOT=str(root), HOME=temp, PYTHONDONTWRITEBYTECODE="1")
        if sys.platform.startswith("linux"):
            child.update(
                DBUS_SESSION_BUS_ADDRESS="disabled:",
                XDG_CONFIG_HOME=str(root / "config"),
                XDG_DATA_HOME=str(root / "data"),
                XDG_CACHE_HOME=str(root / "cache"),
            )
        command = [
            args.qgis,
            "--nologo",
            "--noversioncheck",
            "--noplugins",
            "--globalsettingsfile",
            str(settings),
            "--profiles-path",
            str(root),
            "--profile",
            "test",
            "--code",
            str(script),
        ]
        try:
            subprocess.run(command, check=True, env=child, cwd=temp, timeout=90)
        finally:
            log = root / "test.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8"), flush=True)
        if not (root / "verified").is_file():
            raise RuntimeError("O QGIS encerrou sem confirmar a validação do pacote.")
        print(
            "Instalação, reinstalação, permissões, classificação, exportação e reabertura verificadas."
        )


if __name__ == "__main__":
    main()
