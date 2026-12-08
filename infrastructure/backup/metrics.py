#!/usr/bin/python3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path("/var/lib/library-backup")


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        archive_time = max(
            (int(path.stat().st_mtime) for path in (ROOT / "wal").iterdir()
             if re.fullmatch(r"[A-F0-9]{24}", path.name)), default=0
        )
        backup_time = max(
            (int(path.read_text()) for path in (ROOT / "base").glob("20*/completed-at")),
            default=0
        )
        result_file = ROOT / "base/last-result"
        result = int(result_file.read_text()) if result_file.exists() else 0
        metrics = [
            f"library_backup_last_success_timestamp_seconds {backup_time}",
            f"library_backup_last_run_success {result}",
            f"library_wal_archive_last_segment_timestamp_seconds {archive_time}",
            f"library_backup_storage_free_bytes {shutil.disk_usage(ROOT).free}",
        ]
        try:
            status = subprocess.run(
                ["ssh", "-F", "/etc/library-backup/ssh_config", "backup-vm2", "metrics"],
                check=True, capture_output=True, text=True, timeout=5,
            )
            metrics.append("library_wal_archive_status_up 1")
            metrics.extend(status.stdout.splitlines())
        except (subprocess.SubprocessError, OSError):
            metrics.append("library_wal_archive_status_up 0")
        body = ("\n".join(metrics) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


HTTPServer(("192.168.56.13", 9188), Metrics).serve_forever()
