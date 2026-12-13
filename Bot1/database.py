import sqlite3
import os
import time
from datetime import datetime, timezone

# Use mounted data volume in Docker, fallback to local directory for development
DATA_DIR = os.getenv('DATA_DIR', os.path.dirname(__file__))
DATABASE_PATH = os.path.join(DATA_DIR, 'bot_commands.db')

# Ensure data directory exists
os.makedirs(DATA_DIR, exist_ok=True)

def get_db_connection():
    """Establishes a connection to the SQLite database."""
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        conn.row_factory = sqlite3.Row  # Enable column access by name
        return conn
    except sqlite3.Error as e:
        print(f"FATAL: Could not connect to the database: {e}")
        raise

def setup_database():
    """Creates the tables if they don't exist."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('''
            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                response_text TEXT,
                description TEXT,
                response_json TEXT
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS sticky_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL UNIQUE,
                message_text TEXT,
                embed_json TEXT,
                message_interval INTEGER NOT NULL,
                delete_delay INTEGER DEFAULT 0,
                last_message_id INTEGER
            )
        ''')
        
        migration_columns = {
            'delete_delay': 'ALTER TABLE sticky_messages ADD COLUMN delete_delay INTEGER DEFAULT 0',
            'last_message_id': 'ALTER TABLE sticky_messages ADD COLUMN last_message_id INTEGER',
            'message_count': 'ALTER TABLE sticky_messages ADD COLUMN message_count INTEGER DEFAULT 0'
        }
        
        for column_name, column_sql in migration_columns.items():
            try:
                cur.execute('PRAGMA table_info(sticky_messages)')
                columns = [row[1] for row in cur.fetchall()]
                if column_name not in columns:
                    raise sqlite3.OperationalError()
            except sqlite3.OperationalError:
                cur.execute(column_sql)
                conn.commit()
                print(f"Added {column_name} column to sticky_messages table")
        
        cur.execute('''
            UPDATE sticky_messages
            SET message_interval = 5
            WHERE message_interval = 3
              AND embed_json IS NOT NULL
        ''')
        if cur.rowcount:
            conn.commit()
            print(f"Updated {cur.rowcount} sticky message intervals from 3 to 5")
        
        cur.execute('''
            CREATE TABLE IF NOT EXISTS modals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                command_name TEXT NOT NULL UNIQUE,
                modal_title TEXT NOT NULL,
                submission_channel_id INTEGER NOT NULL,
                submission_embed_title TEXT,
                confirmation_message TEXT,
                fields_json TEXT NOT NULL
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS modal_triggers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger_name TEXT NOT NULL UNIQUE,
                trigger_type TEXT NOT NULL,
                modal_id INTEGER NOT NULL,
                FOREIGN KEY (modal_id) REFERENCES modals(id)
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS ticket_types (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT,
                emoji TEXT,
                ping_role_id INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                ticket_type_id INTEGER REFERENCES ticket_types(id),
                channel_id INTEGER,
                status TEXT NOT NULL DEFAULT 'open',
                title TEXT,
                description TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                closed_at DATETIME,
                closed_by INTEGER
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS ticket_panel_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                footer TEXT,
                accent_color TEXT NOT NULL DEFAULT '#2b2d31',
                image_url TEXT,
                dropdown_placeholder TEXT NOT NULL DEFAULT 'select a ticket type',
                show_categories INTEGER NOT NULL DEFAULT 1,
                channel_id INTEGER,
                message_id INTEGER,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS ping_tracking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                count INTEGER DEFAULT 0,
                UNIQUE(user_id, date)
            )
        ''')

        cur.execute('''
            CREATE TABLE IF NOT EXISTS welcome_tracking (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                welcomed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(guild_id, user_id)
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS ticket_creation_limits (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                attempted_at REAL NOT NULL,
                PRIMARY KEY(guild_id, user_id)
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS starmail_limits (
                action TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                accepted_at REAL NOT NULL
            )
        ''')
        cur.execute('CREATE INDEX IF NOT EXISTS starmail_limits_time ON starmail_limits(accepted_at)')
        cur.execute('CREATE INDEX IF NOT EXISTS starmail_limits_action ON starmail_limits(action, accepted_at)')
        cur.execute('CREATE INDEX IF NOT EXISTS starmail_limits_user ON starmail_limits(action, user_id, accepted_at)')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS moots_ping_limits (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                initial_sent INTEGER NOT NULL DEFAULT 0,
                repeats INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, user_id)
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS moots_channel_limits (
                channel_id INTEGER PRIMARY KEY,
                pinged_at REAL NOT NULL
            )
        ''')
        
        cur.execute('''
            CREATE TABLE IF NOT EXISTS server_guides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                embed_title TEXT,
                embed_description TEXT,
                embed_color TEXT DEFAULT '#2b2d31',
                embed_footer TEXT,
                embed_image_url TEXT,
                embed_thumbnail_url TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cur.execute('''
            CREATE TABLE IF NOT EXISTS guide_components (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guide_id INTEGER NOT NULL,
                component_type TEXT NOT NULL,
                label TEXT NOT NULL,
                custom_id TEXT NOT NULL UNIQUE,
                emoji TEXT,
                style TEXT,
                position INTEGER DEFAULT 0,
                FOREIGN KEY (guide_id) REFERENCES server_guides(id) ON DELETE CASCADE
            )
        ''')
        
        cur.execute('''
            CREATE TABLE IF NOT EXISTS component_responses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                component_id INTEGER NOT NULL,
                response_type TEXT NOT NULL,
                content TEXT,
                embed_title TEXT,
                embed_description TEXT,
                embed_color TEXT,
                is_ephemeral INTEGER DEFAULT 1,
                FOREIGN KEY (component_id) REFERENCES guide_components(id) ON DELETE CASCADE
            )
        ''')
        
        conn.commit()
    finally:
        conn.close()

def reserve_starmail_action(action, user_id):
    limits = {'submit': (300, 10), 'dm': (10, 30)}
    cooldown, global_limit = limits[action]
    conn = sqlite3.connect(DATABASE_PATH, timeout=1)
    try:
        conn.execute('BEGIN IMMEDIATE')
        now = time.time()
        conn.execute('DELETE FROM starmail_limits WHERE accepted_at <= ?', (now - 300,))
        prior = conn.execute(
            'SELECT accepted_at FROM starmail_limits WHERE action = ? AND user_id = ? ORDER BY accepted_at DESC LIMIT 1',
            (action, user_id),
        ).fetchone()
        if prior and now - prior[0] < cooldown:
            seconds = max(1, int(cooldown - (now - prior[0]) + 0.999))
            return f'please wait {seconds} seconds before sending more starmail.'
        count, oldest = conn.execute(
            'SELECT COUNT(*), MIN(accepted_at) FROM starmail_limits WHERE action = ? AND accepted_at > ?',
            (action, now - 60),
        ).fetchone()
        if count >= global_limit:
            seconds = max(1, int(60 - (now - oldest) + 0.999))
            return f'starmail is busy. please try again in {seconds} seconds.'
        conn.execute(
            'INSERT INTO starmail_limits (action, user_id, accepted_at) VALUES (?, ?, ?)',
            (action, user_id, now),
        )
        conn.commit()
        return None
    finally:
        conn.close()


def reserve_ticket_creation(guild_id, user_id):
    """Persist member cooldowns and an atomic ten-attempt/five-minute guild limit."""
    now = time.time()
    conn = get_db_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        prior = conn.execute(
            'SELECT attempted_at FROM ticket_creation_limits WHERE guild_id = ? AND user_id = ?',
            (guild_id, user_id),
        ).fetchone()
        if prior and now - prior['attempted_at'] < 600:
            return "please wait 10 minutes between ticket creation attempts."
        recent = conn.execute(
            'SELECT COUNT(*) FROM ticket_creation_limits WHERE guild_id = ? AND attempted_at > ?',
            (guild_id, now - 300),
        ).fetchone()[0]
        if recent >= 10:
            return "ticket creation is temporarily busy. please try again in a few minutes."
        conn.execute(
            'INSERT OR REPLACE INTO ticket_creation_limits (guild_id, user_id, attempted_at) VALUES (?, ?, ?)',
            (guild_id, user_id, now),
        )
        conn.commit()
        return None
    finally:
        conn.close()


def claim_moots_ping(guild_id, user_id, channel_id, repeat=False):
    """Allow one initial ping and two repeats daily, with a channel-wide cooldown."""
    now = time.time()
    day = datetime.now(timezone.utc).date().isoformat()
    conn = get_db_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        prior = conn.execute(
            'SELECT * FROM moots_ping_limits WHERE guild_id = ? AND user_id = ?',
            (guild_id, user_id),
        ).fetchone()
        initial, repeats = (prior['initial_sent'], prior['repeats']) if prior and prior['day'] == day else (0, 0)
        if (repeat and repeats >= 2) or (not repeat and initial):
            return False
        channel = conn.execute(
            'SELECT pinged_at FROM moots_channel_limits WHERE channel_id = ?', (channel_id,),
        ).fetchone()
        if channel and now - channel['pinged_at'] < 60:
            return False
        conn.execute(
            '''INSERT OR REPLACE INTO moots_ping_limits
               (guild_id, user_id, day, initial_sent, repeats) VALUES (?, ?, ?, ?, ?)''',
            (guild_id, user_id, day, initial if repeat else 1, repeats + 1 if repeat else repeats),
        )
        conn.execute(
            'INSERT OR REPLACE INTO moots_channel_limits (channel_id, pinged_at) VALUES (?, ?)',
            (channel_id, now),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def claim_welcome(guild_id, user_id):
    """Atomically claim the one-time welcome for a member in a guild."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR IGNORE INTO welcome_tracking (guild_id, user_id)
               VALUES (?, ?)''',
            (guild_id, user_id),
        )
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()

def seed_welcome_claims(guild_id, user_ids):
    """Record members who are already verified without sending messages."""
    user_ids = list(user_ids)
    if not user_ids:
        return

    conn = get_db_connection()
    try:
        conn.executemany(
            '''INSERT OR IGNORE INTO welcome_tracking (guild_id, user_id)
               VALUES (?, ?)''',
            ((guild_id, user_id) for user_id in user_ids),
        )
        conn.commit()
    finally:
        conn.close()

def release_welcome_claim(guild_id, user_id):
    """Release a welcome claim when the message could not be sent."""
    conn = get_db_connection()
    try:
        conn.execute(
            'DELETE FROM welcome_tracking WHERE guild_id = ? AND user_id = ?',
            (guild_id, user_id),
        )
        conn.commit()
    finally:
        conn.close()

def add_command(name, response_text, description, response_json=None):
    """Adds a new command or updates an existing one based on its name."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR REPLACE INTO commands (name, response_text, description, response_json)
               VALUES (?, ?, ?, ?)''',
            (name, response_text, description, response_json)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error adding/updating command: {e}")
        raise
    finally:
        conn.close()

