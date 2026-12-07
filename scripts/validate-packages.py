#!/usr/bin/env python3

import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PROGRAMS = ("findoid", "sanoid", "sleepymutex", "syncoid")
CONFIGS = ("sanoid.conf", "sanoid.defaults.conf")
DIRECTORIES = ("etc", "etc/sanoid", "usr", "usr/local", "usr/local/sbin")
PACKAGE_RE = r"[\w.\-]+\.(?:tgz|txz)"
PERL = "perl-5.34.0-x86_64-2_slack15.0.txz"

# Reviewed dependency artifacts, including any Slackware post-install scripts.
DEPENDENCIES = {
    "lzop-1.04-x86_64-2_slonly.txz": "77a2a0dc6689f8a6f3b8824a2f310f8b5f5ae225b0778fd5b3b4a696efda302f",
    "mbuffer-20240107-x86_64-1_SBo.tgz": "2caab9b57e4a70bf133a829d473f16d8fa8ca01f3bd883914a6d656477b85b0e",
    PERL: "4f82fc21e2a67d230c4234e0060dc3744c2b99693b080316f6a09717d8cc54b9",
    "perl-Capture-Tiny-0.48-x86_64-1ponce.txz": "db67291b51e5269769713f7d1a894f857c5d5ce64b7f45c550822934041ea3f7",
    "perl-Config-IniFiles-2.82-x86_64-3_slonly.txz": "6a3cd75913474181431cce9669b4fd3b42036e06953b18f89e6ab90a0edd54f1",
    "perl-Exporter-Tiny-1.000000-x86_64-1ponce.txz": "c2ee0a72af5ae60f4754763f8bfc4cdf0d2c1615ad81c76b4006f32c741d676d",
    "perl-List-MoreUtils-0.425-x86_64-2_slonly.txz": "88463d79ac1b7c4bd7a6577667100b22192defeffa3650449898ff6211ee282c",
}


def path_name(raw):
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe archive path {raw!r}")
    return str(path)


def inspect_archive(data, name, sanoid=False):
    entries = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            path = path_name(member.name)
            mode = stat.S_IMODE(member.mode)
            if path in entries or member.pax_headers:
                raise ValueError(f"duplicate entry or unexpected extended metadata: {path}")
            if (
                (member.uid, member.gid) != (0, 0)
                or member.uname not in ("", "root")
                or member.gname not in ("", "root")
                or mode & 0o7022
            ):
                raise ValueError(f"{path} has unsafe mode {mode:04o} or ownership")
            perl_link = (
                name == PERL and path == "usr/bin/perlthanks" and member.islnk()
                and path_name(member.linkname) == "usr/bin/perlbug" and mode == 0o755
            )
            if not (member.isdir() or member.isfile() or perl_link):
                raise ValueError(f"unexpected archive type at {path}")
            if member.isdir() and mode != 0o755:
                raise ValueError(f"incorrect directory mode at {path}: {mode:04o}")
            entries[path] = (member.type, mode)

    if sanoid:
        expected = {path: (tarfile.DIRTYPE, 0o755) for path in DIRECTORIES}
        expected.update({f"usr/local/sbin/{p}": (tarfile.REGTYPE, 0o755) for p in PROGRAMS})
        expected.update({f"etc/sanoid/{c}.unraid-dist": (tarfile.REGTYPE, 0o644) for c in CONFIGS})
        if entries != expected:
            raise ValueError(f"Sanoid archive differs from expected paths, types or modes: {entries}")


def validate():
    plugin = ET.parse(ROOT / "unRAID6-Sanoid.plg").getroot()
    installer, = [
        f for f in plugin.findall("./FILE[@Run='/bin/bash']") if f.get("Method") is None
    ]
    script = installer.findtext("INLINE")
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    package_list = re.findall(r'(?m)^\s*PACKAGES="([^"]*)"', script)
    references = {p for value in package_list for p in re.findall(PACKAGE_RE, value)}
    sanoid, = re.findall(rf"(?m)^sanoid_package=({PACKAGE_RE})$", script)
    sanoid_hash, = re.findall(r"(?m)^sanoid_sha256=([0-9a-f]{64})$", script)
    if references != set(DEPENDENCIES) | {sanoid}:
        raise ValueError(f"unexpected active packages: {sorted(references)}")
    for name in sorted(references):
        path = ROOT / "packages" / name
        data = path.read_bytes()
        expected = path.with_name(name + ".md5").read_text().split()[0]
        if hashlib.md5(data).hexdigest() != expected:
            raise ValueError(f"MD5 mismatch: {name}")
        sha256 = hashlib.sha256(data).hexdigest()
        if (name == sanoid and sha256 != sanoid_hash) or (
            name != sanoid and sha256 != DEPENDENCIES[name]
        ):
            raise ValueError(f"SHA-256 mismatch: {name}")
        inspect_archive(data, name, sanoid=name == sanoid)
        print(f"Validated {name}")

    old_name = "sanoid.2.3.0.x86_64.tgz"
    old = subprocess.check_output(
        ["git", "show", f"7d6b9c6ba256b4f055894e49e5d68b03da8cb245:packages/{old_name}"],
        cwd=ROOT,
    )
    if hashlib.md5(old).hexdigest() != "90e7cb42e24bf5cd85d2aa416d7d99cc":
        raise ValueError("historical fixture MD5 mismatch")
    try:
        inspect_archive(old, old_name, sanoid=True)
    except ValueError as error:
        if "unsafe mode 0777" not in str(error):
            raise
        print(f"Rejected published vulnerable archive: {error}")
    else:
        raise ValueError("accepted the vulnerable historical archive")


if __name__ == "__main__":
    try:
        validate()
    except (OSError, ValueError, ET.ParseError, tarfile.TarError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
