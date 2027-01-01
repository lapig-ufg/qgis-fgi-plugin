import configparser
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build(destination):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read([ROOT / "pb_tool.cfg", ROOT / "metadata.txt"], encoding="utf-8")
    name = cfg["plugin"]["name"]
    version = cfg["general"]["version"]
    files = cfg["files"]["python_files"].split() + cfg["files"]["extras"].split()
    files.extend(
        f"docs/assets/screens/{language}/{screen}.webp"
        for language in ("pt", "en", "es", "fr")
        for screen in cfg["guide"]["screens"].split()
    )
    target = Path(destination) / f"{name}-{version}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w") as archive:
        for filename in sorted(files):
            path = ROOT / filename
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError("Caminho de distribuição inválido.")
            entry = ZipInfo(f"{name}/{filename}")
            entry.external_attr = 0o100644 << 16
            content = path.read_bytes()
            if filename == "docs/index.html":
                content = b"".join(line for line in content.splitlines(keepends=True) if b" data-video " not in line)
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    return target


if __name__ == "__main__":
    print(build(ROOT / "dist"))
