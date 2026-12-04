"""Release runtime checks, also executed inside each frozen application."""

import importlib.metadata
import json
import platform
import re
import ssl
import sys
from pathlib import Path

from iosrealrun.app_version import BUILD_ID, VERSION


def version_errors(python_version, openssl_version):
    errors = []
    if tuple(python_version[:2]) != (3, 12) or tuple(python_version[:3]) < (3, 12, 16):
        errors.append("Release builds require Python 3.12.16 or a later 3.12 security release.")
    # A higher minor branch is not necessarily patched. Review its security
    # baseline explicitly before adding another OpenSSL release series.
    match = re.fullmatch(r"OpenSSL (\d+)\.(\d+)\.(\d+)(?: .*)?", openssl_version)
    version = tuple(map(int, match.groups())) if match else ()
    if version[:2] != (3, 5) or version < (3, 5, 10):
        errors.append("Release builds require OpenSSL 3.5.10 or a later 3.5 security release.")
    return errors


def dependency_inventory(directory=None):
    options = {} if directory is None else {"path": [str(directory)]}
    packages = {}
    for distribution in importlib.metadata.distributions(**options):
        name = distribution.metadata.get("Name")
        if name:
            canonical = re.sub(r"[-_.]+", "-", name).lower()
            packages.setdefault(canonical, []).append(distribution.version)
    return dict(sorted((name, sorted(versions)) for name, versions in packages.items()))


def runtime_report():
    packages = dependency_inventory(Path(sys._MEIPASS) if getattr(sys, "frozen", False) else None)
    errors = version_errors(sys.version_info, ssl.OPENSSL_VERSION)
    duplicates = {name: versions for name, versions in packages.items() if len(versions) > 1}
    if duplicates:
        errors.append("Duplicate dependency metadata: " + ", ".join(duplicates))
    return {
        "version": VERSION, "build_id": BUILD_ID, "python": platform.python_version(),
        "openssl": ssl.OPENSSL_VERSION, "platform": sys.platform,
        "architecture": platform.machine(), "dependencies": packages, "errors": errors,
    }


def require_secure_runtime():
    report = runtime_report()
    if report["errors"]:
        raise RuntimeError("\n".join(report["errors"]))
    return report


def write_runtime_report(path):
    report = runtime_report()
    Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    report = runtime_report()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(1 if report["errors"] else 0)