def get_all_commands():
    """Fetches all commands from the database."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM commands ORDER BY name')
        commands = cur.fetchall()
        return commands
    finally:
        conn.close()

def delete_command(command_id):
    """Deletes a command by its ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM commands WHERE id = ?', (command_id,))
        conn.commit()
    finally:
        conn.close()

def add_sticky_message(channel_id, message_interval, message_text=None, embed_json=None, delete_delay=0):
    """Adds or updates a sticky message for a channel."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''
            INSERT INTO sticky_messages (channel_id, message_interval, message_text, embed_json, delete_delay)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                message_interval = excluded.message_interval,
                message_text = excluded.message_text,
                embed_json = excluded.embed_json,
                delete_delay = excluded.delete_delay
            ''',
            (channel_id, message_interval, message_text, embed_json, delete_delay)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error adding sticky message: {e}")
    finally:
        conn.close()

def get_sticky_by_channel(channel_id):
    """Gets a sticky message for a specific channel."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM sticky_messages WHERE channel_id = ?', (channel_id,))
        row = cur.fetchone()
        if row:
            columns = [description[0] for description in cur.description]
            return dict(zip(columns, row))
        return None
    finally:
        conn.close()

def update_sticky_last_message_id(channel_id, last_message_id):
    """Stores the most recently posted sticky message ID for a channel."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'UPDATE sticky_messages SET last_message_id = ? WHERE channel_id = ?',
            (last_message_id, channel_id)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error updating sticky last message ID: {e}")
    finally:
        conn.close()

def update_sticky_message_count(channel_id, count):
    """Updates the message count for a sticky message."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'UPDATE sticky_messages SET message_count = ? WHERE channel_id = ?',
            (count, channel_id)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error updating sticky message count: {e}")
    finally:
        conn.close()

