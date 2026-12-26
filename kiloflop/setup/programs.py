"""Download the programs of downloads.toml into a game's `toolchain/` folder."""
from __future__ import annotations

import hashlib
import os
import platform
import tomllib
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kiloflop.errors import CONNECTION_ADVICE, UserError
from kiloflop.setup.folders import is_current, new_folder

DOWNLOADS = Path(__file__).with_name("downloads.toml")


def install_programs(toolchain: Path) -> None:
    toolchain.mkdir(exist_ok=True)
    system = platform.system().lower()
    supported = system in ("linux", "windows") and platform.machine().lower() in ("x86_64", "amd64")
    waiting = []
    for program in tomllib.loads(DOWNLOADS.read_text(encoding="utf-8"))["program"]:
        source = program.get("any") or program.get(system)
        if system == "windows" and not source:
            continue                                    # wibo, which does what Windows does by itself
        path = toolchain / (program["name"] + (".exe" if system == "windows" and not program.get("archive") else ""))
        if program.get("archive"):
            if not is_current(path, source["sha256"]):
                waiting.append((install_archive, program, source, path))
        elif supported:
            if not (path.is_file() and sha256(path) == source["sha256"]):
                waiting.append((install_file, program, source, path))
        elif not path.is_file():
            raise UserError(f"Setup can't download {program['name']} for {platform.system()} on {platform.machine()}: "
                            "it knows Linux and Windows on x86-64.",
                            f"Put {program['name']} {program['version']} at {path} yourself, and run "
                            "`kiloflop setup` again.")
    with ThreadPoolExecutor() as pool:
        for _ in pool.map(lambda job: job[0](*job[1:]), waiting):
            pass


def install_file(program: dict, source: dict, path: Path) -> None:
    partial = download(program, source, path)
    partial.chmod(0o755)
    os.replace(partial, path)


def install_archive(program: dict, source: dict, folder: Path) -> None:
    with new_folder(folder, source["sha256"]) as unpacked:
        archive_path = download(program, source, unpacked / "archive.zip")
        with zipfile.ZipFile(archive_path) as archive:
            for entry in archive.infolist():
                inside, _, name = entry.filename.partition("/")
                if inside == folder.name and name and not entry.is_dir():
                    entry.filename = name
                    archive.extract(entry, unpacked)
        archive_path.unlink()


def download(program: dict, source: dict, path: Path) -> Path:
    """Download to a file next to `path`, and return it if it is what downloads.toml says."""
    name = f"{program['name']} ({program['version']})"
    print(f"Downloading {name}")
    partial = path.with_name(path.name + ".partial")
    try:
        with urllib.request.urlopen(source["url"], timeout=60) as response, partial.open("wb") as file:
            while chunk := response.read(1 << 20):
                file.write(chunk)
    except (OSError, urllib.error.URLError) as error:
        raise UserError(f"Could not download {name}: {getattr(error, 'reason', error)}\n  {source['url']}",
                        CONNECTION_ADVICE) from None
    if (found := sha256(partial)) != source["sha256"]:
        partial.unlink()
        raise UserError(f"The download of {name} is not the file it should be.\n  {source['url']}\n"
                        f"  SHA-256 wanted: {source['sha256']}\n  SHA-256 found:  {found}",
                        "Run `kiloflop setup` again. If it happens every time, the file at that address was changed: "
                        "please report it to Kiloflop, and don't use the file.")
    return partial


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
