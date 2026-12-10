#!/usr/bin/env python3
"""Build version-matched, reproducible Kodi install ZIPs from the two add-ons."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import tempfile
from xml.etree import ElementTree
from zipfile import ZipFile, ZipInfo

if __package__:
    from .estuary import assemble_skin
else:
    from estuary import assemble_skin

PROJECT = Path(__file__).resolve().parents[1]
ADDONS = ("script.tacto", "skin.tacto")
FILE_TYPES = {
    ".py", ".xml", ".po", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".xbt",
    ".ttf", ".otf", ".txt", ".md", ".wav", ".xsp",
}
IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".git", ".mypy_cache"}


class PackageError(ValueError):
    pass


def validate_reference(name, files, description):
    path = PurePosixPath(name)
    if not name or name != str(path) or path.is_absolute() or ".." in path.parts or "\\" in name:
        raise PackageError(f"Invalid {description} path: {name!r}")
    if name not in files:
        raise PackageError(f"Missing {description}: {name}")


def read_addon(directory):
    addon_id = directory.name
    files = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if any(part.startswith(".") or part in IGNORED_DIRS for part in relative.parts):
            continue
        if path.is_symlink():
            raise PackageError(f"Symlink in add-on: {relative}")
        if path.is_dir() or path.suffix in {".pyc", ".pyo"}:
            continue
        if path.suffix.lower() not in FILE_TYPES and path.name not in {"LICENSE", "COPYING", "NOTICE"}:
            raise PackageError(f"Unexpected add-on file: {relative}")
        data = path.read_bytes()
        if path.suffix.lower() == ".xml":
            try:
                ElementTree.fromstring(data)
            except ElementTree.ParseError as exc:
                raise PackageError(f"Malformed XML in {path}: {exc}") from exc
        if path.suffix == ".py":
            try:
                compile(data, str(path), "exec")
            except SyntaxError as exc:
                raise PackageError(f"Invalid Python in {path}: {exc}") from exc
        files[relative.as_posix()] = data

    validate_reference("addon.xml", files, "manifest")
    if len({name.casefold() for name in files}) != len(files):
        raise PackageError(f"Filenames collide on a case-insensitive filesystem in {addon_id}")
    manifest = ElementTree.fromstring(files["addon.xml"])
    if manifest.tag != "addon" or manifest.get("id") != addon_id:
        raise PackageError(f"Manifest id does not match directory {addon_id}")
    version = manifest.get("version", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise PackageError(f"Expected a numeric MAJOR.MINOR.PATCH add-on version in {addon_id}")
    if addon_id == "script.tacto":
        script = manifest.find("extension[@point='xbmc.python.script']")
        if script is None:
            raise PackageError("Missing xbmc.python.script extension")
    else:
        resolutions = manifest.findall("extension[@point='xbmc.gui.skin']/res")
        if not resolutions:
            raise PackageError("Missing skin resolution")
        for resolution in resolutions:
            folder = resolution.get("folder", "")
            for window in ("Home.xml", "Font.xml"):
                validate_reference(f"{folder}/{window}", files, "skin window")
        dependency = manifest.find("requires/import[@addon='script.tacto']")
        if dependency is None or dependency.get("version") != version or dependency.get("optional") == "true":
            raise PackageError("Skin must require script.tacto at the matching version")
    for extension in manifest.findall("extension"):
        if extension.get("point") in {"xbmc.python.script", "xbmc.service", "xbmc.python.pluginsource"}:
            validate_reference(extension.get("library", ""), files, "entry point")
        for asset in extension.findall("assets/*"):
            validate_reference((asset.text or "").strip(), files, "metadata asset")
    return version, files


def texture_names(bundle):
    # Kodi's XBTF2 index holds a 256-byte name, flags, frame count and a
    # 40-byte header per frame. Pixel data begins after the complete index.
    if not bundle:
        return set()
    if not bundle.startswith(b"XBTF2"):
        raise PackageError("Unsupported texture bundle")
    count, = struct.unpack_from("<I", bundle, 5)
    offset, names = 9, set()
    for _ in range(count):
        names.add(bundle[offset:offset + 256].split(b"\0", 1)[0].decode().casefold())
        frames, = struct.unpack_from("<I", bundle, offset + 260)
        offset += 264 + 40 * frames
    return names


def validate_layout_resources(addons):
    skin_files = addons["skin.tacto"][1]
    packed_textures = texture_names(skin_files.get("media/Textures.xbt"))
    fonts = set()
    for name, data in skin_files.items():
        if PurePosixPath(name).name == "Font.xml":
            fonts.update(item.text for item in ElementTree.fromstring(data).findall("fontset/font/name"))
    for addon, (_, files) in addons.items():
        for name, data in files.items():
            if not name.endswith(".xml"):
                continue
            for element in ElementTree.fromstring(data).iter():
                value = (element.text or "").strip()
                if not value or "$" in value:
                    continue
                if element.tag == "font" and value not in fonts:
                    raise PackageError(f"{addon}/{name} uses unknown font {value}")
                if not element.tag.startswith("texture"):
                    continue
                if value.startswith("special://xbmc/"):
                    continue  # Platform-provided vendor logos and system resources.
                if value.startswith("special://skin/"):
                    validate_reference(value[len("special://skin/"):], skin_files, "skin texture")
                elif value.endswith((".png", ".jpg", ".webp")):
                    skin_asset = f"media/{value}"
                    script_asset = f"resources/skins/Default/media/{value}"
                    if (skin_asset not in skin_files and script_asset not in files
                            and value.casefold() not in packed_textures):
                        raise PackageError(f"{addon}/{name} uses missing texture {value}")


def build(project, output, expected_version=None):
    # Read and validate both inputs before changing an existing candidate.
    addons = {"script.tacto": read_addon(project / "addons" / "script.tacto")}
    with tempfile.TemporaryDirectory() as stage:
        skin = Path(stage) / "skin.tacto"
        assemble_skin(project / "addons" / "skin.tacto", skin)
        addons["skin.tacto"] = read_addon(skin)
    validate_layout_resources(addons)
    project_license = project / "LICENSE"
    if project_license.is_file():
        for _, files in addons.values():
            files.setdefault("LICENSE", project_license.read_bytes())
    version = addons[ADDONS[0]][0]
    if any(item[0] != version for item in addons.values()):
        raise PackageError("The skin and script must have the same version")
    if expected_version is not None and expected_version != version:
        raise PackageError(f"Expected {expected_version}, manifests specify {version}")
    output.mkdir(exist_ok=True, parents=True)
    filenames = {f"{addon}-{version}.zip" for addon in addons} | {"SHA256SUMS"}
    unexpected = {path.name for path in output.iterdir()} - filenames
    if unexpected:
        raise PackageError(f"Use a clean output directory. Unexpected files in {output}: {sorted(unexpected)}")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmpdir:
        staging = Path(tmpdir)
        checksums = []
        for addon, (_, contents) in addons.items():
            archive = staging / f"{addon}-{version}.zip"
            with ZipFile(archive, "w") as zf:
                for name, data in sorted(contents.items()):
                    # Stored entries and fixed POSIX metadata are independent of clock and zlib.
                    entry = ZipInfo(f"{addon}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFREG | 0o644) << 16
                    zf.writestr(entry, data)
            with ZipFile(archive) as zf:
                if zf.testzip() or set(zf.namelist()) != {f"{addon}/{name}" for name in contents}:
                    raise PackageError(f"ZIP validation failed for {archive.name}")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksums.append(f"{digest}  {archive.name}\n")
        (staging / "SHA256SUMS").write_bytes("".join(checksums).encode("ascii"))
        for name in [*(f"{addon}-{version}.zip" for addon in addons), "SHA256SUMS"]:
            (staging / name).replace(output / name)
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=PROJECT / "dist")
    parser.add_argument("--expect-version", help="fail if the release tag disagrees with the manifests")
    args = parser.parse_args()
    try:
        version = build(PROJECT, args.output, args.expect_version)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Built Tacto {version} in {args.output.resolve()}")


if __name__ == "__main__":
    main()