def get_all_sticky_messages():
    """Fetches all sticky messages from the database."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM sticky_messages ORDER BY channel_id')
        stickies = cur.fetchall()
        columns = [description[0] for description in cur.description]
        return [dict(zip(columns, row)) for row in stickies]
    finally:
        conn.close()

def delete_sticky_message(sticky_id):
    """Deletes a sticky message by its ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM sticky_messages WHERE id = ?', (sticky_id,))
        conn.commit()
    finally:
        conn.close()

def add_modal(command_name, modal_title, submission_channel_id, submission_embed_title, confirmation_message, fields_json):
    """Adds or updates a modal form configuration."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR REPLACE INTO modals (command_name, modal_title, submission_channel_id, submission_embed_title, confirmation_message, fields_json)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (command_name, modal_title, submission_channel_id, submission_embed_title, confirmation_message, fields_json)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error adding/updating modal: {e}")
    finally:
        conn.close()

def get_all_modals():
    """Fetches all modal configurations from the database."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM modals ORDER BY command_name')
        modals = cur.fetchall()
        return modals
    finally:
        conn.close()

def add_modal_trigger(trigger_name, trigger_type, modal_id):
    """Adds a trigger (prefix or slash command) for a modal."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR REPLACE INTO modal_triggers (trigger_name, trigger_type, modal_id)
               VALUES (?, ?, ?)''',
            (trigger_name, trigger_type, modal_id)
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error adding modal trigger: {e}")
    finally:
        conn.close()

def get_all_modal_triggers():
    """Fetches all modal triggers."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('''SELECT mt.*, m.* FROM modal_triggers mt 
                      JOIN modals m ON mt.modal_id = m.id''')
        triggers = cur.fetchall()
        return triggers
    finally:
        conn.close()

def get_modal_by_id(modal_id):
    """Fetches a modal by its ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM modals WHERE id = ?', (modal_id,))
        modal = cur.fetchone()
        return modal
    finally:
        conn.close()


DEFAULT_TICKET_PANEL_CONFIG = {
    'title': 'starbound support tickets',
    'description': 'any questions, comments, or concerns? feel free to create a ticket and select the category you would like.',
    'footer': None,
    'accent_color': '#2b2d31',
    'image_url': 'https://cdn.discordapp.com/attachments/1261026210301870271/1456461559856365748/blinkiesCafe-Gv.gif?ex=69587307&is=69572187&hm=c9c4e493251091bd9dd7a8730e9d7ac7e13cb9e41abf0c69927cfb3e691cf72b&',
    'dropdown_placeholder': 'select a ticket type',
    'show_categories': 1,
    'channel_id': None,
    'message_id': None,
}


def get_ticket_panel_config():
    """Fetch the editable ticket panel container configuration with defaults."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM ticket_panel_config WHERE id = 1')
        row = cur.fetchone()
        config = dict(DEFAULT_TICKET_PANEL_CONFIG)
        if row:
            for key in config:
                if key in row.keys() and row[key] is not None:
                    config[key] = row[key]
                elif key in ('footer', 'image_url', 'channel_id', 'message_id') and key in row.keys():
                    config[key] = row[key]
        return config
    finally:
        conn.close()


def save_ticket_panel_config(**kwargs):
    """Persist updates to the ticket panel container configuration."""
    allowed_fields = {
        'title': 'title = ?',
        'description': 'description = ?',
        'footer': 'footer = ?',
        'accent_color': 'accent_color = ?',
        'image_url': 'image_url = ?',
        'dropdown_placeholder': 'dropdown_placeholder = ?',
        'show_categories': 'show_categories = ?',
        'channel_id': 'channel_id = ?',
        'message_id': 'message_id = ?',
    }
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR IGNORE INTO ticket_panel_config
               (id, title, description, footer, accent_color, image_url, dropdown_placeholder, show_categories, channel_id, message_id)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (
                DEFAULT_TICKET_PANEL_CONFIG['title'],
                DEFAULT_TICKET_PANEL_CONFIG['description'],
                DEFAULT_TICKET_PANEL_CONFIG['footer'],
                DEFAULT_TICKET_PANEL_CONFIG['accent_color'],
                DEFAULT_TICKET_PANEL_CONFIG['image_url'],
                DEFAULT_TICKET_PANEL_CONFIG['dropdown_placeholder'],
                DEFAULT_TICKET_PANEL_CONFIG['show_categories'],
                DEFAULT_TICKET_PANEL_CONFIG['channel_id'],
                DEFAULT_TICKET_PANEL_CONFIG['message_id'],
            ),
        )
        updates = []
        values = []
        for field, value in kwargs.items():
            if field in allowed_fields:
                updates.append(allowed_fields[field])
                values.append(int(bool(value)) if field == 'show_categories' else value)
        if updates:
            set_clause = ', '.join(updates) + ', updated_at = CURRENT_TIMESTAMP'
            cur.execute('UPDATE ticket_panel_config SET ' + set_clause + ' WHERE id = 1', values)  # nosemgrep
        conn.commit()
    finally:
        conn.close()
    return get_ticket_panel_config()


def reset_ticket_panel_config():
    """Restore default panel text/style while preserving the live message location."""
    current = get_ticket_panel_config()
    return save_ticket_panel_config(
        title=DEFAULT_TICKET_PANEL_CONFIG['title'],
        description=DEFAULT_TICKET_PANEL_CONFIG['description'],
        footer=DEFAULT_TICKET_PANEL_CONFIG['footer'],
        accent_color=DEFAULT_TICKET_PANEL_CONFIG['accent_color'],
        image_url=DEFAULT_TICKET_PANEL_CONFIG['image_url'],
        dropdown_placeholder=DEFAULT_TICKET_PANEL_CONFIG['dropdown_placeholder'],
        show_categories=DEFAULT_TICKET_PANEL_CONFIG['show_categories'],
        channel_id=current.get('channel_id'),
        message_id=current.get('message_id'),
    )


def add_ticket_type(name, description=None, emoji=None, ping_role_id=None):
    """Adds a new ticket type."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO ticket_types (name, description, emoji, ping_role_id)
               VALUES (?, ?, ?, ?)''',
            (name, description, emoji, ping_role_id)
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Database error adding ticket type: {e}")
        return None
    finally:
        conn.close()

