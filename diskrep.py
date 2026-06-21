"""Disk usage reporter core."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class DirectoryUsage:
    """Size summary for one immediate child directory."""

    name: str
    path: Path
    size_bytes: int
    file_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            'name': self.name,
            'path': str(self.path),
            'size_bytes': self.size_bytes,
            'file_count': self.file_count,
        }


@dataclass(frozen=True)
class Report:
    """One scan result ready for display."""

    root: Path
    scanned_at: str
    min_bytes: int
    entries: list[DirectoryUsage]
    total_bytes: int
    skipped_errors: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            'root': str(self.root),
            'scanned_at': self.scanned_at,
            'min_bytes': self.min_bytes,
            'entries': [entry.as_dict() for entry in self.entries],
            'total_bytes': self.total_bytes,
            'skipped_errors': self.skipped_errors,
        }


def format_bytes(size: int) -> str:
    """Return a short human-readable size string."""
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024.0 or unit == 'TB':
            if unit == 'B':
                return f'{int(value)} {unit}'
            return f'{value:.1f} {unit}'
        value /= 1024.0
    return f'{int(size)} B'


def collect_usage(root: Path, min_bytes: int = 0, top: int = 0) -> Report:
    """Walk immediate child directories and total regular file sizes."""
    root = Path(root)
    errors: list[OSError] = []
    entries: list[DirectoryUsage] = []

    for child in sorted(root.iterdir(), key=lambda item: item.name):
        if child.is_symlink() or not child.is_dir():
            continue
        size_bytes = 0
        file_count = 0
        for dirpath, _dirnames, filenames in os.walk(
            child, followlinks=False, onerror=errors.append
        ):
            for filename in filenames:
                file_path = os.path.join(dirpath, filename)
                try:
                    info = os.lstat(file_path)
                except OSError as exc:
                    errors.append(exc)
                    continue
                if stat.S_ISREG(info.st_mode):
                    size_bytes += info.st_size
                    file_count += 1
        if size_bytes >= min_bytes:
            entries.append(
                DirectoryUsage(
                    name=child.name,
                    path=child,
                    size_bytes=size_bytes,
                    file_count=file_count,
                )
            )

    entries.sort(key=lambda item: (-item.size_bytes, item.name))
    if top > 0:
        entries = entries[:top]
    total_bytes = sum(entry.size_bytes for entry in entries)
    return Report(
        root=root,
        scanned_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        min_bytes=min_bytes,
        entries=entries,
        total_bytes=total_bytes,
        skipped_errors=len(errors),
    )


def render_table(report: Report) -> str:
    """Format a report for terminal output."""
    size_header = 'SIZE'
    files_header = 'FILES'
    lines = [
        f'Disk usage under {report.root}',
        f'Minimum: {format_bytes(report.min_bytes)}',
        f'{size_header:>10} {files_header:>8}  NAME',
    ]
    for entry in report.entries:
        lines.append(
            f'{format_bytes(entry.size_bytes):>10} '
            f'{entry.file_count:>8}  {entry.name}'
        )
    lines.append(
        f'Total: {format_bytes(report.total_bytes)} '
        f'across {len(report.entries)} directories'
    )
    if report.skipped_errors:
        lines.append(f'Skipped unreadable paths: {report.skipped_errors}')
    return chr(10).join(lines)
