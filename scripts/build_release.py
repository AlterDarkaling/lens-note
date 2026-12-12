"""Cross-platform portable archive builder for lens-note (PyInstaller + pre-bundled ExifTool)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.exiftool_setup import install_exiftool


def format_archive_name(version: str, sys_platform: str = sys.platform) -> str:
    """Return canonical portable release filename for the current OS."""
    ver = (version or "dev").strip() or "dev"
    if sys_platform == "win32":
        return f"lens-note-{ver}-windows-x64.zip"
    if sys_platform == "darwin":
        return f"lens-note-{ver}-macos-arm64.zip"
    return f"lens-note-{ver}-linux-x64.tar.gz"


def stage_exiftool_tools(tools_dir: Path, archive_path: Optional[str] = None) -> str:
    """Download or extract ExifTool into tools_dir and verify it succeeds."""
    if tools_dir.exists():
        shutil.rmtree(tools_dir)
    tools_dir.mkdir(parents=True, exist_ok=True)
    resolved = install_exiftool(target_dir=tools_dir, zip_path=archive_path, lang="en")
    if not resolved:
        raise RuntimeError("Failed to stage ExifTool into release tools directory")
    return resolved


def _copy_tools_into_bundle(staged_tools: Path, bundle_tools: Path) -> None:
    if bundle_tools.exists():
        shutil.rmtree(bundle_tools)
    shutil.copytree(staged_tools, bundle_tools)
    posix_et = bundle_tools / "exiftool"
    if posix_et.is_file():
        os.chmod(posix_et, 0o755)


def _verify_built_smoke(exe_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="lens_note_smoke_") as tmp:
        smoke_json = Path(tmp) / "smoke.json"
        proc = subprocess.run(
            [str(exe_path), "--smoke-test", str(smoke_json)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0 or not smoke_json.is_file():
            raise RuntimeError(f"Smoke test failed (rc={proc.returncode}): {proc.stderr or proc.stdout}")
        data = json.loads(smoke_json.read_text(encoding="utf-8"))
        if not (
            data.get("template_exists")
            and data.get("gear_template_exists")
            and data.get("aliases_exists")
            and data.get("exiftool_ok")
        ):
            raise RuntimeError(f"Smoke test reported incomplete bundle: {data}")
        print(f"[SMOKE OK] {data}")


def _pack_archive(source_path: Path, archive_path: Path) -> Path:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.exists():
        archive_path.unlink()

    if sys.platform == "darwin":
        subprocess.run(
            ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(source_path), str(archive_path)],
            check=True,
        )
    elif sys.platform == "win32":
        base_parent = source_path.parent
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(source_path.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=str(item.relative_to(base_parent)))
    else:
        with tarfile.open(archive_path, "w:gz") as tf:
            tf.add(source_path, arcname=source_path.name)

    return archive_path


def build_release(
    version: str,
    exiftool_archive: Optional[str] = None,
    skip_smoke: bool = False,
    output_dir: Optional[Path] = None,
    keep_version: bool = False,
) -> Path:
    """Build portable standalone bundle with pre-bundled ExifTool."""
    ver = (version or "dev").strip() or "dev"
    version_file = PROJECT_ROOT / "src" / "version.py"
    orig_version_text = version_file.read_text(encoding="utf-8")

    staging_tools = PROJECT_ROOT / ".release_staging" / "tools"
    dist_dir = PROJECT_ROOT / "dist"
    out_dir = Path(output_dir).resolve() if output_dir else dist_dir
    spec_path = PROJECT_ROOT / "scripts" / "lens_note.spec"

    try:
        version_file.write_text(
            f'"""Application version metadata for lens-note."""\n\nAPP_VERSION = {json.dumps(ver)}\n',
            encoding="utf-8",
        )
        stage_exiftool_tools(staging_tools, archive_path=exiftool_archive)

        env = os.environ.copy()
        env["LENS_NOTE_VERSION"] = ver
        subprocess.run(
            [
                sys.executable,
                "-m",
                "PyInstaller",
                "--noconfirm",
                "--clean",
                str(spec_path),
            ],
            cwd=str(PROJECT_ROOT),
            env=env,
            check=True,
        )

        if sys.platform == "darwin":
            bundle_root = dist_dir / "LensNote.app"
            bundle_tools = bundle_root / "Contents" / "Resources" / "tools"
            built_exe = bundle_root / "Contents" / "MacOS" / "LensNote"
            _copy_tools_into_bundle(staging_tools, bundle_tools)
            subprocess.run(
                ["codesign", "--force", "--deep", "--sign", "-", str(bundle_root)],
                check=True,
            )
        else:
            bundle_root = dist_dir / "lens-note"
            bundle_tools = bundle_root / "tools"
            built_exe = bundle_root / ("LensNote.exe" if sys.platform == "win32" else "LensNote")
            _copy_tools_into_bundle(staging_tools, bundle_tools)

        if not skip_smoke:
            _verify_built_smoke(built_exe)

        archive_path = out_dir / format_archive_name(ver, sys.platform)
        packed = _pack_archive(bundle_root, archive_path)
        print(f"[PACKED] {packed} ({packed.stat().st_size / (1024 * 1024):.1f} MB)")
        return packed
    finally:
        if not keep_version:
            version_file.write_text(orig_version_text, encoding="utf-8")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build portable cross-platform release archive for lens-note")
    parser.add_argument("--version", default=os.environ.get("GITHUB_REF_NAME", "dev"))
    parser.add_argument("--exiftool-archive", help="Optional local ExifTool archive path")
    parser.add_argument("--skip-smoke", action="store_true", help="Skip built executable smoke test")
    parser.add_argument("--output-dir", help="Destination directory for final archive")
    parser.add_argument("--keep-version", action="store_true", help="Keep updated APP_VERSION in src/version.py")
    args = parser.parse_args(argv)

    build_release(
        version=args.version,
        exiftool_archive=args.exiftool_archive,
        skip_smoke=args.skip_smoke,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        keep_version=args.keep_version,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
