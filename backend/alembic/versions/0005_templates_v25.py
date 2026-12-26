"""v2.5 template replacement: reset stored template ids to the new default.

The old 15 designs were removed entirely (owner decision 2026-12-21:
"just replace everything", no nearest-style migration). Any brochure or
company profile still pointing at a removed/unknown template id is reset
to 'minimal-editorial' so no record references a template that no longer
exists. New-design ids are untouched.
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_templates_v25"
down_revision = "0004_track_e"
branch_labels = None
depends_on = None

NEW_TEMPLATE_IDS = (
    "minimal-editorial", "bold-poster", "corporate-grid", "soft-rounded",
    "dark-tech", "magazine-asymmetric", "split-screen", "retro-geometric",
    "swiss-grid", "organic-handmade", "cinematic-fullbleed",
    "infographic-flow", "luxury-classic", "neo-brutalist",
    "sidebar-navigator",
)
DEFAULT_TEMPLATE_ID = "minimal-editorial"


def upgrade():
    bind = op.get_bind()
    tables = sa.inspect(bind).get_table_names()
    valid = ", ".join(f"'{t}'" for t in NEW_TEMPLATE_IDS)
    if "brochures" in tables:
        bind.execute(sa.text(
            f"UPDATE brochures SET template_id='{DEFAULT_TEMPLATE_ID}' "
            f"WHERE template_id NOT IN ({valid})"))
    if "company_profiles" in tables:
        bind.execute(sa.text(
            f"UPDATE company_profiles SET default_template='{DEFAULT_TEMPLATE_ID}' "
            f"WHERE default_template NOT IN ({valid})"))


def downgrade():
    # Old designs no longer exist; there is nothing to restore to.
    pass
