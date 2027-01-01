import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "FGI-guia-videos-pt-en-es-fr.zip"
URL = f"https://github.com/lapig-ufg/qgis-fgi-plugin/releases/download/guia-5.0.0/{ARCHIVE}"
SHA256 = "4a9825dfe4a1be6995ae4a6cf506b0a938afb5d0b3f82ccc31079f60ef8d7e26"
ARCHIVE_SIZE = 675_609_518


def prepare(root):
    guide = root / "docs"
    if (guide / "index.html").is_file():
        return
    if guide.exists():
        raise FileExistsError("A pasta docs já existe sem index.html. O conteúdo local foi preservado.")

    dist = root / "dist"
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as folder:
        work = Path(folder)
        archive = dist / ARCHIVE
        if not archive.is_file():
            archive = work / ARCHIVE
            print("Baixando o guia do FGI 5.0.0 com os vídeos para os testes (644 MiB).", flush=True)
            with urlopen(URL, timeout=60) as response, archive.open("xb") as output:
                while chunk := response.read(1024 * 1024):
                    if output.tell() + len(chunk) > ARCHIVE_SIZE:
                        raise ValueError("O arquivo recebido excede o tamanho publicado para o guia.")
                    output.write(chunk)

        digest = hashlib.sha256()
        with archive.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
            if digest.hexdigest() != SHA256:
                raise ValueError("O SHA-256 do guia difere do publicado para o FGI 5.0.0.")
            with ZipFile(source) as package:
                package.extractall(work / "docs")
        (work / "docs").rename(guide)


if __name__ == "__main__":
    prepare(ROOT)
