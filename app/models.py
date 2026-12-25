from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from .constants import AccountStatus, OfferStatus, OrderStatus, ReviewStatus
from .database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Always store/return timezone-aware UTC datetimes (works on SQLite and PostgreSQL)."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vip_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # Wasaly VIP customer subscription (C-20261211-11)
    ux_consent: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # C-20261211-29: None = not asked yet, off until True
    public_profile: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())  # C-20261213-02 /u/{pid}
    public_fields: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # per-field toggles, see routers/public_profile.py
    country: Mapped[str] = mapped_column(String(2), default="BH", server_default="BH")  # C-20261218-02; EG only while active in PCC
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20), unique=True, index=True, nullable=True)  # NULL after anonymization
    cpr_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpr_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    cpr_last3: Mapped[str | None] = mapped_column(String(3), nullable=True)
    cpr_issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cpr_expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), index=True)
    account_status: Mapped[str] = mapped_column(String(30), index=True, default=AccountStatus.PENDING_APPROVAL)
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_photo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cpr_photo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    referral_code: Mapped[str | None] = mapped_column(String(16), unique=True, index=True, nullable=True)
    wallet_balance: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0, server_default="0")
    last_lat: Mapped[float | None] = mapped_column(Float, nullable=True)  # last location a customer app sent (estimate / order); admin radar only
    last_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_location_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    language: Mapped[str] = mapped_column(String(2), default="en", server_default="ar")  # notification language (ar | en)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    phoenix_logouts: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # C-20261209-38: {sid|"*"|"-": logout iat}
    phoenix_sub: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)  # Phoenix ID subject (SSO link)
    age_confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # 16+ confirmed at signup (C-20261202-01)
    adult_confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # 21+ for payments / business accounts
    theme_key: Mapped[str | None] = mapped_column(String(120), nullable=True)  # chosen owned Phoenix Store theme
    qr_key: Mapped[str | None] = mapped_column(String(120), nullable=True)  # chosen owned Phoenix Store QR template
    kyc_level: Mapped[str] = mapped_column(String(20), default="none", server_default="none")  # Phoenix ID: none|basic|verified|verified_plus
    kyc_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    org_kyc_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    kyc_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # Phoenix ID: verification_pending | verification_failed | ...
    kyc_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kyc_picture: Mapped[str | None] = mapped_column(String(1000), nullable=True)  # verified photo, short-lived signed URL: refreshed on each login
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)  # any authenticated request
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_login_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    login_count: Mapped[int] = mapped_column(Integer, default=0)
    app_open_count: Mapped[int] = mapped_column(Integer, default=0)
    auto_suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_suspend_count: Mapped[int] = mapped_column(Integer, default=0)
    rating_reset_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # 1-star counting restarts after an admin reactivation
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    deleted_prev_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # restored to this by an admin
    anonymized_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    location_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    location_consent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # synthetic stress-test account
    active_device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # DRIVER: the one device that may hold a session
    active_device_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    active_device_info: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # model / os / app_version when the app sends them

    driver_profile: Mapped["DriverProfile | None"] = relationship(
        back_populates="user", uselist=False, lazy="selectin")
    vehicle: Mapped["Vehicle | None"] = relationship(
        back_populates="driver", uselist=False, lazy="selectin")
    roles: Mapped[list | None] = mapped_column(JSON, nullable=True)  # roles granted to the account; `role` is the ACTIVE one
    driver_application: Mapped["DriverApplication | None"] = relationship(
        "DriverApplication", primaryjoin="User.id == DriverApplication.user_id", foreign_keys="DriverApplication.user_id",
        uselist=False, lazy="selectin", viewonly=True)


class DriverProfile(Base):
    __tablename__ = "driver_profiles"
    gender: Mapped[str | None] = mapped_column(String(8), nullable=True)  # MALE | FEMALE, set at registration, changed by admin only
    license_issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    smoking_allowed: Mapped[bool] = mapped_column(Boolean, default=False)  # driver's car allows smoking
    daily_goal: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0, server_default="0")  # earnings goal per day (0 = none)
    debt_balance: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # owed to the company; deducted from payouts before any transfer
    tier_pending: Mapped[str | None] = mapped_column(String(30), nullable=True)  # premium_pending_payment while a premium link is open
    premium_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # premium driver while in the future
    premium_notified_days: Mapped[int | None] = mapped_column(Integer, nullable=True)  # last expiry reminder sent (7/3/1)
    # C-20261214-18 (migration 0057): plan chosen by PCC + suspension. While suspended premium_until = suspension time and the
    # time left is kept in premium_remaining_seconds; activate gives it back.
    premium_plan: Mapped[str | None] = mapped_column(String(20), nullable=True)
    premium_suspended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    premium_suspend_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    premium_remaining_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vip_status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # PENDING | REVIEW | APPROVED | REJECTED | SUSPENDED
    vip_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    vip_luxury: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # luxury car (current-year luxury earns the new-model fee)
    vip_blocked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # too many rejected / fraud applications
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    license_number_encrypted: Mapped[str] = mapped_column(Text)
    license_expiry_date: Mapped[date] = mapped_column(Date)
    license_document: Mapped[str | None] = mapped_column(String(255), nullable=True)
    license_document_back: Mapped[str | None] = mapped_column(String(255), nullable=True)
    has_open_corrections: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    driver_status: Mapped[str] = mapped_column(String(30), default=AccountStatus.PENDING_APPROVAL)
    payout_method: Mapped[str | None] = mapped_column(String(20), nullable=True)  # IBAN | BENEFITPAY
    payout_account_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    payout_holder_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_online: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    mode: Mapped[str] = mapped_column(String(10), default="OFF")  # OFF | NORMAL (offers, no location) | LIVE (offers + shares location)
    last_lat: Mapped[float | None] = mapped_column(Float, nullable=True)  # only while LIVE; cleared otherwise. No history is kept.
    last_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_location_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_speed_kmh: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_heading: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    user: Mapped[User] = relationship(back_populates="driver_profile")


