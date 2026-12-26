#!/usr/bin/env python3
"""Scheduled backup: create a backup ZIP for every organization.
Run from backend/ with its venv, e.g. cron:
  0 2 * * * cd /path/to/backend && .venv/bin/python ../scripts/backend_backup.py
Keeps the newest 14 backups per organization."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from sqlalchemy import select
from app.db import SessionLocal, init_db
from app import models
from app.main import build_export_zip, org_dir, rel
from datetime import datetime, timezone
import secrets

def main():
    init_db()
    db = SessionLocal()
    try:
        for org in db.scalars(select(models.Organization)).all():
            data = build_export_zip(db, org.id)
            dest = org_dir(org.id) / "backups"; dest.mkdir(exist_ok=True)
            path = dest / f"backup-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.zip"
            path.write_bytes(data)
            db.add(models.Backup(org_id=org.id, file_path=rel(path), bytes=len(data)))
            print(f"{org.name}: {path} ({len(data)} bytes)")
            old = db.scalars(select(models.Backup).where(models.Backup.org_id == org.id)
                             .order_by(models.Backup.created_at.desc()).offset(14)).all()
            for row in old:
                try: (Path(rel.__globals__["config"].DATA_DIR) / row.file_path).unlink(missing_ok=True)
                except Exception: pass
                db.delete(row)
        db.commit()
    finally:
        db.close()

if __name__ == "__main__":
    main()
