from flask import Flask, render_template, request, jsonify, session, make_response, redirect, url_for, render_template_string, send_file
import logging
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
import secrets

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
import sqlite3
import os
from datetime import datetime, timedelta
import json
import requests
import time
import threading
import pytz
import csv
from io import StringIO
from requests.auth import HTTPBasicAuth
import hashlib
import pyotp
import qrcode
import base64

# ==================== AUTH CONFIGURATION ====================
# Available permissions
PERMISSIONS = {
    'view_dashboard': 'View dashboard and stats',
    'manage_boards': 'Add, edit, delete controller boards',
    'manage_doors': 'Configure doors and relays',
    'manage_users': 'Create, edit, delete access users',
    'manage_groups': 'Manage user groups',
    'manage_schedules': 'Create and manage schedules',
    'manage_temp_codes': 'Create temporary access codes',
    'emergency_control': 'Use emergency lockdown controls',
    'view_logs': 'View access logs',
    'manage_settings': 'Change system settings',
    '*': 'Full administrator access'
}

def get_auth_config():
    """Read authentication settings from add-on options"""
    try:
        if os.path.exists('/data/options.json'):
            with open('/data/options.json', 'r') as f:
                options = json.load(f)

                # Get admin users (new format)
                admin_users = options.get('admin_users', [])

                # Backward compatibility: if no admin_users, use old single user config
                if not admin_users:
                    admin_users = [{
                        'username': options.get('auth_username', 'admin'),
                        'password': options.get('auth_password', 'admin'),
                        'role': 'admin'
                    }]

                # Get roles configuration
                roles = options.get('roles', {
                    'admin': ['*'],
                    'manager': ['view_dashboard', 'manage_users', 'manage_groups', 'manage_doors', 'manage_schedules', 'manage_temp_codes', 'view_logs'],
                    'operator': ['view_dashboard', 'manage_temp_codes', 'emergency_control', 'view_logs'],
                    'viewer': ['view_dashboard', 'view_logs']
                })

                return {
                    'enabled': options.get('auth_enabled', True),
                    'remember_days': options.get('remember_days', 30),
                    'totp_enabled': options.get('totp_enabled', False),
                    'admin_users': admin_users,
                    'roles': roles
                }
    except Exception as e:
        print(f"⚠️  Could not read auth config: {e}")

    # Default config
    return {
        'enabled': True,
        'remember_days': 30,
        'totp_enabled': False,
        'admin_users': [{'username': 'admin', 'password': 'admin', 'role': 'admin'}],
        'roles': {
            'admin': ['*'],
            'manager': ['view_dashboard', 'manage_users', 'manage_groups', 'manage_doors', 'manage_schedules', 'manage_temp_codes', 'view_logs'],
            'operator': ['view_dashboard', 'manage_temp_codes', 'emergency_control', 'view_logs'],
            'viewer': ['view_dashboard', 'view_logs']
        }
    }

AUTH_CONFIG = get_auth_config()

def get_user_by_username(username):
    """Find a user by username"""
    for user in AUTH_CONFIG.get('admin_users', []):
        if user.get('username') == username:
            return user
    return None

def get_user_permissions(user):
    """Get list of permissions for a user"""
    if not user:
        return []

    permissions = []

    # Get permissions from role
    role = user.get('role')
    if role:
        role_perms = AUTH_CONFIG.get('roles', {}).get(role, [])
        permissions.extend(role_perms)

    # Get direct permissions
    direct_perms = user.get('permissions', [])
    permissions.extend(direct_perms)

    # Remove duplicates
    return list(set(permissions))

def has_permission(user_permissions, required_permission):
    """Check if user has a specific permission"""
    if '*' in user_permissions:
        return True
    return required_permission in user_permissions

def require_permission(permission):
    """Decorator to require a specific permission for an endpoint"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # Check if logged in
            if not session.get('logged_in'):
                return jsonify({'success': False, 'message': 'Authentication required'}), 401

            # Get user permissions from session
            user_permissions = session.get('permissions', [])

            # Check permission
            if not has_permission(user_permissions, permission):
                logger.warning(f"⛔ Permission denied: {session.get('username')} tried to access {permission}")
                return jsonify({
                    'success': False,
                    'message': f'Permission denied. Required: {permission}'
                }), 403

            return f(*args, **kwargs)
        return decorated_function
    return decorator

def get_current_admin_user():
    """Get the currently logged in admin username"""
    return session.get('username', 'system')

def log_admin_action(action_type, details, target_name=None):
    """Log an admin action to the access logs for audit trail"""
    try:
        admin_user = get_current_admin_user()
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO access_logs (user_id, user_name, door_id, door_name, access_type, access_granted, details)
            VALUES (NULL, ?, NULL, ?, ?, 1, ?)
        ''', (admin_user, target_name or 'System', action_type, details))
        conn.commit()
        conn.close()
        logger.info(f"📝 Audit: [{admin_user}] {action_type}: {details}")
    except Exception as e:
        logger.error(f"❌ Failed to log admin action: {e}")

# ==================== TOTP CONFIGURATION (PER-USER) ====================
TOTP_SECRETS_FILE = '/data/.totp_secrets.json'

def load_totp_secrets():
    """Load all user TOTP secrets from file"""
    try:
        if os.path.exists(TOTP_SECRETS_FILE):
            with open(TOTP_SECRETS_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        logger.error(f"❌ Error loading TOTP secrets: {e}")
    return {}

def save_totp_secrets(secrets):
    """Save all user TOTP secrets to file"""
    try:
        with open(TOTP_SECRETS_FILE, 'w') as f:
            json.dump(secrets, f)
    except Exception as e:
        logger.error(f"❌ Error saving TOTP secrets: {e}")

def get_or_create_user_totp_secret(username):
    """Get or create TOTP secret for a specific user"""
    try:
        secrets = load_totp_secrets()

        if username in secrets and secrets[username]:
            return secrets[username]

        # Generate new secret for this user
        secret = pyotp.random_base32()
        secrets[username] = secret
        save_totp_secrets(secrets)
        logger.info(f"🔐 Generated new TOTP secret for user '{username}'")
        return secret
    except Exception as e:
        logger.error(f"❌ Error with TOTP secret for {username}: {e}")
        return pyotp.random_base32()

def verify_user_totp(username, code):
    """Verify a TOTP code for a specific user"""
    try:
        secret = get_or_create_user_totp_secret(username)
        totp = pyotp.TOTP(secret)
        # Allow 1 period tolerance for clock drift
        return totp.verify(code, valid_window=1)
    except Exception as e:
        logger.error(f"❌ TOTP verification error for {username}: {e}")
        return False

def get_user_totp_qr_code(username):
    """Generate QR code for a specific user's authenticator app setup"""
    try:
        secret = get_or_create_user_totp_secret(username)
        totp = pyotp.TOTP(secret)

        # Create provisioning URI
        uri = totp.provisioning_uri(
            name=username,
            issuer_name="Access Control System"
        )

        # Generate QR code
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(uri)
        qr.make(fit=True)

        # Create image
        img = qr.make_image(fill_color="black", back_color="white")

        # Convert to base64
        from io import BytesIO
        buffer = BytesIO()
        img.save(buffer, format='PNG')
        buffer.seek(0)

        img_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')
        return img_base64, secret
    except Exception as e:
        logger.error(f"❌ Error generating QR code for {username}: {e}")
        return None, None

def is_user_totp_enabled(username):
    """Check if TOTP is enabled for a specific user"""
    user = get_user_by_username(username)
    if user:
        return user.get('totp_enabled', False)
    return False

# ==================== TRUSTED DEVICE MANAGEMENT ====================
TRUSTED_DEVICES_FILE = '/data/trusted_devices.json'
TRUSTED_DEVICE_DAYS = 7

def load_trusted_devices():
    """Load trusted devices from file"""
    try:
        if os.path.exists(TRUSTED_DEVICES_FILE):
            with open(TRUSTED_DEVICES_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        logger.error(f"❌ Error loading trusted devices: {e}")
    return {}

def save_trusted_devices(devices):
    """Save trusted devices to file"""
    try:
        with open(TRUSTED_DEVICES_FILE, 'w') as f:
            json.dump(devices, f)
    except Exception as e:
        logger.error(f"❌ Error saving trusted devices: {e}")

def create_trusted_device_token():
    """Create a new trusted device token"""
    import secrets
    token = secrets.token_urlsafe(32)
    expiry = (datetime.now() + timedelta(days=TRUSTED_DEVICE_DAYS)).isoformat()

    devices = load_trusted_devices()
    devices[token] = {'expiry': expiry, 'created': datetime.now().isoformat()}

    # Clean up expired tokens while we're here
    clean_expired_devices(devices)
    save_trusted_devices(devices)

    logger.info(f"🔐 Created trusted device token (expires in {TRUSTED_DEVICE_DAYS} days)")
    return token

def verify_trusted_device(token):
    """Verify if a device token is valid and not expired"""
    if not token:
        return False

    devices = load_trusted_devices()
    if token not in devices:
        return False

    try:
        expiry = datetime.fromisoformat(devices[token]['expiry'])
        if datetime.now() > expiry:
            # Token expired, remove it
            del devices[token]
            save_trusted_devices(devices)
            logger.info("🔐 Trusted device token expired")
            return False
        return True
    except Exception as e:
        logger.error(f"❌ Error verifying trusted device: {e}")
        return False

def clean_expired_devices(devices):
    """Remove expired device tokens"""
    now = datetime.now()
    expired = [token for token, data in devices.items()
               if datetime.fromisoformat(data['expiry']) < now]
    for token in expired:
        del devices[token]
    if expired:
        logger.info(f"🧹 Cleaned up {len(expired)} expired device tokens")

# Generate a password version hash - changes when password changes
def get_password_version():
    """Generate a hash of all user credentials - used to invalidate sessions on password change"""
    # Hash all user credentials together
    admin_users = AUTH_CONFIG.get('admin_users', [])
    password_parts = []
    for user in admin_users:
        password_parts.append(f"{user.get('username', '')}:{user.get('password', '')}")
    password_string = '|'.join(sorted(password_parts))  # Sort for consistent ordering
    return hashlib.sha256(password_string.encode()).hexdigest()[:16]

# ✅ NEW: Persistent password version to prevent false "password changed" warnings
PASSWORD_VERSION_FILE = '/data/password_version.txt'

def get_or_create_password_version():
    """Get persistent password version"""
    current_hash = get_password_version()
    
    try:
        if os.path.exists(PASSWORD_VERSION_FILE):
            with open(PASSWORD_VERSION_FILE, 'r') as f:
                stored_hash = f.read().strip()
                
            # If password actually changed, update the file
            if stored_hash != current_hash:
                logger.info("🔐 Password changed - invalidating sessions")
                with open(PASSWORD_VERSION_FILE, 'w') as f:
                    f.write(current_hash)
                return current_hash
            else:
                return stored_hash
        else:
            # First time - create file
            with open(PASSWORD_VERSION_FILE, 'w') as f:
                f.write(current_hash)
            return current_hash
    except Exception as e:
        logger.warning(f"Could not read password version: {e}")
        return current_hash

PASSWORD_VERSION = get_or_create_password_version()

# ==================== FLASK APP INITIALIZATION ====================
# Get base directory for templates
basedir = os.path.abspath(os.path.dirname(__file__))

# Create Flask app with explicit template folder
app = Flask(__name__,
            template_folder=os.path.join(basedir, 'templates'))

# Database path
DB_PATH = '/data/access_control.db'

# ==================== SECRET KEY (Persistent) ====================
# Use a persistent secret key so sessions survive restarts
SECRET_KEY_FILE = '/data/.flask_secret_key'
if os.path.exists(SECRET_KEY_FILE):
    with open(SECRET_KEY_FILE, 'r') as f:
        app.secret_key = f.read().strip()
    logger.info("🔑 Loaded existing secret key")
else:
    app.secret_key = secrets.token_hex(32)
    with open(SECRET_KEY_FILE, 'w') as f:
        f.write(app.secret_key)
    logger.info("🔑 Generated new secret key")

# ==================== INGRESS SUPPORT ====================
# Get ingress path from environment
INGRESS_PATH = os.environ.get('INGRESS_PATH', '')

# Apply ingress prefix to all routes
if INGRESS_PATH:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Update static/template paths
    app.config['APPLICATION_ROOT'] = INGRESS_PATH

    logger.info(f"🔗 Ingress enabled: {INGRESS_PATH}")

# ==================== SESSION COOKIE CONFIG ====================
# Configure session cookies to work with Home Assistant ingress
app.config['SESSION_COOKIE_PATH'] = '/'
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = False  # Set True if using HTTPS only

# ==================== AUTHENTICATION HELPERS ====================
def login_required(f):
    """Decorator to require login for routes"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not AUTH_CONFIG['enabled']:
            return f(*args, **kwargs)
        
        # Check session
        if 'logged_in' not in session:
            return jsonify({'error': 'Authentication required', 'login_required': True}), 401
        
        # Check password version (invalidate if password changed)
        if session.get('password_version') != PASSWORD_VERSION:
            session.clear()
            return jsonify({'error': 'Session expired (password changed)', 'login_required': True}), 401
        
        return f(*args, **kwargs)
    return decorated_function

def get_current_user():
    """Get currently logged in username"""
    return session.get('username', 'System')

def init_admin_user():
    """Initialize default admin user from config"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT id FROM admin_users WHERE username = ?', (AUTH_CONFIG['username'],))
        if not cursor.fetchone():
            password_hash = generate_password_hash(AUTH_CONFIG['password'])
            cursor.execute('''
                INSERT INTO admin_users (username, password_hash, role)
                VALUES (?, ?, 'admin')
            ''', (AUTH_CONFIG['username'], password_hash))
            conn.commit()
            print(f"✅ Admin user '{AUTH_CONFIG['username']}' created")
        else:
            # Update password if changed in config
            password_hash = generate_password_hash(AUTH_CONFIG['password'])
            cursor.execute('''
                UPDATE admin_users 
                SET password_hash = ?
                WHERE username = ?
            ''', (password_hash, AUTH_CONFIG['username']))
            conn.commit()
    except Exception as e:
        print(f"⚠️  Error initializing admin user: {e}")
    finally:
        if conn:
            conn.close()

# ==================== TIMEZONE CONFIGURATION ====================
def get_timezone_from_config():
    """Read timezone from add-on options"""
    try:
        if os.path.exists('/data/options.json'):
            with open('/data/options.json', 'r') as f:
                options = json.load(f)
                return options.get('timezone', 'America/New_York')
    except Exception as e:
        print(f"⚠️  Could not read timezone from config: {e}")

    return os.environ.get('TZ', 'America/New_York')

def get_resync_interval_seconds():
    """Read the periodic board auto-resync interval (hours) from add-on options.
    Default 2 hours. Clamped to a sane 1..168 hour range."""
    hours = 2
    try:
        if os.path.exists('/data/options.json'):
            with open('/data/options.json', 'r') as f:
                options = json.load(f)
                hours = options.get('resync_interval_hours', 2)
    except Exception as e:
        print(f"⚠️  Could not read resync_interval_hours from config: {e}")
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        hours = 2
    hours = max(1, min(168, hours))  # clamp 1h .. 7 days
    return hours * 3600

# Set timezone
TIMEZONE = get_timezone_from_config()
os.environ['TZ'] = TIMEZONE

try:
    time.tzset()
except:
    pass

try:
    LOCAL_TZ = pytz.timezone(TIMEZONE)
    print(f"🕐 Timezone set to: {TIMEZONE}")
except Exception as e:
    print(f"⚠️  Invalid timezone '{TIMEZONE}', using UTC")
    LOCAL_TZ = pytz.UTC
    TIMEZONE = 'UTC'

# ==================== TIMEZONE HELPER FUNCTIONS ====================
def get_local_timestamp():
    """Get current timestamp in local timezone"""
    return datetime.now(LOCAL_TZ)

def format_timestamp_for_db(dt=None):
    """Format datetime for database storage (ISO format)"""
    if dt is None:
        dt = get_local_timestamp()
    return dt.isoformat()

def format_timestamp_for_display(timestamp_str):
    """Convert database timestamp to display format in local timezone"""
    try:
        if not timestamp_str:
            return 'N/A'
        
        dt = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
        
        if dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        
        local_dt = dt.astimezone(LOCAL_TZ)
        
        return local_dt.strftime('%Y-%m-%d %I:%M:%S %p')
    except Exception as e:
        return str(timestamp_str)

def get_db():
    """Get database connection with proper settings to prevent locks"""
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA busy_timeout = 30000')
    return conn

def migrate_database():
    """Migrate old database schema to new schema"""
    print("🔄 Checking for database migrations...")
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        # Check users table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
        if cursor.fetchone():
            cursor.execute("PRAGMA table_info(users)")
            columns = [col[1] for col in cursor.fetchall()]
            
            if 'valid_from' not in columns:
                print("  ➕ Adding valid_from column...")
                cursor.execute("ALTER TABLE users ADD COLUMN valid_from DATE")
                
            if 'valid_until' not in columns:
                print("  ➕ Adding valid_until column...")
                cursor.execute("ALTER TABLE users ADD COLUMN valid_until DATE")
                
            if 'notes' not in columns:
                print("  ➕ Adding notes column...")
                cursor.execute("ALTER TABLE users ADD COLUMN notes TEXT")
        
        # Check boards table for emergency fields
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='boards'")
        if cursor.fetchone():
            cursor.execute("PRAGMA table_info(boards)")
            columns = [col[1] for col in cursor.fetchall()]
            
            if 'emergency_mode' not in columns:
                print("  ➕ Adding emergency_mode column...")
                cursor.execute("ALTER TABLE boards ADD COLUMN emergency_mode TEXT DEFAULT NULL")
                
            if 'emergency_activated_at' not in columns:
                print("  ➕ Adding emergency_activated_at column...")
                cursor.execute("ALTER TABLE boards ADD COLUMN emergency_activated_at TIMESTAMP")
                
            if 'emergency_activated_by' not in columns:
                print("  ➕ Adding emergency_activated_by column...")
                cursor.execute("ALTER TABLE boards ADD COLUMN emergency_activated_by TEXT")
                
            if 'emergency_auto_reset_at' not in columns:
                print("  ➕ Adding emergency_auto_reset_at column...")
                cursor.execute("ALTER TABLE boards ADD COLUMN emergency_auto_reset_at TIMESTAMP")
        
        # Check doors table for emergency fields
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='doors'")
        if cursor.fetchone():
            cursor.execute("PRAGMA table_info(doors)")
            columns = [col[1] for col in cursor.fetchall()]
            
            if 'emergency_override' not in columns:
                print("  ➕ Adding emergency_override column...")
                cursor.execute("ALTER TABLE doors ADD COLUMN emergency_override TEXT DEFAULT NULL")
                
            if 'emergency_override_at' not in columns:
                print("  ➕ Adding emergency_override_at column...")
                cursor.execute("ALTER TABLE doors ADD COLUMN emergency_override_at TIMESTAMP")
        
        # Admin users table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='admin_users'")
        if not cursor.fetchone():
            print("  ➕ Creating admin_users table...")
            cursor.execute("""
                CREATE TABLE admin_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT DEFAULT 'admin',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_login TIMESTAMP
                )
            """)
        
        # Temporary codes table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='temp_codes'")
        if not cursor.fetchone():
            print("  ➕ Creating temp_codes table...")
            cursor.execute("""
                CREATE TABLE temp_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    description TEXT,
                    active BOOLEAN DEFAULT 1,
                    
                    usage_type TEXT NOT NULL CHECK(usage_type IN ('one_time', 'limited', 'unlimited')),
                    max_uses INTEGER DEFAULT 1,
                    current_uses INTEGER DEFAULT 0,
                    
                    time_type TEXT NOT NULL CHECK(time_type IN ('hours', 'date_range', 'permanent')),
                    valid_hours INTEGER,
                    valid_from TIMESTAMP,
                    valid_until TIMESTAMP,
                    last_activated_at TIMESTAMP,
                    
                    access_method TEXT DEFAULT 'doors' CHECK(access_method IN ('doors', 'groups')),
                    created_by TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_used_at TIMESTAMP,
                    last_used_door TEXT,
                    notes TEXT
                )
            """)
        
        # Temp code doors table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='temp_code_doors'")
        if not cursor.fetchone():
            print("  ➕ Creating temp_code_doors table...")
            cursor.execute("""
                CREATE TABLE temp_code_doors (
                    temp_code_id INTEGER NOT NULL,
                    door_id INTEGER NOT NULL,
                    FOREIGN KEY (temp_code_id) REFERENCES temp_codes(id) ON DELETE CASCADE,
                    FOREIGN KEY (door_id) REFERENCES doors(id) ON DELETE CASCADE,
                    PRIMARY KEY (temp_code_id, door_id)
                )
            """)
        
        # Temp code groups table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='temp_code_groups'")
        if not cursor.fetchone():
            print("  ➕ Creating temp_code_groups table...")
            cursor.execute("""
                CREATE TABLE temp_code_groups (
                    temp_code_id INTEGER NOT NULL,
                    group_id INTEGER NOT NULL,
                    FOREIGN KEY (temp_code_id) REFERENCES temp_codes(id) ON DELETE CASCADE,
                    FOREIGN KEY (group_id) REFERENCES access_groups(id) ON DELETE CASCADE,
                    PRIMARY KEY (temp_code_id, group_id)
                )
            """)
        
        # Add temp code fields to access_logs if missing
        cursor.execute("PRAGMA table_info(access_logs)")
        columns = [col[1] for col in cursor.fetchall()]
        
        if 'temp_code_id' not in columns:
            print("  ➕ Adding temp_code_id to access_logs...")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN temp_code_id INTEGER")
        
        if 'temp_code_name' not in columns:
            print("  ➕ Adding temp_code_name to access_logs...")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN temp_code_name TEXT")
        
        if 'temp_code_usage_count' not in columns:
            print("  ➕ Adding temp_code_usage_count to access_logs...")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN temp_code_usage_count INTEGER")
        
        if 'temp_code_remaining' not in columns:
            print("  ➕ Adding temp_code_remaining to access_logs...")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN temp_code_remaining TEXT")

        if 'user_name' not in columns:
            print("  ➕ Adding user_name to access_logs...")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN user_name TEXT")

        cursor.execute("PRAGMA table_info(access_logs)")
        access_logs_info = cursor.fetchall()
        
        door_id_column = next((col for col in access_logs_info if col[1] == 'door_id'), None)
        
        if door_id_column and door_id_column[3] == 1:  # col[3] is 'notnull' field
            print("  🔧 Fixing door_id NOT NULL constraint in access_logs...")
            
            # Create new table with corrected schema
            cursor.execute("""
                CREATE TABLE access_logs_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    board_name TEXT,
                    door_id INTEGER,
                    door_name TEXT,
                    user_id INTEGER,
                    user_name TEXT,
                    credential TEXT,
                    credential_type TEXT,
                    access_granted BOOLEAN,
                    reason TEXT,
                    temp_code_id INTEGER,
                    temp_code_name TEXT,
                    temp_code_usage_count INTEGER,
                    temp_code_remaining TEXT
                )
            """)
            
            # Copy data from old table
            cursor.execute("""
                INSERT INTO access_logs_new 
                SELECT * FROM access_logs
            """)
            
            # Drop old table and rename
            cursor.execute("DROP TABLE access_logs")
            cursor.execute("ALTER TABLE access_logs_new RENAME TO access_logs")
            
            print("  ✅ door_id constraint fixed")

        # ==================== SCHEDULE TEMPLATES MIGRATION ====================
        # Schedule templates table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schedule_templates'")
        if not cursor.fetchone():
            print("  ➕ Creating schedule_templates table...")
            cursor.execute("""
                CREATE TABLE schedule_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
        
        # Schedule template slots table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schedule_template_slots'")
        if not cursor.fetchone():
            print("  ➕ Creating schedule_template_slots table...")
            cursor.execute("""
                CREATE TABLE schedule_template_slots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    template_id INTEGER NOT NULL,
                    day_of_week INTEGER NOT NULL,
                    start_time TIME NOT NULL,
                    end_time TIME NOT NULL,
                    mode TEXT NOT NULL CHECK(mode IN ('unlock', 'controlled', 'locked')),
                    priority INTEGER DEFAULT 0,
                    FOREIGN KEY (template_id) REFERENCES schedule_templates(id) ON DELETE CASCADE
                )
            """)
        
        # Door template assignments table
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='door_template_assignments'")
        if not cursor.fetchone():
            print("  ➕ Creating door_template_assignments table...")
            cursor.execute("""
                CREATE TABLE door_template_assignments (
                    door_id INTEGER NOT NULL,
                    template_id INTEGER NOT NULL,
                    FOREIGN KEY (door_id) REFERENCES doors(id) ON DELETE CASCADE,
                    FOREIGN KEY (template_id) REFERENCES schedule_templates(id) ON DELETE CASCADE,
                    PRIMARY KEY (door_id, template_id)
                )
            """)
        
        conn.commit()
        print("  ✅ Migration completed")
    except Exception as e:
        print(f"  ⚠️  Migration: {e}")
    finally:
        if conn:
            conn.close()


def upgrade_database():
    """Add missing columns for temp code support and other migrations"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()

        # Check if columns exist in access_logs
        cursor.execute("PRAGMA table_info(access_logs)")
        columns = [col[1] for col in cursor.fetchall()]

        if 'user_id' not in columns:
            logger.info("🔧 Adding user_id column to access_logs")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN user_id INTEGER")

        if 'credential_type' not in columns:
            logger.info("🔧 Adding credential_type column to access_logs")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN credential_type TEXT")

        # Add access_type column for admin action logging
        if 'access_type' not in columns:
            logger.info("🔧 Adding access_type column to access_logs")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN access_type TEXT")

        # Add details column for admin action details
        if 'details' not in columns:
            logger.info("🔧 Adding details column to access_logs")
            cursor.execute("ALTER TABLE access_logs ADD COLUMN details TEXT")

        # Check if unlock_duration column exists in doors table
        cursor.execute("PRAGMA table_info(doors)")
        door_columns = [col[1] for col in cursor.fetchall()]

        if 'unlock_duration' not in door_columns:
            logger.info("🔧 Adding unlock_duration column to doors")
            cursor.execute("ALTER TABLE doors ADD COLUMN unlock_duration INTEGER DEFAULT 3000")

        # Check if mac_address column exists in boards table
        cursor.execute("PRAGMA table_info(boards)")
        board_columns = [col[1] for col in cursor.fetchall()]

        if 'mac_address' not in board_columns:
            logger.info("🔧 Adding mac_address column to boards")
            cursor.execute("ALTER TABLE boards ADD COLUMN mac_address TEXT")
            # Create unique index separately (SQLite doesn't allow UNIQUE in ALTER TABLE)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_boards_mac_address ON boards(mac_address)")

        conn.commit()
        logger.info("✅ Database upgrade complete")
    except Exception as e:
        logger.error(f"❌ Error upgrading database: {e}")
        conn.rollback()
    finally:
        if conn:
            conn.close()

def init_db():
    """Initialize database with complete schema"""
    print("🔧 Initializing database...")
    conn = get_db()
    cursor = conn.cursor()
    
    # Boards table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS boards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            ip_address TEXT NOT NULL,
            mac_address TEXT UNIQUE,
            door1_name TEXT NOT NULL,
            door2_name TEXT NOT NULL,
            online BOOLEAN DEFAULT 0,
            last_seen TIMESTAMP,
            last_sync TIMESTAMP,
            emergency_mode TEXT DEFAULT NULL,
            emergency_activated_at TIMESTAMP,
            emergency_activated_by TEXT,
            emergency_auto_reset_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Boards table created")

    # Pending boards table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pending_boards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ip_address TEXT NOT NULL UNIQUE,
            mac_address TEXT NOT NULL,
            board_name TEXT NOT NULL,
            door1_name TEXT NOT NULL,
            door2_name TEXT NOT NULL,
            first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Pending boards table created")
    
    # Doors table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS doors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            board_id INTEGER NOT NULL,
            door_number INTEGER NOT NULL,
            name TEXT NOT NULL,
            relay_endpoint TEXT NOT NULL,
            unlock_duration INTEGER DEFAULT 3000,
            emergency_override TEXT DEFAULT NULL,
            emergency_override_at TIMESTAMP,
            FOREIGN KEY (board_id) REFERENCES boards(id) ON DELETE CASCADE,
            UNIQUE(board_id, door_number)
        )
    ''')
    print("  ✅ Doors table created")
    
    # Users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            active BOOLEAN DEFAULT 1,
            valid_from DATE,
            valid_until DATE,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Users table created")
    
    # User cards table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            card_number TEXT NOT NULL,
            card_format TEXT DEFAULT 'wiegand26',
            active BOOLEAN DEFAULT 1,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')
    print("  ✅ User cards table created")
    
    # User PINs table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_pins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            pin TEXT NOT NULL,
            active BOOLEAN DEFAULT 1,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')
    print("  ✅ User PINs table created")
    
    # Access groups table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS access_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            color TEXT DEFAULT '#6366f1',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Access groups table created")
    
    # Group doors table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS group_doors (
            group_id INTEGER NOT NULL,
            door_id INTEGER NOT NULL,
            FOREIGN KEY (group_id) REFERENCES access_groups(id) ON DELETE CASCADE,
            FOREIGN KEY (door_id) REFERENCES doors(id) ON DELETE CASCADE,
            PRIMARY KEY (group_id, door_id)
        )
    ''')
    print("  ✅ Group doors table created")
    
    # User groups table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_groups (
            user_id INTEGER NOT NULL,
            group_id INTEGER NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (group_id) REFERENCES access_groups(id) ON DELETE CASCADE,
            PRIMARY KEY (user_id, group_id)
        )
    ''')
    print("  ✅ User groups table created")
    
    # Access schedules table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS access_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            active BOOLEAN DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Access schedules table created")
    
    # Schedule time ranges table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS schedule_times (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schedule_id INTEGER NOT NULL,
            day_of_week INTEGER NOT NULL,
            start_time TIME NOT NULL,
            end_time TIME NOT NULL,
            FOREIGN KEY (schedule_id) REFERENCES access_schedules(id) ON DELETE CASCADE
        )
    ''')
    print("  ✅ Schedule times table created")
    
    # User schedules table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_schedules (
            user_id INTEGER NOT NULL,
            schedule_id INTEGER NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (schedule_id) REFERENCES access_schedules(id) ON DELETE CASCADE,
            PRIMARY KEY (user_id, schedule_id)
        )
    ''')
    print("  ✅ User schedules table created")
    
    # Door schedules table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS door_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            door_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            schedule_type TEXT NOT NULL CHECK(schedule_type IN ('unlock', 'controlled', 'locked')),
            day_of_week INTEGER NOT NULL,
            start_time TIME NOT NULL,
            end_time TIME NOT NULL,
            priority INTEGER DEFAULT 0,
            active BOOLEAN DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (door_id) REFERENCES doors(id) ON DELETE CASCADE
        )
    ''')
    print("  ✅ Door schedules table created")
    
    # Access logs table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS access_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            door_id INTEGER NOT NULL,
            board_name TEXT,
            door_name TEXT,
            credential TEXT,
            credential_type TEXT,
            access_granted INTEGER,
            reason TEXT,
            timestamp TEXT,
            FOREIGN KEY (door_id) REFERENCES doors(id)
        )
    ''')
    
    # ✅ NEW: Temp code per-door usage tracking table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS temp_code_door_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            temp_code_id INTEGER NOT NULL,
            door_id INTEGER NOT NULL,
            uses INTEGER DEFAULT 0,
            last_used_at TEXT,
            FOREIGN KEY (temp_code_id) REFERENCES temp_codes(id) ON DELETE CASCADE,
            FOREIGN KEY (door_id) REFERENCES doors(id) ON DELETE CASCADE,
            UNIQUE(temp_code_id, door_id)
        )
    ''')
    
    # ✅ Migration: Add usage_mode column to temp_codes if it doesn't exist
    try:
        cursor.execute("ALTER TABLE temp_codes ADD COLUMN usage_mode TEXT DEFAULT 'per_door'")
        logger.info("✅ Added usage_mode column to temp_codes")
    except sqlite3.OperationalError:
        # Column already exists
        pass

    # Controller settings table - stores default controller IP/domain for board adoption
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS controller_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            default_protocol TEXT DEFAULT 'http',
            default_controller_address TEXT DEFAULT '',
            default_controller_port INTEGER DEFAULT 8100,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    print("  ✅ Controller settings table created")

    # Insert default settings row if not exists
    cursor.execute('''
        INSERT OR IGNORE INTO controller_settings (id, default_protocol, default_controller_address, default_controller_port)
        VALUES (1, 'http', '', 8100)
    ''')

    conn.commit()
    conn.close()
    logger.info("✅ Database initialized successfully")
    