class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    make: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(60))
    year: Mapped[int] = mapped_column(Integer)
    color: Mapped[str] = mapped_column(String(30))
    plate_number: Mapped[str] = mapped_column(String(20), unique=True)
    vehicle_type: Mapped[str] = mapped_column(String(30), default="SEDAN")
    vehicle_class: Mapped[str] = mapped_column(String(20), default="STANDARD", server_default="STANDARD")  # STANDARD | FAMILY | VIP
    seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    passenger_capacity: Mapped[int] = mapped_column(Integer)
    luggage_capacity: Mapped[int] = mapped_column(Integer, default=0)
    cargo_capacity_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    has_ac: Mapped[bool] = mapped_column(Boolean, default=True)
    is_comfortable: Mapped[bool] = mapped_column(Boolean, default=True)
    photos: Mapped[dict] = mapped_column(JSON, default=dict)  # front/back/left/right/interior/trunk
    vehicle_status: Mapped[str] = mapped_column(String(30), default=AccountStatus.PENDING_APPROVAL)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    driver: Mapped[User] = relationship(back_populates="vehicle")
    documents: Mapped[list["VehicleDocument"]] = relationship(lazy="selectin", order_by="VehicleDocument.id")


class VehicleDocument(Base):
    __tablename__ = "vehicle_documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), index=True)
    document_type: Mapped[str] = mapped_column(String(40))
    document_number: Mapped[str | None] = mapped_column(String(60), nullable=True)  # C-20261211-11
    file_path: Mapped[str] = mapped_column(String(255))
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    review_status: Mapped[str] = mapped_column(String(20), default=ReviewStatus.PENDING)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ServiceArea(Base):
    __tablename__ = "service_areas"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    # {"type":"polygon","points":[[lat,lng],...]} or {"type":"circle","center":[lat,lng],"radius_m":1500}
    boundary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)  # soft delete


class PromoCode(Base):
    """Percentage discount on the trip price, paid by the platform (driver earnings are unchanged)."""
    __tablename__ = "promo_codes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    percent: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    min_order_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    first_trip_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # welcome code: once per phone and per device
    max_discount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # cap on the discount amount


