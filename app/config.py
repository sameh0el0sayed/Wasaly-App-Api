from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./dev.db"
    redis_url: str = ""  # e.g. redis://redis:6379/0 ; empty = no Redis (everything works from PostgreSQL)
    location_ttl_seconds: int = 120  # latest driver location in Redis
    location_db_flush_seconds: int = 15  # PostgreSQL gets the latest location at most this often per driver (when Redis is up)
    passkey_rp_id: str = "phoenixsystems.online"  # PASSKEY_RP_ID
    passkey_origins: str = "https://wasaly.phoenixsystems.online,https://phoenixsystems.online"  # PASSKEY_ORIGINS, comma list (+ android:apk-key-hash:<base64url sha256>)
    db_pool_size: int = 5  # per process: keep (workers x (pool_size + max_overflow)) within the PostgreSQL budget
    db_max_overflow: int = 3
    db_statement_timeout_ms: int = 30000
    secret_key: str = "dev-secret-change-me"
    fernet_key: str = ""  # empty -> derived from secret_key (dev only)
    access_token_minutes: int = 720
    upload_dir: str = "./storage"
    storage_backend: str = "cloudinary"  # cloudinary (default, nothing stored on the server) | local (dev/tests only)
    cloudinary_cloud_name: str = ""
    cloudinary_api_key: str = ""
    cloudinary_api_secret: str = ""
    cloudinary_folder: str = "wasaly"
    cloudinary_url: str = ""  # alternative: cloudinary://API_KEY:API_SECRET@CLOUD_NAME
    max_upload_mb: int = 8
    offer_ttl_seconds: int = 10  # business rule: fixed 10 seconds
    cors_origins: list[str] = ["*"]
    first_admin_phone: str = "+97300000000"
    first_admin_password: str = "ChangeMe!12345"
    first_admin_name: str = "Super Admin"
    run_background_tasks: bool = True
    app_env: str = "development"  # development | production (production refuses demo seed and default secrets)
    first_admin_must_change_password: bool = True
    # --- demo seed (development only): every value comes from .env, nothing is hard-coded ---
    seed_demo_data: bool = False
    seed_admin_phone: str = ""
    seed_admin_password: str = ""
    seed_admin_name: str = "Admin"
    seed_area_name: str = "Manama"
    seed_area_points: str = ""  # JSON: [[lat,lng],...]
    seed_customer_name: str = ""
    seed_customer_phone: str = ""
    seed_customer_cpr: str = ""
    seed_customer_password: str = ""
    seed_driver_name: str = ""
    seed_driver_phone: str = ""
    seed_driver_cpr: str = ""
    seed_driver_password: str = ""
    seed_driver_license: str = ""
    seed_driver_license_expiry: str = "2099-01-01"
    seed_driver_vehicle: str = ""  # JSON: {"make":..,"model":..,"year":..,"color":..,"plate_number":..,"passenger_capacity":..,"has_ac":true}
    seed_driver_payout_iban: str = ""
    seed_driver_gender: str = ""  # MALE | FEMALE
    seed_airport_name: str = ""
    seed_airport_boundary: str = ""  # JSON, e.g. {"type":"circle","center":[lat,lng],"radius_m":2500}
    seed_airport_fee: str = "0"
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    timezone: str = "Asia/Bahrain"
    public_base_url: str = "http://localhost:8000"  # used for Tap redirect/webhook URLs
    # C-20261208-16: the ONE public address of Wasaly (web at /, API at /api). Every link we hand out uses it.
    public_url: str = "https://wasaly.phoenixsystems.online"  # PUBLIC_URL
    root_path: str = ""  # ROOT_PATH: "" on wasaly.phoenixsystems.online (no path prefix)
    firebase_credentials_json: str = ""  # alternative for hosting platforms: the whole service-account JSON as an env value
    firebase_credentials: str = "secrets/firebase-service-account.json"  # path to the Firebase service-account JSON (FCM push). Empty = push disabled
    tap_secret_key: str = ""  # sk_test_... / sk_live_... from your Tap account
    tap_base_url: str = "https://api.tap.company/v2"
    payout_provider: str = "none"  # simulated | none | http  (see services/payouts.py); "none" = admin transfers manually and marks it done
    payout_http_url: str = ""
    payout_http_token: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.7-flash"
    gemini_timeout_seconds: float = 30.0
    gemini_thinking_level: str = "low"  # Gemini 3 models: low | medium | high
    chatbot_rate_limit: int = 10  # requests per user per minute
    ai_service_phone: str = ""
    ai_service_password: str = ""
    ai_service_base_url: str = "http://127.0.0.1:8000"
    ai_review_interval_seconds: int = 600
    ai_review_idle_seconds: int = 3600  # nothing new for this long -> sleep
    ai_review_sleep_seconds: int = 18000  # 5 hours
    ai_review_batch_size: int = 20
    whatsapp_business_number: str = ""  # digits only, international format, e.g. 973XXXXXXXX
    whatsapp_webhook_verify_token: str = ""
    whatsapp_app_secret: str = ""  # used only to validate incoming webhook signatures

    # --- GPS map matching: self-hosted OSRM + OpenStreetMap (no paid API, no per-request charge) ---
    map_matching_enabled: bool = False  # master switch; when false the API keeps the raw-GPS behaviour
    osrm_base_url: str = "http://127.0.0.1:5000"  # local OSRM container, never a public demo API
    osrm_timeout_seconds: float = 5.0
    osrm_match_workers: int = 2  # concurrent matching workers (rolling windows are batched)
    osrm_match_min_interval_seconds: float = 2.0  # per-driver throttle: at most one match request this often
    map_match_window_seconds: float = 30.0  # rolling GPS observation window sent to OSRM
    map_match_min_points: int = 2  # OSRM needs at least two observations
    map_match_max_points: int = 100  # hard cap per match request
    map_match_max_accuracy_m: float = 100.0  # a fix worse than this is degraded, never snapped confidently
    map_match_confidence_threshold: float = 0.45  # below this the raw validated fix is kept
    map_match_max_snap_distance_m: float = 120.0  # snapped point farther than this is rejected as a mismatch
    map_match_min_movement_m: float = 1.0  # below this the vehicle is considered stationary
    location_history_max_points: int = 60
    location_history_ttl_seconds: int = 300
    eta_enabled: bool = False  # live ETA from the self-hosted OSRM routing API
    eta_cache_seconds: int = 30  # do not re-route unchanged positions
    h3_resolution: int = 9  # ~170 m cells: driver proximity / road-state key


settings = Settings()
