"""Stage a clean Windows portable directory and retain a rollback copy.

The caller must close the running application and validate the trusted package
before activation. User files are copied explicitly; vendor files are never
merged into the new _internal directory.
"""

import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath


USER_PATHS = ("config.yaml", "config.local.yaml", "DeveloperDiskImage", "场地参考",
              "routes", "_internal/DeveloperDiskImage")


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _check_tree(directory):
    if _linked(directory) or any(_linked(path) for path in directory.rglob("*")):
        raise ValueError("Update inputs must not contain symbolic links or junctions.")


def _relative(value):
    value = str(value).replace("\\", "/")
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or ":" in value:
        raise ValueError("Preserved paths must stay inside the application directory.")
    if path.parts[0] == "_internal" and path.parts[:2] != ("_internal", "DeveloperDiskImage"):
        raise ValueError("Old dependency files must not be copied into the clean runtime.")
    return Path(*path.parts)


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare_update(package, target, preserve_paths=USER_PATHS):
    package, target = Path(package), Path(target)
    _check_tree(package)
    if _linked(target):
        raise ValueError("The installed application directory must not be a link.")
    package, target = package.resolve(strict=True), target.resolve(strict=True)
    if (package == target or package.is_relative_to(target) or target.is_relative_to(package)
            or target == target.parent or not (package / "_internal").is_dir()):
        raise ValueError("Expected separate portable application directories.")
    if not any((package / name).is_file() for name in ("iOSRealRun.exe", "iOSRealRun")):
        raise ValueError("The staged package has no application executable.")
    preserved = {}
    for value in preserve_paths:
        rel = _relative(value)
        source = target / rel
        if _linked(source):
            raise ValueError("Preserved data must not contain links.")
        if not source.exists():
            continue
        if not source.resolve().is_relative_to(target):
            raise ValueError("Preserved data escapes the application directory.")
        if source.is_dir():
            _check_tree(source)
            paths = [p for p in source.rglob("*") if p.is_file()]
        else:
            paths = [source]
        for path in paths:
            preserved[path.relative_to(target).as_posix()] = file_hash(path)
    stage = Path(tempfile.mkdtemp(prefix=f".{target.name}-update-", dir=target.parent))
    shutil.copytree(package, stage, dirs_exist_ok=True)
    for name, digest in preserved.items():
        source, destination = target / name, stage / name
        if destination.exists() and file_hash(destination) != digest:
            raise ValueError(f"The package conflicts with preserved user data: {name}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if file_hash(destination) != digest:
            raise RuntimeError(f"Preserved file failed verification: {name}")
    return stage, preserved


def activate_update(stage, target, backup, validate):
    stage, target, backup = Path(stage), Path(target), Path(backup)
    if any(_linked(path) for path in (stage, target, backup)):
        raise ValueError("Update paths must not be links.")
    stage, target, backup = stage.resolve(strict=True), target.resolve(strict=True), backup.resolve()
    workspace = target.parent
    if (stage.parent != workspace or stage == target or backup.exists()
            or not backup.is_relative_to(workspace) or backup.is_relative_to(target)
            or backup.is_relative_to(stage) or backup == workspace
            or stage.is_relative_to(backup) or target.is_relative_to(backup)):
        raise ValueError("Unsafe update or backup directory.")
    backup.parent.mkdir(parents=True, exist_ok=True)
    # Keep the old directory intact. If replacement or validation fails, restore
    # it and retain the unsuccessful stage for inspection without deleting data.
    os.replace(target, backup)
    try:
        os.replace(stage, target)
        validate(target)
    except BaseException:
        if target.exists():
            os.replace(target, stage)
        os.replace(backup, target)
        raise
    return backup