class ProfileChange(Base):
    """An admin-reviewed data change. kind=CORRECTION: admin asked the user to fix a field (status OPEN -> SUBMITTED ->
    ACCEPTED). kind=CHANGE: the user asked to change a sensitive field (PENDING_REVIEW -> ACCEPTED | REJECTED).
    The account is never locked by either; the new value is only applied when an admin accepts it."""
    __tablename__ = "profile_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))  # CORRECTION | CHANGE
    field: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Banner(Base):
    """Home-screen banner shown in the apps (admin managed)."""
    __tablename__ = "banners"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title_ar: Mapped[str] = mapped_column(String(160))
    title_en: Mapped[str | None] = mapped_column(String(160), nullable=True)
    subtitle_ar: Mapped[str | None] = mapped_column(String(300), nullable=True)
    subtitle_en: Mapped[str | None] = mapped_column(String(300), nullable=True)
    image_file_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bg_color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    action_type: Mapped[str] = mapped_column(String(10), default="NONE")  # NONE | URL | SCREEN
    action_value: Mapped[str | None] = mapped_column(String(300), nullable=True)
    audience: Mapped[str] = mapped_column(String(10), default="ALL")  # CUSTOMER | DRIVER | ALL
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SavedPlace(Base):
    __tablename__ = "saved_places"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    label: Mapped[str] = mapped_column(String(5))  # HOME | WORK | OTHER
    name: Mapped[str] = mapped_column(String(100))
    address: Mapped[str] = mapped_column(String(300))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AirportZone(Base):
    """Airport area (same boundary format as service areas). Trips starting or ending inside pay `fee` on top of the normal price."""
    __tablename__ = "airport_zones"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    boundary: Mapped[dict] = mapped_column(JSON)  # {"type":"circle","center":[lat,lng],"radius_m":2500} or polygon
    fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DriverServiceArea(Base):
    __tablename__ = "driver_service_areas"
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    service_area_id: Mapped[int] = mapped_column(ForeignKey("service_areas.id"), primary_key=True)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("customer_id", "client_request_id", name="uq_order_client_request"),
                      Index("ix_orders_status_created", "order_status", "created_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    service_area_id: Mapped[int | None] = mapped_column(ForeignKey("service_areas.id"), nullable=True)
    client_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # synthetic stress-test order
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # never deleted; before finance.count_from (C-20261214-03)
    service_type: Mapped[str] = mapped_column(String(20))
    pickup_address: Mapped[str] = mapped_column(String(300))
    pickup_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    pickup_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    destination_address: Mapped[str] = mapped_column(String(300))
    destination_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    destination_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    passenger_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vehicle_class: Mapped[str] = mapped_column(String(20), default="STANDARD", server_default="STANDARD")
    vip_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # Wasaly VIP: added to the customer total (+ new-model fee)
    vip_driver_share: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # part of vip_fee paid to the driver
    # Express ("fastest driver", owner 2026-12-15): fixed fee on top, 100% to the company; nearest driver first, no offer cap
    express: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    express_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    luggage_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cargo_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cargo_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cargo_size_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cargo_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    cargo_photo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    receiver_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    receiver_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    driver_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_status: Mapped[str] = mapped_column(String(30), default=OrderStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    driver_on_the_way_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    driver_arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    trip_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    trip_arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    actual_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="BHD")  # snapshot at creation
    currency_decimals: Mapped[int] = mapped_column(Integer, default=3)
    price_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit_duration_seconds: Mapped[int] = mapped_column(Integer)
    min_price: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    final_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # trip price (time based)
    base_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # time price before night surcharge
    night_enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # snapshot
    night_percent: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)  # snapshot
    night_start: Mapped[str] = mapped_column(String(5), default="00:00")  # snapshot (local time)
    night_end: Mapped[str] = mapped_column(String(5), default="06:00")  # snapshot (local time)
    night_applied: Mapped[bool] = mapped_column(Boolean, default=False)
    night_surcharge: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    est_distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)  # estimate shown before the trip (not used for pricing)
    est_duration_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # customer preferences (hard requirements for dispatch) + the fixed extras they cost, snapshotted at creation
    pickup_photo: Mapped[str | None] = mapped_column(String(120), nullable=True)  # driver proof: before start-trip
    pickup_photo_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    delivery_photo: Mapped[str | None] = mapped_column(String(120), nullable=True)  # driver proof: before arrived-at-destination
    delivery_photo_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    pref_ac: Mapped[bool] = mapped_column(Boolean, default=False)
    pref_smoking: Mapped[str] = mapped_column(String(12), default="ANY")  # ANY | ALLOWED | NOT_ALLOWED
    pref_driver_gender: Mapped[str] = mapped_column(String(8), default="ANY")  # ANY | FEMALE | MALE
    pref_large_car: Mapped[bool] = mapped_column(Boolean, default=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)  # scheduled trip: dispatch starts shortly before
    scheduled_fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0, server_default="0")
    cancel_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    cancel_fee_payer: Mapped[str | None] = mapped_column(String(10), nullable=True)  # CUSTOMER | DRIVER
    stops_fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0, server_default="0")
    preferred_driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)  # direct trip with a favourite driver
    choose_driver: Mapped[bool] = mapped_column(Boolean, default=True, server_default=false())  # customer picks among the drivers who respond
    price_increase_percent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0..max over the ORIGINAL estimate (raise / accepted counter-offer)
    price_increase_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # set at trip end
    promo_code: Mapped[str | None] = mapped_column(String(40), nullable=True)  # snapshot: later edits never change old orders
    promo_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    promo_fixed: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # fixed discount (referral code)
    promo_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # snapshot of the promo's discount cap
    referral_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # referral whose code was used on this order
    # unified services (Pickup / Freight / Recovery): fixed price agreed before booking; Rides keep time-based pricing
    service_code: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    vehicle_category_id: Mapped[int | None] = mapped_column(ForeignKey("vehicle_categories.id"), nullable=True)
    quote_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    agreed_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    corporate_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # corporate account billed monthly for this order
    service_details: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # dimensions, items, helpers, loading, vehicle info, equipment...
    extras_fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # airport + preference fees, part of the trip price
    extras_breakdown: Mapped[list] = mapped_column(JSON, default=list)
    is_outside_bahrain: Mapped[bool] = mapped_column(Boolean, default=False)  # destination outside the country boundary
    outside_driver_percent: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)  # snapshot
    outside_driver_cut: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    commission_type: Mapped[str] = mapped_column(String(10), default="PERCENT")  # snapshot
    commission_value: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # snapshot (% or fixed amount)
    commission_mode: Mapped[str] = mapped_column(String(10), default="DEDUCT")  # snapshot: DEDUCT | ADD
    commission: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # company profit
    customer_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # what the customer pays
    driver_earning: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # what the driver gets
    original_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    price_adjusted: Mapped[bool] = mapped_column(Boolean, default=False)
    payment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)  # TAP | BENEFITPAY (cash is not allowed)
    payment_status: Mapped[str] = mapped_column(String(24), default="UNPAID")
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    cancelled_by_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    customer: Mapped[User] = relationship(foreign_keys=[customer_id], lazy="selectin")
    driver: Mapped[User | None] = relationship(foreign_keys=[driver_id], lazy="selectin")


