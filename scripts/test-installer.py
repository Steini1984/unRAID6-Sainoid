#!/usr/bin/env python3

"""Exercise the decoded Unraid installer in temporary directories."""

import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "sanoid-2.3.0-x86_64-2.tgz"
LEGACY = "sanoid.2.3.0.x86_64.tgz"
PROGRAMS = ("findoid", "sanoid", "sleepymutex", "syncoid")


class InstallerTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = root = Path(work.name)
        self.fs = root / "system"
        for directory in ("etc", "usr/local", "sbin", "var/run", "usr/local/emhttp/plugins/unRAID6-Sanoid"):
            (self.fs / directory).mkdir(parents=True, exist_ok=True)
        for path in ("usr/local/emhttp", "usr/local/emhttp/plugins", "usr/local/emhttp/plugins/unRAID6-Sanoid"):
            (self.fs / path).chmod(0o755)
        self.config_dir = self.fs / "etc/sanoid"
        self.sbin = self.fs / "usr/local/sbin"
        self.cache = self.fs / "boot/config/plugins/unRAID6-Sanoid/packages"
        self.set_version("7.4.0")

        plugin = ET.parse(ROOT / "unRAID6-Sanoid.plg")
        inline, = [
            f.findtext("INLINE") for f in plugin.findall("./FILE[@Run='/bin/bash']")
            if f.get("Method") is None
        ]
        self.script = self.isolate(inline.replace('"${path#/}"', '"${path#"$TEST_FS/"}"'))
        self.remove_script = self.isolate(plugin.findtext("./FILE[@Method='remove']/INLINE"))
        self.env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", PACKAGE=PACKAGE,
                        FIXTURE_PACKAGES=str(ROOT / "packages"), TEST_FS=str(self.fs),
                        TEST_LOG=str(root / "installed"))
        self.env["INSTLOCKDIR"] = str(root / "pkglock")
        Path(self.env["INSTLOCKDIR"]).mkdir()
        self.executable(root / "curl", """#!/bin/bash
set -eu
name=${5##*/}
[[ ${TEST_FAIL_DOWNLOAD:-} != "$name" ]] || exit 22
cp "$FIXTURE_PACKAGES/$name" "$7"
""")
        self.executable(self.fs / "sbin/installpkg", """#!/bin/bash
set -eu
name=${1##*/}
echo "$name" >> "$TEST_LOG"
[[ ${TEST_FAIL_INSTALL:-} != "$name" ]] || exit 1
if [[ "$name" == "$PACKAGE" ]]; then
  if [[ -n ${TEST_SLACKWARE_INSTALLPKG:-} ]]; then
    /bin/sh "$TEST_SLACKWARE_INSTALLPKG" --root "$TEST_FS" "$1"
  else
    tar -xpzf "$1" -C "$TEST_FS"
  fi
fi
""")

    def isolate(self, script):
        return re.sub(
            r"(?<![\w/.-])/(?:etc|usr|sbin|var|boot)(?=/|[\s\x22]|$)",
            lambda m: str(self.fs) + m[0],
            script,
        )

    def executable(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def set_version(self, version):
        (self.fs / "etc/unraid-version").write_text(f'version="{version}"\n')

    def run_installer(self, **env):
        return subprocess.run(
            ["bash"], input=self.script, text=True, capture_output=True,
            env=self.env | env, timeout=60,
        )

    def assert_installed(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for directory in ("etc", "etc/sanoid", "usr", "usr/local", "usr/local/sbin", "sbin"):
            self.assertEqual(stat.S_IMODE((self.fs / directory).stat().st_mode), 0o755, directory)
        for program in PROGRAMS:
            self.assertEqual(stat.S_IMODE((self.sbin / program).stat().st_mode), 0o755)
        for config in ("sanoid.conf", "sanoid.defaults.conf"):
            self.assertEqual(stat.S_IMODE((self.config_dir / config).stat().st_mode), 0o644)
            self.assertFalse((self.config_dir / (config + ".unraid-dist")).exists())

    def test_clean_install_and_repeat(self):
        self.assert_installed(self.run_installer())
        original = (self.config_dir / "sanoid.conf").read_bytes()
        self.assert_installed(self.run_installer(TEST_FAIL_DOWNLOAD=PACKAGE))
        self.assertEqual((self.config_dir / "sanoid.conf").read_bytes(), original)

    def test_cached_upgrade_preserves_both_configs_and_repairs_permissions(self):
        self.sbin.mkdir()
        self.config_dir.mkdir()
        for path in ("etc", "etc/sanoid", "usr", "usr/local", "usr/local/sbin", "sbin"):
            (self.fs / path).chmod(0o777)
        for program in PROGRAMS:
            self.executable(self.sbin / program, "old executable\n")
            (self.sbin / program).chmod(0o777)
        for name in ("sanoid.conf", "sanoid.defaults.conf", "sanoid.example.conf"):
            (self.config_dir / name).write_text(f"custom {name}\n")
            (self.config_dir / name).chmod(0o777)
        self.cache.mkdir(parents=True)
        (self.cache / LEGACY).touch()
        self.assert_installed(self.run_installer())
        for name in ("sanoid.conf", "sanoid.defaults.conf", "sanoid.example.conf"):
            path = self.config_dir / name
            self.assertEqual(path.read_text(), f"custom {name}\n")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertFalse((self.cache / LEGACY).exists())
        self.assertTrue((self.cache / PACKAGE).exists())

    def test_unraid_6_dependency_thresholds(self):
        self.set_version("6.9.2")
        self.assert_installed(self.run_installer())
        log = Path(self.env["TEST_LOG"])
        self.assertIn("mbuffer-20240107", log.read_text())
        self.assertIn("perl-5.34.0", log.read_text())
        log.unlink()
        self.set_version("6.11.0")
        self.assert_installed(self.run_installer())
        self.assertIn("mbuffer-20240107", log.read_text())
        self.assertNotIn("perl-5.34.0", log.read_text())
        log.unlink()
        self.set_version("7.4.0")
        self.assert_installed(self.run_installer())
        self.assertNotIn("mbuffer-20240107", log.read_text())
        self.assertNotIn("perl-5.34.0", log.read_text())

    def test_download_checksum_and_install_errors(self):
        result = self.run_installer(TEST_FAIL_DOWNLOAD=PACKAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("download of", result.stderr)
        self.assertFalse((self.cache / PACKAGE).exists())
        (self.cache / PACKAGE).write_bytes(b"partial download")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MD5 mismatch", result.stderr)
        self.assertFalse((self.cache / PACKAGE).exists())
        self.assertFalse(Path(self.env["TEST_LOG"]).exists())
        result = self.run_installer(TEST_FAIL_INSTALL=PACKAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("installpkg failed", result.stderr)
        self.assert_installed(self.run_installer())

    def test_remove_and_reinstall(self):
        self.assert_installed(self.run_installer())
        result = subprocess.run(["bash"], input=self.remove_script, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.cache.exists())
        self.assert_installed(self.run_installer())

    def test_refuses_linked_directory(self):
        target = self.root / "untouched"
        target.mkdir(mode=0o700)
        self.config_dir.symlink_to(target)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected directory type", result.stderr)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
        self.assertFalse(Path(self.env["TEST_LOG"]).exists())

    def test_refuses_linked_configuration(self):
        self.config_dir.mkdir()
        target = self.root / "untouched"
        target.write_text("untouched")
        (self.config_dir / "sanoid.conf").symlink_to(target)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected a root-owned regular file", result.stderr)
        self.assertEqual(target.read_text(), "untouched")
        self.assertFalse(Path(self.env["TEST_LOG"]).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