def get_all_ticket_types():
    """Fetches all ticket types from the database."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM ticket_types ORDER BY name')
        ticket_types = cur.fetchall()
        return ticket_types
    finally:
        conn.close()

def get_ticket_type(ticket_type_id):
    """Fetches a single ticket type by ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM ticket_types WHERE id = ?', (ticket_type_id,))
        return cur.fetchone()
    finally:
        conn.close()


def update_ticket_type(ticket_type_id, **kwargs):
    """Updates an existing ticket type using whitelisted columns."""
    allowed_fields = {
        'name': 'name = ?',
        'description': 'description = ?',
        'emoji': 'emoji = ?',
        'ping_role_id': 'ping_role_id = ?',
    }
    updates = []
    values = []
    for field, value in kwargs.items():
        if field in allowed_fields:
            updates.append(allowed_fields[field])
            values.append(value)
    if not updates:
        return False

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        values.append(ticket_type_id)
        cur.execute('UPDATE ticket_types SET ' + ', '.join(updates) + ' WHERE id = ?', values)  # nosemgrep
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as e:
        print(f"Database error updating ticket type: {e}")
        return False
    finally:
        conn.close()


def delete_ticket_type(ticket_type_id):
    """Deletes a ticket type by its ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM ticket_types WHERE id = ?', (ticket_type_id,))
        conn.commit()
    finally:
        conn.close()

def create_ticket(ticket_id, user_id, ticket_type_id, channel_id=None, title=None, description=None):
    """Creates a new ticket."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO tickets (ticket_id, user_id, ticket_type_id, channel_id, title, description)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (ticket_id, user_id, ticket_type_id, channel_id, title, description)
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Database error creating ticket: {e}")
        return None
    finally:
        conn.close()