class OrderOffer(Base):
    __tablename__ = "order_offers"
    __table_args__ = (Index("ix_offer_driver_status", "driver_id", "offer_status"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    offered_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    offer_status: Mapped[str] = mapped_column(String(20), default=OfferStatus.PENDING)
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    order: Mapped[Order] = relationship(lazy="selectin")
    counter: Mapped["CounterOffer | None"] = relationship(lazy="selectin", uselist=False)


class CounterOffer(Base):
    """A driver asks for a higher price on an offer (percent over the ORIGINAL estimate); the customer accepts or rejects."""
    __tablename__ = "counter_offers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("order_offers.id"), unique=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    percent: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8), default="COUNTER", server_default="COUNTER")  # COUNTER = asks a higher price | ACCEPT = takes the request at the current price
    status: Mapped[str] = mapped_column(String(10), default="PENDING", index=True)  # PENDING | ACCEPTED | REJECTED | EXPIRED
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    old_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    new_status: Mapped[str] = mapped_column(String(30))
    changed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)  # NULL = system
    changed_by_role: Mapped[str] = mapped_column(String(20), default="SYSTEM")
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DriverWorkSession(Base):
    __tablename__ = "driver_work_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    online_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    offline_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    notification_type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(150))
    message: Mapped[str] = mapped_column(Text)
    related_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DeviceToken(Base):
    __tablename__ = "device_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token: Mapped[str] = mapped_column(String(300), unique=True)
    platform: Mapped[str] = mapped_column(String(20), default="android")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LiveActivityToken(Base):
    """iOS Live Activity push token for one user on one order (live order card)."""
    __tablename__ = "live_activity_tokens"
    __table_args__ = (UniqueConstraint("order_id", "user_id", name="uq_live_activity_order_user"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Payment(Base):
    """Money owed by a customer for an order or a subscription period. All money goes to the COMPANY account first."""
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    kind: Mapped[str] = mapped_column(String(15), default="ORDER")  # ORDER | SUBSCRIPTION
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), index=True, nullable=True)
    subscription_id: Mapped[int | None] = mapped_column(ForeignKey("subscriptions.id"), index=True, nullable=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 3))  # what the customer owes (customer_total), excluding gateway fee
    currency: Mapped[str] = mapped_column(String(3), default="BHD")
    currency_decimals: Mapped[int] = mapped_column(Integer, default=3)
    driver_amount: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # driver share, paid out after confirmation
    company_amount: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # company keeps (commission)
    wallet_amount: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0, server_default="0")  # paid from the customer wallet
    gateway_fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # Tap fee, paid by the customer
    charged_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # amount + gateway_fee (Tap)
    fee_category: Mapped[str | None] = mapped_column(String(10), nullable=True)  # BENEFIT / LOCAL / REGIONAL / GLOBAL (card type the customer chose)
    fee_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # percent, fixed, monthly share, VAT: what the customer was shown
    card_brand: Mapped[str | None] = mapped_column(String(30), nullable=True)  # what Tap reported after payment (VISA, MASTERCARD, AMERICAN_EXPRESS, BENEFIT...)
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)  # TAP | BENEFITPAY
    # UNPAID | PENDING_PAYMENT (Tap link issued) | PENDING_VERIFICATION (BenefitPay proof sent) | PAID | REJECTED | FAILED | REFUNDED | PARTIALLY_REFUNDED
    payment_status: Mapped[str] = mapped_column(String(24), default="UNPAID", index=True)
    transaction_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)  # Tap charge id / customer transfer ref
    tap_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    proof_file: Mapped[str | None] = mapped_column(String(255), nullable=True)  # BenefitPay screenshot
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    refunded_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # refunded through PCC/PPay (C-20261223-03)
    refunded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    customer: Mapped["User"] = relationship(foreign_keys=[customer_id], lazy="selectin")
    driver: Mapped["User | None"] = relationship(foreign_keys=[driver_id], lazy="selectin")
    order: Mapped["Order | None"] = relationship(foreign_keys=[order_id], lazy="selectin")
    subscription: Mapped["Subscription | None"] = relationship(foreign_keys=[subscription_id], lazy="selectin")
    transfer_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # Phoenix Pay fee paid by the customer (not Wasaly revenue)
    charged_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # amount + transfer fee actually charged


class DriverPayout(Base):
    """The driver's share, transferred from the company account after the payment is confirmed."""
    __tablename__ = "driver_payouts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), unique=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 3))  # what is actually transferred (after debt_offset)
    debt_offset: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)  # kept by the company against the driver's debt
    currency: Mapped[str] = mapped_column(String(3))
    currency_decimals: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(15), default="PENDING", index=True)  # PENDING | TRANSFERRED | FAILED | OFFSET
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)  # True = no real money moved
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    transferred_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    driver: Mapped["User"] = relationship(foreign_keys=[driver_id])
    payment: Mapped["Payment"] = relationship(foreign_keys=[payment_id])


class Subscription(Base):
    """Monthly subscription for a fixed route (work / business / school). Holder = an approved customer (individual or parent)."""
    __tablename__ = "subscriptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    service_area_id: Mapped[int | None] = mapped_column(ForeignKey("service_areas.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(15))  # WORK | BUSINESS | SCHOOL
    passenger_name: Mapped[str | None] = mapped_column(String(120), nullable=True)  # student / employee name
    school_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    passengers_count: Mapped[int] = mapped_column(Integer, default=1)
    pickup_address: Mapped[str] = mapped_column(String(300))
    pickup_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    pickup_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    destination_address: Mapped[str] = mapped_column(String(300))
    destination_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    destination_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    weekdays: Mapped[list] = mapped_column(JSON, default=list)  # 0=Monday .. 6=Sunday
    pickup_time: Mapped[str] = mapped_column(String(5), default="07:00")  # local time HH:MM
    return_trip: Mapped[bool] = mapped_column(Boolean, default=False)
    return_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # REQUESTED -> QUOTED (admin set price+driver) -> ACTIVE (paid) ; PAUSED / EXPIRED / CANCELLED / REJECTED
    status: Mapped[str] = mapped_column(String(15), default="REQUESTED", index=True)
    currency: Mapped[str] = mapped_column(String(3), default="BHD")
    currency_decimals: Mapped[int] = mapped_column(Integer, default=3)
    monthly_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # set by admin per route/distance
    commission_type: Mapped[str] = mapped_column(String(10), default="PERCENT")  # snapshot at quote time
    commission_value: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    commission_mode: Mapped[str] = mapped_column(String(10), default="ADD")
    customer_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    driver_earning: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    commission: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    paid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # C-20261211-11: contract issued by PCC (both parties accept before the subscription runs) + PCC receipts
    contract_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)
    contract_status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # issued | accepted
    contract_pdf_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    contract_parties: Mapped[list | None] = mapped_column(JSON, nullable=True)  # parties that accepted
    receipts: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [{receipt_no, file_key, amount, period}]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    driver: Mapped["User | None"] = relationship(foreign_keys=[driver_id], lazy="selectin")


