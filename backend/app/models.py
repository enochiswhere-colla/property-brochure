import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Float, Boolean, Text, DateTime, ForeignKey, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base
from .brochure import DEFAULT_TEMPLATE_ID

def uid(): return uuid.uuid4().hex
def now(): return datetime.now(timezone.utc)

class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="owner")  # owner|admin|staff
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reset_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reset_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_jti: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class CompanyProfile(Base):
    __tablename__ = "company_profiles"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    tagline: Mapped[str] = mapped_column(String(300), default="")
    phones: Mapped[list] = mapped_column(JSON, default=list)
    whatsapp: Mapped[str] = mapped_column(String(50), default="")
    email: Mapped[str] = mapped_column(String(320), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    website: Mapped[str] = mapped_column(String(500), default="")
    social: Mapped[dict] = mapped_column(JSON, default=dict)
    colors: Mapped[dict] = mapped_column(JSON, default=dict)
    font: Mapped[str] = mapped_column(String(100), default="")
    footer: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(10), default="en")
    default_template: Mapped[str] = mapped_column(String(100), default=DEFAULT_TEMPLATE_ID)
    logo_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class BrandPreset(Base):
    __tablename__ = "brand_presets"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Property(Base):
    __tablename__ = "properties"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    source_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="review")  # review|ready
    fields: Mapped[dict] = mapped_column(JSON, default=dict)  # provenance dict per field
    features: Mapped[list] = mapped_column(JSON, default=list)
    amenities: Mapped[list] = mapped_column(JSON, default=list)
    nearby: Mapped[list] = mapped_column(JSON, default=list)
    extra_specs: Mapped[list] = mapped_column(JSON, default=list)  # unrecognized labelled rows, verbatim
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)  # site/adapter/method/status/... contract
    previous_branding: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    conflicts: Mapped[list] = mapped_column(JSON, default=list)
    completeness: Mapped[float] = mapped_column(Float, default=0.0)
    # True once the user drags/reorders photos by hand: label-rank
    # auto-order must then never reshuffle their order.
    manual_photo_order: Mapped[bool] = mapped_column(Boolean, default=False)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    images = relationship("PropertyImage", back_populates="property", cascade="all, delete-orphan")

class PropertyImage(Base):
    __tablename__ = "property_images"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(500))       # optimized working copy, relative to DATA_DIR
    original_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    thumb_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    caption: Mapped[str] = mapped_column(String(500), default="")
    label: Mapped[str] = mapped_column(String(30), default="")  # room label: front/lounge/bedroom/...
    included: Mapped[bool] = mapped_column(Boolean, default=True)
    is_main: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    phash: Mapped[str] = mapped_column(String(32), default="")
    source: Mapped[str] = mapped_column(String(30), default="upload")  # upload|url|screenshot
    source_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # --- photo arranging (Agent B PHOTOS) ---
    room_label: Mapped[str] = mapped_column(String(20), default="other")
    # front|lounge|bedroom|kitchen|bathroom|floor_plan|other
    room_label_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    room_label_user_set: Mapped[bool] = mapped_column(Boolean, default=False)
    blur_score: Mapped[float] = mapped_column(Float, default=0.0)
    cover_score: Mapped[float] = mapped_column(Float, default=0.0)
    is_main_user_set: Mapped[bool] = mapped_column(Boolean, default=False)
    # Screenshot provenance: {screenshot_index,x,y,w,h,screenshot_width,
    # screenshot_height} in original screenshot pixels ({} otherwise).
    source_bbox: Mapped[dict] = mapped_column(JSON, default=dict)
    detection_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    # --- watermark auto-clean (workstream C) ---
    # Originals (file_path/original_path) are NEVER overwritten by cleaning;
    # the cleaned copy lives alongside at cleaned_path.
    clean_status: Mapped[str] = mapped_column(String(30), default="none")
    # none|pending|cleaning|cleaned|flagged|kept_original|failed
    clean_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    clean_method: Mapped[str] = mapped_column(String(30), default="")  # fast|ai|none
    cleaned_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cleaned_thumb_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    clean_progress: Mapped[float] = mapped_column(Float, default=0.0)  # 0..1
    clean_coverage: Mapped[float] = mapped_column(Float, default=0.0)
    clean_regions: Mapped[list] = mapped_column(JSON, default=list)
    clean_error: Mapped[str] = mapped_column(Text, default="")
    # Stable outcome code the UI localizes (EN+Urdu); see watermark_service.
    clean_error_code: Mapped[str] = mapped_column(String(40), default="")
    clean_cached: Mapped[bool] = mapped_column(Boolean, default=False)
    # Hash of the "old logo" template used for this clean ("" = none).
    # Cache reuse requires content_hash AND clean_logo_hash to match.
    clean_logo_hash: Mapped[str] = mapped_column(String(64), default="")
    clean_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_clean: Mapped[bool] = mapped_column(Boolean, default=True)
    rights_status: Mapped[str] = mapped_column(String(30), default="unknown")
    # own|partner|permission|licensed|unknown
    rights_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rights_confirmed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_site: Mapped[str] = mapped_column(String(300), default="")
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    # --- watermark classification / replacement / enhancement (Track E) ---
    wm_status: Mapped[str] = mapped_column(String(20), default="")
    # "" (unchecked) | clean | watermarked | manual_review
    wm_class: Mapped[str] = mapped_column(String(20), default="")
    # "" | platform | own_branding | uncertain | none
    wm_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    wm_evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    wm_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # User verdict ("this is mine" / "this is a watermark") wins over
    # automatic classification on later checks.
    wm_user_set: Mapped[bool] = mapped_column(Boolean, default=False)
    # Original-image replacement: the candidate file is stored as-is at
    # replacement_path and only used once accepted.
    replacement_status: Mapped[str] = mapped_column(String(20), default="")
    # "" | offered | accepted | rejected | no_match | aspect_mismatch
    replacement_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    replacement_thumb_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    replacement_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    replacement_source: Mapped[str] = mapped_column(String(80), default="")  # upload | image:<id>
    replacement_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Conservative enhancement of the brochure copy (never the original).
    enhanced_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    enhanced_thumb_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    enhance_applied: Mapped[list] = mapped_column(JSON, default=list)
    enhance_base: Mapped[str] = mapped_column(String(500), default="")  # rel path the enhanced copy was made from
    # Per-image enhancement override: None = follow org/brochure setting.
    enhance_override: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    property = relationship("Property", back_populates="images")

class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))  # extract|render|clean|ai_setup
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed|blocked|cancelled
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fix: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    property_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    brochure_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
ExtractionJob = Job  # contract alias

class Brochure(Base):
    __tablename__ = "brochures"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    template_id: Mapped[str] = mapped_column(String(100), default=DEFAULT_TEMPLATE_ID)
    layout: Mapped[str] = mapped_column(String(20), default="a4")  # a4|digital
    language: Mapped[str] = mapped_column(String(10), default="en")
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|final
    title: Mapped[str] = mapped_column(String(500), default="")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    rendered: Mapped[dict] = mapped_column(JSON, default=dict)  # format -> relative path
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class BrochureRevision(Base):
    __tablename__ = "brochure_revisions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    brochure_id: Mapped[str] = mapped_column(ForeignKey("brochures.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("brochure_id", "rev"),)

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Backup(Base):
    __tablename__ = "backups"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(500))
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Settings(Base):
    __tablename__ = "org_settings"
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
