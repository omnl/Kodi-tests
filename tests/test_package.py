import hashlib
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from tools.package import PackageError, build


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Exercise package validation with a tiny synthetic skin. Live Kodi
        # and the native-skin tests use the full pinned Estuary assembly.
        assembly = patch("tools.package.assemble_skin",
                         side_effect=lambda src, dst: shutil.copytree(src, dst, symlinks=True))
        assembly.start()
        self.addCleanup(assembly.stop)
        self.project = Path(self.temp.name)
        self.script = self.project / "addons" / "script.tacto"
        self.skin = self.project / "addons" / "skin.tacto"
        self.out = self.project / "dist"
        self.script.mkdir(parents=True)
        (self.skin / "xml").mkdir(parents=True)
        self.set_manifests()
        (self.script / "main.py").write_text("pass\n")
        for name in ("Home.xml", "Font.xml"):
            (self.skin / "xml" / name).write_text("<test/>")

    def set_manifests(self, script_version="0.1.0", skin_version="0.1.0", dependency="0.1.0"):
        (self.script / "addon.xml").write_text(
            f'<addon id="script.tacto" version="{script_version}">'
            '<extension point="xbmc.python.script" library="main.py"/></addon>'
        )
        (self.skin / "addon.xml").write_text(
            f'<addon id="skin.tacto" version="{skin_version}">'
            f'<requires><import addon="script.tacto" version="{dependency}"/></requires>'
            '<extension point="xbmc.gui.skin"><res folder="xml"/></extension></addon>'
        )

    def test_builds_reproducible_installables_and_verifiable_checksums(self):
        (self.script / "__pycache__").mkdir()
        (self.script / "__pycache__" / "noise.pyc").write_bytes(b"local cache")
        (self.script / ".DS_Store").write_text("noise")
        (self.project / "LICENSE").write_text("Example license")
        build(self.project, self.out, "0.1.0")
        second = self.project / "repeat"
        build(self.project, second)
        files = sorted(path.name for path in self.out.iterdir())
        self.assertEqual(["SHA256SUMS", "script.tacto-0.1.0.zip", "skin.tacto-0.1.0.zip"], files)
        for name in files:
            self.assertEqual((second / name).read_bytes(), (self.out / name).read_bytes())
        for row in (self.out / "SHA256SUMS").read_text().splitlines():
            digest, name = row.split("  ")
            self.assertEqual(digest, hashlib.sha256((self.out / name).read_bytes()).hexdigest())
        with ZipFile(self.out / "script.tacto-0.1.0.zip") as zf:
            self.assertEqual(zf.namelist(), ["script.tacto/LICENSE", "script.tacto/addon.xml", "script.tacto/main.py"])
            self.assertEqual(zf.testzip(), None)

    def test_rejects_mismatched_versions_tags_and_dependencies(self):
        with self.assertRaisesRegex(PackageError, "Expected 0.2.0"):
            build(self.project, self.out, "0.2.0")
        self.set_manifests(script_version="0.2.0")
        with self.assertRaisesRegex(PackageError, "same version"):
            build(self.project, self.out)
        self.set_manifests(dependency="0.0.9")
        with self.assertRaisesRegex(PackageError, "must require"):
            build(self.project, self.out)

    def test_rejects_missing_script_and_unusable_resolution(self):
        (self.skin / "xml" / "Home.xml").unlink()
        with self.assertRaisesRegex(PackageError, "Home.xml"):
            build(self.project, self.out)
        (self.script / "main.py").unlink()
        with self.assertRaisesRegex(PackageError, "main.py"):
            build(self.project, self.out)

    def test_rejects_broken_ancillary_xml_and_missing_asset(self):
        window = self.skin / "xml" / "Other.xml"
        window.write_text("<incomplete")
        with self.assertRaisesRegex(PackageError, "Malformed XML"):
            build(self.project, self.out)
        window.unlink()
        manifest = self.script / "addon.xml"
        manifest.write_text(manifest.read_text().replace(
            "</addon>", '<extension point="xbmc.addon.metadata"><assets><icon>gone.png</icon></assets></extension></addon>'
        ))
        with self.assertRaisesRegex(PackageError, "gone.png"):
            build(self.project, self.out)

    def test_requires_referenced_textures_and_named_fonts(self):
        layout = self.script / "browser.xml"
        layout.write_text("<window><control><texturefocus>absent.png</texturefocus></control></window>")
        with self.assertRaisesRegex(PackageError, "missing texture"):
            build(self.project, self.out)
        layout.write_text("<window><control><font>Body</font></control></window>")
        with self.assertRaisesRegex(PackageError, "unknown font"):
            build(self.project, self.out)
        (self.skin / "xml" / "Font.xml").write_text("<fonts><fontset><font><name>Body</name></font></fontset></fonts>")
        build(self.project, self.out)

    def test_rejects_unexpected_files_and_symlinks(self):
        surprise = self.script / "debug.log"
        surprise.write_text("log data")
        with self.assertRaisesRegex(PackageError, "Unexpected"):
            build(self.project, self.out)
        surprise.unlink()
        (self.script / "alias.py").symlink_to(self.script / "main.py")
        with self.assertRaisesRegex(PackageError, "Symlink"):
            build(self.project, self.out)

    def test_resolves_bundled_kodi_textures_by_name(self):
        media = self.skin / "media"
        media.mkdir()
        name = b"icons/play.png".ljust(256, b"\0")
        (media / "Textures.xbt").write_bytes(b"XBTF2" + struct.pack("<I", 1) + name
                                             + struct.pack("<II", 0, 1) + bytes(40))
        window = self.skin / "xml" / "Home.xml"
        window.write_text("<window><texture>Icons/Play.png</texture></window>")
        build(self.project, self.out)
        window.write_text("<window><texture>icons/next.png</texture></window>")
        with self.assertRaisesRegex(PackageError, "missing texture"):
            build(self.project, self.out)

    def test_rejects_stale_artifacts_and_preserves_existing_candidate_on_bad_input(self):
        build(self.project, self.out)
        sums = (self.out / "SHA256SUMS").read_bytes()
        (self.out / "unrelated.zip").touch()
        with self.assertRaisesRegex(PackageError, "clean output"):
            build(self.project, self.out)
        self.assertEqual((self.out / "SHA256SUMS").read_bytes(), sums)