class SubscriptionTrip(Base):
    __tablename__ = "subscription_trips"
    __table_args__ = (UniqueConstraint("subscription_id", "trip_date", "leg", name="uq_sub_trip"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    trip_date: Mapped[date] = mapped_column(Date, index=True)
    leg: Mapped[str] = mapped_column(String(8), default="GO")  # GO | RETURN
    scheduled_time: Mapped[str] = mapped_column(String(5))
    status: Mapped[str] = mapped_column(String(12), default="SCHEDULED")  # SCHEDULED | COMPLETED | MISSED | CANCELLED
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Complaint(Base):
    __tablename__ = "complaints"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    # COMPLAINT | DISPUTE | NO_SHOW_DRIVER | NO_SHOW_CUSTOMER | VEHICLE_BREAKDOWN | PASSWORD_RESET | DELETION_REQUEST
    type: Mapped[str] = mapped_column(String(30), default="COMPLAINT")
    subject: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="OPEN")
    admin_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    file_key: Mapped[str] = mapped_column(String(120), primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    original_name: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class UserDevice(Base):
    """A phone/tablet the user has used. Reported by the app at start-up (POST /api/app/open)."""
    __tablename__ = "user_devices"
    __table_args__ = (UniqueConstraint("user_id", "device_id", name="uq_user_device"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    device_id: Mapped[str] = mapped_column(String(100))  # app-generated install id
    platform: Mapped[str] = mapped_column(String(20), default="android")
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    os_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    locale: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    open_count: Mapped[int] = mapped_column(Integer, default=0)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LoginEvent(Base):
    __tablename__ = "login_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    new_device: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class LocationSnapshot(Base):
    """A position reported at an important moment (NOT continuous tracking). Needs the user's consent; auto-deleted."""
    __tablename__ = "location_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event: Mapped[str] = mapped_column(String(30))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class Rating(Base):
    """One rating per order per rater: the customer rates the driver, the driver rates the customer."""
    __tablename__ = "ratings"
    __table_args__ = (UniqueConstraint("order_id", "rater_id", name="uq_rating_order_rater"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    rater_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ratee_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    rater_role: Mapped[str] = mapped_column(String(20))
    stars: Mapped[int] = mapped_column(Integer)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AppErrorLog(Base):
    """Errors reported by the mobile apps (crashes, failed API calls, push/Firebase problems). Kept 30 days."""
    __tablename__ = "app_error_logs"
    __table_args__ = (Index("ix_app_error_level_created", "level", "created_at"),
                      Index("ix_app_error_user_created", "user_id", "created_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    platform: Mapped[str | None] = mapped_column(String(20), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    os_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    locale: Mapped[str | None] = mapped_column(String(20), nullable=True)
    level: Mapped[str] = mapped_column(String(10))  # fatal | error | warning
    source: Mapped[str] = mapped_column(String(40), index=True)
    error_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    stack: Mapped[str | None] = mapped_column(Text, nullable=True)
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AppOpenEvent(Base):
    __tablename__ = "app_open_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class SosAlert(Base):
    __tablename__ = "sos_alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    raised_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="OPEN", index=True)  # OPEN | ESCALATED | RESOLVED
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    escalated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(500), nullable=True)


class TripShare(Base):
    __tablename__ = "trip_shares"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    token: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class OrderStop(Base):
    __tablename__ = "order_stops"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    address: Mapped[str] = mapped_column(String(300))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="PENDING")  # PENDING | ARRIVED | DONE
    fee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Referral(Base):
    __tablename__ = "referrals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inviter_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    invitee_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="REGISTERED")  # REGISTERED | REWARDED | REVOKED
    reward_inviter: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    reward_invitee: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    rewarded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class WalletEntry(Base):
    __tablename__ = "wallet_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 3))  # + credit / - spend
    kind: Mapped[str] = mapped_column(String(20))  # REFERRAL_INVITER | REFERRAL_INVITEE | REVOKED | SPEND | REFUND | ADMIN_CREDIT | ADMIN_DEBIT
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # admin reason
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Partner(Base):
    """Company partner paid a monthly percentage of the company's net profit."""
    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    beneficiary_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tap_destination_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)  # soft delete (statements are kept)


class PartnerStatement(Base):
    """One row per partner per month. base = company net profit of the month, amount = base x percent."""
    __tablename__ = "partner_statements"
    __table_args__ = (UniqueConstraint("partner_id", "period", name="uq_partner_period"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    period: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM
    gross_commission: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    referral_cost: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    base_amount: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=0)
    status: Mapped[str] = mapped_column(String(10), default="PENDING", index=True)  # PENDING | PAID
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    paid_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    paid_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pay_method: Mapped[str | None] = mapped_column(String(10), nullable=True)  # MANUAL | TAP
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PartnerPayout(Base):
    """One transfer attempt of a partner statement (a FAILED attempt can be retried as a new row)."""
    __tablename__ = "partner_payouts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    statement_id: Mapped[int] = mapped_column(ForeignKey("partner_statements.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    status: Mapped[str] = mapped_column(String(15), default="PENDING", index=True)  # PENDING | TRANSFERRED | FAILED
    provider: Mapped[str] = mapped_column(String(10), default="TAP")
    provider_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    transferred_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Translation(Base):
    """UI text dictionary. `key` is the Arabic source text exactly as written in the app."""
    __tablename__ = "translations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(500), unique=True)
    ar: Mapped[str] = mapped_column(Text, default="")
    en: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AppEvent(Base):
    """Product analytics event sent by the apps (no personal data in props)."""
    __tablename__ = "app_events"
    __table_args__ = (Index("ix_app_events_name_created", "name", "created_at"),
                      Index("ix_app_events_user_created", "user_id", "created_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    role: Mapped[str] = mapped_column(String(10), default="GUEST")
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(60))
    screen: Mapped[str | None] = mapped_column(String(120), nullable=True)
    props: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    platform: Mapped[str | None] = mapped_column(String(10), nullable=True)
    client_ts: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DriverApplication(Base):
    """A customer applying to also drive. One row per user (resubmitting updates it)."""
    __tablename__ = "driver_applications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20), index=True, default="PENDING_REVIEW")  # PENDING_REVIEW | APPROVED | REJECTED | NEEDS_CORRECTION
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Passkey(Base):
    """WebAuthn credential (Face ID / fingerprint / screen lock). credential_id is base64url."""
    __tablename__ = "passkeys"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    credential_id: Mapped[str] = mapped_column(String(512), unique=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[list | None] = mapped_column(JSON, nullable=True)
    device_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class WhatsAppVerification(Base):
    __tablename__ = "whatsapp_verifications"
    __table_args__ = (Index("ix_whatsapp_verifications_phone_status_expiry", "phone", "status", "expires_at"),)

    verification_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    otp_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    token_issued_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class WhatsAppWebhookEvent(Base):
    __tablename__ = "whatsapp_webhook_events"

    provider_message_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatConversation(Base):
    __tablename__ = "chat_conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, index=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | model
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatAction(Base):
    """An action the AI assistant PROPOSED; it runs only after the user confirms it in the app (v23)."""
    __tablename__ = "chat_actions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    card: Mapped[dict] = mapped_column(JSON, default=dict)  # title, summary, details, danger (+ quote total for create_order)
    status: Mapped[str] = mapped_column(String(12), default="PENDING", index=True)  # PENDING | DONE | CANCELLED
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    executed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FraudFlag(Base):
    """A suspicious pattern found by the automatic scan on a driver (v24). Rule based, reviewed by an admin."""
    __tablename__ = "fraud_flags"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(30), index=True)
    severity: Mapped[str] = mapped_column(String(8))  # LOW | MEDIUM | HIGH
    summary: Mapped[str] = mapped_column(String(300))
    details: Mapped[dict] = mapped_column(JSON, default=dict)  # evidence: order ids, counts, customer ids
    status: Mapped[str] = mapped_column(String(10), default="OPEN", index=True)  # OPEN | CONFIRMED | DISMISSED
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class RefreshToken(Base):
    """Rotating refresh token (hashed). One row per issued token; a used token presented again = reuse -> the whole family is revoked."""
    __tablename__ = "refresh_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[str] = mapped_column(String(36), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_version: Mapped[int] = mapped_column(Integer)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phoenix_sid: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)  # C-20261209-38
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Merchant(Base):
    """A business (e.g. a Phoenix POS restaurant) that orders Wasaly drivers through the merchant API. Billed monthly, never pays cash."""
    __tablename__ = "merchants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # uuid
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="BH", server_default="BH")  # C-20261218-02
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)  # hidden CUSTOMER account that owns every order of this merchant
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    signing_secret_encrypted: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12), default="MERCHANT")  # MERCHANT / AGGREGATOR (delivery platforms) / SHIPPING (freight companies)
    pricing_mode: Mapped[str] = mapped_column(String(10), default="STANDARD")  # STANDARD = Wasaly delivery price, FIXED = fixed_fee per delivery, DISTANCE = base_fee + per_km * km (min fixed_fee)
    fixed_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    base_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    per_km: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=600)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    pid_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)  # Phoenix 360 owner account (login via Phoenix ID only)
    account_type: Mapped[str | None] = mapped_column(String(12), nullable=True)  # company | individual
    onboarding: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # values/billing/features from PCC (read-only data)
    trial_ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    slug: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True, index=True)  # public link / QR (C-20261208-13)
    slug_aliases: Mapped[list | None] = mapped_column(JSON, nullable=True)  # old slugs kept as permanent redirects
    # C-20261211-45: the company's OWN VAT for its own sales (never PCC tax.vat_enabled); off by default, on only with its VAT number
    vat_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    vat_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)  # percent, e.g. 10.00
    vat_number: Mapped[str | None] = mapped_column(String(40), nullable=True)