def fix_future_timestamps():
    """Idempotent repair for log rows stamped in the future by a corrupted board
    clock (before the 5-minute ingest guard existed). Any access_logs row whose
    timestamp parses to more than 1 hour ahead of now is re-stamped with the
    timestamp of the entry inserted just before it (insertion order = true
    arrival order, so the repaired times land where the event really happened).
    Runs at every startup; once clean - and with the ingest guard preventing new
    future stamps - it finds nothing and costs milliseconds."""
    conn = None
    try:
        now_utc = datetime.now(pytz.UTC)

        def _parse_ts(raw):
            if not raw:
                return None
            try:
                dt = datetime.fromisoformat(str(raw))
            except Exception:
                return None
            if dt.tzinfo is None:
                dt = pytz.UTC.localize(dt)  # board-path rows are stored naive-UTC
            return dt.astimezone(pytz.UTC)

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT id, timestamp FROM access_logs ORDER BY id')
        rows = cursor.fetchall()

        last_good_raw = None
        fixed = 0
        for row in rows:
            dt = _parse_ts(row['timestamp'])
            if dt is not None and (dt - now_utc).total_seconds() > 3600:
                if last_good_raw is not None:
                    cursor.execute('UPDATE access_logs SET timestamp = ? WHERE id = ?',
                                   (last_good_raw, row['id']))
                    fixed += 1
            else:
                last_good_raw = row['timestamp']

        if fixed:
            conn.commit()
            logger.info(f"🧹 Re-stamped {fixed} future-dated log entries (corrupted-clock era)")
    except Exception as e:
        logger.error(f"❌ Error repairing future-dated log timestamps: {e}")
    finally:
        if conn:
            conn.close()


# Initialize database on startup
init_db()
migrate_database()
upgrade_database()
init_admin_user()
fix_future_timestamps()

# ==================== MAIN ROUTES ====================
@app.route('/')
def index():
    """Serve the main dashboard"""
    # ✅ If auth disabled, set fake session to prevent login screen
    if not AUTH_CONFIG['enabled']:
        session.permanent = True
        session['logged_in'] = True
        session['username'] = 'no_auth'
        session['password_version'] = PASSWORD_VERSION
        logger.info("🔓 Auth disabled - auto-authenticated")
    
    return render_template('dashboard.html')



@app.route('/api/debug-auth', methods=['GET'])
def debug_auth():
    """Debug endpoint to verify auth config"""
    return jsonify({
        'auth_enabled': AUTH_CONFIG['enabled'],
        'auth_username': AUTH_CONFIG['username'],
        'remember_days': AUTH_CONFIG['remember_days'],
        'password_version': PASSWORD_VERSION,
        'session_logged_in': 'logged_in' in session,
        'session_username': session.get('username'),
        'config_file_exists': os.path.exists('/data/options.json')
    })
    
# ==================== AUTHENTICATION API ====================

