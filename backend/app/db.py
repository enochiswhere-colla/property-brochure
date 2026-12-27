from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from . import config

connect_args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
if config.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _):
        cur = dbapi_conn.cursor(); cur.execute("PRAGMA foreign_keys=ON"); cur.execute("PRAGMA journal_mode=WAL"); cur.execute("PRAGMA busy_timeout=15000"); cur.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

def init_db():
    from . import models  # noqa
    Base.metadata.create_all(engine)
    # Lightweight migration for columns added after first release
    # (create_all never alters existing tables).
    insp = inspect(engine)
    if "properties" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("properties")}
        with engine.begin() as conn:
            for name in ("extra_specs", "extraction"):
                if name not in cols:
                    conn.execute(text(f"ALTER TABLE properties ADD COLUMN {name} JSON"))
            if "manual_photo_order" not in cols:
                conn.execute(text(
                    "ALTER TABLE properties ADD COLUMN "
                    "manual_photo_order BOOLEAN DEFAULT 0"))
    # Watermark auto-clean columns (alembic 0002 mirror for create_all DBs)
    if "property_images" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("property_images")}
        wm_cols = {
            "clean_status": "VARCHAR(30) DEFAULT 'none'",
            "clean_confidence": "FLOAT DEFAULT 0",
            "clean_method": "VARCHAR(30) DEFAULT ''",
            "cleaned_path": "VARCHAR(500)",
            "cleaned_thumb_path": "VARCHAR(500)",
            "clean_progress": "FLOAT DEFAULT 0",
            "clean_coverage": "FLOAT DEFAULT 0",
            "clean_regions": "JSON",
            "clean_error": "TEXT DEFAULT ''",
            "clean_error_code": "VARCHAR(40) DEFAULT ''",
            "clean_cached": "BOOLEAN DEFAULT 0",
            "clean_logo_hash": "VARCHAR(64) DEFAULT ''",
            "clean_updated_at": "DATETIME",
            "auto_clean": "BOOLEAN DEFAULT 1",
            "rights_status": "VARCHAR(30) DEFAULT 'unknown'",
            "rights_confirmed_at": "DATETIME",
            "rights_confirmed_by": "VARCHAR(32)",
            "source_site": "VARCHAR(300) DEFAULT ''",
            "content_hash": "VARCHAR(64) DEFAULT ''",
            # Track E: classification / replacement / enhancement (0004 mirror)
            "wm_status": "VARCHAR(20) DEFAULT ''",
            "wm_class": "VARCHAR(20) DEFAULT ''",
            "wm_confidence": "FLOAT DEFAULT 0",
            "wm_evidence": "JSON",
            "wm_checked_at": "DATETIME",
            "replacement_status": "VARCHAR(20) DEFAULT ''",
            "replacement_path": "VARCHAR(500)",
            "replacement_thumb_path": "VARCHAR(500)",
            "replacement_confidence": "FLOAT DEFAULT 0",
            "replacement_source": "VARCHAR(80) DEFAULT ''",
            "replacement_checked_at": "DATETIME",
            "enhanced_path": "VARCHAR(500)",
            "enhanced_thumb_path": "VARCHAR(500)",
            "enhance_applied": "JSON",
            "enhance_base": "VARCHAR(500) DEFAULT ''",
            "wm_user_set": "BOOLEAN DEFAULT 0",
            "enhance_override": "BOOLEAN",
            # Agent B PHOTOS: arranging + screenshot provenance (0006 mirror)
            "room_label": "VARCHAR(20) DEFAULT 'other'",
            "room_label_confidence": "FLOAT DEFAULT 0",
            "room_label_user_set": "BOOLEAN DEFAULT 0",
            "blur_score": "FLOAT DEFAULT 0",
            "cover_score": "FLOAT DEFAULT 0",
            "is_main_user_set": "BOOLEAN DEFAULT 0",
            "source_bbox": "JSON",
            "detection_confidence": "FLOAT DEFAULT 0",
            "label": "VARCHAR(30) DEFAULT ''",
        }
        with engine.begin() as conn:
            for name, ddl in wm_cols.items():
                if name not in cols:
                    conn.execute(text(
                        f"ALTER TABLE property_images ADD COLUMN {name} {ddl}"))

    # v2.5 template replacement (alembic 0005 mirror for create_all DBs):
    # stored template ids that are not one of the new 15 (all old designs,
    # per Waleed's replace-everything decision) reset to the new default so
    # no record points at a removed template.
    from .brochure import TEMPLATE_IDS, DEFAULT_TEMPLATE_ID
    _valid = ", ".join(f"'{t}'" for t in TEMPLATE_IDS)
    with engine.begin() as conn:
        if "brochures" in insp.get_table_names():
            conn.execute(text(
                f"UPDATE brochures SET template_id='{DEFAULT_TEMPLATE_ID}' "
                f"WHERE template_id NOT IN ({_valid})"))
        if "company_profiles" in insp.get_table_names():
            conn.execute(text(
                f"UPDATE company_profiles SET default_template='{DEFAULT_TEMPLATE_ID}' "
                f"WHERE default_template NOT IN ({_valid})"))

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