class MerchantKey(Base):
    """Extra API keys of a merchant (per environment / per system); each can be revoked on its own."""
    __tablename__ = "merchant_keys"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    is_sandbox: Mapped[bool] = mapped_column(Boolean, default=False)  # test key: simulated deliveries, no real orders or drivers
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MerchantDelivery(Base):
    __tablename__ = "merchant_deliveries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # uuid
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    external_ref: Mapped[str] = mapped_column(String(100), index=True)
    external_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sub_merchant_ref: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)  # restaurant / branch inside an aggregator
    sub_merchant_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    webhook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    items_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    order_total: Mapped[str | None] = mapped_column(String(20), nullable=True)
    quoted_price: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_status: Mapped[str] = mapped_column(String(20), default="searching")
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # when the food is/was ready (early dispatch)
    is_ready: Mapped[bool] = mapped_column(Boolean, default=False)
    cancel_fee: Mapped[str | None] = mapped_column(String(20), nullable=True)  # fee charged for a cancellation after a driver was assigned
    cancel_fee_payer: Mapped[str | None] = mapped_column(String(10), nullable=True)  # merchant | customer
    connect_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)  # Phoenix Connect order (C-20261216-05)
    hook_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)  # per-delivery Connect callback secret, never logged
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MerchantWebhookEvent(Base):
    """Outbox: signed status webhooks to the merchant, retried with backoff (1m, 5m, 30m, 2h)."""
    __tablename__ = "merchant_webhook_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # event_id (uuid)
    delivery_id: Mapped[str | None] = mapped_column(ForeignKey("merchant_deliveries.id"), index=True, nullable=True)
    merchant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # quote events (no delivery yet)
    quote_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    webhook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    raw_status: Mapped[str] = mapped_column(String(30))  # order status at the time of the event (or QUOTE_PRICED)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    state: Mapped[str] = mapped_column(String(10), default="PENDING", index=True)  # PENDING | SENT | FAILED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)


class ServiceCategory(Base):
    """RIDES | PICKUP | FREIGHT | RECOVERY. Each can be switched on/off independently by an admin."""
    __tablename__ = "service_categories"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name_ar: Mapped[str] = mapped_column(String(80))
    name_en: Mapped[str] = mapped_column(String(80))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # booking form hints, quote validity, rules


