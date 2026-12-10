"""Assemble the pinned Kodi 21 Estuary distribution, including its native textures."""
import hashlib
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import urllib.request

DEB = "kodi-data_21.2+dfsg-4_all.deb"
DEB_SHA256 = "8ec635addba84a9d0dca2266b14448e883167fad16374cff9c24e56961c7a320"
DEB_URLS = (
    "https://deb.debian.org/debian/pool/main/k/kodi/" + DEB,
    "https://snapshot.debian.org/file/185d626dd275f0541e14ad030aad6636478368f1",
)
FONTS_URL = ("https://raw.githubusercontent.com/xbmc/xbmc/"
             "d1a1d48c3cb3722d39264ffdd8132f755ffecd27/addons/skin.estuary/fonts/")
FONTS = {
    "NotoMono-Regular.ttf": "41fd7ccc82375e2a1e47f0cc2c941c14d7c99ba2f57cf69c9f738d07fb257686",
    "NotoSans-Regular.ttf": "013ca90fb8838b03c57726245c038300051ff7c5014c4f72ed8facd28ff225aa",
    "Roboto-Thin.ttf": "283753c05e3c3eca4f399bb690507f2a08bd3e9200a2e96ad47ff0974864cd09",
}


def cached(name, digest, urls):
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    cache = Path(os.environ.get("TACTO_SKIN_CACHE", root / "tacto" / "estuary-4.0.0"))
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / name
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Incorrect checksum in {path}. Remove that cached file and rerun.")
        return path
    for url in urls:
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as file:
            temp = Path(file.name)
        try:
            with urllib.request.urlopen(url, timeout=90) as source, temp.open("wb") as out:
                shutil.copyfileobj(source, out)
            if hashlib.sha256(temp.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Incorrect SHA-256 from {url}")
            temp.replace(path)
            return path
        except OSError as error:
            last_error = error
        finally:
            temp.unlink(missing_ok=True)
    raise OSError(f"Unable to obtain {name}: {last_error}")


def unpack_skin(deb, destination):
    # Debian binary packages are Unix ar archives. Read the data member using
    # Python so builders need neither dpkg nor an installed Kodi.
    prefix = "./usr/share/kodi/addons/skin.estuary/"
    with deb.open("rb") as package:
        if package.read(8) != b"!<arch>\n":
            raise ValueError("Invalid Debian ar package")
        while header := package.read(60):
            size = int(header[48:58])
            if header[:16].rstrip(b" /") != b"data.tar.xz":
                package.seek(size + size % 2, 1)
                continue
            with tarfile.open(fileobj=package, mode="r|xz") as tree:
                for member in tree:
                    if not member.isfile() or not member.name.startswith(prefix):
                        continue
                    relative = Path(member.name[len(prefix):])
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError(f"Invalid Estuary path: {member.name}")
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with tree.extractfile(member) as source, target.open("wb") as out:
                        shutil.copyfileobj(source, out)
            return
    raise ValueError("Missing Debian package data")


def assemble_skin(overlay, destination):
    unpack_skin(cached(DEB, DEB_SHA256, DEB_URLS), destination)
    # Debian symlinks its three active fonts to distro packages. Ship matching
    # upstream font files so the installable also works on Android and Windows.
    for name, digest in FONTS.items():
        path = cached(name, digest, [FONTS_URL + name])
        shutil.copyfile(path, destination / "fonts" / name)
    shutil.copytree(overlay, destination, dirs_exist_ok=True, symlinks=True)
    if __package__:
        from .native_skin import customize_skin
    else:
        from native_skin import customize_skin
    customize_skin(destination)
