# diskrep-cli

Disk usage reporter that walks a directory and totals file sizes per top-level child. Directories below the minimum size are skipped, and each run is saved to a small SQLite database for later comparison.

```sh
python -m diskrep /var --top 15 --min-mb 100 --db diskrep.sqlite3
```

The table lists the largest directories first. Add `--json` for machine-readable output, or `--no-save` to skip the SQLite history.