@app.route('/api/login', methods=['POST'])
def login():
    """Login endpoint with multi-user support, permissions, and optional TOTP"""
    conn = None
    try:
        data = request.json
        username = data.get('username', '').strip()
        password = data.get('password', '').strip()
        totp_code = data.get('totp_code', '').strip()
        remember = data.get('remember', False)
        remember_device = data.get('remember_device', False)

        # Check for trusted device cookie
        trusted_device_token = request.cookies.get('trusted_device')

        logger.info(f"🔐 Login attempt: username='{username}'")

        if not username or not password:
            return jsonify({'success': False, 'message': 'Username and password required'}), 400

        # Find user in admin_users list
        user = get_user_by_username(username)

        if user and user.get('password') == password:
            # Get user permissions
            permissions = get_user_permissions(user)
            role = user.get('role', 'custom')

            # Check TOTP if enabled for this user
            user_totp_enabled = user.get('totp_enabled', False)
            if user_totp_enabled:
                # Check if device is trusted (skip TOTP)
                is_trusted = verify_trusted_device(trusted_device_token)

                if is_trusted:
                    logger.info(f"🔐 Trusted device, skipping TOTP for '{username}'")
                elif not totp_code:
                    logger.info(f"🔐 TOTP required for '{username}'")
                    return jsonify({
                        'success': False,
                        'message': 'Authenticator code required',
                        'totp_required': True
                    }), 401
                elif not verify_user_totp(username, totp_code):
                    logger.warning(f"❌ Invalid TOTP code for '{username}'")
                    return jsonify({
                        'success': False,
                        'message': 'Invalid authenticator code',
                        'totp_required': True
                    }), 401
                else:
                    logger.info(f"✅ TOTP verified for '{username}'")

            # Store user info and permissions in session
            session['logged_in'] = True
            session['username'] = username
            session['role'] = role
            session['permissions'] = permissions
            session['password_version'] = PASSWORD_VERSION

            # Set session duration based on remember checkbox
            if remember:
                session.permanent = True
                app.permanent_session_lifetime = timedelta(days=AUTH_CONFIG['remember_days'])
                logger.info(f"✅ User '{username}' ({role}) logged in (remembered for {AUTH_CONFIG['remember_days']} days)")
            else:
                session.permanent = False
                logger.info(f"✅ User '{username}' ({role}) logged in (session only)")

            # Log admin login action
            try:
                conn = get_db()
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO access_logs (user_id, user_name, door_id, door_name, access_type, granted, details)
                    VALUES (NULL, ?, NULL, 'System', 'ADMIN_LOGIN', 1, ?)
                ''', (username, f"Admin user '{username}' ({role}) logged in"))
                conn.commit()
            except Exception as db_error:
                logger.warning(f"Could not log admin login: {db_error}")

            # Prepare response with permissions
            response_data = {
                'success': True,
                'message': 'Login successful',
                'username': username,
                'role': role,
                'permissions': permissions,
                'remember_days': AUTH_CONFIG['remember_days'] if remember else 0
            }

            # Create trusted device token if requested and TOTP was verified
            if remember_device and user_totp_enabled and totp_code:
                new_token = create_trusted_device_token()
                response = make_response(jsonify(response_data))
                response.set_cookie(
                    'trusted_device',
                    new_token,
                    max_age=TRUSTED_DEVICE_DAYS * 24 * 60 * 60,
                    httponly=True,
                    samesite='Lax',
                    path='/'
                )
                logger.info(f"🔐 Created trusted device cookie for '{username}' ({TRUSTED_DEVICE_DAYS} days)")
                return response

            return jsonify(response_data)
        else:
            logger.warning(f"❌ Failed login attempt for '{username}'")
            return jsonify({'success': False, 'message': 'Invalid credentials'}), 401

    except Exception as e:
        logger.error(f"❌ Login error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()
@app.route('/api/logout', methods=['POST'])
def logout():
    """Logout endpoint"""
    username = session.get('username', 'Unknown')
    session.clear()
    logger.info(f"✅ User '{username}' logged out")
    return jsonify({'success': True, 'message': 'Logged out'})

@app.route('/api/auth-status', methods=['GET'])
def auth_status():
    """Check authentication status and return user permissions"""
    # If auth disabled, return full access
    if not AUTH_CONFIG['enabled']:
        return jsonify({
            'success': True,
            'auth_required': False,
            'authenticated': True,
            'username': 'admin',
            'role': 'admin',
            'permissions': ['*'],
            'remember_days': 0
        })

    # Check if user has an existing session with old password
    has_session = 'logged_in' in session
    session_password_version = session.get('password_version')

    # Password changed = user HAD a session but password version doesn't match
    password_changed = has_session and session_password_version and session_password_version != PASSWORD_VERSION

    # If password changed, clear the session
    if password_changed:
        session.clear()
        return jsonify({
            'success': True,
            'auth_required': True,
            'authenticated': False,
            'password_changed': True,
            'remember_days': AUTH_CONFIG['remember_days']
        })

    # Normal auth status response with user info
    response = {
        'success': True,
        'auth_required': True,
        'authenticated': has_session,
        'remember_days': AUTH_CONFIG['remember_days'],
        'password_changed': False,
        'totp_enabled': False
    }

    # Add user details if authenticated
    if has_session:
        username = session.get('username')
        response['username'] = username
        response['role'] = session.get('role')
        response['permissions'] = session.get('permissions', [])
        # Return per-user TOTP status
        response['totp_enabled'] = is_user_totp_enabled(username)

    return jsonify(response)

@app.route('/api/totp/qr-code', methods=['GET'])
@login_required
def get_totp_qr():
    """Get TOTP QR code for the currently logged-in user"""
    try:
        username = session.get('username')
        if not username:
            return jsonify({
                'success': False,
                'message': 'Not logged in'
            }), 401

        # Check if TOTP is enabled for this user
        if not is_user_totp_enabled(username):
            return jsonify({
                'success': False,
                'message': 'Two-factor authentication is not enabled for your account'
            }), 400

        qr_base64, secret = get_user_totp_qr_code(username)

        if qr_base64:
            return jsonify({
                'success': True,
                'qr_code': qr_base64,
                'secret': secret,
                'issuer': 'Access Control System',
                'account': username
            })
        else:
            return jsonify({
                'success': False,
                'message': 'Failed to generate QR code'
            }), 500
    except Exception as e:
        logger.error(f"❌ Error getting TOTP QR code: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/totp/verify', methods=['POST'])
@login_required
def verify_totp_code():
    """Verify a TOTP code for the current user (for testing setup)"""
    try:
        username = session.get('username')
        if not username:
            return jsonify({'success': False, 'message': 'Not logged in'}), 401

        data = request.json
        code = data.get('code', '').strip()

        if not code:
            return jsonify({'success': False, 'message': 'Code required'}), 400

        if verify_user_totp(username, code):
            return jsonify({'success': True, 'message': 'Code is valid'})
        else:
            return jsonify({'success': False, 'message': 'Invalid code'}), 401
    except Exception as e:
        logger.error(f"❌ Error verifying TOTP: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

# ==================== TEMPORARY CODES API ====================

@app.route('/api/temp-codes', methods=['GET'])
@login_required
def get_temp_codes():
    """Get all temporary access codes with status"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM temp_codes ORDER BY created_at DESC')
        
        codes_data = cursor.fetchall()
        codes = []
        
        now = get_local_timestamp()
        
        for code in codes_data:
            code_dict = dict(code)
            
            # Determine status
            status = "active"
            status_color = "#10b981"
            status_text = "Active"
            is_expired = False  # ✅ ADD THIS FLAG
            
            if not code_dict['active']:
                # Determine WHY it's inactive
                is_used_up = False
                
                # ✅ NEW: Check per-door usage for "one_time_per_door" mode
                if code_dict['usage_type'] == 'one_time':
                    # Check if all assigned doors have been used
                    cursor.execute('''
                        SELECT COUNT(DISTINCT door_id) as doors_used
                        FROM temp_code_door_usage
                        WHERE temp_code_id = ? AND uses > 0
                    ''', (code_dict['id'],))
                    
                    usage_result = cursor.fetchone()
                    doors_used = usage_result['doors_used'] if usage_result else 0
                    
                    # Get total assigned doors
                    cursor.execute('''
                        SELECT COUNT(*) as total_doors
                        FROM temp_code_doors
                        WHERE temp_code_id = ?
                    ''', (code_dict['id'],))
                    
                    total_doors_result = cursor.fetchone()
                    total_doors = total_doors_result['total_doors'] if total_doors_result else 0
                    
                    # If all doors used, it's used up
                    if doors_used >= total_doors and total_doors > 0:
                        is_used_up = True
                
                elif code_dict['usage_type'] == 'limited':
                    # For limited, check global counter
                    if code_dict['current_uses'] >= code_dict['max_uses']:
                        is_used_up = True
                
                # Check time limits for expiry
                if code_dict['time_type'] == 'hours':
                    if code_dict['last_activated_at']:
                        activated = datetime.fromisoformat(code_dict['last_activated_at'])
                    else:
                        activated = datetime.fromisoformat(code_dict['created_at'])
                    
                    if activated.tzinfo is None:
                        activated = pytz.utc.localize(activated)
                    
                    expiry = activated + timedelta(hours=code_dict['valid_hours'])
                    
                    if now > expiry:
                        is_expired = True
                
                elif code_dict['time_type'] == 'date_range':
                    valid_until = datetime.fromisoformat(code_dict['valid_until'])
                    
                    if valid_until.tzinfo is None:
                        valid_until = pytz.utc.localize(valid_until)
                    
                    if now > valid_until:
                        is_expired = True
                
                # Set status based on reason for being inactive
                if is_used_up:
                    status = "used_up"
                    status_color = "#f59e0b"
                    
                    if code_dict['usage_type'] == 'one_time':
                        # Get doors used count
                        cursor.execute('''
                            SELECT COUNT(DISTINCT door_id) as doors_used
                            FROM temp_code_door_usage
                            WHERE temp_code_id = ? AND uses > 0
                        ''', (code_dict['id'],))
                        
                        doors_used = cursor.fetchone()['doors_used'] or 0
                        
                        cursor.execute('''
                            SELECT COUNT(*) as total_doors
                            FROM temp_code_doors
                            WHERE temp_code_id = ?
                        ''', (code_dict['id'],))
                        
                        total_doors = cursor.fetchone()['total_doors'] or 0
                        
                        status_text = f"Used ({doors_used}/{total_doors} doors)"
                    else:
                        status_text = f"Used ({code_dict['current_uses']}/{code_dict['max_uses']})"
                elif is_expired:
                    status = "expired"
                    status_color = "#f59e0b"
                    status_text = "Expired"
                else:
                    # Manually disabled
                    status = "disabled"
                    status_color = "#64748b"
                    status_text = "Disabled"
            
            else:
                # Active - check if it WILL expire soon
                if code_dict['time_type'] == 'hours':
                    if code_dict['last_activated_at']:
                        activated = datetime.fromisoformat(code_dict['last_activated_at'])
                    else:
                        activated = datetime.fromisoformat(code_dict['created_at'])
                    
                    if activated.tzinfo is None:
                        activated = pytz.utc.localize(activated)
                    
                    expiry = activated + timedelta(hours=code_dict['valid_hours'])
                    
                    if now > expiry:
                        is_expired = True
                        status = "expired"
                        status_color = "#f59e0b"
                        status_text = "Expired"
                    else:
                        remaining = expiry - now
                        hours_left = int(remaining.total_seconds() / 3600)
                        mins_left = int((remaining.total_seconds() % 3600) / 60)
                        status_text = f"Active ({hours_left}h {mins_left}m left)"
                
                elif code_dict['time_type'] == 'date_range':
                    valid_from = datetime.fromisoformat(code_dict['valid_from'])
                    valid_until = datetime.fromisoformat(code_dict['valid_until'])
                    
                    if valid_from.tzinfo is None:
                        valid_from = pytz.utc.localize(valid_from)
                    if valid_until.tzinfo is None:
                        valid_until = pytz.utc.localize(valid_until)
                    
                    if now < valid_from:
                        status = "not_yet_valid"
                        status_color = "#f59e0b"
                        status_text = "Not Yet Valid"
                    elif now > valid_until:
                        is_expired = True
                        status = "expired"
                        status_color = "#f59e0b"
                        status_text = "Expired"
            
            code_dict['status'] = status
            code_dict['status_color'] = status_color
            code_dict['status_text'] = status_text
            code_dict['is_expired'] = is_expired  # ✅ ADD THIS
            
            # Get doors
            cursor.execute('''
                SELECT d.id, d.name, b.name as board_name
                FROM doors d
                JOIN temp_code_doors tcd ON d.id = tcd.door_id
                JOIN boards b ON d.board_id = b.id
                WHERE tcd.temp_code_id = ?
            ''', (code_dict['id'],))
            
            code_dict['doors'] = [dict(door) for door in cursor.fetchall()]
            
            # ✅ NEW: Get per-door usage count
            cursor.execute('''
                SELECT COUNT(DISTINCT door_id) as doors_used
                FROM temp_code_door_usage
                WHERE temp_code_id = ? AND uses > 0
            ''', (code_dict['id'],))
            
            usage_result = cursor.fetchone()
            doors_used = usage_result['doors_used'] if usage_result else 0
            
            # Update usage text
            total_doors = len(code_dict['doors'])
            if code_dict['usage_type'] == 'one_time':
                code_dict['usage_text'] = f"One-time per door ({doors_used}/{total_doors} doors used)"
            elif code_dict['usage_type'] == 'limited':
                code_dict['usage_text'] = f"Limited ({code_dict['current_uses']} total uses, {doors_used}/{total_doors} doors used)"
            else:
                code_dict['usage_text'] = f"Unlimited ({code_dict['current_uses']} uses)"
            
            # Get groups
            cursor.execute('''
                SELECT ag.id, ag.name
                FROM access_groups ag
                JOIN temp_code_groups tcg ON ag.id = tcg.group_id
                WHERE tcg.temp_code_id = ?
            ''', (code_dict['id'],))
            
            code_dict['groups'] = [dict(group) for group in cursor.fetchall()]
            
            # Format timestamps
            if code_dict['created_at']:
                code_dict['created_at'] = format_timestamp_for_display(code_dict['created_at'])
            if code_dict['last_used_at']:
                code_dict['last_used_at'] = format_timestamp_for_display(code_dict['last_used_at'])
            if code_dict['last_activated_at']:
                code_dict['last_activated_at'] = format_timestamp_for_display(code_dict['last_activated_at'])
            if code_dict['valid_from']:
                code_dict['valid_from'] = format_timestamp_for_display(code_dict['valid_from'])
            if code_dict['valid_until']:
                code_dict['valid_until'] = format_timestamp_for_display(code_dict['valid_until'])
            
            codes.append(code_dict)
        
        return jsonify({'success': True, 'temp_codes': codes})
        
    except Exception as e:
        logger.error(f"❌ Error getting temp codes: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/temp-codes', methods=['POST'])
@login_required
@require_permission('manage_temp_codes')
def create_temp_code():
    """Create a new temporary access code"""
    conn = None
    try:
        data = request.json
        logger.info(f"🎫 Creating temp code: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Generate unique code
        code = data.get('code', '').strip()
        if not code:
            import random
            while True:
                code = ''.join([str(random.randint(0, 9)) for _ in range(6)])
                cursor.execute('SELECT id FROM temp_codes WHERE code = ?', (code,))
                if not cursor.fetchone():
                    break

        # Generate unique code
        code = data.get('code', '').strip()
        if not code:
            import random
            while True:
                code = ''.join([str(random.randint(0, 9)) for _ in range(6)])
                cursor.execute('SELECT id FROM temp_codes WHERE code = ?', (code,))
                if not cursor.fetchone():
                    break
        
        # ✅ NEW: Check if PIN is already used by a regular user
        cursor.execute('''
            SELECT u.name 
            FROM user_pins up
            JOIN users u ON up.user_id = u.id
            WHERE up.pin = ?
        ''', (code,))
        
        existing_user = cursor.fetchone()
        if existing_user:
            logger.warning(f"⚠️ PIN {code} already assigned to user {existing_user['name']}")
            return jsonify({
                'success': False, 
                'message': f"PIN {code} is already registered to user '{existing_user['name']}'"
            }), 400
        
        # Check if already exists as temp code
        cursor.execute('SELECT name FROM temp_codes WHERE code = ?', (code,))
        existing_temp = cursor.fetchone()
        if existing_temp:
            logger.warning(f"⚠️ PIN {code} already used as temp code '{existing_temp['name']}'")
            return jsonify({
                'success': False, 
                'message': f"PIN {code} is already used as temporary code '{existing_temp['name']}'"
            }), 400
        
        # Calculate time limits
        valid_from = None
        valid_until = None
        valid_hours = None
        last_activated_at = None
        
        time_type = data.get('time_type', 'hours')
        
        if time_type == 'hours':
            valid_hours = data.get('valid_hours', 24)
            last_activated_at = format_timestamp_for_db()
        elif time_type == 'date_range':
            valid_from = data.get('valid_from')
            valid_until = data.get('valid_until')
        
        # Insert temp code
        cursor.execute('''
            INSERT INTO temp_codes (
                code, name, description, active,
                usage_type, max_uses, current_uses,
                time_type, valid_hours, valid_from, valid_until, last_activated_at,
                access_method, created_by, notes
            ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            code,
            data['name'],
            data.get('description', ''),
            data.get('active', True),
            data.get('usage_type', 'one_time'),
            data.get('max_uses', 1),
            time_type,
            valid_hours,
            valid_from,
            valid_until,
            last_activated_at,
            data.get('access_method', 'doors'),
            get_current_user(),
            data.get('notes', '')
        ))
        
        temp_code_id = cursor.lastrowid
        
        # Add door or group access
        if data.get('access_method') == 'groups':
            if 'group_ids' in data:
                for group_id in data['group_ids']:
                    cursor.execute('''
                        INSERT INTO temp_code_groups (temp_code_id, group_id)
                        VALUES (?, ?)
                    ''', (temp_code_id, group_id))
        else:
            if 'door_ids' in data:
                for door_id in data['door_ids']:
                    cursor.execute('''
                        INSERT INTO temp_code_doors (temp_code_id, door_id)
                        VALUES (?, ?)
                    ''', (temp_code_id, door_id))
        
        conn.commit()
        
        logger.info(f"✅ Temp code created: {code} (ID: {temp_code_id})")
        log_admin_action('TEMP_CODE_CREATED', f"Created temp code '{data.get('name', code)}' (Code: {code})", data.get('name', code))
        trigger_async_sync()  # push the new temp code to boards
        return jsonify({
            'success': True,
            'message': 'Temporary code created',
            'temp_code_id': temp_code_id,
            'code': code
        })
        
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'message': 'Code already exists'}), 400
    except Exception as e:
        logger.error(f"❌ Error creating temp code: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/temp-codes/<int:temp_code_id>', methods=['PUT'])
@login_required
@require_permission('manage_temp_codes')
def update_temp_code(temp_code_id):
    """Update a temporary code"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating temp code ID {temp_code_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # ✅ Check if being reactivated (was inactive, now active)
        cursor.execute('SELECT active, current_uses FROM temp_codes WHERE id = ?', (temp_code_id,))
        old_data = cursor.fetchone()
        was_inactive = old_data and not old_data['active']
        is_now_active = data.get('active', True)
        
        # Reset usage counter if reactivating
        reset_uses = 0 if (was_inactive and is_now_active) else old_data['current_uses']
        
        if was_inactive and is_now_active:
            logger.info(f"🔄 Reactivating temp code - resetting usage counter to 0")
        
        # Update temp code
        cursor.execute('''
            UPDATE temp_codes 
            SET name = ?, description = ?, active = ?,
                usage_type = ?, max_uses = ?,
                time_type = ?, valid_hours = ?, valid_from = ?, valid_until = ?,
                access_method = ?, notes = ?,
                current_uses = ?
            WHERE id = ?
        ''', (
            data['name'],
            data.get('description', ''),
            is_now_active,
            data.get('usage_type', 'one_time'),
            data.get('max_uses', 1),
            data.get('time_type', 'hours'),
            data.get('valid_hours'),
            data.get('valid_from'),
            data.get('valid_until'),
            data.get('access_method', 'doors'),
            data.get('notes', ''),
            reset_uses,  # ✅ Reset counter if reactivating
            temp_code_id
        ))
        
        # Update access
        cursor.execute('DELETE FROM temp_code_doors WHERE temp_code_id = ?', (temp_code_id,))
        cursor.execute('DELETE FROM temp_code_groups WHERE temp_code_id = ?', (temp_code_id,))
        
        if data.get('access_method') == 'groups':
            if 'group_ids' in data:
                for group_id in data['group_ids']:
                    cursor.execute('''
                        INSERT INTO temp_code_groups (temp_code_id, group_id)
                        VALUES (?, ?)
                    ''', (temp_code_id, group_id))
        else:
            if 'door_ids' in data:
                for door_id in data['door_ids']:
                    cursor.execute('''
                        INSERT INTO temp_code_doors (temp_code_id, door_id)
                        VALUES (?, ?)
                    ''', (temp_code_id, door_id))
        
        conn.commit()
        
        # ✅ Force sync to all boards after temp code update
        logger.info(f"✅ Temp code {temp_code_id} updated - syncing to boards...")
        
        try:
            # Get all online boards and sync
            cursor.execute('SELECT id, name, ip_address FROM boards WHERE online = 1')
            boards = cursor.fetchall()
            
            synced_count = 0
            for board in boards:
                try:
                    sync_board(board['id'])
                    synced_count += 1
                except Exception as sync_error:
                    logger.warning(f"⚠️ Could not sync to {board['name']}: {sync_error}")
            
            logger.info(f"✅ Temp code synced to {synced_count} board(s)")
            
        except Exception as sync_error:
            logger.warning(f"⚠️ Sync warning: {sync_error}")
        
        return jsonify({'success': True, 'message': 'Temporary code updated and synced'})
        
    except Exception as e:
        logger.error(f"❌ Error updating temp code: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/temp-codes/<int:temp_code_id>', methods=['DELETE'])
@login_required
@require_permission('manage_temp_codes')
def delete_temp_code(temp_code_id):
    """Delete a temporary code"""
    conn = None
    try:
        logger.info(f"🗑️ Deleting temp code ID {temp_code_id}")

        conn = get_db()
        cursor = conn.cursor()

        # Get temp code info before deleting for audit log
        cursor.execute('SELECT name, code FROM temp_codes WHERE id = ?', (temp_code_id,))
        temp_code_info = cursor.fetchone()
        temp_code_name = temp_code_info['name'] if temp_code_info else f'ID:{temp_code_id}'
        temp_code_code = temp_code_info['code'] if temp_code_info else 'unknown'

        cursor.execute('DELETE FROM temp_codes WHERE id = ?', (temp_code_id,))

        conn.commit()

        logger.info(f"✅ Temp code {temp_code_id} deleted")
        log_admin_action('TEMP_CODE_DELETED', f"Deleted temp code '{temp_code_name}' (Code: {temp_code_code})", temp_code_name)
        trigger_async_sync()  # remove the temp code from boards
        return jsonify({'success': True, 'message': 'Temporary code deleted'})
        
    except Exception as e:
        logger.error(f"❌ Error deleting temp code: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/temp-codes/<int:temp_code_id>/toggle', methods=['PATCH'])
@login_required
def toggle_temp_code(temp_code_id):
    """Toggle temp code active/inactive"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM temp_codes WHERE id = ?', (temp_code_id,))
        temp_code = cursor.fetchone()
        
        if not temp_code:
            return jsonify({'success': False, 'message': 'Temp code not found'}), 404
        
        current_active = temp_code['active']
        new_active = not current_active
        
        # If activating an expired date-based code, check validity
        if new_active and temp_code['time_type'] == 'date_range':
            now = get_local_timestamp()
            valid_until = datetime.fromisoformat(temp_code['valid_until'])
            if valid_until.tzinfo is None:
                valid_until = pytz.utc.localize(valid_until)
            
            if now > valid_until:
                return jsonify({
                    'success': False,
                    'expired': True,
                    'message': 'Cannot activate expired code. Please edit expiration date.',
                    'expired_at': format_timestamp_for_display(temp_code['valid_until'])
                }), 400
        
        # If activating, reset usage counter and time expiry
        if new_active:
            # Reset usage counter
            cursor.execute('''
                UPDATE temp_codes 
                SET active = ?, current_uses = 0, last_activated_at = ?
                WHERE id = ?
            ''', (True, format_timestamp_for_db() if temp_code['time_type'] == 'hours' else None, temp_code_id))
            
            logger.info(f"✅ Temp code {temp_code_id} reactivated - counter reset to 0, timer reset")
        else:
            # Just disable
            cursor.execute('''
                UPDATE temp_codes 
                SET active = ?
                WHERE id = ?
            ''', (False, temp_code_id))
            
            logger.info(f"✅ Temp code {temp_code_id} deactivated")
        
        conn.commit()

        trigger_async_sync()  # push the enabled/disabled state to boards
        return jsonify({
            'success': True,
            'active': new_active,
            'message': f"Temp code {'activated' if new_active else 'deactivated'}"
        })
        
    except Exception as e:
        logger.error(f"❌ Error toggling temp code: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== STATS API ====================
@app.route('/api/stats', methods=['GET'])
@login_required
def get_stats():
    """Get dashboard statistics"""
    conn = None
    try:
        # Update stale boards before counting
        mark_stale_boards_offline()
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT COUNT(*) as count FROM boards')
        total_boards = cursor.fetchone()['count']
        
        cursor.execute('SELECT COUNT(*) as count FROM boards WHERE online = 1')
        online_boards = cursor.fetchone()['count']
        
        cursor.execute('SELECT COUNT(*) as count FROM users')
        total_users = cursor.fetchone()['count']

        cursor.execute('SELECT COUNT(*) as count FROM users WHERE active = 1')
        active_users = cursor.fetchone()['count']

        cursor.execute('SELECT COUNT(*) as count FROM doors')
        total_doors = cursor.fetchone()['count']

        # Get today's date in local timezone for accurate event count
        today_local = get_local_timestamp().strftime('%Y-%m-%d')
        cursor.execute('''
            SELECT COUNT(*) as count
            FROM access_logs
            WHERE DATE(timestamp) = ?
        ''', (today_local,))
        today_events = cursor.fetchone()['count']
        
        cursor.execute('''
            SELECT COUNT(*) as count 
            FROM boards 
            WHERE emergency_mode IS NOT NULL
        ''')
        emergency_active = cursor.fetchone()['count']
        
        return jsonify({
            'success': True,
            'stats': {
                'total_boards': total_boards,
                'online_boards': online_boards,
                'total_users': total_users,
                'active_users': active_users,
                'total_doors': total_doors,
                'today_events': today_events,
                'emergency_active': emergency_active
            }
        })
    except Exception as e:
        logger.error(f"❌ Error getting stats: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()




@app.route('/api/timezone', methods=['GET'])
def get_timezone_info():
    """Get current timezone configuration"""
    try:
        now = get_local_timestamp()
        return jsonify({
            'success': True,
            'timezone': TIMEZONE,
            'current_time': now.strftime('%Y-%m-%d %I:%M:%S %p %Z'),
            'utc_offset': now.strftime('%z')
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

# ==================== EMERGENCY API ====================
# ==================== BOARD-LEVEL EMERGENCY CONTROLS ====================

@app.route('/api/boards/<int:board_id>/emergency-lock', methods=['POST'])
@login_required
@require_permission('emergency_control')
def emergency_lock_board(board_id):
    """Activate emergency lockdown for entire board"""
    conn = None
    try:
        data = request.json
        activated_by = data.get('activated_by', 'Unknown')
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Set emergency mode
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = 'lock',
                emergency_activated_by = ?,
                emergency_activated_at = datetime('now')
            WHERE id = ?
        ''', (activated_by, board_id))
        
        # Get board info
        cursor.execute('SELECT name, ip_address FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()
        
        # Log without door_id (board-wide event)
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES (?, 'emergency', 0, 'Emergency lockdown activated', ?)
        ''', (board['name'], activated_by))
        
        conn.commit()
        
        # Sync board
        if board:
            sync_board(board_id)
        
        logger.info(f"🚨 Emergency LOCK activated on board {board_id} by {activated_by}")
        
        return jsonify({
            'success': True,
            'message': f"Emergency lockdown activated on {board['name']}"
        })
        
    except Exception as e:
        logger.error(f"❌ Error activating emergency lock: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/boards/<int:board_id>/emergency-unlock', methods=['POST'])
@login_required
@require_permission('emergency_control')
def emergency_unlock_board(board_id):
    """Activate emergency unlock (evacuation) for entire board"""
    conn = None
    try:
        data = request.json
        activated_by = data.get('activated_by', 'Unknown')
        auto_reset_minutes = data.get('auto_reset_minutes', 30)
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Calculate auto-reset time
        auto_reset_at = None
        if auto_reset_minutes:
            from datetime import datetime, timedelta
            auto_reset_at = (datetime.now() + timedelta(minutes=auto_reset_minutes)).isoformat()
        
        # Set emergency mode
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = 'unlock',
                emergency_activated_by = ?,
                emergency_activated_at = datetime('now'),
                emergency_auto_reset_at = ?
            WHERE id = ?
        ''', (activated_by, auto_reset_at, board_id))
        
        # Get board info
        cursor.execute('SELECT name, ip_address FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()
        
        # Log without door_id
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES (?, 'emergency', 1, 'Emergency unlock (evacuation) activated', ?)
        ''', (board['name'], activated_by))
        
        conn.commit()
        
        # Sync board
        if board:
            sync_board(board_id)
        
        logger.info(f"🚨 Emergency UNLOCK activated on board {board_id} by {activated_by}")
        
        return jsonify({
            'success': True,
            'message': f"Emergency unlock activated on {board['name']}"
        })
        
    except Exception as e:
        logger.error(f"❌ Error activating emergency unlock: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/boards/<int:board_id>/emergency-reset', methods=['POST'])
@login_required
@require_permission('emergency_control')
def emergency_reset_board(board_id):
    """Reset emergency mode back to normal"""
    conn = None
    try:
        data = request.json
        reset_by = data.get('reset_by', 'Unknown')
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get board info
        cursor.execute('SELECT name, ip_address FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()
        
        # Reset emergency mode
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = NULL,
                emergency_activated_by = NULL,
                emergency_activated_at = NULL,
                emergency_auto_reset_at = NULL
            WHERE id = ?
        ''', (board_id,))
        
        # Log without door_id
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES (?, 'emergency', 1, 'Emergency mode reset to normal', ?)
        ''', (board['name'], reset_by))
        
        conn.commit()
        
        # Sync board
        if board:
            sync_board(board_id)
        
        logger.info(f"✅ Emergency mode reset on board {board_id} by {reset_by}")
        
        return jsonify({
            'success': True,
            'message': f"Emergency mode reset on {board['name']}"
        })
        
    except Exception as e:
        logger.error(f"❌ Error resetting emergency mode: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


# ==================== SYSTEM-WIDE EMERGENCY CONTROLS ====================

@app.route('/api/emergency/system-lock', methods=['POST'])
@login_required
def emergency_system_lock():
    """Activate emergency lockdown on ALL boards"""
    conn = None
    try:
        data = request.json
        activated_by = data.get('activated_by', 'Unknown')
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get all boards
        cursor.execute('SELECT id, name, ip_address FROM boards')
        boards = cursor.fetchall()
        
        if not boards:
            return jsonify({'success': False, 'message': 'No boards found'}), 404
        
        # Lock all boards
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = 'lock',
                emergency_activated_by = ?,
                emergency_activated_at = datetime('now')
        ''', (activated_by,))
        
        # Log system-wide emergency
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES ('SYSTEM-WIDE', 'emergency', 0, 'SYSTEM-WIDE emergency lockdown activated', ?)
        ''', (activated_by,))
        
        conn.commit()
        
        # Sync all boards
        synced = 0
        for board in boards:
            try:
                sync_board(board['id'])
                synced += 1
            except Exception as e:
                logger.error(f"Failed to sync board {board['id']}: {e}")
        
        logger.info(f"🚨🚨 SYSTEM-WIDE EMERGENCY LOCK activated by {activated_by} - {synced}/{len(boards)} boards synced")
        
        return jsonify({
            'success': True,
            'message': f"SYSTEM-WIDE lockdown activated on {synced}/{len(boards)} boards"
        })
        
    except Exception as e:
        logger.error(f"❌ Error activating system-wide emergency lock: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/emergency/system-unlock', methods=['POST'])
@login_required
def emergency_system_unlock():
    """Activate emergency unlock on ALL boards (evacuation)"""
    conn = None
    try:
        data = request.json
        activated_by = data.get('activated_by', 'Unknown')
        auto_reset_minutes = data.get('auto_reset_minutes', 30)
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get all boards
        cursor.execute('SELECT id, name, ip_address FROM boards')
        boards = cursor.fetchall()
        
        if not boards:
            return jsonify({'success': False, 'message': 'No boards found'}), 404
        
        # Calculate auto-reset time
        auto_reset_at = None
        if auto_reset_minutes:
            from datetime import datetime, timedelta
            auto_reset_at = (datetime.now() + timedelta(minutes=auto_reset_minutes)).isoformat()
        
        # Unlock all boards
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = 'unlock',
                emergency_activated_by = ?,
                emergency_activated_at = datetime('now'),
                emergency_auto_reset_at = ?
        ''', (activated_by, auto_reset_at))
        
        # Log system-wide emergency
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES ('SYSTEM-WIDE', 'emergency', 1, 'SYSTEM-WIDE emergency unlock (evacuation) activated', ?)
        ''', (activated_by,))
        
        conn.commit()
        
        # Sync all boards
        synced = 0
        for board in boards:
            try:
                sync_board(board['id'])
                synced += 1
            except Exception as e:
                logger.error(f"Failed to sync board {board['id']}: {e}")
        
        logger.info(f"🚨🚨 SYSTEM-WIDE EMERGENCY UNLOCK activated by {activated_by} - {synced}/{len(boards)} boards synced")
        
        return jsonify({
            'success': True,
            'message': f"SYSTEM-WIDE unlock activated on {synced}/{len(boards)} boards"
        })
        
    except Exception as e:
        logger.error(f"❌ Error activating system-wide emergency unlock: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/emergency/system-reset', methods=['POST'])
@login_required
def emergency_system_reset():
    """Reset ALL boards to normal operation"""
    conn = None
    try:
        data = request.json
        reset_by = data.get('reset_by', 'Unknown')
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get all boards
        cursor.execute('SELECT id, name, ip_address FROM boards')
        boards = cursor.fetchall()
        
        if not boards:
            return jsonify({'success': False, 'message': 'No boards found'}), 404
        
        # Reset all boards
        cursor.execute('''
            UPDATE boards 
            SET emergency_mode = NULL,
                emergency_activated_by = NULL,
                emergency_activated_at = NULL,
                emergency_auto_reset_at = NULL
        ''')
        
        # Reset all door overrides
        cursor.execute('''
            UPDATE doors
            SET emergency_override = NULL
        ''')
        
        # Log system-wide reset
        cursor.execute('''
            INSERT INTO access_logs 
            (board_name, credential_type, access_granted, reason, user_name)
            VALUES ('SYSTEM-WIDE', 'emergency', 1, 'SYSTEM-WIDE emergency reset to normal', ?)
        ''', (reset_by,))
        
        conn.commit()
        
        # Sync all boards
        synced = 0
        for board in boards:
            try:
                sync_board(board['id'])
                synced += 1
            except Exception as e:
                logger.error(f"Failed to sync board {board['id']}: {e}")
        
        logger.info(f"✅ SYSTEM-WIDE emergency reset by {reset_by} - {synced}/{len(boards)} boards synced")
        
        return jsonify({
            'success': True,
            'message': f"SYSTEM-WIDE reset completed on {synced}/{len(boards)} boards"
        })
        
    except Exception as e:
        logger.error(f"❌ Error resetting system-wide emergency: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ✅ Continue with next function (emergency-status)
@app.route('/api/emergency-status', methods=['GET'])
@login_required
def get_emergency_status():
    """Get current emergency status for all boards"""
    conn = None
    try:
        # Clear any expired auto-reset timers first (and push cleared state to boards).
        process_emergency_auto_resets()

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, name, ip_address, emergency_mode, emergency_activated_at,
                   emergency_activated_by, emergency_auto_reset_at
            FROM boards
            WHERE emergency_mode IS NOT NULL
        ''')

        emergency_boards = [dict(board) for board in cursor.fetchall()]
        
        cursor.execute('''
            SELECT d.id, d.name, d.emergency_override, d.emergency_override_at,
                   b.name as board_name, b.ip_address
            FROM doors d
            JOIN boards b ON d.board_id = b.id
            WHERE d.emergency_override IS NOT NULL
        ''')
        
        emergency_doors = [dict(door) for door in cursor.fetchall()]
        
        return jsonify({
            'success': True,
            'emergency_boards': emergency_boards,
            'emergency_doors': emergency_doors
        })
        
    except Exception as e:
        logger.error(f"❌ Error getting emergency status: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== BOARD API ====================
def mark_stale_boards_offline():
    """Mark boards as offline if they haven't sent heartbeat in 2 minutes"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE boards 
            SET online = 0
            WHERE online = 1 
              AND last_seen IS NOT NULL
              AND (julianday('now') - julianday(last_seen)) * 86400 > 120
        ''')
        
        updated = cursor.rowcount
        if updated > 0:
            logger.info(f"🔴 Marked {updated} board(s) as offline (no heartbeat for 2+ minutes)")

        conn.commit()

    except Exception as e:
        logger.error(f"❌ Error marking stale boards offline: {e}")
    finally:
        if conn:
            conn.close()


def process_emergency_auto_resets():
    """Clear expired emergency auto-reset timers AND push the cleared state to the
    affected boards. Safe to call from a background thread. Returns the list of
    board ids that were reset."""
    conn = None
    reset_board_ids = []
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, name, emergency_auto_reset_at
            FROM boards
            WHERE emergency_mode IS NOT NULL AND emergency_auto_reset_at IS NOT NULL
        ''')
        for board in cursor.fetchall():
            try:
                reset_time = datetime.fromisoformat(board['emergency_auto_reset_at'])
            except Exception:
                continue
            if datetime.now() > reset_time:
                cursor.execute('''
                    UPDATE boards
                    SET emergency_mode = NULL,
                        emergency_activated_at = NULL,
                        emergency_activated_by = NULL,
                        emergency_auto_reset_at = NULL
                    WHERE id = ?
                ''', (board['id'],))
                conn.commit()
                reset_board_ids.append(board['id'])
                try:
                    sync_board(board['id'])
                    logger.info(f"⏰ Emergency auto-reset synced to board {board['id']} ({board['name']})")
                except Exception as sync_err:
                    logger.error(f"⚠️ Emergency auto-reset: failed to sync board {board['id']}: {sync_err}")
    except Exception as e:
        logger.error(f"❌ Error processing emergency auto-resets: {e}")
    finally:
        if conn:
            conn.close()
    return reset_board_ids


def trigger_async_sync():
    """Fire-and-forget: sync all online boards in a background daemon thread so the
    calling request (e.g. user create/update/delete) returns immediately and never
    hangs on an offline board."""
    def _worker():
        conn = None
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute('SELECT id, name FROM boards WHERE online = 1')
            boards = cursor.fetchall()
        except Exception as e:
            logger.error(f"❌ Async sync: could not list boards: {e}")
            boards = []
        finally:
            if conn:
                conn.close()
        for board in boards:
            try:
                _sync_board_core(board['id'])
            except Exception as e:
                logger.warning(f"⚠️ Async sync: board {board['name']} failed: {e}")

    threading.Thread(target=_worker, name='async-board-sync', daemon=True).start()


def sync_board_after_announce(board_id, delay_seconds=8):
    """A board announcing itself means it just (re)booted - its in-RAM schedules,
    temp codes and emergency state are gone, and (after the LittleFS migration's
    first boot) possibly its whole user DB. Push it a fresh full sync, after a
    short delay so the board has finished its setup and is serving its web API."""
    def _worker():
        time.sleep(delay_seconds)
        try:
            result, _status = _sync_board_core(board_id)
            if result and result.get('success'):
                logger.info(f"🔄 Auto-sync after announce: board {board_id} refreshed")
            else:
                logger.warning(f"⚠️ Auto-sync after announce failed for board {board_id}: "
                               f"{(result or {}).get('message')} (periodic resync will retry)")
        except Exception as e:
            logger.warning(f"⚠️ Auto-sync after announce error for board {board_id}: {e}")

    threading.Thread(target=_worker, name='announce-sync', daemon=True).start()


# How often to force a full re-sync of every online board, as a safety net so a
# board that missed a change while briefly offline can never stay stale longer
# than this. Configured via the add-on option `resync_interval_hours` (default 2h).
PERIODIC_RESYNC_SECONDS = get_resync_interval_seconds()


def _background_maintenance_loop():
    """Runs periodically regardless of whether anyone has the dashboard open:
    marks stale boards offline, processes emergency auto-reset timers, and does a
    periodic full re-sync of all online boards so they can't drift stale."""
    logger.info("🩺 Background maintenance thread started (30s interval, "
                f"periodic resync every {PERIODIC_RESYNC_SECONDS // 3600}h)")
    last_resync = time.monotonic()
    while True:
        try:
            time.sleep(30)
            mark_stale_boards_offline()
            process_emergency_auto_resets()

            # Periodic safety-net full resync of all online boards.
            if time.monotonic() - last_resync >= PERIODIC_RESYNC_SECONDS:
                last_resync = time.monotonic()
                logger.info("🔁 Periodic auto-resync: syncing all online boards")
                trigger_async_sync()
        except Exception as e:
            logger.error(f"❌ Background maintenance error: {e}")


_maintenance_thread_started = False


def start_background_maintenance():
    """Start the maintenance thread exactly once."""
    global _maintenance_thread_started
    if _maintenance_thread_started:
        return
    _maintenance_thread_started = True
    threading.Thread(target=_background_maintenance_loop, name='bg-maintenance', daemon=True).start()


@app.route('/api/boards', methods=['GET'])
@login_required
def get_boards():
    """Get all boards"""
    conn = None
    try:
        mark_stale_boards_offline()
        
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM boards ORDER BY name')
        boards_data = cursor.fetchall()
        
        boards = []
        for board in boards_data:
            board_dict = dict(board)
            
            if board_dict['last_seen']:
                try:
                    last_seen_str = board_dict['last_seen']
                    
                    if 'T' in last_seen_str:
                        last_seen = datetime.fromisoformat(last_seen_str.replace('Z', '+00:00'))
                    else:
                        last_seen = datetime.fromisoformat(last_seen_str)
                        if last_seen.tzinfo is None:
                            last_seen = pytz.utc.localize(last_seen)
                    
                    now = datetime.now(pytz.utc)
                    
                    if last_seen.tzinfo is not None:
                        last_seen = last_seen.astimezone(pytz.utc)
                    else:
                        last_seen = pytz.utc.localize(last_seen)
                    
                    diff = now - last_seen
                    diff_seconds = diff.total_seconds()
                    
                    if diff_seconds < 0:
                        board_dict['last_seen_text'] = 'Just now (clock skew)'
                        board_dict['online'] = abs(diff_seconds) < 300
                    elif diff_seconds < 60:
                        board_dict['last_seen_text'] = 'Just now'
                        board_dict['online'] = True
                    elif diff_seconds < 3600:
                        mins = int(diff_seconds / 60)
                        board_dict['last_seen_text'] = f'{mins} minute{"s" if mins != 1 else ""} ago'
                        board_dict['online'] = diff_seconds < 120
                    elif diff_seconds < 86400:
                        hours = int(diff_seconds / 3600)
                        board_dict['last_seen_text'] = f'{hours} hour{"s" if hours != 1 else ""} ago'
                        board_dict['online'] = False
                    else:
                        days = diff.days
                        board_dict['last_seen_text'] = f'{days} day{"s" if days != 1 else ""} ago'
                        board_dict['online'] = False
                    
                except Exception as e:
                    logger.error(f"❌ Error parsing timestamp: {e}")
                    board_dict['last_seen_text'] = 'Unknown'
                    board_dict['online'] = False
            else:
                board_dict['last_seen_text'] = 'Never'
                board_dict['online'] = False
            
            if board_dict['last_sync']:
                try:
                    board_dict['last_sync'] = datetime.fromisoformat(board_dict['last_sync']).strftime('%Y-%m-%d %H:%M')
                except:
                    board_dict['last_sync'] = 'Unknown'
            
            boards.append(board_dict)
        
        return jsonify({'success': True, 'boards': boards})
    except Exception as e:
        logger.error(f"❌ Error getting boards: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/boards', methods=['POST'])
@login_required
@require_permission('manage_boards')
def create_board():
    """Create a new board and auto-create doors"""
    conn = None
    try:
        data = request.json
        logger.info(f"💾 Creating board: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Store mac_address if provided so the board can be matched by MAC on reboot
        # (otherwise it relies on the fragile IP-match fallback and can reappear as
        # a new pending adoption after a reboot / DHCP change).
        cursor.execute('''
            INSERT INTO boards (name, ip_address, mac_address, door1_name, door2_name)
            VALUES (?, ?, ?, ?, ?)
        ''', (data['name'], data['ip_address'], data.get('mac_address'), data['door1_name'], data['door2_name']))

        board_id = cursor.lastrowid
        
        cursor.execute('''
            INSERT INTO doors (board_id, door_number, name, relay_endpoint)
            VALUES (?, 1, ?, ?)
        ''', (board_id, data['door1_name'], '/unlock_door1'))
        
        cursor.execute('''
            INSERT INTO doors (board_id, door_number, name, relay_endpoint)
            VALUES (?, 2, ?, ?)
        ''', (board_id, data['door2_name'], '/unlock_door2'))
        
        conn.commit()
        
        logger.info(f"✅ Board created: {data['name']} (ID: {board_id})")
        return jsonify({'success': True, 'message': 'Board created successfully', 'board_id': board_id})
    except sqlite3.IntegrityError as e:
        logger.error(f"⚠️ Integrity error: {e}")
        return jsonify({'success': False, 'message': 'Board with this IP address already exists'}), 400
    except Exception as e:
        logger.error(f"❌ Error creating board: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/boards/<int:board_id>', methods=['PUT'])
@login_required
@require_permission('manage_boards')
def update_board(board_id):
    """Update a board and sync names to ESP32"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating board ID {board_id}")

        conn = get_db()
        cursor = conn.cursor()

        # Get current board IP for syncing
        cursor.execute('SELECT ip_address FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()
        board_ip = board['ip_address'] if board else data['ip_address']

        cursor.execute('''
            UPDATE boards
            SET name = ?, ip_address = ?, door1_name = ?, door2_name = ?
            WHERE id = ?
        ''', (data['name'], data['ip_address'], data['door1_name'], data['door2_name'], board_id))

        cursor.execute('''
            UPDATE doors
            SET name = ?
            WHERE board_id = ? AND door_number = 1
        ''', (data['door1_name'], board_id))

        cursor.execute('''
            UPDATE doors
            SET name = ?
            WHERE board_id = ? AND door_number = 2
        ''', (data['door2_name'], board_id))

        conn.commit()

        # Push name changes to ESP32 board
        sync_success = False
        try:
            import requests
            esp_url = f"http://{data['ip_address']}/api/set-config"
            config_data = {
                'board_name': data['name'],
                'door1_name': data['door1_name'],
                'door2_name': data['door2_name']
            }
            response = requests.post(esp_url, json=config_data, timeout=5)
            if response.status_code == 200:
                sync_success = True
                logger.info(f"✅ Names synced to ESP32 at {data['ip_address']}")
            else:
                logger.warning(f"⚠️ ESP32 sync returned status {response.status_code}")
        except Exception as sync_error:
            logger.warning(f"⚠️ Could not sync names to ESP32: {sync_error}")

        logger.info(f"✅ Board {board_id} updated")
        message = 'Board updated successfully'
        if sync_success:
            message += ' and synced to device'
        else:
            message += ' (device sync pending - will update on next reboot)'
        return jsonify({'success': True, 'message': message})
    except Exception as e:
        logger.error(f"❌ Error updating board: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/boards/<int:board_id>', methods=['DELETE'])
@login_required
@require_permission('manage_boards')
def delete_board(board_id):
    """Delete a board and preserve access logs"""
    conn = None
    try:
        logger.info(f"🗑️ Delete board request: ID={board_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT name FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()
        
        if not board:
            return jsonify({'success': False, 'message': 'Board not found'}), 404
        
        board_name = board['name']
        
        cursor.execute('SELECT COUNT(*) as count FROM doors WHERE board_id = ?', (board_id,))
        door_count = cursor.fetchone()['count']
        
        cursor.execute('''
            SELECT COUNT(*) as count FROM access_logs 
            WHERE door_id IN (SELECT id FROM doors WHERE board_id = ?)
        ''', (board_id,))
        log_count = cursor.fetchone()['count']
        
        logger.info(f"🗑️ Deleting board '{board_name}': {door_count} doors, {log_count} logs will be preserved")
        
        cursor.execute('''
            UPDATE access_logs 
            SET door_id = NULL
            WHERE door_id IN (SELECT id FROM doors WHERE board_id = ?)
        ''', (board_id,))
        
        cursor.execute('''
            DELETE FROM door_schedules 
            WHERE door_id IN (SELECT id FROM doors WHERE board_id = ?)
        ''', (board_id,))
        
        cursor.execute('''
            DELETE FROM group_doors 
            WHERE door_id IN (SELECT id FROM doors WHERE board_id = ?)
        ''', (board_id,))
        
        cursor.execute('DELETE FROM doors WHERE board_id = ?', (board_id,))
        cursor.execute('DELETE FROM boards WHERE id = ?', (board_id,))
        
        conn.commit()
        
        logger.info(f"✅ Board '{board_name}' deleted successfully")
        
        return jsonify({
            'success': True,
            'message': f'Board "{board_name}" deleted successfully'
        })
        
    except Exception as e:
        logger.error(f"❌ Error deleting board {board_id}: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/boards/<int:board_id>/sync', methods=['POST'])
@login_required
def sync_board_route(board_id):
    """Route to sync a single board."""
    result, status = _sync_board_core(board_id)
    return jsonify(result), status


def sync_board(board_id):
    """Internal helper to sync a single board (no request context required).
    Returns the result dict."""
    result, _status = _sync_board_core(board_id)
    return result

@app.route('/api/boards/sync-all', methods=['POST'])
@login_required
def sync_all_boards():
    """Sync all boards"""
    conn = None
    try:
        logger.info("🔄 Syncing all boards")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT id, name, online, ip_address FROM boards')
        boards = cursor.fetchall()

        if not boards:
            return jsonify({'success': True, 'message': 'No boards to sync'})

        success_count = 0
        fail_count = 0
        skipped_count = 0

        logger.info(f"📋 Found {len(boards)} boards in database")

        for board in boards:
            board_id = board['id']
            board_name = board['name']
            board_ip = board['ip_address'] if 'ip_address' in board.keys() else 'unknown'

            logger.info(f"  🔄 Syncing board: {board_name} (ID: {board_id}, IP: {board_ip})")

            if not board['online']:
                logger.info(f"    ⚠️  Board {board_name} (ID: {board_id}, IP: {board_ip}) is offline - skipping")
                skipped_count += 1
                continue
            
            try:
                result, _status = _sync_board_core(board_id)
                if result and result.get('success'):
                    success_count += 1
                else:
                    fail_count += 1
            except Exception as e:
                logger.error(f"    ❌ Error syncing board {board_name}: {e}")
                fail_count += 1
        
        total = len(boards)
        logger.info(f"✅ Sync complete: {success_count} synced, {fail_count} failed, {skipped_count} offline (of {total} total)")

        return jsonify({
            'success': True,
            'message': f'Synced {success_count}/{total} boards ({skipped_count} offline, {fail_count} failed)'
        })
        
    except Exception as e:
        logger.error(f"❌ Error syncing all boards: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/heartbeat', methods=['POST'])
def heartbeat():
    """Receive heartbeat from ESP32 board"""
    conn = None
    try:
        data = request.json
        ip_address = data.get('ip_address')
        
        if not ip_address:
            return jsonify({'success': False, 'message': 'IP address required'}), 400
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE boards 
            SET last_seen = CURRENT_TIMESTAMP, online = 1
            WHERE ip_address = ?
        ''', (ip_address,))
        
        if cursor.rowcount == 0:
            return jsonify({'success': False, 'message': 'Board not found'}), 404

        conn.commit()

        # Serve the controller's LOCAL wall-clock time (as an epoch-style number)
        # so boards align their clocks to the server on every heartbeat instead of
        # relying on NTP (which has fed boards corrupted times in the field).
        # Local-as-epoch keeps the boards timezone/DST-free: the controller's
        # configured timezone (LOCAL_TZ) does all the work.
        local_now = get_local_timestamp()
        server_time_local = int(time.time() + local_now.utcoffset().total_seconds())
        return jsonify({'success': True, 'server_time': server_time_local})
    except Exception as e:
        logger.error(f"❌ Error processing heartbeat: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/board-announce', methods=['POST'])
def board_announce():
    """Board announces itself - identifies by MAC address to handle IP changes"""
    conn = None
    try:
        data = request.json
        board_ip = data.get('board_ip')
        mac_address = data.get('mac_address')
        board_name = data.get('board_name', 'Unknown Board')
        door1_name = data.get('door1_name', 'Door 1')
        door2_name = data.get('door2_name', 'Door 2')

        logger.info(f"📢 Board announced: {board_name} at {board_ip} (MAC: {mac_address})")

        conn = get_db()
        cursor = conn.cursor()

        # STEP 1: Check if this MAC is already adopted (board with new IP)
        cursor.execute('SELECT id, ip_address, name FROM boards WHERE mac_address = ?', (mac_address,))
        existing_board = cursor.fetchone()

        if existing_board:
            old_ip = existing_board['ip_address']
            if old_ip != board_ip:
                # Board got a new IP - update it!
                cursor.execute('''
                    UPDATE boards
                    SET ip_address = ?, last_seen = CURRENT_TIMESTAMP, online = 1
                    WHERE mac_address = ?
                ''', (board_ip, mac_address))
                logger.info(f"  🔄 Board '{existing_board['name']}' IP updated: {old_ip} → {board_ip}")
            else:
                # Just update last_seen timestamp
                cursor.execute('''
                    UPDATE boards
                    SET last_seen = CURRENT_TIMESTAMP, online = 1
                    WHERE mac_address = ?
                ''', (mac_address,))
                logger.info(f"  ℹ️  Board already adopted: {board_ip} (MAC: {mac_address})")

            # Clean up any stale pending_boards entry for this MAC
            cursor.execute('DELETE FROM pending_boards WHERE mac_address = ?', (mac_address,))
            if cursor.rowcount > 0:
                logger.info(f"  🧹 Cleaned up stale pending entry for MAC: {mac_address}")

            conn.commit()

            # Board just (re)booted - push it a fresh sync so schedules/temp codes
            # (RAM-only on the board) and the user DB come back automatically.
            sync_board_after_announce(existing_board['id'])

            return jsonify({
                'success': True,
                'message': 'Board already registered',
                'board_id': existing_board['id'],
                'board_name': existing_board['name']
            })

        # STEP 1.5: Check if this is a legacy board (adopted before MAC tracking)
        # Look for board by IP that doesn't have MAC set yet
        cursor.execute('SELECT id, name FROM boards WHERE ip_address = ? AND (mac_address IS NULL OR mac_address = "")', (board_ip,))
        legacy_board = cursor.fetchone()

        if legacy_board:
            # Update legacy board with its MAC address
            cursor.execute('''
                UPDATE boards
                SET mac_address = ?, last_seen = CURRENT_TIMESTAMP, online = 1
                WHERE id = ?
            ''', (mac_address, legacy_board['id']))

            # Clean up any stale pending_boards entry for this MAC
            cursor.execute('DELETE FROM pending_boards WHERE mac_address = ?', (mac_address,))
            if cursor.rowcount > 0:
                logger.info(f"  🧹 Cleaned up stale pending entry for MAC: {mac_address}")

            conn.commit()
            logger.info(f"  🔧 Legacy board '{legacy_board['name']}' updated with MAC: {mac_address}")

            # Same as above: freshly booted board gets an automatic resync.
            sync_board_after_announce(legacy_board['id'])

            return jsonify({
                'success': True,
                'message': f'Board MAC address recorded: {mac_address}',
                'board_id': legacy_board['id'],
                'board_name': legacy_board['name']
            })

        # STEP 2: Check if MAC is in pending_boards
        cursor.execute('SELECT id FROM pending_boards WHERE mac_address = ?', (mac_address,))
        pending = cursor.fetchone()

        if pending:
            # Update pending board with new IP and info
            cursor.execute('''
                UPDATE pending_boards
                SET ip_address = ?,
                    last_seen = CURRENT_TIMESTAMP,
                    board_name = ?,
                    door1_name = ?,
                    door2_name = ?
                WHERE mac_address = ?
            ''', (board_ip, board_name, door1_name, door2_name, mac_address))
            logger.info(f"  🔄 Updated pending board: {mac_address} (IP: {board_ip})")
        else:
            # STEP 3: New board - add to pending
            cursor.execute('''
                INSERT INTO pending_boards (ip_address, mac_address, board_name, door1_name, door2_name)
                VALUES (?, ?, ?, ?, ?)
            ''', (board_ip, mac_address, board_name, door1_name, door2_name))
            logger.info(f"  ✅ New board added to pending: {mac_address} (IP: {board_ip})")

        conn.commit()

        return jsonify({
            'success': True,
            'message': 'Board announcement received - pending adoption'
        })

    except Exception as e:
        logger.error(f"❌ Error processing board announcement: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/access-log', methods=['POST'])
def receive_access_log():
    """Receive access log from ESP32 board"""
    conn = None
    try:
        data = request.get_json()
        
        logger.info("📥 Access log received from " + data.get('board_ip', 'unknown'))
        logger.info(f"  Door: {data.get('door_name')}")
        logger.info(f"  User: {data.get('user_name')}")
        logger.info(f"  Result: {'GRANTED' if data.get('access_granted') else 'DENIED'}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT d.id, b.name as board_name
            FROM doors d
            JOIN boards b ON d.board_id = b.id
            WHERE b.ip_address = ? AND d.door_number = ?
        ''', (data['board_ip'], data['door_number']))
        
        door = cursor.fetchone()
        
        if not door:
            logger.warning(f"⚠️  Door not found for IP {data['board_ip']}, door {data['door_number']}")
            return jsonify({'success': False, 'message': 'Door not found'}), 404
        
        user_id = None
        user_name_received = data.get('user_name', 'Unknown')
        credential_type_received = data.get('credential_type', '')

        if credential_type_received == 'fire_alarm':
            state = 'TRIGGERED' if data.get('access_granted') else 'CLEARED'
            logger.warning(f"  🔥 FIRE ALARM {state} on {data.get('board_name')} / {data.get('door_name')}")
            user_id = None

        # ✅ FIX: Check if it's a temp code (by credential_type OR by name prefix)
        elif credential_type_received == 'temp_code' or (user_name_received and (user_name_received.startswith('🎫') or user_name_received.startswith('Temp'))):
            # It's a temp code - just use the name as-is, no user lookup needed
            logger.info(f"  🎫 Temp code access: {user_name_received}")
            user_id = None  # Temp codes don't have user IDs
            
        elif user_name_received and user_name_received != 'Unknown' and 'N/A' not in user_name_received:
            cursor.execute('SELECT id, name FROM users WHERE name = ?', (user_name_received,))
            user = cursor.fetchone()
            if user:
                user_id = user['id']
                logger.info(f"  ✅ Matched user: {user['name']} (ID: {user_id})")
            else:
                logger.warning(f"  ⚠️ User '{user_name_received}' not found in database")
        
        received_timestamp = data.get('timestamp')
        if received_timestamp:
            try:
                # ESP32 reports its local wall-clock time; interpret it in the
                # controller's configured timezone (not a hardcoded one).
                local_tz = LOCAL_TZ
                dt_naive = datetime.strptime(received_timestamp, '%Y-%m-%d %H:%M:%S')
                dt_local = local_tz.localize(dt_naive)
                dt_utc = dt_local.astimezone(pytz.UTC)

                # Sanity guard: trust the board's clock only within 5 minutes of
                # server time (boards are heartbeat-aligned to the server, so a
                # bigger deviation means a corrupted clock). Otherwise stamp with
                # the server's own time so a bad clock can't poison the log order.
                drift = abs((dt_utc - datetime.now(pytz.UTC)).total_seconds())
                if drift > 300:
                    logger.warning(f"  ⚠️ Board timestamp '{received_timestamp}' is {int(drift)}s "
                                   f"off server time - stamping with server time instead")
                    timestamp_for_db = format_timestamp_for_db()
                else:
                    timestamp_for_db = dt_utc.strftime('%Y-%m-%d %H:%M:%S')
            except Exception as e:
                logger.warning(f"  ⚠️ Could not parse timestamp, using server time: {e}")
                timestamp_for_db = format_timestamp_for_db()
        else:
            timestamp_for_db = format_timestamp_for_db()
        
        # ✅ Prepare temp_code_name for temp codes
        temp_code_name_to_store = None
        if credential_type_received == 'temp_code':
            temp_code_name_to_store = user_name_received if user_name_received != 'Unknown' else None
        
        cursor.execute('''
            INSERT INTO access_logs (
                door_id, board_name, door_name, credential, 
                credential_type, access_granted, reason, timestamp,
                user_id, temp_code_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            door['id'],
            data.get('board_name', door['board_name']),
            data.get('door_name'),
            data.get('credential'),
            data.get('credential_type'),
            data.get('access_granted'),
            data.get('reason'),
            timestamp_for_db,
            user_id,  # ✅ This will be set for regular users, NULL for temp codes
            temp_code_name_to_store  # ✅ This will be set for temp codes, NULL for regular users
        ))
        
        # ✅ TRACK TEMP CODE USAGE WITH PER-DOOR SUPPORT
        credential_type_check = data.get('credential_type')
        if (credential_type_check == 'pin' or credential_type_check == 'temp_code') and data.get('access_granted'):
            credential = data.get('credential')
            door_id = door['id']  # We already have this from earlier lookup
            
            # Find matching temp code
            cursor.execute('''
                SELECT id, name, usage_type, max_uses, current_uses, active, usage_mode
                FROM temp_codes
                WHERE code = ? AND active = 1
            ''', (credential,))
            
            temp_code = cursor.fetchone()
            
            if temp_code:
                usage_mode = temp_code['usage_mode'] or 'per_door'
                
                # ✅ Track per-door usage
                cursor.execute('''
                    INSERT INTO temp_code_door_usage (temp_code_id, door_id, uses, last_used_at)
                    VALUES (?, ?, 1, ?)
                    ON CONFLICT(temp_code_id, door_id) 
                    DO UPDATE SET uses = uses + 1, last_used_at = ?
                ''', (temp_code['id'], door_id, timestamp_for_db, timestamp_for_db))
                
                # ✅ Update global counter atomically (avoids lost updates when two
                # doors report near-simultaneously). Re-read the committed value for
                # the deactivation checks below.
                cursor.execute('''
                    UPDATE temp_codes
                    SET current_uses = current_uses + 1,
                        last_used_at = ?
                    WHERE id = ?
                ''', (timestamp_for_db, temp_code['id']))

                cursor.execute('SELECT current_uses FROM temp_codes WHERE id = ?', (temp_code['id'],))
                new_uses = cursor.fetchone()['current_uses']
                
                # ✅ Check if should deactivate
                should_deactivate = False
                deactivate_reason = ""
                
                if usage_mode == 'total':
                    # Total usage across all doors
                    if temp_code['usage_type'] == 'one_time' and new_uses >= 1:
                        should_deactivate = True
                        deactivate_reason = "one-time use completed"
                    elif temp_code['usage_type'] == 'limited' and new_uses >= temp_code['max_uses']:
                        should_deactivate = True
                        deactivate_reason = "usage limit reached"
                
                elif usage_mode == 'per_door':
                    # Check if ALL assigned doors have been used
                    cursor.execute('''
                        SELECT d.id
                        FROM doors d
                        JOIN temp_code_doors tcd ON d.id = tcd.door_id
                        WHERE tcd.temp_code_id = ?
                    ''', (temp_code['id'],))
                    
                    assigned_doors = [row['id'] for row in cursor.fetchall()]
                    
                    if assigned_doors:
                        all_doors_exhausted = True
                        for check_door_id in assigned_doors:
                            cursor.execute('''
                                SELECT uses FROM temp_code_door_usage 
                                WHERE temp_code_id = ? AND door_id = ?
                            ''', (temp_code['id'], check_door_id))
                            
                            door_usage = cursor.fetchone()
                            door_uses = door_usage['uses'] if door_usage else 0
                            
                            # Check if this door still has uses remaining
                            if temp_code['usage_type'] == 'one_time' and door_uses < 1:
                                all_doors_exhausted = False
                                break
                            elif temp_code['usage_type'] == 'limited' and door_uses < temp_code['max_uses']:
                                all_doors_exhausted = False
                                break
                        
                        if all_doors_exhausted:
                            should_deactivate = True
                            deactivate_reason = "all doors exhausted"
                
                # Apply deactivation if needed
                if should_deactivate:
                    cursor.execute('UPDATE temp_codes SET active = 0 WHERE id = ?', (temp_code['id'],))
                    logger.info(f"🎫 Temp code '{temp_code['name']}' DEACTIVATED ({deactivate_reason})")
                else:
                    logger.info(f"🎫 Temp code '{temp_code['name']}' used: {new_uses} total uses")
        
        conn.commit()
        
        logger.info("✅ Access log saved to database")
        
        return jsonify({'success': True})
        
    except Exception as e:
        logger.error(f"❌ Error receiving access log: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


        


@app.route('/api/temp-code-usage', methods=['POST'])
def update_temp_code_usage():
    """Compatibility endpoint for ESP32 temp-code usage reports.

    NOTE: Temp-code usage counting is now handled authoritatively in
    /api/access-log (receive_access_log), which does per-door tracking and
    auto-deactivation using the temp_code_doors table. Older firmware also
    POSTs here right after granting a temp code; if this endpoint ALSO
    incremented the counter, every temp-code use would be double-counted.

    So this endpoint intentionally does NOT modify usage counters. It simply
    acknowledges the request so the firmware's fire-and-forget call succeeds.
    (The previous implementation referenced a non-existent `door_id` field and
    a non-existent `temp_codes.doors` column, so it never actually worked.)
    """
    try:
        data = request.get_json(silent=True) or {}
        code = data.get('code')
        logger.info(f"🎫 Temp-code usage ping received (code={code}) - counting handled by /api/access-log")
        return jsonify({'success': True, 'message': 'acknowledged (usage tracked via access-log)'})
    except Exception as e:
        logger.error(f"❌ Error in temp-code-usage compatibility endpoint: {e}")
        return jsonify({'success': True})  # never fail the board's fire-and-forget call



def _sync_board_core(board_id):
    """Core full-sync logic. No auth decorator and no request context needed,
    so this is safe to call from background threads. Returns (result_dict, http_status)."""
    conn = None
    try:
        logger.info(f"🔄 Full sync requested for board {board_id}")

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('SELECT * FROM boards WHERE id = ?', (board_id,))
        board = cursor.fetchone()

        if not board:
            return {'success': False, 'message': 'Board not found'}, 404
        
        # Get all users with their credentials and access
        cursor.execute('SELECT * FROM users WHERE active = 1')
        users_data = cursor.fetchall()
        
        users = []
        for user in users_data:
            user_dict = {
                'name': user['name'],
                'active': user['active'],
                'cards': [],
                'pins': [],
                'doors': []
            }
            
            cursor.execute('SELECT card_number FROM user_cards WHERE user_id = ? AND active = 1', (user['id'],))
            user_dict['cards'] = [row['card_number'] for row in cursor.fetchall()]
            
            cursor.execute('SELECT pin FROM user_pins WHERE user_id = ? AND active = 1', (user['id'],))
            user_dict['pins'] = [row['pin'] for row in cursor.fetchall()]
            
            cursor.execute('''
                SELECT DISTINCT d.door_number
                FROM doors d
                JOIN group_doors gd ON d.id = gd.door_id
                JOIN user_groups ug ON gd.group_id = ug.group_id
                WHERE ug.user_id = ? AND d.board_id = ?
            ''', (user['id'], board_id))
            
            user_dict['doors'] = [row['door_number'] for row in cursor.fetchall()]
            
            users.append(user_dict)
        
        # Get door schedules for this board
        cursor.execute('''
            SELECT d.door_number, ds.schedule_type, ds.day_of_week, ds.start_time, ds.end_time
            FROM door_schedules ds
            JOIN doors d ON ds.door_id = d.id
            WHERE d.board_id = ? AND ds.active = 1
            ORDER BY d.door_number, ds.priority DESC, ds.day_of_week, ds.start_time
        ''', (board_id,))
        
        door_schedules = {}
        for row in cursor.fetchall():
            door_num = str(row['door_number'])
            if door_num not in door_schedules:
                door_schedules[door_num] = []
            
            door_schedules[door_num].append({
                'type': row['schedule_type'],
                'day': row['day_of_week'],
                'start': row['start_time'],
                'end': row['end_time']
            })
        
        # Get door names for this board
        cursor.execute('''
            SELECT door_number, name 
            FROM doors 
            WHERE board_id = ?
            ORDER BY door_number
        ''', (board_id,))
        
        door_names = {}
        for row in cursor.fetchall():
            door_names[str(row['door_number'])] = row['name']
        
        # ✅ NEW: Get temp codes for this board
        cursor.execute('''
            SELECT tc.*
            FROM temp_codes tc
            WHERE tc.active = 1
        ''')
        
        temp_codes_data = cursor.fetchall()
        temp_codes = []
        
        for tc in temp_codes_data:
            tc_dict = {
                'code': tc['code'],
                'name': tc['name'],
                'usage_type': tc['usage_type'],
                'max_uses': tc['max_uses'],
                'current_uses': tc['current_uses'],
                'time_type': tc['time_type'],
                'valid_hours': tc['valid_hours'],
                'valid_from': tc['valid_from'],
                'valid_until': tc['valid_until'],
                'last_activated_at': tc['last_activated_at'],
                'access_method': tc['access_method'],
                'doors': []
            }
            
            # Get doors this temp code can access (only for THIS board)
            if tc['access_method'] == 'groups':
                cursor.execute('''
                    SELECT DISTINCT d.door_number
                    FROM doors d
                    JOIN group_doors gd ON d.id = gd.door_id
                    JOIN temp_code_groups tcg ON gd.group_id = tcg.group_id
                    WHERE tcg.temp_code_id = ? AND d.board_id = ?
                ''', (tc['id'], board_id))
            else:
                cursor.execute('''
                    SELECT d.door_number
                    FROM doors d
                    JOIN temp_code_doors tcd ON d.id = tcd.door_id
                    WHERE tcd.temp_code_id = ? AND d.board_id = ?
                ''', (tc['id'], board_id))
            
            tc_dict['doors'] = [row['door_number'] for row in cursor.fetchall()]
            
            # Only include temp codes that have access to at least one door on this board
            if tc_dict['doors']:
                temp_codes.append(tc_dict)

        # ✅ NEW: Get user schedules
        cursor.execute('''
            SELECT u.id, u.name, st.day_of_week, st.start_time, st.end_time
            FROM users u
            JOIN user_schedules us ON u.id = us.user_id
            JOIN access_schedules s ON us.schedule_id = s.id
            JOIN schedule_times st ON s.id = st.schedule_id
            WHERE u.active = 1 AND s.active = 1
            ORDER BY u.name, st.day_of_week, st.start_time
        ''')
        
        schedule_data = cursor.fetchall()
        user_schedules = {}
        
        for row in schedule_data:
            user_name = row['name']
            if user_name not in user_schedules:
                user_schedules[user_name] = []
            
            user_schedules[user_name].append({
                'day': row['day_of_week'],
                'start': row['start_time'],
                'end': row['end_time']
            })
        
        # ✅ Get unlock durations for this board's doors
        cursor.execute('''
            SELECT door_number, unlock_duration
            FROM doors
            WHERE board_id = ?
        ''', (board_id,))
        
        unlock_durations = {}
        for row in cursor.fetchall():
            door_key = f"door{row['door_number']}"
            unlock_durations[door_key] = row['unlock_duration'] or 3000

        # ✅ ADD THIS SECTION - Get door emergency overrides
        cursor.execute('''
            SELECT door_number, emergency_override
            FROM doors
            WHERE board_id = ? AND emergency_override IS NOT NULL
        ''', (board_id,))
        
        door_overrides = []
        for row in cursor.fetchall():
            door_overrides.append({
                'door_number': row['door_number'],
                'mode': row['emergency_override']
            })
        
        logger.info(f"  📤 Emergency mode: {board['emergency_mode']}")
        logger.info(f"  📤 Door overrides: {len(door_overrides)}")
        
        sync_data = {
            'users': users,
            'door_schedules': door_schedules,
            'door_names': door_names,
            'temp_codes': temp_codes,
            'user_schedules': user_schedules,
            'unlock_durations': unlock_durations,
            'emergency_mode': board['emergency_mode'],  # ✅ ADD THIS
            'door_overrides': door_overrides  # ✅ ADD THIS
        }

        # Send to board (increased timeout for large user databases)
        board_url = f"http://{board['ip_address']}/api/sync"

        response = requests.post(board_url, json=sync_data, timeout=30)
        
        if response.status_code == 200:
            cursor.execute('UPDATE boards SET last_sync = CURRENT_TIMESTAMP WHERE id = ?', (board_id,))
            conn.commit()

            logger.info(f"✅ Board {board_id} synced - {len(users)} users, {len(temp_codes)} temp codes sent")
            return {
                'success': True,
                'message': f'Synced {len(users)} users and {len(temp_codes)} temp codes to board'
            }, 200
        else:
            logger.error(f"❌ Board sync failed: HTTP {response.status_code}")
            return {'success': False, 'message': 'Board did not accept sync'}, 500

    except Exception as e:
        logger.error(f"❌ Error syncing board: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {'success': False, 'message': str(e)}, 500
    finally:
        if conn:
            conn.close()


@app.route('/api/boards/<int:board_id>/sync-full', methods=['POST'])
@login_required
def sync_board_full(board_id):
    """Route wrapper around _sync_board_core()."""
    result, status = _sync_board_core(board_id)
    return jsonify(result), status

# ==================== PENDING BOARDS API ====================
@app.route('/api/pending-boards', methods=['GET'])
@login_required
def get_pending_boards():
    """Get all boards waiting to be adopted"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM pending_boards ORDER BY first_seen DESC')
        
        pending_data = cursor.fetchall()
        pending = []
        
        for board in pending_data:
            board_dict = dict(board)
            
            try:
                board_dict['first_seen'] = datetime.fromisoformat(board_dict['first_seen']).strftime('%Y-%m-%d %H:%M:%S')
                board_dict['last_seen'] = datetime.fromisoformat(board_dict['last_seen']).strftime('%Y-%m-%d %H:%M:%S')
            except:
                pass
            
            pending.append(board_dict)
        
        return jsonify({'success': True, 'pending_boards': pending})
    except Exception as e:
        logger.error(f"❌ Error getting pending boards: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/pending-boards/<int:pending_id>/adopt', methods=['POST'])
@login_required
def adopt_pending_board(pending_id):
    """Adopt a pending board - move it to main boards table AND configure it"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('SELECT * FROM pending_boards WHERE id = ?', (pending_id,))
        pending = cursor.fetchone()

        if not pending:
            return jsonify({'success': False, 'message': 'Pending board not found'}), 404

        # Check by MAC address (primary identifier) instead of IP
        cursor.execute('SELECT id, name FROM boards WHERE mac_address = ?', (pending['mac_address'],))
        existing = cursor.fetchone()
        if existing:
            return jsonify({'success': False, 'message': f"Board with this MAC already exists as '{existing['name']}'"}), 400

        # Get controller settings from request body or use defaults
        data = request.json or {}
        use_default = data.get('use_default', True)

        if use_default:
            # Get default settings from database
            cursor.execute('SELECT * FROM controller_settings WHERE id = 1')
            settings = cursor.fetchone()
            if settings and settings['default_controller_address']:
                controller_protocol = settings['default_protocol'] or 'http'
                controller_address = settings['default_controller_address']
                controller_port = settings['default_controller_port']
            else:
                # Fallback to request host if no default is configured
                controller_protocol = 'http'
                controller_address = request.host.split(':')[0]
                controller_port = 8100
        else:
            # Use custom settings from request
            controller_protocol = data.get('controller_protocol', 'http') or 'http'
            controller_address = data.get('controller_address', '')
            controller_port = data.get('controller_port')

            if not controller_address:
                # Fallback to request host if no address provided
                controller_address = request.host.split(':')[0]

        # Set default port based on protocol if not specified
        # HTTPS uses 443, HTTP uses 8100 (custom app port)
        if controller_port is None or controller_port == '' or controller_port == 0:
            controller_port = 443 if controller_protocol == 'https' else 8100
        else:
            controller_port = int(controller_port)

        cursor.execute('''
            INSERT INTO boards (name, ip_address, mac_address, door1_name, door2_name)
            VALUES (?, ?, ?, ?, ?)
        ''', (pending['board_name'], pending['ip_address'], pending['mac_address'], pending['door1_name'], pending['door2_name']))

        board_id = cursor.lastrowid

        cursor.execute('''
            INSERT INTO doors (board_id, door_number, name, relay_endpoint)
            VALUES (?, 1, ?, ?)
        ''', (board_id, pending['door1_name'], '/unlock_door1'))

        cursor.execute('''
            INSERT INTO doors (board_id, door_number, name, relay_endpoint)
            VALUES (?, 2, ?, ?)
        ''', (board_id, pending['door2_name'], '/unlock_door2'))

        cursor.execute('DELETE FROM pending_boards WHERE id = ?', (pending_id,))

        conn.commit()

        logger.info(f"✅ Board adopted: {pending['board_name']} ({pending['ip_address']}) - ID: {board_id}")

        try:
            board_url = f"http://{pending['ip_address']}/api/set-controller"

            # Build the controller URL that the board will use to communicate back
            config_data = {
                'controller_ip': controller_address,
                'controller_port': controller_port,
                'controller_protocol': controller_protocol
            }

            logger.info(f"🔧 Configuring board to use controller at {controller_protocol}://{controller_address}:{controller_port}")

            response = requests.post(board_url, json=config_data, timeout=5)

            if response.status_code == 200:
                logger.info(f"✅ Board configured successfully!")

                time.sleep(2)

                logger.info(f"🔄 Syncing user database to board...")
                sync_data, _sync_status = _sync_board_core(board_id)

                if sync_data and sync_data.get('success'):
                    logger.info(f"✅ Board synced with user database!")

                return jsonify({
                    'success': True,
                    'message': f'Board adopted and configured to use {controller_protocol}://{controller_address}:{controller_port}',
                    'board_id': board_id
                })
            else:
                logger.warning(f"⚠️ Board adopted but configuration failed: HTTP {response.status_code}")
                return jsonify({
                    'success': True,
                    'message': 'Board adopted but auto-configuration failed - please sync manually',
                    'board_id': board_id
                })

        except Exception as config_error:
            logger.warning(f"⚠️ Board adopted but configuration failed: {config_error}")
            return jsonify({
                'success': True,
                'message': 'Board adopted but auto-configuration failed - please sync manually',
                'board_id': board_id
            })

    except Exception as e:
        logger.error(f"❌ Error adopting board: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/pending-boards/<int:pending_id>', methods=['DELETE'])
@login_required
def delete_pending_board(pending_id):
    """Reject/delete a pending board"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM pending_boards WHERE id = ?', (pending_id,))
        
        conn.commit()
        
        logger.info(f"🗑️ Pending board {pending_id} deleted")
        return jsonify({'success': True, 'message': 'Pending board removed'})
    except Exception as e:
        logger.error(f"❌ Error deleting pending board: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== CONTROLLER SETTINGS API ====================

@app.route('/api/controller-settings', methods=['GET'])
@login_required
def get_controller_settings():
    """Get default controller settings for board adoption"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('SELECT * FROM controller_settings WHERE id = 1')
        settings = cursor.fetchone()

        if settings:
            return jsonify({
                'success': True,
                'settings': {
                    'default_protocol': settings['default_protocol'],
                    'default_controller_address': settings['default_controller_address'],
                    'default_controller_port': settings['default_controller_port']
                }
            })
        else:
            # Return defaults if no settings exist
            return jsonify({
                'success': True,
                'settings': {
                    'default_protocol': 'http',
                    'default_controller_address': '',
                    'default_controller_port': 8100
                }
            })
    except Exception as e:
        logger.error(f"❌ Error getting controller settings: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/controller-settings', methods=['POST'])
@login_required
def save_controller_settings():
    """Save default controller settings for board adoption"""
    conn = None
    try:
        data = request.json
        default_protocol = data.get('default_protocol', 'http')
        default_controller_address = data.get('default_controller_address', '')
        default_controller_port = data.get('default_controller_port', 8100)

        # Validate protocol
        if default_protocol not in ['http', 'https']:
            return jsonify({'success': False, 'message': 'Protocol must be http or https'}), 400

        # Validate port
        try:
            default_controller_port = int(default_controller_port)
            if default_controller_port < 1 or default_controller_port > 65535:
                raise ValueError("Port out of range")
        except (ValueError, TypeError):
            return jsonify({'success': False, 'message': 'Port must be a number between 1 and 65535'}), 400

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute('''
            INSERT OR REPLACE INTO controller_settings
            (id, default_protocol, default_controller_address, default_controller_port, updated_at)
            VALUES (1, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (default_protocol, default_controller_address, default_controller_port))

        conn.commit()

        logger.info(f"✅ Controller settings saved: {default_protocol}://{default_controller_address}:{default_controller_port}")

        return jsonify({
            'success': True,
            'message': 'Controller settings saved successfully'
        })
    except Exception as e:
        logger.error(f"❌ Error saving controller settings: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== BACKGROUND IMAGE API ====================

BACKGROUND_IMAGE_PATH = '/data/background_image'
BACKGROUND_SETTINGS_FILE = '/data/background_settings.json'

@app.route('/api/background', methods=['GET'])
@login_required
def get_background_settings():
    """Get background image settings"""
    try:
        settings = {
            'enabled': False,
            'mode': 'cover',  # 'cover' = one big picture, 'repeat' = tiled
            'has_image': os.path.exists(BACKGROUND_IMAGE_PATH)
        }

        if os.path.exists(BACKGROUND_SETTINGS_FILE):
            with open(BACKGROUND_SETTINGS_FILE, 'r') as f:
                saved = json.load(f)
                settings.update(saved)

        settings['has_image'] = os.path.exists(BACKGROUND_IMAGE_PATH)

        return jsonify({'success': True, 'settings': settings})
    except Exception as e:
        logger.error(f"❌ Error getting background settings: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/background', methods=['POST'])
@login_required
def save_background_settings():
    """Save background settings (mode, enabled)"""
    try:
        data = request.json
        settings = {
            'enabled': data.get('enabled', False),
            'mode': data.get('mode', 'cover')
        }

        # Validate mode
        if settings['mode'] not in ['cover', 'repeat']:
            return jsonify({'success': False, 'message': 'Mode must be "cover" or "repeat"'}), 400

        with open(BACKGROUND_SETTINGS_FILE, 'w') as f:
            json.dump(settings, f)

        logger.info(f"✅ Background settings saved: enabled={settings['enabled']}, mode={settings['mode']}")
        return jsonify({'success': True, 'message': 'Background settings saved'})
    except Exception as e:
        logger.error(f"❌ Error saving background settings: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/background/upload', methods=['POST'])
@login_required
def upload_background():
    """Upload background image"""
    try:
        if 'image' not in request.files:
            return jsonify({'success': False, 'message': 'No image file provided'}), 400

        file = request.files['image']
        if file.filename == '':
            return jsonify({'success': False, 'message': 'No file selected'}), 400

        # Check file type
        allowed_extensions = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
        ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
        if ext not in allowed_extensions:
            return jsonify({'success': False, 'message': f'File type not allowed. Use: {", ".join(allowed_extensions)}'}), 400

        # Save the file
        file.save(BACKGROUND_IMAGE_PATH)

        logger.info(f"✅ Background image uploaded: {file.filename}")
        return jsonify({'success': True, 'message': 'Background image uploaded successfully'})
    except Exception as e:
        logger.error(f"❌ Error uploading background: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/background/image', methods=['GET'])
def get_background_image():
    """Serve the background image"""
    try:
        if os.path.exists(BACKGROUND_IMAGE_PATH):
            return send_file(BACKGROUND_IMAGE_PATH, mimetype='image/png')
        else:
            return jsonify({'success': False, 'message': 'No background image'}), 404
    except Exception as e:
        logger.error(f"❌ Error serving background image: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/background/delete', methods=['DELETE'])
@login_required
def delete_background():
    """Delete background image"""
    try:
        if os.path.exists(BACKGROUND_IMAGE_PATH):
            os.remove(BACKGROUND_IMAGE_PATH)
            logger.info("✅ Background image deleted")

        # Also disable background in settings
        if os.path.exists(BACKGROUND_SETTINGS_FILE):
            with open(BACKGROUND_SETTINGS_FILE, 'r') as f:
                settings = json.load(f)
            settings['enabled'] = False
            with open(BACKGROUND_SETTINGS_FILE, 'w') as f:
                json.dump(settings, f)

        return jsonify({'success': True, 'message': 'Background image deleted'})
    except Exception as e:
        logger.error(f"❌ Error deleting background: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

# ==================== DOOR API ====================

@app.route('/api/doors', methods=['GET'])
@login_required
def get_doors():
    """Get all doors"""
    conn = None
    try:
        mark_stale_boards_offline()
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT d.*, b.name as board_name, b.ip_address, b.online as board_online,
                   b.emergency_mode
            FROM doors d
            JOIN boards b ON d.board_id = b.id
            ORDER BY b.name, d.door_number
        ''')
        
        doors_data = cursor.fetchall()
        
        doors = []
        for door in doors_data:
            door_dict = dict(door)
            
            status = "🔒 Locked"
            status_reason = ""
            status_color = "#64748b"
            
            if door['emergency_override']:
                if door['emergency_override'] == 'lock':
                    status = "🚨 Emergency Locked"
                    status_color = "#ef4444"
                elif door['emergency_override'] == 'unlock':
                    status = "🚨 Emergency Unlocked"
                    status_color = "#f59e0b"
            
            elif door_dict.get('emergency_mode'):
                if door_dict['emergency_mode'] == 'lock':
                    status = "🚨 Emergency Lockdown"
                    status_color = "#ef4444"
                elif door_dict['emergency_mode'] == 'unlock':
                    status = "🚨 Emergency Evacuation"
                    status_color = "#f59e0b"
            
            else:
                current_mode = get_current_door_mode(door['id'])
                
                if current_mode['mode'] == 'unlock':
                    status = "🔓 Unlocked"
                    status_reason = f"by schedule: {current_mode['schedule_name']}"
                    status_color = "#10b981"
                elif current_mode['mode'] == 'locked':
                    status = "🔒 Locked"
                    status_reason = f"by schedule: {current_mode['schedule_name']}"
                    status_color = "#ef4444"
                else:
                    if current_mode['schedule_name']:
                        status = "🔐 Controlled"
                        status_reason = f"by schedule: {current_mode['schedule_name']}"
                        status_color = "#3b82f6"
                    else:
                        status = "🔐 Controlled"
                        status_reason = "requires credentials"
                        status_color = "#3b82f6"
            
            door_dict['status'] = status
            door_dict['status_reason'] = status_reason
            door_dict['status_color'] = status_color
            
            doors.append(door_dict)
        
        return jsonify({'success': True, 'doors': doors})
    except Exception as e:
        logger.error(f"❌ Error getting doors: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

def get_current_door_mode(door_id):
    """Get the current mode of a door based on schedules"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        now = datetime.now(LOCAL_TZ)
        current_day = now.weekday()
        current_time = now.strftime('%H:%M:%S')
        
        cursor.execute('''
            SELECT ds.*, s.name as schedule_name
            FROM door_schedules ds
            JOIN (
                SELECT DISTINCT name
                FROM door_schedules
                WHERE door_id = ? AND day_of_week = ? 
                  AND start_time <= ? AND end_time > ?
            ) s ON ds.name = s.name
            WHERE ds.door_id = ? AND ds.day_of_week = ?
              AND ds.start_time <= ? AND ds.end_time > ?
            ORDER BY ds.priority DESC
            LIMIT 1
        ''', (door_id, current_day, current_time, current_time,
              door_id, current_day, current_time, current_time))
        
        schedule = cursor.fetchone()
        
        if schedule:
            return {
                'mode': schedule['schedule_type'],
                'schedule_name': schedule['name']
            }
        else:
            return {
                'mode': 'controlled',
                'schedule_name': None
            }
            
    except Exception as e:
        logger.error(f"Error getting door mode: {e}")
        return {
            'mode': 'controlled',
            'schedule_name': None
        }
    finally:
        if conn:
            conn.close()

@app.route('/api/doors/<int:door_id>/unlock', methods=['POST'])
@login_required
def unlock_door(door_id):
    """Manually unlock a specific door"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT d.*, b.ip_address, b.online, b.name as board_name
            FROM doors d
            JOIN boards b ON d.board_id = b.id
            WHERE d.id = ?
        ''', (door_id,))
        
        door = cursor.fetchone()
        
        if not door:
            return jsonify({'success': False, 'message': 'Door not found'}), 404
        
        if not door['online']:
            return jsonify({'success': False, 'message': 'Board is offline'}), 503
        
        # Get current logged-in user
        manual_user = get_current_user()  # Returns username from session
        
        cursor.execute('''
            INSERT INTO access_logs (
                door_id, board_name, door_name, credential, 
                credential_type, access_granted, reason, timestamp,
                user_id, temp_code_name
            ) VALUES (?, ?, ?, 'Manual', 'manual', 1, ?, ?, NULL, ?)
        ''', (
            door_id, 
            door['board_name'], 
            door['name'], 
            f'Manual unlock by {manual_user}',
            format_timestamp_for_db(),
            f'👤 {manual_user}'  # This will show in logs
        ))
        
        conn.commit()
        
        try:
            url = f"http://{door['ip_address']}/unlock?door={door['door_number']}"
            
            logger.info(f"🔓 Sending manual unlock to {url}")
            response = requests.get(
                url, 
                auth=HTTPBasicAuth('admin', 'admin'),
                timeout=5
            )
            logger.info(f"✅ ESP32 Response: {response.status_code}")
        except Exception as e:
            logger.error(f"❌ Failed to send unlock command to ESP32: {e}")
        
        return jsonify({'success': True, 'message': f'{door["name"]} unlocked'})
    except Exception as e:
        logger.error(f"❌ Error unlocking door: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/doors/<int:door_id>/settings', methods=['POST'])
@login_required
def save_door_settings(door_id):
    """Save door settings (unlock duration)"""
    conn = None
    try:
        data = request.json
        unlock_duration = data.get('unlock_duration', 3000)
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Update door settings
        cursor.execute('''
            UPDATE doors 
            SET unlock_duration = ?
            WHERE id = ?
        ''', (unlock_duration, door_id))
        
        conn.commit()
        
        logger.info(f"✅ Door settings saved for door {door_id}: unlock_duration={unlock_duration}ms")
        
        # ✅ Get the board for this door and sync it
        cursor.execute('SELECT board_id FROM doors WHERE id = ?', (door_id,))
        result = cursor.fetchone()
        
        if result:
            board_id = result['board_id']
            
            # Trigger board sync
            cursor.execute('SELECT ip_address FROM boards WHERE id = ?', (board_id,))
            board = cursor.fetchone()
            
            if board:
                try:
                    sync_board(board_id)  # ✅ Just board_id
                    logger.info(f"✅ Board {board_id} synced with new door settings")
                except Exception as e:
                    logger.error(f"⚠️ Failed to sync board after settings update: {e}")
        
        return jsonify({
            'success': True,
            'message': 'Door settings saved and synced to board'
        })
        
    except Exception as e:
        logger.error(f"❌ Error saving door settings: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()
# ==================== DOOR SCHEDULES API ====================

@app.route('/api/door-schedules/<int:door_id>', methods=['GET'])
@login_required
def get_door_schedules(door_id):
    """Get all schedules for a specific door"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT * FROM door_schedules
            WHERE door_id = ? AND active = 1
            ORDER BY priority DESC, day_of_week, start_time
        ''', (door_id,))
        
        schedules_data = cursor.fetchall()
        schedules = [dict(row) for row in schedules_data]
        
        return jsonify({'success': True, 'schedules': schedules})
    except Exception as e:
        logger.error(f"❌ Error getting door schedules: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/door-schedules/<int:door_id>', methods=['POST'])
@login_required
def save_door_schedules(door_id):
    """Save door schedules (replaces existing)"""
    conn = None
    try:
        data = request.json
        schedules = data.get('schedules', [])
        
        logger.info(f"💾 Saving {len(schedules)} schedules for door {door_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM door_schedules WHERE door_id = ?', (door_id,))
        
        for schedule in schedules:
            days = schedule.get('days', [])
            
            for day in days:
                cursor.execute('''
                    INSERT INTO door_schedules 
                    (door_id, name, schedule_type, day_of_week, start_time, end_time, priority, active)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                ''', (
                    door_id,
                    schedule.get('name', 'Unnamed Schedule'),
                    schedule.get('type', 'controlled'),
                    day,
                    schedule.get('start_time', '09:00:00'),
                    schedule.get('end_time', '17:00:00'),
                    schedule.get('priority', 0)
                ))
        
        conn.commit()
        
        logger.info(f"✅ Door schedules saved for door {door_id}")
        return jsonify({'success': True, 'message': 'Schedules saved successfully'})
    except Exception as e:
        logger.error(f"❌ Error saving door schedules: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/door-schedules/<int:door_id>', methods=['DELETE'])
@login_required
def delete_door_schedules(door_id):
    """Delete all schedules for a door"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM door_schedules WHERE door_id = ?', (door_id,))
        
        conn.commit()
        
        logger.info(f"✅ Door schedules deleted for door {door_id}")
        return jsonify({'success': True, 'message': 'Schedules deleted successfully'})
    except Exception as e:
        logger.error(f"❌ Error deleting door schedules: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/door-schedules/<int:target_door_id>/copy', methods=['POST'])
@login_required
def copy_door_schedule(target_door_id):
    """Copy a door schedule to another door"""
    conn = None
    try:
        data = request.json
        schedule = data.get('schedule')
        
        if not schedule:
            return jsonify({'success': False, 'message': 'No schedule data provided'}), 400
        
        logger.info(f"📋 Copying schedule '{schedule['name']}' to door {target_door_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # ✅ Copy directly to door_schedules table (matching your save_door_schedules structure)
        days = schedule.get('days', [])
        
        for day in days:
            cursor.execute('''
                INSERT INTO door_schedules 
                (door_id, name, schedule_type, day_of_week, start_time, end_time, priority, active)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            ''', (
                target_door_id,
                f"{schedule.get('name', 'Unnamed Schedule')} (Copy)",
                schedule.get('type', 'controlled'),
                day,
                schedule.get('start_time', '09:00:00'),
                schedule.get('end_time', '17:00:00'),
                schedule.get('priority', 0)
            ))
        
        conn.commit()
        
        logger.info(f"✅ Copied schedule '{schedule['name']}' to door {target_door_id} ({len(days)} day entries created)")
        
        return jsonify({
            'success': True,
            'message': f"Schedule copied successfully"
        })
        
    except Exception as e:
        logger.error(f"❌ Error copying schedule: {e}")
        import traceback
        logger.error(traceback.format_exc())
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== USER API ====================
@app.route('/api/users', methods=['GET'])
@login_required
def get_users():
    """Get all users with their credentials and group assignments"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM users ORDER BY name')
        users_data = cursor.fetchall()
        
        users = []
        for user in users_data:
            user_dict = dict(user)
            
            cursor.execute('SELECT * FROM user_cards WHERE user_id = ?', (user['id'],))
            user_dict['cards'] = [dict(card) for card in cursor.fetchall()]
            
            cursor.execute('SELECT * FROM user_pins WHERE user_id = ?', (user['id'],))
            user_dict['pins'] = [dict(pin) for pin in cursor.fetchall()]
            
            cursor.execute('''
                SELECT ag.* 
                FROM access_groups ag
                JOIN user_groups ug ON ag.id = ug.group_id
                WHERE ug.user_id = ?
            ''', (user['id'],))
            user_dict['groups'] = [dict(group) for group in cursor.fetchall()]
            
            cursor.execute('''
                SELECT s.* 
                FROM access_schedules s
                JOIN user_schedules us ON s.id = us.schedule_id
                WHERE us.user_id = ?
            ''', (user['id'],))
            user_dict['schedules'] = [dict(schedule) for schedule in cursor.fetchall()]
            
            users.append(user_dict)
        
        return jsonify({'success': True, 'users': users})
    except Exception as e:
        logger.error(f"❌ Error getting users: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/users', methods=['POST'])
@login_required
@require_permission('manage_users')
def create_user():
    """Create a new user"""
    conn = None
    try:
        data = request.json
        logger.info(f"👤 Creating user: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # ✅ NEW: Check for duplicate cards
        if 'cards' in data:
            for card in data['cards']:
                card_number = card['number']
                cursor.execute('''
                    SELECT u.name 
                    FROM user_cards uc
                    JOIN users u ON uc.user_id = u.id
                    WHERE uc.card_number = ?
                ''', (card_number,))
                
                existing = cursor.fetchone()
                if existing:
                    logger.warning(f"⚠️ Card {card_number} already assigned to {existing['name']}")
                    return jsonify({
                        'success': False, 
                        'message': f"Card {card_number} is already registered to user '{existing['name']}'"
                    }), 400
        
        # ✅ NEW: Check for duplicate PINs
        if 'pins' in data:
            for pin in data['pins']:
                pin_code = pin['pin']
                
                # Check in user_pins
                cursor.execute('''
                    SELECT u.name 
                    FROM user_pins up
                    JOIN users u ON up.user_id = u.id
                    WHERE up.pin = ?
                ''', (pin_code,))
                
                existing = cursor.fetchone()
                if existing:
                    logger.warning(f"⚠️ PIN {pin_code} already assigned to {existing['name']}")
                    return jsonify({
                        'success': False, 
                        'message': f"PIN {pin_code} is already registered to user '{existing['name']}'"
                    }), 400
                
                # Check in temp_codes
                cursor.execute('''
                    SELECT name 
                    FROM temp_codes
                    WHERE code = ?
                ''', (pin_code,))
                
                existing_temp = cursor.fetchone()
                if existing_temp:
                    logger.warning(f"⚠️ PIN {pin_code} already used as temp code '{existing_temp['name']}'")
                    return jsonify({
                        'success': False, 
                        'message': f"PIN {pin_code} is already used as temporary code '{existing_temp['name']}'"
                    }), 400
        
        # ✅ All checks passed - proceed with creation
        cursor.execute('''
            INSERT INTO users (name, active, valid_from, valid_until, notes)
            VALUES (?, ?, ?, ?, ?)
        ''', (
            data['name'],
            data.get('active', True),
            data.get('valid_from'),
            data.get('valid_until'),
            data.get('notes', '')
        ))
        
        user_id = cursor.lastrowid
        
        if 'cards' in data:
            for card in data['cards']:
                cursor.execute('''
                    INSERT INTO user_cards (user_id, card_number, card_format)
                    VALUES (?, ?, ?)
                ''', (user_id, card['number'], card.get('format', 'wiegand26')))
        
        if 'pins' in data:
            for pin in data['pins']:
                cursor.execute('''
                    INSERT INTO user_pins (user_id, pin)
                    VALUES (?, ?)
                ''', (user_id, pin['pin']))
        
        if 'group_ids' in data:
            for group_id in data['group_ids']:
                cursor.execute('''
                    INSERT INTO user_groups (user_id, group_id)
                    VALUES (?, ?)
                ''', (user_id, group_id))
        
        if 'schedule_ids' in data:
            for schedule_id in data['schedule_ids']:
                cursor.execute('''
                    INSERT INTO user_schedules (user_id, schedule_id)
                    VALUES (?, ?)
                ''', (user_id, schedule_id))
        
        conn.commit()

        # Audit log
        log_admin_action('USER_CREATED', f"Created user '{data['name']}' (ID: {user_id})", data['name'])

        logger.info(f"✅ User created: {data['name']} (ID: {user_id})")
        trigger_async_sync()  # push the new user to boards without blocking the response
        return jsonify({'success': True, 'message': 'User created successfully', 'user_id': user_id})
    except Exception as e:
        logger.error(f"❌ Error creating user: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/users/<int:user_id>', methods=['PUT'])
@login_required
@require_permission('manage_users')
def update_user(user_id):
    """Update a user"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating user ID {user_id}")

        conn = get_db()
        cursor = conn.cursor()

        # ✅ Check for duplicate cards (exclude this user's own cards)
        if 'cards' in data:
            for card in data['cards']:
                card_number = card['number']
                cursor.execute('''
                    SELECT u.name
                    FROM user_cards uc
                    JOIN users u ON uc.user_id = u.id
                    WHERE uc.card_number = ? AND uc.user_id != ?
                ''', (card_number, user_id))

                existing = cursor.fetchone()
                if existing:
                    logger.warning(f"⚠️ Card {card_number} already assigned to {existing['name']}")
                    return jsonify({
                        'success': False,
                        'message': f"Card {card_number} is already registered to user '{existing['name']}'"
                    }), 400

        # ✅ Check for duplicate PINs (exclude this user's own PINs)
        if 'pins' in data:
            for pin in data['pins']:
                pin_code = pin['pin']

                # Check in user_pins (exclude current user)
                cursor.execute('''
                    SELECT u.name
                    FROM user_pins up
                    JOIN users u ON up.user_id = u.id
                    WHERE up.pin = ? AND up.user_id != ?
                ''', (pin_code, user_id))

                existing = cursor.fetchone()
                if existing:
                    logger.warning(f"⚠️ PIN {pin_code} already assigned to {existing['name']}")
                    return jsonify({
                        'success': False,
                        'message': f"PIN {pin_code} is already registered to user '{existing['name']}'"
                    }), 400

                # Check in temp_codes
                cursor.execute('''
                    SELECT name
                    FROM temp_codes
                    WHERE code = ?
                ''', (pin_code,))

                existing_temp = cursor.fetchone()
                if existing_temp:
                    logger.warning(f"⚠️ PIN {pin_code} already used as temp code '{existing_temp['name']}'")
                    return jsonify({
                        'success': False,
                        'message': f"PIN {pin_code} is already in use as temporary code '{existing_temp['name']}'"
                    }), 400

        cursor.execute('''
            UPDATE users
            SET name = ?, active = ?, valid_from = ?, valid_until = ?, notes = ?
            WHERE id = ?
        ''', (
            data['name'],
            data.get('active', True),
            data.get('valid_from'),
            data.get('valid_until'),
            data.get('notes', ''),
            user_id
        ))

        cursor.execute('DELETE FROM user_cards WHERE user_id = ?', (user_id,))
        if 'cards' in data:
            for card in data['cards']:
                cursor.execute('''
                    INSERT INTO user_cards (user_id, card_number, card_format)
                    VALUES (?, ?, ?)
                ''', (user_id, card['number'], card.get('format', 'wiegand26')))
        
        cursor.execute('DELETE FROM user_pins WHERE user_id = ?', (user_id,))
        if 'pins' in data:
            for pin in data['pins']:
                cursor.execute('''
                    INSERT INTO user_pins (user_id, pin)
                    VALUES (?, ?)
                ''', (user_id, pin['pin']))
        
        cursor.execute('DELETE FROM user_groups WHERE user_id = ?', (user_id,))
        if 'group_ids' in data:
            for group_id in data['group_ids']:
                cursor.execute('''
                    INSERT INTO user_groups (user_id, group_id)
                    VALUES (?, ?)
                ''', (user_id, group_id))
        
        cursor.execute('DELETE FROM user_schedules WHERE user_id = ?', (user_id,))
        if 'schedule_ids' in data:
            for schedule_id in data['schedule_ids']:
                cursor.execute('''
                    INSERT INTO user_schedules (user_id, schedule_id)
                    VALUES (?, ?)
                ''', (user_id, schedule_id))
        
        conn.commit()

        # Log admin action
        log_admin_action('USER_MODIFIED', f"Modified user '{data['name']}' (ID: {user_id})", data['name'])

        logger.info(f"✅ User {user_id} updated")
        trigger_async_sync()  # push the change to boards without blocking the response
        return jsonify({'success': True, 'message': 'User updated successfully'})
    except Exception as e:
        logger.error(f"❌ Error updating user: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/users/<int:user_id>', methods=['DELETE'])
@login_required
@require_permission('manage_users')
def delete_user(user_id):
    """Delete a user"""
    conn = None
    try:
        logger.info(f"🗑️ Deleting user ID {user_id}")

        conn = get_db()
        cursor = conn.cursor()

        # Get user name for audit log
        cursor.execute('SELECT name FROM users WHERE id = ?', (user_id,))
        user = cursor.fetchone()
        user_name = user['name'] if user else f'ID:{user_id}'

        cursor.execute('DELETE FROM users WHERE id = ?', (user_id,))
        conn.commit()

        # Audit log
        log_admin_action('USER_DELETED', f"Deleted user '{user_name}' (ID: {user_id})", user_name)

        logger.info(f"✅ User {user_id} deleted")
        trigger_async_sync()  # push the removal to boards without blocking the response
        return jsonify({'success': True, 'message': 'User deleted successfully'})
    except Exception as e:
        logger.error(f"❌ Error deleting user: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/users/bulk-delete', methods=['POST'])
@login_required
@require_permission('manage_users')
def bulk_delete_users():
    """Delete multiple users at once"""
    conn = None
    try:
        data = request.json
        user_ids = data.get('user_ids', [])

        if not user_ids:
            return jsonify({'success': False, 'message': 'No user IDs provided'}), 400

        logger.info(f"🗑️ Bulk deleting {len(user_ids)} users: {user_ids}")

        conn = get_db()
        cursor = conn.cursor()

        # Get user names for audit log
        placeholders = ','.join('?' * len(user_ids))
        cursor.execute(f'SELECT id, name FROM users WHERE id IN ({placeholders})', user_ids)
        users = cursor.fetchall()
        user_names = [u['name'] for u in users]

        # Delete users (cascade will handle cards, pins, groups)
        cursor.execute(f'DELETE FROM users WHERE id IN ({placeholders})', user_ids)

        deleted = cursor.rowcount
        conn.commit()

        # Audit log
        log_admin_action('USERS_BULK_DELETED', f"Bulk deleted {deleted} users: {', '.join(user_names)}")

        logger.info(f"✅ Bulk delete complete: {deleted} users deleted")
        trigger_async_sync()  # push the removals to boards without blocking the response
        return jsonify({'success': True, 'deleted': deleted, 'message': f'{deleted} user(s) deleted successfully'})
    except Exception as e:
        logger.error(f"❌ Error bulk deleting users: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== CSV IMPORT/EXPORT FOR USERS ====================

@app.route('/api/users/template', methods=['GET'])
@login_required
def download_user_template():
    """Download CSV template for bulk user import"""
    logger.info("📥 Generating user import template")

    output = StringIO()
    writer = csv.writer(output)

    writer.writerow(['Name', 'Card Numbers', 'PIN Codes', 'Groups', 'Active', 'Valid From', 'Valid Until', 'Notes'])

    # Add instruction row
    writer.writerow([
        '⚠️ TIP: If card numbers start with 0, format the Card Numbers column as TEXT in Excel before pasting',
        '', '', '', '', '', '', ''
    ])

    writer.writerow([
        'John Doe',
        '012 34567',
        '1234,5678',
        'Employees,Security',
        'Yes',
        '2025-01-01',
        '2025-12-31',
        'Full-time employee - notice card starts with 0'
    ])
    writer.writerow([
        'Jane Smith',
        '200 12345,201 99999',
        '0999',
        'Employees',
        'Yes',
        '',
        '',
        'Manager - notice PIN starts with 0'
    ])
    writer.writerow([
        'Bob Johnson',
        '',
        '4321',
        'Visitors',
        'No',
        '',
        '2025-06-30',
        'Temporary contractor'
    ])
    
    output.seek(0)
    
    from flask import Response
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=user_import_template.csv'}
    )

@app.route('/api/users/export', methods=['GET'])
@login_required
def export_users_csv():
    """Export all users to CSV file"""
    logger.info("📤 Exporting users to CSV")
    
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM users ORDER BY name')
        users_data = cursor.fetchall()
        
        output = StringIO()
        writer = csv.writer(output)
        
        writer.writerow(['Name', 'Card Numbers', 'PIN Codes', 'Groups', 'Active', 'Valid From', 'Valid Until', 'Notes'])
        
        for user in users_data:
            cursor.execute('SELECT card_number FROM user_cards WHERE user_id = ?', (user['id'],))
            cards = ','.join([row['card_number'] for row in cursor.fetchall()])
            
            cursor.execute('SELECT pin FROM user_pins WHERE user_id = ?', (user['id'],))
            pins = ','.join([row['pin'] for row in cursor.fetchall()])
            
            cursor.execute('''
                SELECT ag.name 
                FROM access_groups ag
                JOIN user_groups ug ON ag.id = ug.group_id
                WHERE ug.user_id = ?
            ''', (user['id'],))
            groups = ','.join([row['name'] for row in cursor.fetchall()])
            
            writer.writerow([
                user['name'],
                cards,
                pins,
                groups,
                'Yes' if user['active'] else 'No',
                user['valid_from'] or '',
                user['valid_until'] or '',
                user['notes'] or ''
            ])
        
        output.seek(0)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        from flask import Response
        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename=users_export_{timestamp}.csv'}
        )
        
    except Exception as e:
        logger.error(f"❌ Error exporting users: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/users/import', methods=['POST'])
@login_required
def import_users_csv():
    """Import users from CSV file"""
    logger.info("📥 Importing users from CSV")
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    
    file = request.files['file']
    if not file.filename.endswith('.csv'):
        return jsonify({'error': 'File must be CSV format'}), 400
    
    conn = None
    try:
        stream = StringIO(file.stream.read().decode("UTF8"), newline=None)
        csv_reader = csv.DictReader(stream)
        
        conn = get_db()
        cursor = conn.cursor()
        
        imported = 0
        updated = 0
        errors = []
        
        for row_num, row in enumerate(csv_reader, start=2):
            try:
                name = row.get('Name', '').strip()
                if not name:
                    errors.append(f"Row {row_num}: Name is required")
                    continue

                # Skip instruction/tip rows
                if name.startswith('⚠️') or 'TIP:' in name.upper():
                    continue
                
                cursor.execute('SELECT id FROM users WHERE name = ?', (name,))
                existing = cursor.fetchone()
                
                if existing:
                    user_id = existing['id']
                    cursor.execute('''
                        UPDATE users 
                        SET active = ?, valid_from = ?, valid_until = ?, notes = ?
                        WHERE id = ?
                    ''', (
                        row.get('Active', 'Yes').strip().lower() in ['yes', 'true', '1'],
                        row.get('Valid From', '').strip() or None,
                        row.get('Valid Until', '').strip() or None,
                        row.get('Notes', '').strip(),
                        user_id
                    ))
                    
                    cursor.execute('DELETE FROM user_cards WHERE user_id = ?', (user_id,))
                    cursor.execute('DELETE FROM user_pins WHERE user_id = ?', (user_id,))
                    cursor.execute('DELETE FROM user_groups WHERE user_id = ?', (user_id,))
                    
                    updated += 1
                else:
                    cursor.execute('''
                        INSERT INTO users (name, active, valid_from, valid_until, notes)
                        VALUES (?, ?, ?, ?, ?)
                    ''', (
                        name,
                        row.get('Active', 'Yes').strip().lower() in ['yes', 'true', '1'],
                        row.get('Valid From', '').strip() or None,
                        row.get('Valid Until', '').strip() or None,
                        row.get('Notes', '').strip()
                    ))
                    user_id = cursor.lastrowid
                    imported += 1
                
                cards_str = row.get('Card Numbers', '').strip()
                if cards_str:
                    for card_num in cards_str.split(','):
                        card_num = card_num.strip()
                        # Strip leading apostrophe (Excel text prefix)
                        if card_num.startswith("'"):
                            card_num = card_num[1:]
                        if card_num:
                            # Check if card already exists for another user
                            cursor.execute('''
                                SELECT u.name FROM user_cards uc
                                JOIN users u ON uc.user_id = u.id
                                WHERE uc.card_number = ? AND uc.user_id != ?
                            ''', (card_num, user_id))
                            existing_card = cursor.fetchone()
                            if existing_card:
                                errors.append(f"Row {row_num}: Card '{card_num}' already assigned to '{existing_card['name']}' - skipped")
                            else:
                                cursor.execute('''
                                    INSERT INTO user_cards (user_id, card_number, card_format)
                                    VALUES (?, ?, 'wiegand26')
                                ''', (user_id, card_num))

                pins_str = row.get('PIN Codes', '').strip()
                if pins_str:
                    for pin in pins_str.split(','):
                        pin = pin.strip()
                        # Strip leading apostrophe (Excel text prefix)
                        if pin.startswith("'"):
                            pin = pin[1:]
                        if pin:
                            # Check if PIN already exists for another user
                            cursor.execute('''
                                SELECT u.name FROM user_pins up
                                JOIN users u ON up.user_id = u.id
                                WHERE up.pin = ? AND up.user_id != ?
                            ''', (pin, user_id))
                            existing_pin = cursor.fetchone()
                            if existing_pin:
                                errors.append(f"Row {row_num}: PIN '{pin}' already assigned to '{existing_pin['name']}' - skipped")
                            else:
                                cursor.execute('''
                                    INSERT INTO user_pins (user_id, pin)
                                    VALUES (?, ?)
                                ''', (user_id, pin))
                
                groups_str = row.get('Groups', '').strip()
                if groups_str:
                    for group_name in groups_str.split(','):
                        group_name = group_name.strip()
                        if group_name:
                            cursor.execute('SELECT id FROM access_groups WHERE name = ?', (group_name,))
                            group = cursor.fetchone()
                            if group:
                                cursor.execute('''
                                    INSERT INTO user_groups (user_id, group_id)
                                    VALUES (?, ?)
                                ''', (user_id, group['id']))
                            else:
                                errors.append(f"Row {row_num}: Group '{group_name}' not found")
                
            except Exception as e:
                errors.append(f"Row {row_num}: {str(e)}")
        
        conn.commit()
        
        logger.info(f"✅ Import complete: {imported} new, {updated} updated")

        trigger_async_sync()  # push imported users to boards without blocking the response

        return jsonify({
            'success': True,
            'imported': imported,
            'updated': updated,
            'errors': errors
        })
        
    except Exception as e:
        logger.error(f"❌ Error importing CSV: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== SYSTEM BACKUP/RESTORE API ====================
@app.route('/api/system/export', methods=['GET'])
@login_required
def export_system_backup():
    """Export full system configuration to JSON file"""
    logger.info("📦 Exporting full system backup")

    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()

        backup_data = {
            'version': '2.1',
            'export_date': datetime.now().isoformat(),
            'data': {}
        }

        # Export access groups
        cursor.execute('SELECT * FROM access_groups')
        backup_data['data']['access_groups'] = [dict(row) for row in cursor.fetchall()]

        # Export users with their cards, pins, groups, and schedules
        cursor.execute('SELECT * FROM users')
        users = []
        for user in cursor.fetchall():
            user_dict = dict(user)

            # Get user's cards
            cursor.execute('SELECT card_number, card_format, active FROM user_cards WHERE user_id = ?', (user['id'],))
            user_dict['cards'] = [dict(row) for row in cursor.fetchall()]

            # Get user's pins
            cursor.execute('SELECT pin, active FROM user_pins WHERE user_id = ?', (user['id'],))
            user_dict['pins'] = [dict(row) for row in cursor.fetchall()]

            # Get user's group memberships (by group name for portability)
            cursor.execute('''
                SELECT ag.name FROM access_groups ag
                JOIN user_groups ug ON ag.id = ug.group_id
                WHERE ug.user_id = ?
            ''', (user['id'],))
            user_dict['group_names'] = [row['name'] for row in cursor.fetchall()]

            # Get user's schedule assignments (by schedule name for portability)
            cursor.execute('''
                SELECT s.name FROM access_schedules s
                JOIN user_schedules us ON s.id = us.schedule_id
                WHERE us.user_id = ?
            ''', (user['id'],))
            user_dict['schedule_names'] = [row['name'] for row in cursor.fetchall()]

            users.append(user_dict)
        backup_data['data']['users'] = users

        # Export access schedules with their time slots
        cursor.execute('SELECT * FROM access_schedules')
        schedules = []
        for schedule in cursor.fetchall():
            schedule_dict = dict(schedule)

            cursor.execute('SELECT day_of_week, start_time, end_time FROM schedule_times WHERE schedule_id = ?', (schedule['id'],))
            schedule_dict['time_slots'] = [dict(row) for row in cursor.fetchall()]

            schedules.append(schedule_dict)
        backup_data['data']['access_schedules'] = schedules

        # Export group-door assignments (by group name and door info for portability)
        cursor.execute('''
            SELECT ag.name as group_name, b.name as board_name, d.door_number, d.name as door_name
            FROM group_doors gd
            JOIN access_groups ag ON gd.group_id = ag.id
            JOIN doors d ON gd.door_id = d.id
            JOIN boards b ON d.board_id = b.id
        ''')
        backup_data['data']['group_door_assignments'] = [dict(row) for row in cursor.fetchall()]

        # Export door schedules
        cursor.execute('''
            SELECT b.name as board_name, d.door_number, d.name as door_name,
                   ds.day_of_week, ds.start_time, ds.end_time, ds.schedule_type, ds.priority, ds.active
            FROM door_schedules ds
            JOIN doors d ON ds.door_id = d.id
            JOIN boards b ON d.board_id = b.id
        ''')
        backup_data['data']['door_schedules'] = [dict(row) for row in cursor.fetchall()]

        # Export temp codes with their door/group assignments
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='temp_codes'")
        if cursor.fetchone():
            cursor.execute('SELECT * FROM temp_codes')
            temp_codes = []
            for tc in cursor.fetchall():
                tc_dict = dict(tc)

                # Get door assignments (by door name for portability)
                cursor.execute('''
                    SELECT b.name as board_name, d.door_number, d.name as door_name
                    FROM temp_code_doors tcd
                    JOIN doors d ON tcd.door_id = d.id
                    JOIN boards b ON d.board_id = b.id
                    WHERE tcd.temp_code_id = ?
                ''', (tc['id'],))
                tc_dict['door_assignments'] = [dict(row) for row in cursor.fetchall()]

                # Get group assignments (by group name for portability)
                cursor.execute('''
                    SELECT ag.name FROM access_groups ag
                    JOIN temp_code_groups tcg ON ag.id = tcg.group_id
                    WHERE tcg.temp_code_id = ?
                ''', (tc['id'],))
                tc_dict['group_names'] = [row['name'] for row in cursor.fetchall()]

                temp_codes.append(tc_dict)
            backup_data['data']['temp_codes'] = temp_codes

        # Export controller settings
        cursor.execute('SELECT * FROM controller_settings WHERE id = 1')
        settings = cursor.fetchone()
        if settings:
            backup_data['data']['controller_settings'] = dict(settings)

        # Export boards configuration (for reference, IPs may change)
        cursor.execute('SELECT name, door1_name, door2_name FROM boards')
        backup_data['data']['boards_reference'] = [dict(row) for row in cursor.fetchall()]

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        from flask import Response
        return Response(
            json.dumps(backup_data, indent=2, default=str),
            mimetype='application/json',
            headers={'Content-Disposition': f'attachment; filename=system_backup_{timestamp}.json'}
        )

    except Exception as e:
        logger.error(f"❌ Error exporting system backup: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/system/import', methods=['POST'])
@login_required
def import_system_backup():
    """Import full system configuration from JSON file"""
    logger.info("📦 Importing system backup")

    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No file provided'}), 400

    file = request.files['file']
    if not file.filename.endswith('.json'):
        return jsonify({'success': False, 'message': 'File must be JSON format'}), 400

    conn = None
    try:
        backup_data = json.load(file)

        if 'data' not in backup_data:
            return jsonify({'success': False, 'message': 'Invalid backup file format'}), 400

        data = backup_data['data']
        conn = get_db()
        cursor = conn.cursor()

        stats = {
            'groups_imported': 0,
            'users_imported': 0,
            'schedules_imported': 0,
            'temp_codes_imported': 0,
            'door_schedules_imported': 0,
            'errors': []
        }

        # Step 1: Import access groups
        if 'access_groups' in data:
            for group in data['access_groups']:
                try:
                    cursor.execute('SELECT id FROM access_groups WHERE name = ?', (group['name'],))
                    existing = cursor.fetchone()
                    if not existing:
                        cursor.execute('''
                            INSERT INTO access_groups (name, description, color)
                            VALUES (?, ?, ?)
                        ''', (group['name'], group.get('description', ''), group.get('color', '#6366f1')))
                        stats['groups_imported'] += 1
                except Exception as e:
                    stats['errors'].append(f"Group '{group.get('name', 'unknown')}': {str(e)}")

        # Step 2: Import access schedules
        if 'access_schedules' in data:
            for schedule in data['access_schedules']:
                try:
                    cursor.execute('SELECT id FROM access_schedules WHERE name = ?', (schedule['name'],))
                    existing = cursor.fetchone()
                    if not existing:
                        cursor.execute('''
                            INSERT INTO access_schedules (name, description, active)
                            VALUES (?, ?, ?)
                        ''', (schedule['name'], schedule.get('description', ''), schedule.get('active', 1)))
                        schedule_id = cursor.lastrowid

                        # Import time slots
                        for slot in schedule.get('time_slots', []):
                            cursor.execute('''
                                INSERT INTO schedule_times (schedule_id, day_of_week, start_time, end_time)
                                VALUES (?, ?, ?, ?)
                            ''', (schedule_id, slot['day_of_week'], slot['start_time'], slot['end_time']))

                        stats['schedules_imported'] += 1
                except Exception as e:
                    stats['errors'].append(f"Schedule '{schedule.get('name', 'unknown')}': {str(e)}")

        # Step 3: Import users
        if 'users' in data:
            for user in data['users']:
                try:
                    cursor.execute('SELECT id FROM users WHERE name = ?', (user['name'],))
                    existing = cursor.fetchone()

                    if existing:
                        user_id = existing['id']
                        # Update existing user
                        cursor.execute('''
                            UPDATE users SET active = ?, valid_from = ?, valid_until = ?, notes = ?
                            WHERE id = ?
                        ''', (user.get('active', 1), user.get('valid_from'), user.get('valid_until'), user.get('notes', ''), user_id))
                    else:
                        # Create new user
                        cursor.execute('''
                            INSERT INTO users (name, active, valid_from, valid_until, notes)
                            VALUES (?, ?, ?, ?, ?)
                        ''', (user['name'], user.get('active', 1), user.get('valid_from'), user.get('valid_until'), user.get('notes', '')))
                        user_id = cursor.lastrowid
                        stats['users_imported'] += 1

                    # Clear and re-import cards
                    cursor.execute('DELETE FROM user_cards WHERE user_id = ?', (user_id,))
                    for card in user.get('cards', []):
                        card_num = card.get('card_number') or card  # Handle both dict and string formats
                        if isinstance(card, dict):
                            cursor.execute('''
                                INSERT INTO user_cards (user_id, card_number, card_format, active)
                                VALUES (?, ?, ?, ?)
                            ''', (user_id, card['card_number'], card.get('card_format', 'wiegand26'), card.get('active', 1)))
                        else:
                            cursor.execute('''
                                INSERT INTO user_cards (user_id, card_number, card_format, active)
                                VALUES (?, ?, 'wiegand26', 1)
                            ''', (user_id, card))

                    # Clear and re-import pins
                    cursor.execute('DELETE FROM user_pins WHERE user_id = ?', (user_id,))
                    for pin in user.get('pins', []):
                        if isinstance(pin, dict):
                            cursor.execute('''
                                INSERT INTO user_pins (user_id, pin, active)
                                VALUES (?, ?, ?)
                            ''', (user_id, pin['pin'], pin.get('active', 1)))
                        else:
                            cursor.execute('''
                                INSERT INTO user_pins (user_id, pin, active)
                                VALUES (?, ?, 1)
                            ''', (user_id, pin))

                    # Clear and re-import group memberships
                    cursor.execute('DELETE FROM user_groups WHERE user_id = ?', (user_id,))
                    for group_name in user.get('group_names', []):
                        cursor.execute('SELECT id FROM access_groups WHERE name = ?', (group_name,))
                        group = cursor.fetchone()
                        if group:
                            cursor.execute('INSERT INTO user_groups (user_id, group_id) VALUES (?, ?)', (user_id, group['id']))

                    # Clear and re-import schedule assignments
                    cursor.execute('DELETE FROM user_schedules WHERE user_id = ?', (user_id,))
                    for schedule_name in user.get('schedule_names', []):
                        cursor.execute('SELECT id FROM access_schedules WHERE name = ?', (schedule_name,))
                        schedule = cursor.fetchone()
                        if schedule:
                            cursor.execute('INSERT INTO user_schedules (user_id, schedule_id) VALUES (?, ?)', (user_id, schedule['id']))

                except Exception as e:
                    stats['errors'].append(f"User '{user.get('name', 'unknown')}': {str(e)}")

        # Step 4: Import group-door assignments (requires boards to be adopted first)
        if 'group_door_assignments' in data:
            for assignment in data['group_door_assignments']:
                try:
                    cursor.execute('SELECT id FROM access_groups WHERE name = ?', (assignment['group_name'],))
                    group = cursor.fetchone()

                    cursor.execute('''
                        SELECT d.id FROM doors d
                        JOIN boards b ON d.board_id = b.id
                        WHERE b.name = ? AND d.door_number = ?
                    ''', (assignment['board_name'], assignment['door_number']))
                    door = cursor.fetchone()

                    if group and door:
                        cursor.execute('SELECT 1 FROM group_doors WHERE group_id = ? AND door_id = ?', (group['id'], door['id']))
                        if not cursor.fetchone():
                            cursor.execute('INSERT INTO group_doors (group_id, door_id) VALUES (?, ?)', (group['id'], door['id']))
                except Exception as e:
                    stats['errors'].append(f"Group-door assignment: {str(e)}")

        # Step 5: Import door schedules (requires boards to be adopted first)
        if 'door_schedules' in data:
            for ds in data['door_schedules']:
                try:
                    cursor.execute('''
                        SELECT d.id FROM doors d
                        JOIN boards b ON d.board_id = b.id
                        WHERE b.name = ? AND d.door_number = ?
                    ''', (ds['board_name'], ds['door_number']))
                    door = cursor.fetchone()

                    if door:
                        cursor.execute('''
                            INSERT OR REPLACE INTO door_schedules (door_id, day_of_week, start_time, end_time, schedule_type, priority, active)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                        ''', (door['id'], ds['day_of_week'], ds['start_time'], ds['end_time'], ds['schedule_type'], ds.get('priority', 1), ds.get('active', 1)))
                        stats['door_schedules_imported'] += 1
                except Exception as e:
                    stats['errors'].append(f"Door schedule: {str(e)}")

        # Step 6: Import temp codes
        if 'temp_codes' in data:
            for tc in data['temp_codes']:
                try:
                    cursor.execute('SELECT id FROM temp_codes WHERE code = ?', (tc['code'],))
                    existing = cursor.fetchone()

                    if not existing:
                        cursor.execute('''
                            INSERT INTO temp_codes (name, code, active, usage_type, max_uses, current_uses,
                                time_type, valid_hours, valid_from, valid_until, access_method, notes)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', (tc['name'], tc['code'], tc.get('active', 1), tc.get('usage_type', 'unlimited'),
                              tc.get('max_uses', 1), tc.get('current_uses', 0), tc.get('time_type', 'permanent'),
                              tc.get('valid_hours'), tc.get('valid_from'), tc.get('valid_until'),
                              tc.get('access_method', 'doors'), tc.get('notes', '')))
                        tc_id = cursor.lastrowid

                        # Import door assignments
                        for door_assign in tc.get('door_assignments', []):
                            cursor.execute('''
                                SELECT d.id FROM doors d
                                JOIN boards b ON d.board_id = b.id
                                WHERE b.name = ? AND d.door_number = ?
                            ''', (door_assign['board_name'], door_assign['door_number']))
                            door = cursor.fetchone()
                            if door:
                                cursor.execute('INSERT INTO temp_code_doors (temp_code_id, door_id) VALUES (?, ?)', (tc_id, door['id']))

                        # Import group assignments
                        for group_name in tc.get('group_names', []):
                            cursor.execute('SELECT id FROM access_groups WHERE name = ?', (group_name,))
                            group = cursor.fetchone()
                            if group:
                                cursor.execute('INSERT INTO temp_code_groups (temp_code_id, group_id) VALUES (?, ?)', (tc_id, group['id']))

                        stats['temp_codes_imported'] += 1
                except Exception as e:
                    stats['errors'].append(f"Temp code '{tc.get('name', 'unknown')}': {str(e)}")

        # Step 7: Import controller settings
        if 'controller_settings' in data:
            settings = data['controller_settings']
            cursor.execute('''
                INSERT OR REPLACE INTO controller_settings (id, default_protocol, default_controller_address, default_controller_port)
                VALUES (1, ?, ?, ?)
            ''', (settings.get('default_protocol', 'http'), settings.get('default_controller_address', ''), settings.get('default_controller_port', 8100)))

        conn.commit()

        logger.info(f"✅ System import complete: {stats}")

        return jsonify({
            'success': True,
            'message': 'System backup imported successfully',
            'stats': stats
        })

    except json.JSONDecodeError as e:
        logger.error(f"❌ Invalid JSON format: {e}")
        return jsonify({'success': False, 'message': 'Invalid JSON format'}), 400
    except Exception as e:
        logger.error(f"❌ Error importing system backup: {e}")
        import traceback
        logger.error(traceback.format_exc())
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== ACCESS GROUPS API ====================
@app.route('/api/groups', methods=['GET'])
@login_required
def get_groups():
    """Get all access groups"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM access_groups ORDER BY name')
        groups_data = cursor.fetchall()
        
        groups = []
        for group in groups_data:
            group_dict = dict(group)
            
            cursor.execute('''
                SELECT COUNT(*) as count
                FROM group_doors
                WHERE group_id = ?
            ''', (group['id'],))
            group_dict['door_count'] = cursor.fetchone()['count']
            
            cursor.execute('''
                SELECT COUNT(*) as count
                FROM user_groups
                WHERE group_id = ?
            ''', (group['id'],))
            group_dict['user_count'] = cursor.fetchone()['count']
            
            cursor.execute('''
                SELECT d.*, b.name as board_name
                FROM doors d
                JOIN group_doors gd ON d.id = gd.door_id
                JOIN boards b ON d.board_id = b.id
                WHERE gd.group_id = ?
            ''', (group['id'],))
            group_dict['doors'] = [dict(door) for door in cursor.fetchall()]
            
            groups.append(group_dict)
        
        return jsonify({'success': True, 'groups': groups})
    except Exception as e:
        logger.error(f"❌ Error getting groups: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/groups', methods=['POST'])
@login_required
@require_permission('manage_groups')
def create_group():
    """Create a new access group"""
    conn = None
    try:
        data = request.json
        logger.info(f"👥 Creating group: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO access_groups (name, description, color)
            VALUES (?, ?, ?)
        ''', (data['name'], data.get('description', ''), data.get('color', '#6366f1')))
        
        group_id = cursor.lastrowid
        
        if 'door_ids' in data:
            for door_id in data['door_ids']:
                cursor.execute('''
                    INSERT INTO group_doors (group_id, door_id)
                    VALUES (?, ?)
                ''', (group_id, door_id))
        
        conn.commit()
        
        logger.info(f"✅ Group created: {data['name']} (ID: {group_id})")
        trigger_async_sync()  # group door assignments changed -> resync boards
        return jsonify({'success': True, 'message': 'Group created successfully', 'group_id': group_id})
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'message': 'Group with this name already exists'}), 400
    except Exception as e:
        logger.error(f"❌ Error creating group: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/groups/<int:group_id>', methods=['PUT'])
@login_required
@require_permission('manage_groups')
def update_group(group_id):
    """Update an access group"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating group ID {group_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE access_groups 
            SET name = ?, description = ?, color = ?
            WHERE id = ?
        ''', (data['name'], data.get('description', ''), data.get('color', '#6366f1'), group_id))
        
        cursor.execute('DELETE FROM group_doors WHERE group_id = ?', (group_id,))
        if 'door_ids' in data:
            for door_id in data['door_ids']:
                cursor.execute('''
                    INSERT INTO group_doors (group_id, door_id)
                    VALUES (?, ?)
                ''', (group_id, door_id))
        
        conn.commit()
        
        logger.info(f"✅ Group {group_id} updated")
        trigger_async_sync()  # group door assignments changed -> resync boards
        return jsonify({'success': True, 'message': 'Group updated successfully'})
    except Exception as e:
        logger.error(f"❌ Error updating group: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/groups/<int:group_id>', methods=['DELETE'])
@login_required
@require_permission('manage_groups')
def delete_group(group_id):
    """Delete an access group"""
    conn = None
    try:
        logger.info(f"🗑️ Deleting group ID {group_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM access_groups WHERE id = ?', (group_id,))
        
        conn.commit()
        
        logger.info(f"✅ Group {group_id} deleted")
        trigger_async_sync()  # group removed -> resync boards
        return jsonify({'success': True, 'message': 'Group deleted successfully'})
    except Exception as e:
        logger.error(f"❌ Error deleting group: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== ACCESS SCHEDULES API ====================
@app.route('/api/schedules', methods=['GET'])
@login_required
def get_schedules():
    """Get all access schedules (user time restrictions)"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM access_schedules ORDER BY name')
        schedules_data = cursor.fetchall()
        
        schedules = []
        for schedule in schedules_data:
            schedule_dict = dict(schedule)
            
            cursor.execute('''
                SELECT * FROM schedule_times
                WHERE schedule_id = ?
                ORDER BY day_of_week, start_time
            ''', (schedule['id'],))
            schedule_dict['times'] = [dict(time) for time in cursor.fetchall()]
            
            cursor.execute('''
                SELECT COUNT(*) as count
                FROM user_schedules
                WHERE schedule_id = ?
            ''', (schedule['id'],))
            schedule_dict['user_count'] = cursor.fetchone()['count']
            
            schedules.append(schedule_dict)
        
        return jsonify({'success': True, 'schedules': schedules})
    except Exception as e:
        logger.error(f"❌ Error getting schedules: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/schedules', methods=['POST'])
@login_required
@require_permission('manage_schedules')
def create_schedule():
    """Create a new access schedule"""
    conn = None
    try:
        data = request.json
        logger.info(f"📅 Creating schedule: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO access_schedules (name, description, active)
            VALUES (?, ?, ?)
        ''', (data['name'], data.get('description', ''), data.get('active', True)))
        
        schedule_id = cursor.lastrowid
        
        if 'times' in data:
            for time_range in data['times']:
                cursor.execute('''
                    INSERT INTO schedule_times (schedule_id, day_of_week, start_time, end_time)
                    VALUES (?, ?, ?, ?)
                ''', (schedule_id, time_range['day_of_week'], time_range['start_time'], time_range['end_time']))
        
        conn.commit()
        
        logger.info(f"✅ Schedule created: {data['name']} (ID: {schedule_id})")
        trigger_async_sync()  # user schedules changed -> resync boards
        return jsonify({'success': True, 'message': 'Schedule created successfully', 'schedule_id': schedule_id})
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'message': 'Schedule with this name already exists'}), 400
    except Exception as e:
        logger.error(f"❌ Error creating schedule: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/schedules/<int:schedule_id>', methods=['PUT'])
@login_required
@require_permission('manage_schedules')
def update_schedule(schedule_id):
    """Update an access schedule"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating schedule ID {schedule_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE access_schedules 
            SET name = ?, description = ?, active = ?
            WHERE id = ?
        ''', (data['name'], data.get('description', ''), data.get('active', True), schedule_id))
        
        cursor.execute('DELETE FROM schedule_times WHERE schedule_id = ?', (schedule_id,))
        if 'times' in data:
            for time_range in data['times']:
                cursor.execute('''
                    INSERT INTO schedule_times (schedule_id, day_of_week, start_time, end_time)
                    VALUES (?, ?, ?, ?)
                ''', (schedule_id, time_range['day_of_week'], time_range['start_time'], time_range['end_time']))
        
        conn.commit()
        
        logger.info(f"✅ Schedule {schedule_id} updated")
        trigger_async_sync()  # user schedules changed -> resync boards
        return jsonify({'success': True, 'message': 'Schedule updated successfully'})
    except Exception as e:
        logger.error(f"❌ Error updating schedule: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/schedules/<int:schedule_id>', methods=['DELETE'])
@login_required
@require_permission('manage_schedules')
def delete_schedule(schedule_id):
    """Delete an access schedule"""
    conn = None
    try:
        logger.info(f"🗑️ Deleting schedule ID {schedule_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM access_schedules WHERE id = ?', (schedule_id,))
        
        conn.commit()
        
        logger.info(f"✅ Schedule {schedule_id} deleted")
        trigger_async_sync()  # user schedules changed -> resync boards
        return jsonify({'success': True, 'message': 'Schedule deleted successfully'})
    except Exception as e:
        logger.error(f"❌ Error deleting schedule: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== ACCESS LOGS API ====================
@app.route('/api/logs', methods=['GET'])
@login_required
def get_logs():
    """Get access logs with advanced filtering including admin actions"""
    conn = None
    try:
        limit = min(request.args.get('limit', 100, type=int), 1000)  # Max 1000
        time_range = request.args.get('time_range', '24h')  # '24h' or 'all'
        user_id = request.args.get('user_id', type=int)
        door_id = request.args.get('door_id', type=int)
        board_name = request.args.get('board_name')
        credential_type = request.args.get('credential_type')
        credential = request.args.get('credential')
        access_granted = request.args.get('access_granted')
        date_from = request.args.get('date_from')
        date_to = request.args.get('date_to')
        search = request.args.get('search')

        logger.info(f"📊 Loading logs with limit={limit}, time_range={time_range}")

        conn = get_db()
        cursor = conn.cursor()

        # Build query to include admin actions (access_type column)
        query = '''
            SELECT
                al.id,
                al.timestamp,
                al.board_name,
                al.door_name,
                COALESCE(u.name, al.temp_code_name, al.user_name, 'Unknown') as user_name,
                al.credential,
                al.credential_type,
                al.access_granted,
                al.reason,
                al.door_id,
                al.user_id,
                al.temp_code_id,
                al.temp_code_name,
                al.temp_code_usage_count,
                al.temp_code_remaining,
                al.access_type,
                al.details
            FROM access_logs al
            LEFT JOIN users u ON al.user_id = u.id
            WHERE 1=1
        '''
        params = []

        # Apply time range filter (default 24 hours)
        if time_range == '24h':
            # Calculate 24 hours ago in local timezone (timestamps are stored in local time)
            cutoff_time = (get_local_timestamp() - timedelta(hours=24)).isoformat()
            query += ' AND al.timestamp >= ?'
            params.append(cutoff_time)

        if user_id:
            query += ' AND al.user_id = ?'
            params.append(user_id)
        
        if door_id:
            query += ' AND al.door_id = ?'
            params.append(door_id)
        
        if board_name:
            query += ' AND al.board_name = ?'
            params.append(board_name)
        
        if credential_type:
            query += ' AND al.credential_type = ?'
            params.append(credential_type)
        
        if credential:
            query += ' AND al.credential LIKE ?'
            params.append(f'%{credential}%')
        
        if access_granted is not None:
            if access_granted.lower() == 'true':
                query += ' AND al.access_granted = 1'
            elif access_granted.lower() == 'false':
                query += ' AND al.access_granted = 0'
        
        if date_from:
            query += ' AND DATE(al.timestamp) >= ?'
            params.append(date_from)
        
        if date_to:
            query += ' AND DATE(al.timestamp) <= ?'
            params.append(date_to)
        
        if search:
            query += ''' AND (
                COALESCE(u.name, al.temp_code_name, al.user_name, 'Unknown') LIKE ? OR
                al.board_name LIKE ? OR
                al.door_name LIKE ? OR
                al.credential LIKE ? OR
                al.reason LIKE ? OR
                al.access_type LIKE ? OR
                al.details LIKE ?
            )'''
            search_param = f'%{search}%'
            params.extend([search_param] * 7)
        
        query += ' ORDER BY datetime(al.timestamp) DESC LIMIT ?'
        params.append(limit)
        
        cursor.execute(query, params)
        logs_data = cursor.fetchall()
        
        logger.info(f"✅ Retrieved {len(logs_data)} logs from database")
        
        logs = []
        for log in logs_data:
            log_dict = dict(log)
            
            try:
                log_dict['timestamp'] = format_timestamp_for_display(log_dict.get('timestamp'))
            except Exception as e:
                logger.warning(f"⚠️ Could not format timestamp: {e}")
                log_dict['timestamp'] = log_dict.get('timestamp', 'Unknown')
            
            logs.append(log_dict)
        
        logger.info(f"📤 Returning {len(logs)} logs to frontend")
        
        return jsonify({'success': True, 'logs': logs})
        
    except Exception as e:
        logger.error(f"❌ Error getting logs: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

@app.route('/api/logs/filter-options', methods=['GET'])
@login_required
def get_log_filter_options():
    """Get available filter options for logs"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT DISTINCT u.id, u.name 
            FROM users u
            JOIN access_logs al ON u.id = al.user_id
            ORDER BY u.name
        ''')
        users = [{'id': row['id'], 'name': row['name']} for row in cursor.fetchall()]
        
        cursor.execute('''
            SELECT DISTINCT board_name 
            FROM access_logs 
            WHERE board_name IS NOT NULL
            ORDER BY board_name
        ''')
        boards = [row['board_name'] for row in cursor.fetchall()]
        
        cursor.execute('''
            SELECT DISTINCT d.id, d.name, b.name as board_name
            FROM doors d
            JOIN boards b ON d.board_id = b.id
            JOIN access_logs al ON d.id = al.door_id
            ORDER BY b.name, d.name
        ''')
        doors = [{'id': row['id'], 'name': f"{row['board_name']} - {row['name']}"} for row in cursor.fetchall()]
        
        cursor.execute('''
            SELECT DISTINCT credential_type 
            FROM access_logs 
            WHERE credential_type IS NOT NULL
            ORDER BY credential_type
        ''')
        credential_types = [row['credential_type'] for row in cursor.fetchall()]
        
        return jsonify({
            'success': True,
            'users': users,
            'boards': boards,
            'doors': doors,
            'credential_types': credential_types
        })
    except Exception as e:
        logger.error(f"❌ Error getting filter options: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


# ==================== ACCESS VALIDATION API (WITH TEMP CODES SUPPORT) ====================
@app.route('/api/validate_access', methods=['POST'])
def validate_access():
    """COMPLETE MULTI-LAYER ACCESS VALIDATION INCLUDING TEMP CODES"""
    conn = None
    try:
        data = request.json
        board_ip = data.get('board_ip')
        door_number = data.get('door_number')
        credential = data.get('credential')
        credential_type = data.get('credential_type')
        
        logger.info(f"🔐 Access request: {credential_type}={credential} for door {door_number} from {board_ip}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # STEP 1: Get door info
        cursor.execute('''
            SELECT b.id as board_id, b.name as board_name, d.id as door_id, d.name as door_name
            FROM boards b
            JOIN doors d ON d.board_id = b.id
            WHERE b.ip_address = ? AND d.door_number = ?
        ''', (board_ip, door_number))
        
        door_info = cursor.fetchone()
        
        if not door_info:
            return jsonify({
                'success': False,
                'access_granted': False,
                'reason': 'Board or door not configured'
            }), 404
        
        door_id = door_info['door_id']
        door_name = door_info['door_name']
        board_name = door_info['board_name']
        
        # STEP 2: Check door schedule (what mode is door in?)
        now = get_local_timestamp()
        current_day = now.weekday()
        current_time = now.strftime('%H:%M:%S')
        
        cursor.execute('''
            SELECT schedule_type, priority
            FROM door_schedules
            WHERE door_id = ? 
              AND day_of_week = ?
              AND start_time <= ?
              AND end_time > ?
              AND active = 1
            ORDER BY priority DESC
            LIMIT 1
        ''', (door_id, current_day, current_time, current_time))
        
        door_schedule = cursor.fetchone()
        door_mode = door_schedule['schedule_type'] if door_schedule else 'controlled'
        
        logger.info(f"  📅 Door mode: {door_mode}")
        
        # If UNLOCK mode - grant immediately
        if door_mode == 'unlock':
            cursor.execute('''
                INSERT INTO access_logs (door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ''', (door_id, board_name, door_name, credential, credential_type, 'Door unlocked by schedule', format_timestamp_for_db()))
            conn.commit()
            
            logger.info(f"✅ Access granted: Door in UNLOCK mode")
            return jsonify({
                'success': True,
                'access_granted': True,
                'reason': 'Door unlocked by schedule',
                'user_name': 'N/A (Free Access)'
            })
        
        # ==================== STEP 2.5: CHECK IF IT'S A TEMP CODE (PINs ONLY) ====================
        if credential_type == 'pin':
            cursor.execute('''
                SELECT tc.*
                FROM temp_codes tc
                WHERE tc.code = ?
            ''', (credential,))
            
            temp_code = cursor.fetchone()
            
            if temp_code:
                logger.info(f"  🎫 Temp code found: {temp_code['name']} (ID: {temp_code['id']})")
                
                temp_code_id = temp_code['id']
                temp_code_name = temp_code['name']
                
                # Helper function to log temp code access
                def log_temp_code_access(granted, reason, usage_info=""):
                    cursor.execute('''
                        INSERT INTO access_logs (
                            temp_code_id, door_id, board_name, door_name,
                            credential, credential_type, access_granted, reason,
                            temp_code_name, temp_code_usage_count, temp_code_remaining,
                            timestamp
                        ) VALUES (?, ?, ?, ?, ?, 'temp_code', ?, ?, ?, ?, ?, ?)
                    ''', (
                        temp_code_id, door_id, board_name, door_name,
                        credential, granted, reason,
                        temp_code_name,
                        temp_code['current_uses'],
                        usage_info,
                        format_timestamp_for_db()
                    ))
                    conn.commit()
                
                # Check 1: Is it manually disabled?
                if not temp_code['active']:
                    logger.info(f"  ❌ DENIED: Temp code manually disabled")
                    log_temp_code_access(False, f"Temp code '{temp_code_name}' is disabled")
                    
                    return jsonify({
                        'success': True,
                        'access_granted': False,
                        'reason': 'Temp code disabled',
                        'user_name': f"🎫 {temp_code_name}"
                    })
                
                # Check 2: Door access (by groups or individual doors)
                has_access = False
                
                if temp_code['access_method'] == 'groups':
                    cursor.execute('''
                        SELECT COUNT(*) as count
                        FROM temp_code_groups tcg
                        JOIN group_doors gd ON tcg.group_id = gd.group_id
                        WHERE tcg.temp_code_id = ? AND gd.door_id = ?
                    ''', (temp_code_id, door_id))
                    has_access = cursor.fetchone()['count'] > 0
                else:
                    cursor.execute('''
                        SELECT COUNT(*) as count
                        FROM temp_code_doors
                        WHERE temp_code_id = ? AND door_id = ?
                    ''', (temp_code_id, door_id))
                    has_access = cursor.fetchone()['count'] > 0
                
                if not has_access:
                    logger.info(f"  ❌ DENIED: No access to {door_name}")
                    log_temp_code_access(False, f"Temp code '{temp_code_name}' has no access to {door_name}")
                    
                    return jsonify({
                        'success': True,
                        'access_granted': False,
                        'reason': f'Temp code has no access to {door_name}',
                        'user_name': f"🎫 {temp_code_name}"
                    })
                
                # Check 3: Time validity
                if temp_code['time_type'] == 'hours':
                    if temp_code['last_activated_at']:
                        last_activated = datetime.fromisoformat(temp_code['last_activated_at'])
                    else:
                        last_activated = datetime.fromisoformat(temp_code['created_at'])
                    
                    if last_activated.tzinfo is None:
                        last_activated = pytz.utc.localize(last_activated)
                    
                    expiry = last_activated + timedelta(hours=temp_code['valid_hours'])
                    
                    if now > expiry:
                        cursor.execute('UPDATE temp_codes SET active = 0 WHERE id = ?', (temp_code_id,))
                        conn.commit()
                        
                        logger.info(f"  ❌ DENIED: Temp code expired")
                        log_temp_code_access(False, f"Temp code '{temp_code_name}' expired (was valid for {temp_code['valid_hours']} hours)")
                        
                        return jsonify({
                            'success': True,
                            'access_granted': False,
                            'reason': 'Temp code expired',
                            'user_name': f"🎫 {temp_code_name}"
                        })
                    
                    remaining = expiry - now
                    hours_left = int(remaining.total_seconds() / 3600)
                    mins_left = int((remaining.total_seconds() % 3600) / 60)
                    remaining_str = f"{hours_left}h {mins_left}m remaining"
                
                elif temp_code['time_type'] == 'date_range':
                    valid_from = datetime.fromisoformat(temp_code['valid_from'])
                    valid_until = datetime.fromisoformat(temp_code['valid_until'])
                    
                    if valid_from.tzinfo is None:
                        valid_from = pytz.utc.localize(valid_from)
                    if valid_until.tzinfo is None:
                        valid_until = pytz.utc.localize(valid_until)
                    
                    if now < valid_from:
                        logger.info(f"  ❌ DENIED: Temp code not yet valid")
                        log_temp_code_access(False, f"Temp code '{temp_code_name}' not yet valid (starts {format_timestamp_for_display(temp_code['valid_from'])})")
                        
                        return jsonify({
                            'success': True,
                            'access_granted': False,
                            'reason': 'Temp code not yet valid',
                            'user_name': f"🎫 {temp_code_name}"
                        })
                    
                    if now > valid_until:
                        cursor.execute('UPDATE temp_codes SET active = 0 WHERE id = ?', (temp_code_id,))
                        conn.commit()
                        
                        logger.info(f"  ❌ DENIED: Temp code expired")
                        log_temp_code_access(False, f"Temp code '{temp_code_name}' expired on {format_timestamp_for_display(temp_code['valid_until'])}")
                        
                        return jsonify({
                            'success': True,
                            'access_granted': False,
                            'reason': 'Temp code expired',
                            'user_name': f"🎫 {temp_code_name}"
                        })
                    
                    remaining_str = f"Valid until {format_timestamp_for_display(temp_code['valid_until'])}"
                
                else:  # permanent
                    remaining_str = "Permanent access"
                
                # Check 4: Usage limits
                if temp_code['usage_type'] == 'one_time':
                    if temp_code['current_uses'] >= 1:
                        cursor.execute('UPDATE temp_codes SET active = 0 WHERE id = ?', (temp_code_id,))
                        conn.commit()
                        
                        logger.info(f"  ❌ DENIED: One-time code already used")
                        log_temp_code_access(False, f"Temp code '{temp_code_name}' already used (one-time only)", "1/1 uses")
                        
                        return jsonify({
                            'success': True,
                            'access_granted': False,
                            'reason': 'One-time code already used',
                            'user_name': f"🎫 {temp_code_name}"
                        })
                    
                    usage_info = "1st use (one-time)"
                
                elif temp_code['usage_type'] == 'limited':
                    if temp_code['current_uses'] >= temp_code['max_uses']:
                        cursor.execute('UPDATE temp_codes SET active = 0 WHERE id = ?', (temp_code_id,))
                        conn.commit()
                        
                        logger.info(f"  ❌ DENIED: Usage limit reached")
                        log_temp_code_access(False, f"Temp code '{temp_code_name}' usage limit reached", f"{temp_code['max_uses']}/{temp_code['max_uses']} uses")
                        
                        return jsonify({
                            'success': True,
                            'access_granted': False,
                            'reason': f"Usage limit reached ({temp_code['max_uses']}/{temp_code['max_uses']})",
                            'user_name': f"🎫 {temp_code_name}"
                        })
                    
                    usage_info = f"{temp_code['current_uses'] + 1}/{temp_code['max_uses']} uses"
                
                else:  # unlimited
                    usage_info = f"{temp_code['current_uses'] + 1} uses (unlimited)"
                
                # ✅ ALL CHECKS PASSED - GRANT ACCESS!
                
                cursor.execute('''
                    UPDATE temp_codes 
                    SET current_uses = current_uses + 1,
                        last_used_at = ?,
                        last_used_door = ?
                    WHERE id = ?
                ''', (format_timestamp_for_db(), door_name, temp_code_id))
                
                conn.commit()
                
                logger.info(f"  ✅ GRANTED: Temp code access")
                log_temp_code_access(True, f"Temp code '{temp_code_name}' access granted", f"{usage_info}, {remaining_str}")
                
                return jsonify({
                    'success': True,
                    'access_granted': True,
                    'reason': 'Temp code access granted',
                    'user_name': f"🎫 {temp_code_name}",
                    'door_name': door_name
                })
        
        # ==================== CONTINUE WITH REGULAR USER VALIDATION ====================
        
        # STEP 3: Find user
        if credential_type == 'card':
            # Helper function to normalize card number (strip leading zeros from facility code)
            def normalize_card(card_num):
                if ' ' not in card_num:
                    return card_num
                parts = card_num.split(' ', 1)
                facility = parts[0].lstrip('0') or '0'  # Strip leading zeros, keep at least one digit
                return f"{facility} {parts[1]}"

            # First try exact match (e.g., "173 37764")
            cursor.execute('''
                SELECT u.id, u.name, u.active, u.valid_from, u.valid_until
                FROM users u
                JOIN user_cards uc ON u.id = uc.user_id
                WHERE uc.card_number = ? AND uc.active = 1
            ''', (credential,))

            user = cursor.fetchone()

            # If no exact match, try normalized match (handles leading zeros like "030" vs "30")
            if not user and ' ' in credential:
                normalized_credential = normalize_card(credential)
                logger.info(f"  🔍 No exact match, trying normalized: {normalized_credential}")

                # Get all active cards and compare normalized versions
                cursor.execute('''
                    SELECT u.id, u.name, u.active, u.valid_from, u.valid_until, uc.card_number
                    FROM users u
                    JOIN user_cards uc ON u.id = uc.user_id
                    WHERE uc.active = 1
                ''')
                all_users = cursor.fetchall()

                for potential_user in all_users:
                    stored_card = potential_user['card_number']
                    # Check normalized match (e.g., "030 33993" matches "30 33993")
                    if normalize_card(stored_card) == normalized_credential:
                        user = potential_user
                        logger.info(f"  ✅ Found user by normalized match: {user['name']}")
                        break
                    # Also check card code only match (e.g., stored "33993" matches "30 33993")
                    if ' ' not in stored_card:
                        card_code_only = credential.split(' ', 1)[1]
                        if stored_card == card_code_only:
                            user = potential_user
                            logger.info(f"  ✅ Found user by card code only: {user['name']}")
                            break
        elif credential_type == 'pin':
            cursor.execute('''
                SELECT u.id, u.name, u.active, u.valid_from, u.valid_until
                FROM users u
                JOIN user_pins up ON u.id = up.user_id
                WHERE up.pin = ? AND up.active = 1
            ''', (credential,))
            user = cursor.fetchone()
        else:
            return jsonify({
                'success': False,
                'access_granted': False,
                'reason': 'Invalid credential type'
            }), 400
        
        if not user:
            cursor.execute('''
                INSERT INTO access_logs (door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            ''', (door_id, board_name, door_name, credential, credential_type, 'Unknown credential', format_timestamp_for_db()))
            conn.commit()
            
            logger.info(f"❌ Access denied: Unknown credential")
            return jsonify({
                'success': True,
                'access_granted': False,
                'reason': 'Unknown credential'
            })
        
        user_id = user['id']
        user_name = user['name']
        
        logger.info(f"  👤 User: {user_name}")
        
        # STEP 4: Check user status
        if not user['active']:
            cursor.execute('''
                INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
            ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'User inactive', format_timestamp_for_db()))
            conn.commit()
            
            logger.info(f"❌ Access denied: User inactive")
            return jsonify({
                'success': True,
                'access_granted': False,
                'reason': 'User inactive',
                'user_name': user_name
            })
        
        # Check valid dates
        today = get_local_timestamp().date()
        if user['valid_from']:
            valid_from = datetime.fromisoformat(user['valid_from']).date()
            if today < valid_from:
                cursor.execute('''
                    INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'Not yet valid', format_timestamp_for_db()))
                conn.commit()
                
                logger.info(f"❌ Access denied: Not yet valid")
                return jsonify({
                    'success': True,
                    'access_granted': False,
                    'reason': 'Access not yet valid',
                    'user_name': user_name
                })
        
        if user['valid_until']:
            valid_until = datetime.fromisoformat(user['valid_until']).date()
            if today > valid_until:
                cursor.execute('''
                    INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'Expired', format_timestamp_for_db()))
                conn.commit()
                
                logger.info(f"❌ Access denied: Expired")
                return jsonify({
                    'success': True,
                    'access_granted': False,
                    'reason': 'Access expired',
                    'user_name': user_name
                })
        
        # STEP 5: Check door access via groups
        cursor.execute('''
            SELECT COUNT(*) as count
            FROM user_groups ug
            JOIN group_doors gd ON ug.group_id = gd.group_id
            WHERE ug.user_id = ? AND gd.door_id = ?
        ''', (user_id, door_id))
        
        door_access = cursor.fetchone()['count']
        
        if door_access == 0:
            cursor.execute('''
                INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
            ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'No door access', format_timestamp_for_db()))
            conn.commit()
            
            logger.info(f"❌ Access denied: No door access")
            return jsonify({
                'success': True,
                'access_granted': False,
                'reason': 'No access to this door',
                'user_name': user_name
            })
        
        logger.info(f"  ✅ User has door access via groups")
        
        # STEP 6: Check user schedule
        logger.info(f"🔍 STEP 6: Checking user schedule for user_id={user_id}")
        
        cursor.execute('''
            SELECT COUNT(*) as has_schedule
            FROM user_schedules us
            JOIN access_schedules s ON us.schedule_id = s.id
            WHERE us.user_id = ? AND s.active = 1
        ''', (user_id,))
        
        has_schedule = cursor.fetchone()['has_schedule'] > 0
        
        logger.info(f"  📅 User has schedule? {has_schedule}")
        
        if has_schedule:
            # Get current time
            current_day = now.weekday()  # 0=Monday, 6=Sunday
            current_time = now.strftime('%H:%M:%S')
            
            logger.info(f"  🕐 Current day: {current_day} (0=Mon, 6=Sun)")
            logger.info(f"  🕐 Current time: {current_time}")
            
            cursor.execute('''
                SELECT COUNT(*) as count
                FROM user_schedules us
                JOIN access_schedules s ON us.schedule_id = s.id
                JOIN schedule_times st ON s.id = st.schedule_id
                WHERE us.user_id = ?
                  AND s.active = 1
                  AND st.day_of_week = ?
                  AND st.start_time <= ?
                  AND st.end_time >= ?
            ''', (user_id, current_day, current_time, current_time))
            
            in_schedule = cursor.fetchone()['count'] > 0
            
            logger.info(f"  📊 Schedule match count: {in_schedule}")
            
            # DEBUG: Show what schedules exist for this user
            cursor.execute('''
                SELECT st.day_of_week, st.start_time, st.end_time, s.name
                FROM user_schedules us
                JOIN access_schedules s ON us.schedule_id = s.id
                JOIN schedule_times st ON s.id = st.schedule_id
                WHERE us.user_id = ? AND s.active = 1
            ''', (user_id,))
            
            user_schedules = cursor.fetchall()
            for sched in user_schedules:
                logger.info(f"    Schedule: {sched['name']} - Day {sched['day_of_week']}, {sched['start_time']} to {sched['end_time']}")
            
            if not in_schedule:
                logger.info(f"  ❌ User is OUTSIDE their schedule!")
                
                cursor.execute('''
                    INSERT INTO access_logs (
                        user_id, door_id, board_name, door_name, 
                        credential, credential_type, access_granted, 
                        reason, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                ''', (
                    user_id, door_id, board_name, door_name, 
                    credential, credential_type, 
                    f'Outside allowed schedule (Day: {current_day}, Time: {current_time})', 
                    format_timestamp_for_db()
                ))
                conn.commit()
                
                return jsonify({
                    'success': True,
                    'access_granted': False,
                    'reason': f'Outside allowed schedule',
                    'user_name': user_name
                })
            
            logger.info(f"  ✅ User is WITHIN their schedule")
        else:
            logger.info(f"  ℹ️  User has no schedule restrictions (24/7)")
        
        # STEP 7: Final check - door LOCKED mode
        if door_mode == 'locked':
            cursor.execute('''
                INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
            ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'Door locked by schedule', format_timestamp_for_db()))
            conn.commit()
            
            logger.info(f"❌ Access denied: Door in LOCKED mode")
            return jsonify({
                'success': True,
                'access_granted': False,
                'reason': 'Door locked by schedule (emergency lockdown)',
                'user_name': user_name
            })
        
        # ✅ ALL CHECKS PASSED!
        cursor.execute('''
            INSERT INTO access_logs (user_id, door_id, board_name, door_name, credential, credential_type, access_granted, reason, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
        ''', (user_id, door_id, board_name, door_name, credential, credential_type, 'Access granted', format_timestamp_for_db()))
        
        conn.commit()
        
        logger.info(f"✅ Access granted: All checks passed")
        return jsonify({
            'success': True,
            'access_granted': True,
            'reason': 'Access granted',
            'user_name': user_name,
            'door_name': door_name
        })
        
    except Exception as e:
        logger.error(f"❌ Error validating access: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()

# ==================== SCHEDULE TEMPLATES API ====================

@app.route('/api/schedule-templates', methods=['GET'])
@login_required
def get_schedule_templates():
    """Get all schedule templates with their slots and assigned doors"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM schedule_templates ORDER BY name')
        templates_data = cursor.fetchall()
        
        templates = []
        for template in templates_data:
            template_dict = dict(template)
            
            # Get slots grouped by day
            cursor.execute('''
                SELECT * FROM schedule_template_slots
                WHERE template_id = ?
                ORDER BY day_of_week, start_time
            ''', (template['id'],))
            template_dict['slots'] = [dict(slot) for slot in cursor.fetchall()]
            
            # Get assigned doors
            cursor.execute('''
                SELECT d.id, d.name, b.name as board_name
                FROM doors d
                JOIN door_template_assignments dta ON d.id = dta.door_id
                JOIN boards b ON d.board_id = b.id
                WHERE dta.template_id = ?
                ORDER BY b.name, d.name
            ''', (template['id'],))
            template_dict['doors'] = [dict(door) for door in cursor.fetchall()]
            
            templates.append(template_dict)
        
        return jsonify({'success': True, 'templates': templates})
    except Exception as e:
        logger.error(f"❌ Error getting schedule templates: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates', methods=['POST'])
@login_required
def create_schedule_template():
    """Create a new schedule template"""
    conn = None
    try:
        data = request.json
        logger.info(f"📅 Creating schedule template: {data.get('name')}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Create template
        cursor.execute('''
            INSERT INTO schedule_templates (name, description)
            VALUES (?, ?)
        ''', (data['name'], data.get('description', '')))
        
        template_id = cursor.lastrowid
        
        # Add slots
        if 'slots' in data:
            for slot in data['slots']:
                cursor.execute('''
                    INSERT INTO schedule_template_slots 
                    (template_id, day_of_week, start_time, end_time, mode, priority)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (
                    template_id,
                    slot['day_of_week'],
                    slot['start_time'],
                    slot['end_time'],
                    slot.get('mode', 'controlled'),
                    slot.get('priority', 0)
                ))
        
        # Assign doors
        if 'door_ids' in data:
            for door_id in data['door_ids']:
                cursor.execute('''
                    INSERT INTO door_template_assignments (door_id, template_id)
                    VALUES (?, ?)
                ''', (door_id, template_id))
                
                # Also sync to door_schedules table for ESP32 compatibility
                sync_template_to_door_schedules(cursor, template_id, door_id)
        
        conn.commit()
        
        # Sync affected boards
        sync_boards_for_doors(data.get('door_ids', []))
        
        logger.info(f"✅ Schedule template created: {data['name']} (ID: {template_id})")
        return jsonify({
            'success': True, 
            'message': 'Schedule template created',
            'template_id': template_id
        })
        
    except sqlite3.IntegrityError:
        return jsonify({'success': False, 'message': 'Template with this name already exists'}), 400
    except Exception as e:
        logger.error(f"❌ Error creating schedule template: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/<int:template_id>', methods=['GET'])
@login_required
def get_schedule_template(template_id):
    """Get a single schedule template"""
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM schedule_templates WHERE id = ?', (template_id,))
        template = cursor.fetchone()
        
        if not template:
            return jsonify({'success': False, 'message': 'Template not found'}), 404
        
        template_dict = dict(template)
        
        # Get slots
        cursor.execute('''
            SELECT * FROM schedule_template_slots
            WHERE template_id = ?
            ORDER BY day_of_week, start_time
        ''', (template_id,))
        template_dict['slots'] = [dict(slot) for slot in cursor.fetchall()]
        
        # Get assigned doors
        cursor.execute('''
            SELECT d.id, d.name, b.name as board_name
            FROM doors d
            JOIN door_template_assignments dta ON d.id = dta.door_id
            JOIN boards b ON d.board_id = b.id
            WHERE dta.template_id = ?
        ''', (template_id,))
        template_dict['doors'] = [dict(door) for door in cursor.fetchall()]
        
        return jsonify({'success': True, 'template': template_dict})
        
    except Exception as e:
        logger.error(f"❌ Error getting template: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/<int:template_id>', methods=['PUT'])
@login_required
def update_schedule_template(template_id):
    """Update a schedule template"""
    conn = None
    try:
        data = request.json
        logger.info(f"✏️ Updating schedule template ID {template_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get old door assignments for syncing
        cursor.execute('''
            SELECT door_id FROM door_template_assignments WHERE template_id = ?
        ''', (template_id,))
        old_door_ids = [row['door_id'] for row in cursor.fetchall()]
        
        # Update template
        cursor.execute('''
            UPDATE schedule_templates 
            SET name = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data['name'], data.get('description', ''), template_id))
        
        # Replace slots
        cursor.execute('DELETE FROM schedule_template_slots WHERE template_id = ?', (template_id,))
        if 'slots' in data:
            for slot in data['slots']:
                cursor.execute('''
                    INSERT INTO schedule_template_slots 
                    (template_id, day_of_week, start_time, end_time, mode, priority)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (
                    template_id,
                    slot['day_of_week'],
                    slot['start_time'],
                    slot['end_time'],
                    slot.get('mode', 'controlled'),
                    slot.get('priority', 0)
                ))
        
        # Replace door assignments
        cursor.execute('DELETE FROM door_template_assignments WHERE template_id = ?', (template_id,))
        new_door_ids = data.get('door_ids', [])
        
        for door_id in new_door_ids:
            cursor.execute('''
                INSERT INTO door_template_assignments (door_id, template_id)
                VALUES (?, ?)
            ''', (door_id, template_id))
            
            # Sync to door_schedules
            sync_template_to_door_schedules(cursor, template_id, door_id)
        
        # Clear door_schedules for doors that were removed from this template
        removed_doors = set(old_door_ids) - set(new_door_ids)
        for door_id in removed_doors:
            cursor.execute('''
                DELETE FROM door_schedules 
                WHERE door_id = ? AND name LIKE ?
            ''', (door_id, f'[T:{template_id}]%'))
        
        conn.commit()
        
        # Sync all affected boards
        all_affected_doors = list(set(old_door_ids + new_door_ids))
        sync_boards_for_doors(all_affected_doors)
        
        logger.info(f"✅ Schedule template {template_id} updated")
        return jsonify({'success': True, 'message': 'Template updated'})
        
    except Exception as e:
        logger.error(f"❌ Error updating template: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/<int:template_id>', methods=['DELETE'])
@login_required
def delete_schedule_template(template_id):
    """Delete a schedule template"""
    conn = None
    try:
        logger.info(f"🗑️ Deleting schedule template ID {template_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get affected doors before deleting
        cursor.execute('''
            SELECT door_id FROM door_template_assignments WHERE template_id = ?
        ''', (template_id,))
        affected_door_ids = [row['door_id'] for row in cursor.fetchall()]
        
        # Clean up door_schedules entries from this template
        for door_id in affected_door_ids:
            cursor.execute('''
                DELETE FROM door_schedules 
                WHERE door_id = ? AND name LIKE ?
            ''', (door_id, f'[T:{template_id}]%'))
        
        # Delete template (CASCADE will handle slots and assignments)
        cursor.execute('DELETE FROM schedule_templates WHERE id = ?', (template_id,))
        
        conn.commit()
        
        # Sync affected boards
        sync_boards_for_doors(affected_door_ids)
        
        logger.info(f"✅ Schedule template {template_id} deleted")
        return jsonify({'success': True, 'message': 'Template deleted'})
        
    except Exception as e:
        logger.error(f"❌ Error deleting template: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/<int:template_id>/copy-day', methods=['POST'])
@login_required
def copy_template_day(template_id):
    """Copy slots from one day to other days"""
    conn = None
    try:
        data = request.json
        source_day = data.get('source_day')  # 0-6
        target_days = data.get('target_days', [])  # list of 0-6
        
        logger.info(f"📋 Copying day {source_day} to days {target_days} for template {template_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get source day slots
        cursor.execute('''
            SELECT start_time, end_time, mode, priority
            FROM schedule_template_slots
            WHERE template_id = ? AND day_of_week = ?
        ''', (template_id, source_day))
        
        source_slots = cursor.fetchall()
        
        if not source_slots:
            return jsonify({'success': False, 'message': 'No slots on source day'}), 400
        
        # Delete existing slots on target days
        for target_day in target_days:
            cursor.execute('''
                DELETE FROM schedule_template_slots
                WHERE template_id = ? AND day_of_week = ?
            ''', (template_id, target_day))
        
        # Copy slots to target days
        for target_day in target_days:
            for slot in source_slots:
                cursor.execute('''
                    INSERT INTO schedule_template_slots 
                    (template_id, day_of_week, start_time, end_time, mode, priority)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (template_id, target_day, slot['start_time'], slot['end_time'], 
                      slot['mode'], slot['priority']))
        
        # Update affected door_schedules
        cursor.execute('''
            SELECT door_id FROM door_template_assignments WHERE template_id = ?
        ''', (template_id,))
        door_ids = [row['door_id'] for row in cursor.fetchall()]
        
        for door_id in door_ids:
            sync_template_to_door_schedules(cursor, template_id, door_id)
        
        conn.commit()
        
        # Sync boards
        sync_boards_for_doors(door_ids)
        
        logger.info(f"✅ Copied {len(source_slots)} slots to {len(target_days)} days")
        return jsonify({
            'success': True, 
            'message': f'Copied {len(source_slots)} slots to {len(target_days)} days'
        })
        
    except Exception as e:
        logger.error(f"❌ Error copying day: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/<int:template_id>/assign-doors', methods=['POST'])
@login_required
def assign_template_doors(template_id):
    """Assign or update doors for a template"""
    conn = None
    try:
        data = request.json
        door_ids = data.get('door_ids', [])
        
        logger.info(f"🚪 Assigning {len(door_ids)} doors to template {template_id}")
        
        conn = get_db()
        cursor = conn.cursor()
        
        # Get old assignments
        cursor.execute('''
            SELECT door_id FROM door_template_assignments WHERE template_id = ?
        ''', (template_id,))
        old_door_ids = [row['door_id'] for row in cursor.fetchall()]
        
        # Clear old assignments
        cursor.execute('DELETE FROM door_template_assignments WHERE template_id = ?', (template_id,))
        
        # Add new assignments
        for door_id in door_ids:
            cursor.execute('''
                INSERT INTO door_template_assignments (door_id, template_id)
                VALUES (?, ?)
            ''', (door_id, template_id))
            
            # Sync to door_schedules
            sync_template_to_door_schedules(cursor, template_id, door_id)
        
        # Clear door_schedules for removed doors
        removed_doors = set(old_door_ids) - set(door_ids)
        for door_id in removed_doors:
            cursor.execute('''
                DELETE FROM door_schedules 
                WHERE door_id = ? AND name LIKE ?
            ''', (door_id, f'[T:{template_id}]%'))
        
        conn.commit()
        
        # Sync all affected boards
        all_affected_doors = list(set(old_door_ids + door_ids))
        sync_boards_for_doors(all_affected_doors)
        
        logger.info(f"✅ Template {template_id} now assigned to {len(door_ids)} doors")
        return jsonify({
            'success': True, 
            'message': f'Template assigned to {len(door_ids)} doors'
        })
        
    except Exception as e:
        logger.error(f"❌ Error assigning doors: {e}")
        if conn:
            conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


# ==================== HELPER FUNCTIONS FOR TEMPLATES ====================

def sync_template_to_door_schedules(cursor, template_id, door_id):
    """Sync a template's slots to the door_schedules table for ESP32 compatibility"""
    
    # Get template info
    cursor.execute('SELECT name FROM schedule_templates WHERE id = ?', (template_id,))
    template = cursor.fetchone()
    if not template:
        return
    
    template_name = template['name']
    
    # Delete old entries from this template for this door
    cursor.execute('''
        DELETE FROM door_schedules 
        WHERE door_id = ? AND name LIKE ?
    ''', (door_id, f'[T:{template_id}]%'))
    
    # Get all slots for this template
    cursor.execute('''
        SELECT * FROM schedule_template_slots
        WHERE template_id = ?
    ''', (template_id,))
    
    slots = cursor.fetchall()
    
    # Insert into door_schedules
    for slot in slots:
        cursor.execute('''
            INSERT INTO door_schedules 
            (door_id, name, schedule_type, day_of_week, start_time, end_time, priority, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        ''', (
            door_id,
            f"[T:{template_id}] {template_name}",  # Prefix to identify template-based schedules
            slot['mode'],
            slot['day_of_week'],
            slot['start_time'],
            slot['end_time'],
            slot['priority']
        ))


def sync_boards_for_doors(door_ids):
    """Sync all boards that have the specified doors"""
    if not door_ids:
        return
    
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        # Get unique board IDs for these doors
        placeholders = ','.join('?' * len(door_ids))
        cursor.execute(f'''
            SELECT DISTINCT board_id 
            FROM doors 
            WHERE id IN ({placeholders})
        ''', door_ids)
        
        board_ids = [row['board_id'] for row in cursor.fetchall()]
        
        # Sync each board
        for board_id in board_ids:
            try:
                _sync_board_core(board_id)
                logger.info(f"✅ Board {board_id} synced after template change")
            except Exception as e:
                logger.warning(f"⚠️ Could not sync board {board_id}: {e}")
                
    except Exception as e:
        logger.error(f"❌ Error syncing boards for doors: {e}")
    finally:
        if conn:
            conn.close()


@app.route('/api/schedule-templates/presets', methods=['GET'])
@login_required
def get_template_presets():
    """Get preset templates for quick creation"""
    presets = [
        {
            'name': 'Business Hours (M-F 9-5)',
            'description': 'Standard business hours - unlocked Monday through Friday 9 AM to 5 PM',
            'slots': [
                {'day_of_week': d, 'start_time': '09:00:00', 'end_time': '17:00:00', 'mode': 'unlock'}
                for d in range(5)  # Mon-Fri
            ]
        },
        {
            'name': '24/7 Unlocked',
            'description': 'Door always unlocked',
            'slots': [
                {'day_of_week': d, 'start_time': '00:00:00', 'end_time': '23:59:59', 'mode': 'unlock'}
                for d in range(7)
            ]
        },
        {
            'name': '24/7 Controlled',
            'description': 'Always require credentials',
            'slots': [
                {'day_of_week': d, 'start_time': '00:00:00', 'end_time': '23:59:59', 'mode': 'controlled'}
                for d in range(7)
            ]
        },
        {
            'name': 'Extended Hours (M-F 7am-9pm)',
            'description': 'Extended business hours with evening access',
            'slots': [
                {'day_of_week': d, 'start_time': '07:00:00', 'end_time': '21:00:00', 'mode': 'unlock'}
                for d in range(5)
            ]
        },
        {
            'name': 'Weekdays Controlled + Weekends Locked',
            'description': 'Controlled access weekdays, locked on weekends',
            'slots': [
                *[{'day_of_week': d, 'start_time': '00:00:00', 'end_time': '23:59:59', 'mode': 'controlled'} for d in range(5)],
                *[{'day_of_week': d, 'start_time': '00:00:00', 'end_time': '23:59:59', 'mode': 'locked'} for d in range(5, 7)]
            ]
        }
    ]
    
    return jsonify({'success': True, 'presets': presets})

# ==================== SERVER START ====================
# Start background maintenance at import time too, because in production the app
# is launched via `waitress app.main:app` and the __main__ block below never runs.
# (start_background_maintenance is idempotent.)
start_background_maintenance()


if __name__ == '__main__':
    from waitress import serve
    print("=" * 60)
    print("🚀 Access Control System Starting...")
    print("=" * 60)
    
    # ✅ Initialize database and run migrations BEFORE starting server
    init_db()
    migrate_database()
    upgrade_database()

    # ✅ Start background maintenance (stale-board detection + emergency auto-reset)
    # so these run even when nobody has the dashboard open.
    start_background_maintenance()

    print(f"🕐 Timezone: {TIMEZONE}")
    print(f"🔐 Authentication: {'ENABLED' if AUTH_CONFIG['enabled'] else 'DISABLED'}")
    if AUTH_CONFIG['enabled']:
        admin_users = AUTH_CONFIG.get('admin_users', [])
        print(f"👤 Admin Users: {len(admin_users)} configured")
        for user in admin_users:
            print(f"   - {user.get('username')} ({user.get('role', 'viewer')})")
    print(f"🌐 Serving on http://0.0.0.0:8100")
    print("=" * 60)
    serve(app, host='0.0.0.0', port=8100)
