# Real Estate Brochure Generator — Backup & Recovery

- **Export** (Settings → Export): ZIP with all organization data (JSON) +
  files (photos, logos, rendered PDFs). Store it outside the server.
- **Restore** (Settings → Restore): upload an export ZIP; IDs are remapped,
  so restoring into another organization/account is safe.
- **Backup button** (Settings): server-side snapshot listed under Backups.
- **Scheduled local backups**: run `scripts/backend_backup.py` from cron /
  Task Scheduler, e.g. daily:
  `0 2 * * * cd /path/to/app && backend/.venv/bin/python scripts/backend_backup.py`
  Keep copies off-machine (external drive/cloud you control).
- **Docker**: back up the `brochure-data` volume
  (`docker run --rm -v brochure-data:/data -v $PWD:/backup alpine tar czf /backup/data.tgz /data`).
- **Recovery test**: restore into a fresh install and open a brochure PDF
  before you need it for real. (Export/restore roundtrip is covered by
  automated tests — see TEST_REPORT.md.)
- **Delete data**: Settings → Delete account removes the organization and its
  files. Export first if you may need it again.
