"""Old-logo template clean cache key on property_images (Track C).

Additive only: clean_logo_hash records which "old company logo" template
produced a clean ("" = none), so cached cleans are reused only when both
the photo content and the logo template match. The logo template itself
is stored per-organization in org_settings JSON + a PNG file under the
org data directory; no new table is needed.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_old_logo"
down_revision = "0002_watermark_clean"
branch_labels = None
depends_on = None


def _existing_columns(bind, table):
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, "property_images")
    if not existing:
        return  # fresh DB: create_all already built the full schema
    if "clean_logo_hash" not in existing:
        op.add_column("property_images",
                      sa.Column("clean_logo_hash", sa.String(64),
                                nullable=True, server_default=sa.text("''")))


def downgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, "property_images")
    if "clean_logo_hash" in existing:
        op.drop_column("property_images", "clean_logo_hash")
