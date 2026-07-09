"""Disk usage reporter with a small SQLite history store."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence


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
    """One scan result ready for display or storage."""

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


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name."""
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection


def init_db(connection: sqlite3.Connection) -> None:
    """Create tables used for report history."""
    connection.executescript(
        '''
        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            root TEXT NOT NULL,
            scanned_at TEXT NOT NULL,
            min_bytes INTEGER NOT NULL,
            total_bytes INTEGER NOT NULL,
            skipped_errors INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS report_entries (
            report_id INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            file_count INTEGER NOT NULL,
            PRIMARY KEY (report_id, path)
        );
        '''
    )
    connection.commit()


def save_report(connection: sqlite3.Connection, report: Report) -> int:
    """Store one report and return its database id."""
    cursor = connection.execute(
        '''
        INSERT INTO reports(root, scanned_at, min_bytes, total_bytes, skipped_errors)
        VALUES (?, ?, ?, ?, ?)
        ''',
        (
            str(report.root),
            report.scanned_at,
            report.min_bytes,
            report.total_bytes,
            report.skipped_errors,
        ),
    )
    report_id = int(cursor.lastrowid)
    connection.executemany(
        '''
        INSERT INTO report_entries(report_id, name, path, size_bytes, file_count)
        VALUES (?, ?, ?, ?, ?)
        ''',
        [
            (report_id, entry.name, str(entry.path), entry.size_bytes, entry.file_count)
            for entry in report.entries
        ],
    )
    connection.commit()
    return report_id


def recent_reports(connection: sqlite3.Connection, limit: int = 5) -> list[dict[str, object]]:
    """Return the newest stored reports for a quick history view."""
    rows = connection.execute(
        '''
        SELECT id, root, scanned_at, total_bytes
        FROM reports
        ORDER BY id DESC
        LIMIT ?
        ''',
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def build_parser() -> argparse.ArgumentParser:
    """Build the command line parser."""
    parser = argparse.ArgumentParser(
        prog='diskrep',
        description='Summarize disk usage by top-level directory.',
    )
    parser.add_argument('root', nargs='?', default='.', help='directory to scan')
    parser.add_argument('--top', type=int, default=15, help='show at most N directories')
    parser.add_argument(
        '--min-mb',
        type=int,
        default=100,
        help='ignore directories below this size in MB',
    )
    parser.add_argument(
        '--db',
        default='diskrep.sqlite3',
        help='SQLite file for report history',
    )
    parser.add_argument('--json', action='store_true', help='print JSON instead of a table')
    parser.add_argument('--no-save', action='store_true', help='do not write to SQLite')
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code."""
    args = build_parser().parse_args(argv)
    if args.top < 0 or args.min_mb < 0:
        print('top and min-mb must be zero or greater', file=sys.stderr)
        return 2

    root = Path(args.root)
    if not root.is_dir():
        print(f'not a directory: {root}', file=sys.stderr)
        return 2

    min_bytes = args.min_mb * 1024 * 1024
    report = collect_usage(root, min_bytes=min_bytes, top=args.top)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(render_table(report))

    if not args.no_save:
        connection = connect(args.db)
        try:
            init_db(connection)
            save_report(connection, report)
        except sqlite3.Error as exc:
            print(f'could not save report: {exc}', file=sys.stderr)
            return 1
        finally:
            connection.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