def get_ticket(ticket_id):
    """Fetches a ticket by its ticket_id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM tickets WHERE ticket_id = ?', (ticket_id,))
        ticket = cur.fetchone()
        return ticket
    finally:
        conn.close()


def get_ticket_by_channel(channel_id):
    """Fetches the most recent ticket associated with a Discord channel ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM tickets WHERE channel_id = ? ORDER BY id DESC LIMIT 1', (channel_id,))
        return cur.fetchone()
    finally:
        conn.close()

def get_all_tickets():
    """Fetches all tickets from the database."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM tickets ORDER BY created_at DESC')
        tickets = cur.fetchall()
        return tickets
    finally:
        conn.close()

def get_user_tickets(user_id, status='open'):
    """Fetches all tickets for a user with optional status filter."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM tickets WHERE user_id = ? AND status = ? ORDER BY created_at DESC',
                   (user_id, status))
        tickets = cur.fetchall()
        return tickets
    finally:
        conn.close()

def update_ticket_status(ticket_id, status, closed_by=None):
    """Updates a ticket's status."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if status == 'closed':
            cur.execute(
                'UPDATE tickets SET status = ?, closed_at = CURRENT_TIMESTAMP, closed_by = ? WHERE ticket_id = ?',
                (status, closed_by, ticket_id)
            )
        else:
            cur.execute(
                'UPDATE tickets SET status = ?, closed_at = NULL, closed_by = NULL WHERE ticket_id = ?',
                (status, ticket_id)
            )
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error updating ticket status: {e}")
    finally:
        conn.close()

def delete_ticket(ticket_id):
    """Deletes a ticket by its ticket_id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM tickets WHERE ticket_id = ?', (ticket_id,))
        conn.commit()
    finally:
        conn.close()