class VehicleCategory(Base):
    __tablename__ = "vehicle_categories"
    __table_args__ = (UniqueConstraint("service_code", "code", name="uq_vehicle_category"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_code: Mapped[str] = mapped_column(ForeignKey("service_categories.code"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name_ar: Mapped[str] = mapped_column(String(80))
    name_en: Mapped[str] = mapped_column(String(80))
    max_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    max_length_cm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_width_cm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_height_cm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    equipment: Mapped[list | None] = mapped_column(JSON, nullable=True)  # what this vehicle carries (e.g. winch, ramps, lift)
    price_multiplier: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PricingProfile(Base):
    """Independent, admin-editable price model per service. Commission fields are optional: empty = same as the Rides commission."""
    __tablename__ = "pricing_profiles"
    service_code: Mapped[str] = mapped_column(ForeignKey("service_categories.code"), primary_key=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    commission_type: Mapped[str | None] = mapped_column(String(10), nullable=True)
    commission_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    commission_mode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class ProviderCategory(Base):
    """A driver/provider authorised (after admin approval) for one service with one vehicle category."""
    __tablename__ = "provider_categories"
    __table_args__ = (UniqueConstraint("driver_id", "service_code", name="uq_provider_service"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    service_code: Mapped[str] = mapped_column(ForeignKey("service_categories.code"))
    vehicle_category_id: Mapped[int | None] = mapped_column(ForeignKey("vehicle_categories.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING_APPROVAL", index=True)  # PENDING_APPROVAL | APPROVED | REJECTED
    documents: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # permits / insurance file keys
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ServiceQuote(Base):
    """Price shown BEFORE confirmation. QUOTED -> ACCEPTED (order created) | DECLINED | EXPIRED. MANUAL_PENDING: an admin sets the price."""
    __tablename__ = "service_quotes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    service_code: Mapped[str] = mapped_column(ForeignKey("service_categories.code"))
    vehicle_category_id: Mapped[int | None] = mapped_column(ForeignKey("vehicle_categories.id"), nullable=True)
    request: Mapped[dict] = mapped_column(JSON)
    breakdown: Mapped[list | None] = mapped_column(JSON, nullable=True)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="BHD")
    status: Mapped[str] = mapped_column(String(16), default="QUOTED", index=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    admin_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Corporate(Base):
    """Business account: several employees book on one monthly statement, optional agreed discount and monthly credit limit."""
    __tablename__ = "corporates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    cr_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    business_type: Mapped[str | None] = mapped_column(String(40), nullable=True)  # MOVING / FREIGHT / RETAIL / WAREHOUSE / CONSTRUCTION / DEALERSHIP / CAR_RENTAL / FLEET / OTHER
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)  # corporate pricing, applied on the monthly statement
    monthly_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # credit ceiling per calendar month (UTC); null = unlimited
    account_manager: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phoenix_org_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)  # company account created from Phoenix ID (one company per org)
    name_ar: Mapped[str | None] = mapped_column(String(160), nullable=True)
    pickup_address: Mapped[str | None] = mapped_column(String(300), nullable=True)  # filled by the company inside Wasaly
    contact_person: Mapped[str | None] = mapped_column(String(120), nullable=True)
    billing_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CorporateMember(Base):
    __tablename__ = "corporate_members"
    __table_args__ = (UniqueConstraint("corporate_id", "user_id", name="uq_corporate_member"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    corporate_id: Mapped[int] = mapped_column(ForeignKey("corporates.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(12), default="EMPLOYEE")  # OWNER / MANAGER / EMPLOYEE
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MerchantLead(Base):
    """Merchant sign-up request from the public landing page."""
    __tablename__ = "merchant_leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    business: Mapped[str] = mapped_column(String(150))
    phone: Mapped[str] = mapped_column(String(30))
    phone_norm: Mapped[str] = mapped_column(String(30), index=True)
    area: Mapped[str | None] = mapped_column(String(100), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="NEW", index=True)  # NEW | CONTACTED | CONVERTED | REJECTED
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    marketing_opt_in: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class OpsFinding(Base):
    """What the AI operations manager noticed. It only suggests: nothing here changes money, bans or orders by itself."""
    __tablename__ = "ops_findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)  # NO_DRIVER / DRIVER_LATE / DRIVER_SILENT / LONG_TRIP / QUOTE_WAITING / PRICE_ANOMALY / DEMAND_SURGE
    severity: Mapped[str] = mapped_column(String(8), default="MEDIUM")  # LOW / MEDIUM / HIGH
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[str] = mapped_column(String(40), index=True)
    message: Mapped[str] = mapped_column(String(400))
    suggestion: Mapped[str | None] = mapped_column(String(600), nullable=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="OPEN", index=True)  # OPEN / ACKED / RESOLVED / DISMISSED
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OpsReport(Base):
    __tablename__ = "ops_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    period_start: Mapped[datetime] = mapped_column(UTCDateTime)
    period_end: Mapped[datetime] = mapped_column(UTCDateTime)
    metrics: Mapped[dict] = mapped_column(JSON)
    text_ar: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MerchantMember(Base):
    """Staff of a partner (platform / shipping company / business) who may use the partner portal. They log in with a normal Wasaly account."""
    __tablename__ = "merchant_members"
    __table_args__ = (UniqueConstraint("merchant_id", "user_id", name="uq_merchant_member"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(10), default="VIEWER")  # OWNER (team + keys + cancel) / MANAGER (cancel + invoices) / VIEWER (read only)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CommandLink(Base):
    """Single-row link to Phoenix Command & Control (PCC). The shared secret is encrypted at rest."""
    __tablename__ = "command_link"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key_id: Mapped[str] = mapped_column(String(60), default="phoenix-command")
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    allowed_ips: Mapped[str | None] = mapped_column(Text, nullable=True)
    command_url: Mapped[str] = mapped_column(String(300), default="https://phoenixsystems.online/control-api")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class OwnerConfig(Base):
    """Owner unified settings pushed from PCC (payment credentials, AI, tax, company). DB overrides .env; secrets encrypted."""
    __tablename__ = "owner_config"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class StressTestRun(Base):
    __tablename__ = "stress_test_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    size: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), index=True, default="RUNNING")
    started_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    abort_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class LegalAcceptance(Base):
    """Who accepted which legal document version (C-20261202-01). Texts live in PCC; only versions are stored here."""
    __tablename__ = "legal_acceptances"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    document: Mapped[str] = mapped_column(String(30))
    version: Mapped[str] = mapped_column(String(20))
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)


class Consent(Base):
    """Marketing opt-in per channel (email / sms / whatsapp). Never pre-checked; STOP / unsubscribe sets granted=False."""
    __tablename__ = "consents"
    __table_args__ = (UniqueConstraint("user_id", "channel", name="uq_consent_user_channel"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(12))
    granted: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(30), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DataExport(Base):
    """One-time, expiring 'export my data' link (only the token hash is stored)."""
    __tablename__ = "data_exports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    downloaded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class TenantEntitlement(Base):
    """Phoenix Store items unlocked by PCC for a tenant (tenant_ref: 'biz_<merchant id>' or 'u<user id>')."""
    __tablename__ = "tenant_entitlements"
    __table_args__ = (UniqueConstraint("tenant_ref", "item_key", name="uq_tenant_item"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_ref: Mapped[str] = mapped_column(String(64), index=True)
    item_key: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(12))  # addon | theme | qr | feature
    spec: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str | None] = mapped_column(String(30), nullable=True)
    invoice: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DriverPremiumPayment(Base):
    """Premium driver plan charge; paid on a PCC payment link (Phoenix Pay), confirmed by PCC."""
    __tablename__ = "driver_premium_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_key: Mapped[str] = mapped_column(String(20))
    months: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    vat: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    total: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    currency: Mapped[str] = mapped_column(String(3), default="BHD")
    link_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payment_link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(12), index=True)  # requested | paid | expired | failed | refunded | part_refund
    channel: Mapped[str | None] = mapped_column(String(12), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    receipt_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    receipt_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    refunded_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # refunded through PCC/PPay (C-20261223-03)
    refunded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    transfer_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    charged_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)


class VipApplication(Base):
    """Driver request to drive Wasaly VIP: photos checked by AI + fraud checks; admin decides the unclear ones."""
    __tablename__ = "vip_applications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    vehicle_id: Mapped[int | None] = mapped_column(ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=True)
    declared: Mapped[dict] = mapped_column(JSON, default=dict)  # make, model, year, color, plate_number at the time of the request
    photos: Mapped[dict] = mapped_column(JSON, default=dict)  # kind -> file_key
    captured_in_app: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), index=True)  # PENDING | APPROVED | REJECTED | REVIEW
    reason_codes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    fraud: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_luxury: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class VipPhotoHash(Base):
    __tablename__ = "vip_photo_hashes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("vip_applications.id", ondelete="CASCADE"), index=True)
    driver_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    dhash: Mapped[str] = mapped_column(String(16), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class VipReport(Base):
    """Customer report after a VIP trip: car not clean / no scent / no water."""
    __tablename__ = "vip_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    driver_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), unique=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class SanadLink(Base):
    """A driver or customer collected by Sanad (WhatsApp / web) and imported into Wasaly (owner 2026-12-05)."""
    __tablename__ = "sanad_links"
    __table_args__ = (UniqueConstraint("kind", "external_id", name="uq_sanad_kind_ext"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # driver | customer
    external_id: Mapped[str] = mapped_column(String(80))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # areas, working hours, verification flags, text places
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MerchantPromo(Base):
    """A merchant's own promo sheet for its own customers (C-20261209-18, paid add-on promo_sheet)."""
    __tablename__ = "merchant_promos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="discount")  # discount | ad | update
    title_en: Mapped[str] = mapped_column(String(120))
    title_ar: Mapped[str | None] = mapped_column(String(120), nullable=True)
    headline_en: Mapped[str] = mapped_column(String(120))
    headline_ar: Mapped[str | None] = mapped_column(String(120), nullable=True)
    summary_en: Mapped[str] = mapped_column(String(160))
    summary_ar: Mapped[str | None] = mapped_column(String(160), nullable=True)
    facts: Mapped[list | None] = mapped_column(JSON, nullable=True)  # max 4: {label_en, label_ar, value}
    cta_en: Mapped[str | None] = mapped_column(String(60), nullable=True)
    cta_ar: Mapped[str | None] = mapped_column(String(60), nullable=True)
    cta_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    color: Mapped[str | None] = mapped_column(String(9), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class VipCustomerPayment(Base):
    """Wasaly VIP customer subscription payment (C-20261211-11): Phoenix Pay link confirmed by PCC, ref vipc:<id>."""
    __tablename__ = "vip_customer_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    finance_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)  # before finance.count_from (C-20261214-03)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_key: Mapped[str] = mapped_column(String(24))
    months: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    total: Mapped[Decimal] = mapped_column(Numeric(10, 3))
    currency: Mapped[str] = mapped_column(String(3), default="BHD")
    link_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payment_link: Mapped[str | None] = mapped_column(String(300), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(12), index=True)  # requested | paid | expired
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    receipt_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    receipt_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    refunded_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # refunded through PCC/PPay (C-20261223-03)
    refunded_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class UxDay(Base):
    """One user's app experience for one Bahrain day (C-20261211-29), merged from app batches; sent to PCC only with consent."""
    __tablename__ = "ux_days"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_ux_user_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sent: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AnnouncementSeen(Base):
    """'What's new' announcements from PCC each user has already seen (C-20261217-01)."""
    __tablename__ = "announcement_seen"
    __table_args__ = (UniqueConstraint("user_id", "announcement_id", name="uq_announcement_seen"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    announcement_id: Mapped[str] = mapped_column(String(64))
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