def get_ping_count(user_id, date):
    """Get the number of pings a user has made today."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT count FROM ping_tracking WHERE user_id = ? AND date = ?', (user_id, date))
        result = cur.fetchone()
        return result['count'] if result else 0
    finally:
        conn.close()

def increment_ping_count(user_id, date):
    """Increment the ping count for a user on a specific date."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO ping_tracking (user_id, date, count)
               VALUES (?, ?, 1)
               ON CONFLICT(user_id, date) DO UPDATE SET count = count + 1''',
            (user_id, date)
        )
        conn.commit()
    finally:
        conn.close()


def create_server_guide(name, embed_title=None, embed_description=None, embed_color='#2b2d31', 
                       embed_footer=None, embed_image_url=None, embed_thumbnail_url=None):
    """Create a new server guide."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO server_guides (name, embed_title, embed_description, embed_color, 
               embed_footer, embed_image_url, embed_thumbnail_url)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (name, embed_title, embed_description, embed_color, embed_footer, embed_image_url, embed_thumbnail_url)
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Database error creating server guide: {e}")
        return None
    finally:
        conn.close()

def update_server_guide(guide_id, **kwargs):
    """Update a server guide's properties.
    
    Security: This function uses dynamic SQL construction but is SAFE because:
    1. All field names are validated against a hardcoded whitelist dictionary
    2. Field names never come directly from user input
    3. All values are properly parameterized using ? placeholders
    4. The updates list only contains pre-defined SQL fragments from allowed_fields
    """
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        allowed_fields = {
            'name': 'name = ?',
            'embed_title': 'embed_title = ?',
            'embed_description': 'embed_description = ?',
            'embed_color': 'embed_color = ?',
            'embed_footer': 'embed_footer = ?',
            'embed_image_url': 'embed_image_url = ?',
            'embed_thumbnail_url': 'embed_thumbnail_url = ?'
        }
        
        updates = []
        values = []
        for field, value in kwargs.items():
            if field in allowed_fields:
                updates.append(allowed_fields[field])
                values.append(value)
        
        if updates:
            values.append(guide_id)
            set_clause = ", ".join(updates) + ", updated_at = CURRENT_TIMESTAMP"
            cur.execute("UPDATE server_guides SET " + set_clause + " WHERE id = ?", values)  # nosemgrep
            conn.commit()
    except sqlite3.Error as e:
        print(f"Database error updating server guide: {e}")
    finally:
        conn.close()

def get_server_guide(guide_id):
    """Get a server guide by ID."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM server_guides WHERE id = ?', (guide_id,))
        return cur.fetchone()
    finally:
        conn.close()

def get_server_guide_by_name(name):
    """Get a server guide by name."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM server_guides WHERE name = ?', (name,))
        return cur.fetchone()
    finally:
        conn.close()

def get_all_server_guides():
    """Get all server guides."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM server_guides ORDER BY name')
        return cur.fetchall()
    finally:
        conn.close()

def delete_server_guide(guide_id):
    """Delete a server guide and all its components."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM server_guides WHERE id = ?', (guide_id,))
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error deleting server guide: {e}")
    finally:
        conn.close()

def add_guide_component(guide_id, component_type, label, custom_id, emoji=None, style=None, position=0):
    """Add a component (button or dropdown option) to a guide."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO guide_components (guide_id, component_type, label, custom_id, emoji, style, position)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (guide_id, component_type, label, custom_id, emoji, style, position)
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Database error adding guide component: {e}")
        return None
    finally:
        conn.close()

def get_guide_components(guide_id):
    """Get all components for a guide."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM guide_components WHERE guide_id = ? ORDER BY position, id', (guide_id,))
        return cur.fetchall()
    finally:
        conn.close()

def delete_guide_component(component_id):
    """Delete a guide component."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('DELETE FROM guide_components WHERE id = ?', (component_id,))
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error deleting guide component: {e}")
    finally:
        conn.close()

def add_component_response(component_id, response_type, content=None, embed_title=None, 
                          embed_description=None, embed_color=None, is_ephemeral=True):
    """Add a response to a component."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO component_responses (component_id, response_type, content, embed_title, 
               embed_description, embed_color, is_ephemeral)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (component_id, response_type, content, embed_title, embed_description, embed_color, int(is_ephemeral))
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as e:
        print(f"Database error adding component response: {e}")
        return None
    finally:
        conn.close()

def get_component_response(component_id):
    """Get the response for a component."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM component_responses WHERE component_id = ?', (component_id,))
        return cur.fetchone()
    finally:
        conn.close()

def get_component_by_custom_id(custom_id):
    """Get a component by its custom_id."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT * FROM guide_components WHERE custom_id = ?', (custom_id,))
        return cur.fetchone()
    finally:
        conn.close()

def update_component_response(component_id, **kwargs):
    """Update a component response.
    
    Security: This function uses dynamic SQL construction but is SAFE because:
    1. All field names are validated against a hardcoded whitelist dictionary
    2. Field names never come directly from user input
    3. All values are properly parameterized using ? placeholders
    4. The updates list only contains pre-defined SQL fragments from allowed_fields
    """
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        allowed_fields = {
            'response_type': 'response_type = ?',
            'content': 'content = ?',
            'embed_title': 'embed_title = ?',
            'embed_description': 'embed_description = ?',
            'embed_color': 'embed_color = ?',
            'is_ephemeral': 'is_ephemeral = ?'
        }
        
        updates = []
        values = []
        for field, value in kwargs.items():
            if field in allowed_fields:
                updates.append(allowed_fields[field])
                if field == 'is_ephemeral':
                    values.append(int(value))
                else:
                    values.append(value)
        
        if updates:
            values.append(component_id)
        if updates:
            values.append(component_id)
            set_clause = ", ".join(updates)
            cur.execute("UPDATE component_responses SET " + set_clause + " WHERE component_id = ?", values)  # nosemgrep
            conn.commit()
    except sqlite3.Error as e:
        print(f"Database error updating component response: {e}")
    finally:
        conn.close()
