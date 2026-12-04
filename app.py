from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, abort, g, has_app_context
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from datetime import datetime
import sqlite3
import os
import json
import random

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'fantabirra-secret-key-2025-change-in-prod')

DATABASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fantabirra.db')


# ── DB helpers ────────────────────────────────────────────────────────────────

def get_db():
    # connessione dedicata (per i blocchi che gestiscono commit/close manualmente)
    db = sqlite3.connect(DATABASE, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=15000")
    return db

def _read_conn():
    """Connessione in sola lettura riusata per l'intera richiesta (meno aperture di file = più veloce)."""
    if has_app_context():
        db = getattr(g, '_read_conn', None)
        if db is None:
            db = sqlite3.connect(DATABASE, timeout=15)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=15000")
            g._read_conn = db
        return db, False
    # fuori da una richiesta: connessione usa-e-getta
    db = sqlite3.connect(DATABASE, timeout=15)
    db.row_factory = sqlite3.Row
    return db, True

@app.teardown_appcontext
def _close_read_conn(exc):
    db = getattr(g, '_read_conn', None)
    if db is not None:
        db.close()

def query_db(query, args=(), one=False):
    db, temp = _read_conn()
    cur = db.execute(query, args)
    rv = cur.fetchall()
    cur.close()
    if temp:
        db.close()
    return (rv[0] if rv else None) if one else rv

def execute_db(query, args=()):
    db = get_db()
    cur = db.execute(query, args)
    db.commit()
    lid = cur.lastrowid
    db.close()
    return lid

def get_setting(key, default=None):
    row = query_db("SELECT value FROM settings WHERE key=?", [key], one=True)
    return row['value'] if row else default

def set_setting(key, value):
    db = get_db()
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", [key, str(value)])
    db.commit()
    db.close()


def init_db():
    db = get_db()
    # Esci dalla modalità WAL: su PythonAnywhere (filesystem di rete) è lenta/problematica.
    try:
        db.execute("PRAGMA journal_mode=DELETE")
    except Exception:
        pass
    db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            team_name TEXT NOT NULL,
            short_name TEXT,
            budget INTEGER DEFAULT 500,
            is_admin INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS players (
            id INTEGER PRIMARY KEY,
            role TEXT NOT NULL,
            name TEXT NOT NULL,
            team TEXT NOT NULL,
            base_value INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS nominations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (player_id) REFERENCES players(id),
            UNIQUE(user_id, player_id)
        );
        CREATE TABLE IF NOT EXISTS auction_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_by INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            opened_at TEXT,
            closed_at TEXT,
            FOREIGN KEY (created_by) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS auction_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            winner_id INTEGER,
            final_price INTEGER,
            FOREIGN KEY (session_id) REFERENCES auction_sessions(id),
            FOREIGN KEY (player_id) REFERENCES players(id),
            FOREIGN KEY (winner_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS bids (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            auction_item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            submitted_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (auction_item_id) REFERENCES auction_items(id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(auction_item_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS acquisitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            price INTEGER NOT NULL,
            session_name TEXT,
            acquired_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (player_id) REFERENCES players(id)
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS history_seasons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            season TEXT NOT NULL,
            sort_order INTEGER DEFAULT 0,
            champion TEXT,
            champion_team TEXT,
            champion_cup TEXT,
            champion_cup_team TEXT,
            note TEXT
        );
        CREATE TABLE IF NOT EXISTS history_standings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            season_id INTEGER NOT NULL,
            position INTEGER,
            team TEXT,
            presidente TEXT,
            points INTEGER,
            FOREIGN KEY (season_id) REFERENCES history_seasons(id)
        );
        CREATE TABLE IF NOT EXISTS curiosita (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            value TEXT,
            detail TEXT,
            sort_order INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS user_strategy (
            user_id INTEGER PRIMARY KEY,
            plan_P INTEGER DEFAULT 0,
            plan_D INTEGER DEFAULT 0,
            plan_C INTEGER DEFAULT 0,
            plan_A INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS player_targets (
            user_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            target_price INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, player_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (player_id) REFERENCES players(id)
        );
        CREATE TABLE IF NOT EXISTS item_renounces (
            item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY (item_id, user_id),
            FOREIGN KEY (item_id) REFERENCES auction_items(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS predictions (
            user_id INTEGER NOT NULL,
            predicted_user_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (user_id, predicted_user_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (predicted_user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS free_phase (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT DEFAULT 'choosing',     -- choosing | bidding | done
            role TEXT,                          -- reparto della fase (P/D/C/A)
            turn_order TEXT,                    -- JSON list di user_id
            turn_index INTEGER DEFAULT 0,
            current_session_id INTEGER,
            active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS champ_standings (
            pos INTEGER, team_name TEXT, g INTEGER, v INTEGER, n INTEGER, p INTEGER,
            gf INTEGER, gs INTEGER, dr INTEGER, pt REAL, pt_totali REAL
        );
        CREATE TABLE IF NOT EXISTS champ_matches (
            giornata INTEGER, home TEXT, away TEXT,
            home_fp REAL, away_fp REAL, home_g INTEGER, away_g INTEGER, played INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS repair_bonus (
            user_id INTEGER NOT NULL,
            g_from INTEGER NOT NULL,
            g_to INTEGER NOT NULL,
            gf INTEGER, gs INTEGER, bonus INTEGER NOT NULL,
            applied_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, g_from, g_to),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS nominations_archive (
            user_id INTEGER, player_id INTEGER, created_at TEXT,
            label TEXT, archived_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS repair_cuts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            value INTEGER NOT NULL,
            orig_price INTEGER, orig_session TEXT, orig_market INTEGER,
            cut_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (player_id) REFERENCES players(id)
        );
        CREATE INDEX IF NOT EXISTS idx_nom_player ON nominations(player_id);
        CREATE INDEX IF NOT EXISTS idx_nom_user ON nominations(user_id);
        CREATE INDEX IF NOT EXISTS idx_acq_player ON acquisitions(player_id);
        CREATE INDEX IF NOT EXISTS idx_acq_user ON acquisitions(user_id);
        CREATE INDEX IF NOT EXISTS idx_bids_item ON bids(auction_item_id);
        CREATE INDEX IF NOT EXISTS idx_bids_user ON bids(user_id);
        CREATE INDEX IF NOT EXISTS idx_ren_item ON item_renounces(item_id);
        CREATE INDEX IF NOT EXISTS idx_items_session ON auction_items(session_id);
        CREATE INDEX IF NOT EXISTS idx_items_player ON auction_items(player_id);
        CREATE INDEX IF NOT EXISTS idx_items_status ON auction_items(status);
        CREATE INDEX IF NOT EXISTS idx_players_role ON players(role);
        CREATE INDEX IF NOT EXISTS idx_pred_user ON predictions(user_id);
    ''')

    defaults = [
        ('nomination_open', '0'),
        ('nominations_revealed', '0'),
        ('max_nom_P', '5'),
        ('max_nom_D', '15'),
        ('max_nom_C', '15'),
        ('max_nom_A', '12'),
        ('initial_budget', '500'),
        ('max_players', '25'),
        ('league_name', 'Fantabirra'),
        ('season_label', '2026-27'),
        ('tie_rule', 'first'),
        ('slots_P', '3'),
        ('slots_D', '8'),
        ('slots_C', '8'),
        ('slots_A', '6'),
        ('rip_from', '1'),
        ('rip_to', '11'),
        ('market_mode', 'main'),       # main | repair
        ('rip_market_id', '0'),
        ('rip_max_nom', '10'),
        ('rip_max_buy', '5'),
        ('rip_interval_min', '120'),    # minuti tra una scadenza e la successiva
        ('rip_per_slot', '1'),          # aste che scadono a ogni scadenza
        ('rip_day_start', '14:00'),
        ('rip_day_end', '22:00'),
    ]
    for k, v in defaults:
        db.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", [k, v])
    # scadenza aste di riparazione: il default è passato da 1 a 2 ore (una volta sola)
    if not db.execute("SELECT 1 FROM settings WHERE key='rip_interval_v2'").fetchone():
        db.execute("UPDATE settings SET value='120' WHERE key='rip_interval_min' AND value='60'")
        db.execute("INSERT INTO settings VALUES ('rip_interval_v2','1')")

    # Migrazione: colonne min_bid (pareggi/rilancio) e caller_id (chiamata giocatori liberi)
    cols = [r['name'] for r in db.execute("PRAGMA table_info(auction_items)").fetchall()]
    if 'min_bid' not in cols:
        db.execute("ALTER TABLE auction_items ADD COLUMN min_bid INTEGER")
    if 'caller_id' not in cols:
        db.execute("ALTER TABLE auction_items ADD COLUMN caller_id INTEGER")
    if 'deadline' not in cols:
        db.execute("ALTER TABLE auction_items ADD COLUMN deadline TEXT")  # ora locale 'YYYY-MM-DD HH:MM:SS'
    scols = [r['name'] for r in db.execute("PRAGMA table_info(auction_sessions)").fetchall()]
    if 'kind' not in scols:
        db.execute("ALTER TABLE auction_sessions ADD COLUMN kind TEXT DEFAULT 'main'")
    if 'market_id' not in scols:
        db.execute("ALTER TABLE auction_sessions ADD COLUMN market_id INTEGER")
    if 'starts_at' not in scols:
        db.execute("ALTER TABLE auction_sessions ADD COLUMN starts_at TEXT")
    pcols = [r['name'] for r in db.execute("PRAGMA table_info(players)").fetchall()]
    if 'out_of_list' not in pcols:
        # "Fuori lista" su leghe.fantacalcio.it: non più in Serie A, non si può acquistare
        db.execute("ALTER TABLE players ADD COLUMN out_of_list INTEGER DEFAULT 0")
    acols = [r['name'] for r in db.execute("PRAGMA table_info(acquisitions)").fetchall()]
    if 'market_id' not in acols:
        db.execute("ALTER TABLE acquisitions ADD COLUMN market_id INTEGER")
    db.execute("CREATE INDEX IF NOT EXISTS idx_items_deadline ON auction_items(status, deadline)")
    fp_cols = [r['name'] for r in db.execute("PRAGMA table_info(free_phase)").fetchall()]
    if fp_cols and 'role' not in fp_cols:
        db.execute("ALTER TABLE free_phase ADD COLUMN role TEXT")
    ucols = [r['name'] for r in db.execute("PRAGMA table_info(users)").fetchall()]
    if 'short_name' not in ucols:
        db.execute("ALTER TABLE users ADD COLUMN short_name TEXT")
    # popola i nomi brevi mancanti coi primi 4 caratteri del nome squadra
    for u in db.execute("SELECT id, team_name FROM users WHERE short_name IS NULL OR short_name=''").fetchall():
        db.execute("UPDATE users SET short_name=? WHERE id=?", [(u['team_name'] or '')[:4].upper(), u['id']])

    admin_exists = db.execute("SELECT id FROM users WHERE is_admin=1").fetchone()
    if not admin_exists:
        db.execute(
            "INSERT OR IGNORE INTO users (username,password,team_name,is_admin,budget) VALUES (?,?,?,?,?)",
            ['admin', generate_password_hash('admin123'), 'Amministratore', 1, 0]
        )

    db.commit()
    db.close()


# ── Auth decorators ────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Effettua il login per continuare.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        if not session.get('is_admin'):
            flash('Accesso riservato all\'amministratore.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated


@app.context_processor
def inject_globals():
    return dict(
        league_name=get_setting('league_name', 'Fantabirra'),
        season_label=get_setting('season_label', '2026-27'),
        nomination_open=get_setting('nomination_open', '0') == '1',
        view_mode=session.get('view_mode', 'full'),
        now=datetime.now()
    )


@app.route('/sw.js')
def service_worker():
    from flask import send_from_directory, make_response
    resp = make_response(send_from_directory(os.path.join(app.root_path, 'static'), 'sw.js'))
    resp.headers['Content-Type'] = 'application/javascript'
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@app.route('/view/<mode>')
def set_view(mode):
    session['view_mode'] = 'light' if mode == 'light' else 'full'
    dest = request.referrer
    if not dest or '/view/' in dest:
        dest = url_for('index')
    return redirect(dest)


# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('admin_dashboard' if session.get('is_admin') else 'dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = query_db("SELECT * FROM users WHERE username=?", [username], one=True)
        if user and check_password_hash(user['password'], password):
            session.clear()
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['team_name'] = user['team_name']
            session['is_admin'] = bool(user['is_admin'])
            flash(f'Benvenuto, {user["team_name"]}!', 'success')
            return redirect(url_for('admin_dashboard' if user['is_admin'] else 'dashboard'))
        flash('Username o password non validi.', 'danger')
    return render_template('auth/login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logout effettuato con successo.', 'info')
    return redirect(url_for('login'))


# ── Manager ───────────────────────────────────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    uid = session['user_id']
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)

    my_players = query_db("""
        SELECT a.price, p.role, p.name, p.team, p.base_value
        FROM acquisitions a JOIN players p ON p.id=a.player_id
        WHERE a.user_id=? ORDER BY p.role, p.name
    """, [uid])

    role_counts = {}
    for p in my_players:
        role_counts[p['role']] = role_counts.get(p['role'], 0) + 1

    active_sessions = query_db("""
        SELECT s.id, s.name, s.status, s.opened_at,
               COUNT(DISTINCT ai.id) as total_items,
               COUNT(DISTINCT b.id) as my_bids
        FROM auction_sessions s
        JOIN auction_items ai ON ai.session_id=s.id AND ai.status='pending'
        LEFT JOIN bids b ON b.auction_item_id=ai.id AND b.user_id=?
        WHERE s.status='bidding'
        GROUP BY s.id
    """, [uid])

    my_nominations = query_db("""
        SELECT n.player_id, p.role, p.name, p.team, p.base_value
        FROM nominations n JOIN players p ON p.id=n.player_id
        WHERE n.user_id=? ORDER BY p.role, p.name
    """, [uid])

    nom_by_role = {}
    for n in my_nominations:
        nom_by_role[n['role']] = nom_by_role.get(n['role'], 0) + 1

    settings = {k: int(get_setting(k, v)) for k, v in
                [('max_nom_P','5'),('max_nom_D','15'),('max_nom_C','15'),('max_nom_A','12')]}

    # giocatori nominati da un solo manager (non vanno in asta): evidenziabili solo a nomination chiuse
    single_ids = set()
    if get_setting('nomination_open', '0') != '1':
        single_ids = {r['pid'] for r in
                      query_db("SELECT player_id pid FROM nominations GROUP BY player_id HAVING COUNT(*)=1")}
    solo_count = sum(1 for n in my_nominations if n['player_id'] in single_ids)

    return render_template('manager/dashboard.html',
        user=user, my_players=my_players, role_counts=role_counts,
        active_sessions=active_sessions, my_nominations=my_nominations,
        nom_by_role=nom_by_role, settings=settings,
        single_ids=single_ids, solo_count=solo_count)


@app.route('/nominations')
@login_required
def nominations():
    if session.get('is_admin'):
        return redirect(url_for('admin_nominations'))
    uid = session['user_id']
    nomination_open = get_setting('nomination_open', '0') == '1'
    revealed = get_setting('nominations_revealed', '0') == '1'

    settings = {k: int(get_setting(k, v)) for k, v in
                [('max_nom_P','5'),('max_nom_D','15'),('max_nom_C','15'),('max_nom_A','12')]}

    my_noms = query_db("""
        SELECT n.player_id, p.role, p.name, p.team, p.base_value
        FROM nominations n JOIN players p ON p.id=n.player_id
        WHERE n.user_id=? ORDER BY p.role, p.name
    """, [uid])
    my_nom_ids = {n['player_id'] for n in my_noms}
    nom_by_role = {}
    for n in my_noms:
        nom_by_role[n['role']] = nom_by_role.get(n['role'], 0) + 1

    role_filter = request.args.get('role', 'Tutti')
    search = request.args.get('q', '').strip()

    sql = """
        SELECT p.id, p.role, p.name, p.team, p.base_value, p.out_of_list,
               COUNT(n2.id) as nom_count
        FROM players p
        LEFT JOIN nominations n2 ON n2.player_id=p.id
    """
    params = []
    where = []
    if role_filter != 'Tutti':
        where.append("p.role=?"); params.append(role_filter)
    if search:
        where.append("(p.name LIKE ? OR p.team LIKE ?)"); params.extend([f'%{search}%', f'%{search}%'])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " GROUP BY p.id ORDER BY p.role, p.base_value DESC, p.name"

    players = query_db(sql, params)
    acquired_ids = {r['player_id'] for r in query_db("SELECT player_id FROM acquisitions")}
    in_session_ids = {r['player_id'] for r in query_db("""
        SELECT DISTINCT ai.player_id FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id WHERE s.status IN ('pending','bidding')
    """)}

    # Tabellone "chi ha nominato chi": visibile ai manager solo dopo la PUBBLICAZIONE
    # (nomination chiuse E rivelate dall'admin), per evitare accordi.
    managers = []
    matrix = {'P': [], 'D': [], 'C': [], 'A': []}
    free_pool = {'P': [], 'D': [], 'C': [], 'A': []}
    free_count = 0
    if not nomination_open and revealed:
        managers = query_db("SELECT id, team_name, short_name FROM users WHERE is_admin=0 ORDER BY team_name")
        nom_map = {}
        for r in query_db("SELECT player_id, user_id FROM nominations"):
            nom_map.setdefault(r['player_id'], set()).add(r['user_id'])
        nominated = query_db("""
            SELECT p.id, p.role, p.name, p.team, p.base_value, COUNT(n.id) as nom_count
            FROM players p JOIN nominations n ON n.player_id=p.id
            GROUP BY p.id
            ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                     nom_count DESC, p.base_value DESC, p.name
        """)
        for pl in nominated:
            d = dict(pl)
            d['nominators'] = nom_map.get(pl['id'], set())
            matrix[pl['role']].append(d)

        # Giocatori liberi: mai nominati da nessuno, non acquistati, non in sessione attiva
        free_players_rows = query_db("""
            SELECT p.id, p.role, p.name, p.team, p.base_value
            FROM players p
            WHERE p.id NOT IN (SELECT player_id FROM nominations)
              AND p.id NOT IN (SELECT player_id FROM acquisitions)
              AND p.id NOT IN (SELECT ai.player_id FROM auction_items ai
                               JOIN auction_sessions s ON s.id=ai.session_id
                               WHERE s.status IN ('pending','bidding','resolving'))
            ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                     p.base_value DESC, p.name
        """)
        for pl in free_players_rows:
            free_pool[pl['role']].append(pl)
        free_count = len(free_players_rows)

    return render_template('manager/nominations.html',
        repair_max=_repair_params()['max_nom'] if _repair_mode() else None,
        players=players, my_noms=my_noms, my_nom_ids=my_nom_ids,
        nom_by_role=nom_by_role, acquired_ids=acquired_ids,
        in_session_ids=in_session_ids, nomination_open=nomination_open,
        revealed=revealed,
        settings=settings, role_filter=role_filter, search=search,
        managers=managers, matrix=matrix, free_pool=free_pool, free_count=free_count)


def _incomplete_managers():
    """Manager (non-admin) che non hanno completato tutte le nomination, con il dettaglio mancante."""
    mx = {r: int(get_setting(f'max_nom_{r}', '0')) for r in ['P', 'D', 'C', 'A']}
    rows = query_db("""
        SELECT u.id, u.team_name,
               SUM(CASE WHEN p.role='P' THEN 1 ELSE 0 END) as nP,
               SUM(CASE WHEN p.role='D' THEN 1 ELSE 0 END) as nD,
               SUM(CASE WHEN p.role='C' THEN 1 ELSE 0 END) as nC,
               SUM(CASE WHEN p.role='A' THEN 1 ELSE 0 END) as nA
        FROM users u
        LEFT JOIN nominations n ON n.user_id=u.id
        LEFT JOIN players p ON p.id=n.player_id
        WHERE u.is_admin=0 GROUP BY u.id ORDER BY u.team_name
    """)
    out = []
    repair_max = _repair_params()['max_nom'] if _repair_mode() else None
    for r in rows:
        cnt = {'P': r['nP'] or 0, 'D': r['nD'] or 0, 'C': r['nC'] or 0, 'A': r['nA'] or 0}
        if repair_max:
            if sum(cnt.values()) < repair_max:
                out.append({'team_name': r['team_name'], 'missing': f"{sum(cnt.values())}/{repair_max}"})
            continue
        missing = [f"{role} {cnt[role]}/{mx[role]}" for role in ['P', 'D', 'C', 'A'] if cnt[role] < mx[role]]
        if missing:
            out.append({'team_name': r['team_name'], 'missing': ', '.join(missing)})
    return out


@app.route('/admin/nominations/incomplete')
@admin_required
def nominations_incomplete():
    return jsonify({'incomplete': _incomplete_managers()})


@app.route('/nominations/export-mine')
@login_required
def export_my_nominations():
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    uid = session['user_id']
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment
    from flask import send_file
    rows = query_db("""
        SELECT p.role, p.name, p.team, p.base_value
        FROM nominations n JOIN players p ON p.id=n.player_id
        WHERE n.user_id=?
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 p.base_value DESC, p.name
    """, [uid])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Le mie nomination'
    ws.append(['Ruolo', 'Giocatore', 'Squadra', 'Prezzo'])
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2E7D32')
        cell.alignment = Alignment(horizontal='center')
    for r in rows:
        ws.append([r['role'], r['name'], r['team'], r['base_value']])
    ws.column_dimensions['A'].width = 7
    ws.column_dimensions['B'].width = 26
    ws.column_dimensions['C'].width = 18
    ws.column_dimensions['D'].width = 9
    ws.freeze_panes = 'A2'
    team = ''.join(ch for ch in (session.get('team_name') or 'squadra') if ch.isalnum())[:20] or 'squadra'
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"nomination_{team}_{datetime.now():%Y%m%d}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@app.route('/nominations/export')
@login_required
def export_nominations():
    # L'esportazione è disponibile solo dopo la PUBBLICAZIONE del tabellone (vale anche per l'admin, partecipante)
    if get_setting('nominations_revealed', '0') != '1':
        flash('Il tabellone non è ancora stato pubblicato: esportazione non disponibile.', 'warning')
        return redirect(url_for('admin_nominations' if session.get('is_admin') else 'nominations'))
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from flask import send_file
    managers = query_db("SELECT id, username, team_name, short_name FROM users WHERE is_admin=0 ORDER BY username")
    nom_map = {}
    for r in query_db("SELECT player_id, user_id FROM nominations"):
        nom_map.setdefault(r['player_id'], set()).add(r['user_id'])
    nominated = query_db("""
        SELECT p.id, p.role, p.name, p.team, p.base_value, COUNT(n.id) as nc
        FROM players p JOIN nominations n ON n.player_id=p.id
        GROUP BY p.id
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 nc DESC, p.base_value DESC, p.name
    """)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Nomination'
    # intestazioni delle colonne = nome del fantaallenatore (username)
    headers = ['Ruolo', 'Giocatore', 'Squadra', 'Prezzo', 'Nom.'] + [(m['username'] or m['team_name']).capitalize() for m in managers]
    ws.append(headers)
    hfill = PatternFill('solid', fgColor='2E7D32')
    center = Alignment(horizontal='center')
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = hfill
        cell.alignment = center
    for pl in nominated:
        noms = nom_map.get(pl['id'], set())
        ws.append([pl['role'], pl['name'], pl['team'], pl['base_value'], len(noms)]
                  + ['X' if m['id'] in noms else '' for m in managers])
    # larghezze e blocco riquadri
    ws.column_dimensions['A'].width = 7
    ws.column_dimensions['B'].width = 24
    ws.column_dimensions['C'].width = 16
    ws.column_dimensions['D'].width = 8
    ws.column_dimensions['E'].width = 6
    from openpyxl.utils import get_column_letter
    for i in range(len(managers)):
        ws.column_dimensions[get_column_letter(6 + i)].width = 6
    ws.freeze_panes = 'B2'
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"nomination_{datetime.now():%Y%m%d}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
ROLE_ORDER_SQL = "CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END"


@app.route('/admin/players/export-all')
@admin_required
def export_players_all():
    if get_setting('nominations_revealed', '0') != '1':
        flash('Disponibile dopo la pubblicazione del tabellone nomination.', 'warning')
        return redirect(url_for('admin_players'))
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment
    from flask import send_file
    nc = {r['pid']: r['c'] for r in query_db("SELECT player_id pid, COUNT(*) c FROM nominations GROUP BY player_id")}
    players = query_db(f"""SELECT p.id, p.role, p.name, p.team, p.base_value FROM players p
                           ORDER BY {ROLE_ORDER_SQL}, p.base_value DESC, p.name""")
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Listone'
    ws.append(['Ruolo', 'Giocatore', 'Squadra', 'Prezzo', 'Nominato', 'N. nomination'])
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2E7D32')
        cell.alignment = Alignment(horizontal='center')
    green = PatternFill('solid', fgColor='C6EFCE')
    nominati = 0
    for p in players:
        n = nc.get(p['id'], 0)
        ws.append([p['role'], p['name'], p['team'], p['base_value'], 'Sì' if n else '', n or ''])
        if n:
            nominati += 1
            for cell in ws[ws.max_row]:
                cell.fill = green
    for col, w in {'A': 7, 'B': 26, 'C': 18, 'D': 9, 'E': 10, 'F': 14}.items():
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'A2'
    bio = io.BytesIO(); wb.save(bio); bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"listone_{datetime.now():%Y%m%d}.xlsx", mimetype=XLSX_MIME)


@app.route('/admin/players/export-free')
@admin_required
def export_players_free():
    if get_setting('nominations_revealed', '0') != '1':
        flash('Disponibile dopo la pubblicazione del tabellone nomination.', 'warning')
        return redirect(url_for('admin_players'))
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment
    from flask import send_file
    players = query_db(f"""SELECT p.id, p.role, p.name, p.team, p.base_value FROM players p
                           WHERE p.id NOT IN (SELECT player_id FROM nominations)
                           ORDER BY {ROLE_ORDER_SQL}, p.base_value DESC, p.name""")
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Giocatori liberi'
    ws.append(['Ruolo', 'Giocatore', 'Squadra', 'Prezzo'])
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2E7D32')
        cell.alignment = Alignment(horizontal='center')
    for p in players:
        ws.append([p['role'], p['name'], p['team'], p['base_value']])
    for col, w in {'A': 7, 'B': 26, 'C': 18, 'D': 9}.items():
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'A2'
    bio = io.BytesIO(); wb.save(bio); bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"giocatori_liberi_{datetime.now():%Y%m%d}.xlsx", mimetype=XLSX_MIME)


def _roster_csv(rows):
    """Costruisce il CSV nel formato squadra,id,costo (una riga per calciatore)."""
    import csv, io
    from flask import Response
    sio = io.StringIO()
    w = csv.writer(sio)
    for r in rows:
        w.writerow([r['team_name'], r['player_id'], r['price']])
    return sio.getvalue()


@app.route('/team/export-csv')
@login_required
def export_team_csv():
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    from flask import Response
    uid = session['user_id']
    rows = query_db("""
        SELECT u.team_name, a.player_id, a.price
        FROM acquisitions a JOIN users u ON u.id=a.user_id
        JOIN players p ON p.id=a.player_id
        WHERE a.user_id=?
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END, p.name
    """, [uid])
    team = ''.join(ch for ch in (session.get('team_name') or 'rosa') if ch.isalnum())[:20] or 'rosa'
    return Response(_roster_csv(rows), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="rosa_{team}.csv"'})


@app.route('/admin/acquisti/export-csv')
@admin_required
def export_all_rosters_csv():
    from flask import Response
    rows = query_db("""
        SELECT u.team_name, a.player_id, a.price
        FROM acquisitions a JOIN users u ON u.id=a.user_id
        JOIN players p ON p.id=a.player_id
        ORDER BY u.team_name,
                 CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END, p.name
    """)
    return Response(_roster_csv(rows), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="rose_tutte_{datetime.now():%Y%m%d}.csv"'})


# ── Import/Export rose (formato "ROSE" a blocchi: per ogni squadra due colonne nome/costo) ──

def _norm_name(s):
    """Normalizza un nome per il confronto: minuscolo, senza accenti/punteggiatura, spazi compattati."""
    import unicodedata, re
    s = unicodedata.normalize('NFKD', str(s or ''))
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("'", ' ').replace('`', ' ')
    s = re.sub(r'[^a-z0-9 ]', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _parse_roster_blocks(data):
    """Legge un file 'ROSE': per ogni cella 'costo' la colonna a sinistra è una squadra,
    con i giocatori elencati sotto fino a una riga vuota o 'totale'. Ritorna [{team, players:[{name,cost}]}]."""
    import openpyxl, io
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb.active
    grid = list(ws.iter_rows(values_only=True))
    n = len(grid)
    teams = []
    for r, row in enumerate(grid):
        for c, val in enumerate(row):
            if c >= 1 and isinstance(val, str) and val.strip().lower() == 'costo':
                tname = row[c - 1]
                if not isinstance(tname, str) or not tname.strip():
                    continue
                players = []
                rr = r + 1
                while rr < n:
                    prow = grid[rr]
                    pname = prow[c - 1] if c - 1 < len(prow) else None
                    pcost = prow[c] if c < len(prow) else None
                    if pname is None or (isinstance(pname, str) and pname.strip() == ''):
                        break
                    if isinstance(pname, str) and pname.strip().lower() == 'totale':
                        break
                    try:
                        cost = int(pcost) if pcost is not None else 0
                    except (ValueError, TypeError):
                        cost = 0
                    players.append({'name': str(pname).strip(), 'cost': cost})
                    rr += 1
                teams.append({'team': tname.strip(), 'players': players})
    return teams


@app.route('/admin/rose/export-xlsx')
@admin_required
def export_rosters_xlsx():
    """Esporta tutte le rose nel formato 'ROSE' a blocchi (round-trip con l'import)."""
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment
    from flask import send_file
    rows = query_db(f"""
        SELECT u.team_name, p.name, a.price
        FROM acquisitions a JOIN users u ON u.id=a.user_id JOIN players p ON p.id=a.player_id
        ORDER BY u.team_name, {ROLE_ORDER_SQL}, a.price DESC, p.name
    """)
    by_team = {}
    for r in rows:
        by_team.setdefault(r['team_name'], []).append((r['name'], r['price']))
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'ROSE'
    hdr_font = Font(bold=True, color='FFFFFF')
    hdr_fill = PatternFill('solid', fgColor='2E7D32')
    for i, (team, players) in enumerate(sorted(by_team.items())):
        col = i * 3 + 1  # blocco di 3 colonne: nome, costo, spaziatore
        h1 = ws.cell(row=1, column=col, value=team)
        h2 = ws.cell(row=1, column=col + 1, value='costo')
        for cell in (h1, h2):
            cell.font = hdr_font; cell.fill = hdr_fill; cell.alignment = Alignment(horizontal='center')
        rr = 2
        for name, price in players:
            ws.cell(row=rr, column=col, value=name)
            ws.cell(row=rr, column=col + 1, value=price)
            rr += 1
        ws.cell(row=rr, column=col, value='totale').font = Font(bold=True)
        ws.cell(row=rr, column=col + 1, value=sum(p for _, p in players)).font = Font(bold=True)
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 22
        ws.column_dimensions[openpyxl.utils.get_column_letter(col + 1)].width = 7
    ws.freeze_panes = 'A2'
    bio = io.BytesIO(); wb.save(bio); bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"rose_{datetime.now():%Y%m%d}.xlsx", mimetype=XLSX_MIME)


@app.route('/admin/rose/import', methods=['POST'])
@admin_required
def import_rosters_preview():
    """Step 1: legge il file, abbina i giocatori al listone e le squadre agli utenti, mostra l'anteprima."""
    import json
    f = request.files.get('file')
    if not f or not f.filename:
        flash('Seleziona il file Excel delle rose da importare.', 'warning')
        return redirect(url_for('admin_acquisti'))
    try:
        teams = _parse_roster_blocks(f.read())
    except Exception as e:
        flash(f'File non leggibile: {e}', 'danger')
        return redirect(url_for('admin_acquisti'))

    # indice del listone: nome normalizzato -> lista di id (per rilevare ambiguità)
    idx = {}
    for p in query_db("SELECT id, name FROM players"):
        idx.setdefault(_norm_name(p['name']), []).append(p['id'])

    users = query_db("SELECT id, username, team_name FROM users WHERE is_admin=0 ORDER BY team_name")
    by_team = {_norm_name(u['team_name']): u['id'] for u in users}
    # suggerimenti per le rinomine indicate: squadra del file -> termine da cercare in username/team_name
    hints = {'red cull salisbullo': 'michele', 'atletico gufo': 'mattia'}

    def _preselect(team_name):
        key = _norm_name(team_name)
        if key in by_team:
            return by_team[key]
        term = hints.get(key)
        if term:
            for u in users:
                if term in _norm_name(u['username']) or term in _norm_name(u['team_name']):
                    return u['id']
        return None

    preview = []
    for t in teams:
        players = t['players']
        if not players:
            continue  # squadra vuota: salta (es. F.C. PokaVoja, Fantabirra United)
        matched, unmatched, total = [], [], 0
        for pl in players:
            ids = idx.get(_norm_name(pl['name']), [])
            total += pl['cost']
            if len(ids) == 1:
                matched.append({'name': pl['name'], 'cost': pl['cost'], 'pid': ids[0]})
            else:
                unmatched.append(pl['name'] + ('' if ids else '') + (' (ambiguo)' if len(ids) > 1 else ''))
                matched.append({'name': pl['name'], 'cost': pl['cost'], 'pid': None})
        preview.append({
            'team': t['team'],
            'preselect': _preselect(t['team']),
            'players': matched,
            'n_players': len(players),
            'n_matched': sum(1 for m in matched if m['pid']),
            'unmatched': unmatched,
            'total_cost': total,
        })

    payload = json.dumps([{'team': p['team'], 'players': p['players']} for p in preview], ensure_ascii=False)
    initial_budget = int(get_setting('initial_budget', '500'))
    return render_template('admin/rose_import.html', preview=preview, users=users,
                           payload=payload, initial_budget=initial_budget)


@app.route('/admin/rose/import/apply', methods=['POST'])
@admin_required
def import_rosters_apply():
    """Step 2: applica l'import. Sostituisce le rose delle squadre mappate e ricalcola il budget."""
    import json
    try:
        teams = json.loads(request.form.get('payload', '[]'))
    except Exception:
        flash('Dati di import non validi. Riprova.', 'danger')
        return redirect(url_for('admin_acquisti'))

    initial_budget = int(get_setting('initial_budget', '500'))
    season = get_setting('season_label', '')
    session_name = f'Import {season}'.strip()
    valid_pids = {r['id'] for r in query_db("SELECT id FROM players")}

    db = get_db()
    assigned = {}           # player_id -> team (per rilevare doppioni)
    imported_teams = 0
    imported_players = 0
    skipped_dupes = []
    skipped_teams = []
    for i, t in enumerate(teams):
        sel = request.form.get(f'user_{i}', '').strip()
        if not sel or sel == 'skip':
            skipped_teams.append(t.get('team', '?'))
            continue
        uid = int(sel)
        rows = []
        for pl in t.get('players', []):
            pid = pl.get('pid')
            if not pid or pid not in valid_pids:
                continue
            if pid in assigned:
                skipped_dupes.append(f"{pl.get('name')} (già in {assigned[pid]})")
                continue
            assigned[pid] = t.get('team', '?')
            rows.append((uid, pid, int(pl.get('cost') or 0), session_name))
        if not rows:
            skipped_teams.append(t.get('team', '?') + ' (0 giocatori abbinati)')
            continue
        # sostituisci la rosa dell'utente e ricalcola il budget
        db.execute("DELETE FROM acquisitions WHERE user_id=?", [uid])
        db.executemany("INSERT INTO acquisitions (user_id, player_id, price, session_name) VALUES (?,?,?,?)", rows)
        spent = sum(r[2] for r in rows)
        db.execute("UPDATE users SET budget=? WHERE id=?", [initial_budget - spent, uid])
        imported_teams += 1
        imported_players += len(rows)
    db.commit()
    db.close()

    msg = f'Import completato: {imported_teams} squadre, {imported_players} giocatori. Budget ricalcolato (iniziale {initial_budget}).'
    flash(msg, 'success')
    if skipped_dupes:
        flash('Doppioni saltati (giocatore già assegnato): ' + ', '.join(skipped_dupes), 'warning')
    if skipped_teams:
        flash('Squadre non importate: ' + ', '.join(skipped_teams), 'info')
    return redirect(url_for('admin_acquisti'))


@app.route('/admin/aste/clear-history', methods=['POST'])
@admin_required
def clear_auction_history():
    """Cancella lo storico delle aste (sessioni, item, offerte, rinunce, fase liberi).
    NON tocca rose (acquisitions), nomination, giocatori o utenti."""
    db = get_db()
    counts = {}
    for tbl in ('bids', 'item_renounces', 'auction_items', 'auction_sessions', 'free_phase'):
        try:
            counts[tbl] = db.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            db.execute(f"DELETE FROM {tbl}")
        except Exception:
            counts[tbl] = 0
    db.commit()
    db.close()
    tot = sum(counts.values())
    flash(f'Storico aste svuotato ({tot} record eliminati). Rose, nomination e listone restano intatti.', 'success')
    return redirect(request.referrer or url_for('admin_acquisti'))


@app.route('/nominations/toggle', methods=['POST'])
@login_required
def toggle_nomination():
    if session.get('is_admin'):
        return jsonify({'error': 'Admin non può fare nomination'}), 403
    if get_setting('nomination_open', '0') != '1':
        return jsonify({'error': 'Le nomination sono chiuse'}), 403

    uid = session['user_id']
    pid = int(request.form.get('player_id', 0))
    player = query_db("SELECT * FROM players WHERE id=?", [pid], one=True)
    if not player:
        return jsonify({'error': 'Giocatore non trovato'}), 404

    role = player['role']

    def role_counts():
        rows = query_db("""
            SELECT p.role, COUNT(*) as c FROM nominations n JOIN players p ON p.id=n.player_id
            WHERE n.user_id=? GROUP BY p.role
        """, [uid])
        counts = {r['role']: r['c'] for r in rows}
        counts['total'] = sum(r['c'] for r in rows)
        return counts

    existing = query_db("SELECT id FROM nominations WHERE user_id=? AND player_id=?", [uid, pid], one=True)
    if existing:
        execute_db("DELETE FROM nominations WHERE user_id=? AND player_id=?", [uid, pid])
        return jsonify({'action': 'removed', 'role': role, 'counts': role_counts()})

    if player['out_of_list']:
        return jsonify({'error': f'{player["name"]} è fuori lista: non si può nominare.'}), 400

    if _repair_mode():
        # riparazione: nomination libere senza distinzione di ruolo, solo giocatori svincolati
        if query_db("SELECT 1 FROM acquisitions WHERE player_id=?", [pid], one=True):
            return jsonify({'error': 'Puoi nominare solo giocatori svincolati.'}), 400
        max_tot = _repair_params()['max_nom']
        if role_counts()['total'] >= max_tot:
            return jsonify({'error': f'Hai già fatto {max_tot} nomination.'}), 400
    else:
        max_nom = int(get_setting(f'max_nom_{role}', '8'))
        current = query_db("""
            SELECT COUNT(*) as c FROM nominations n JOIN players p ON p.id=n.player_id
            WHERE n.user_id=? AND p.role=?
        """, [uid, role], one=True)['c']

        if current >= max_nom:
            return jsonify({'error': f'Hai già raggiunto il limite di {max_nom} nomination per il ruolo {role}'}), 400

    execute_db("INSERT OR IGNORE INTO nominations (user_id, player_id) VALUES (?,?)", [uid, pid])
    return jsonify({'action': 'added', 'role': role, 'counts': role_counts()})


# ── Import nomination da Excel ───────────────────────────────────────────────

def _normalize_name(s):
    import unicodedata
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode()
    return ''.join(ch for ch in s.lower() if ch.isalnum())

_KNOWN_COLS = {'id', 'r', 'rm', 'nome', 'squadra', 'qt.a', 'qt.i', 'diff', 'diff.',
               'qt.a m', 'qt.i m', 'diff.m', 'fvm', 'fvm m', 'tot'}

def import_nominations_from_file(file_storage, user_id):
    """Legge un file Excel tipo 'nominations Lord Cavallo' e crea le nomination.
       Un giocatore è nominato se ha un valore in una colonna 'manager' (non standard).
       Ritorna (added, skipped_limit, not_found_list)."""
    import pandas as pd
    xls = pd.ExcelFile(file_storage)
    sheet = 'Tutti' if 'Tutti' in xls.sheet_names else xls.sheet_names[0]
    df = pd.read_excel(xls, sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]

    name_col = next((c for c in df.columns if c.strip().lower() == 'nome'), None)
    if not name_col:
        raise ValueError("Colonna 'Nome' non trovata nel file.")
    marker_cols = [c for c in df.columns if c.strip().lower() not in _KNOWN_COLS]
    if not marker_cols:
        raise ValueError("Nessuna colonna manager trovata (es. 'Allenatore').")

    # indice giocatori per nome normalizzato
    players = query_db("SELECT id, role, name, out_of_list FROM players")
    by_name = {}
    for p in players:
        by_name.setdefault(_normalize_name(p['name']), p)

    repair = _repair_mode()
    max_by_role = {r: int(get_setting(f'max_nom_{r}', '99')) for r in ['P', 'D', 'C', 'A']}
    max_tot = _repair_params()['max_nom'] if repair else None
    acquired = {r['player_id'] for r in query_db("SELECT player_id FROM acquisitions")} if repair else set()
    cur_by_role = {}
    for r in query_db("""SELECT p.role, COUNT(*) c FROM nominations n JOIN players p ON p.id=n.player_id
                         WHERE n.user_id=? GROUP BY p.role""", [user_id]):
        cur_by_role[r['role']] = r['c']

    db = get_db()
    added, skipped_limit, not_found = 0, 0, []
    for _, row in df.iterrows():
        marked = any(pd.notna(row[c]) and str(row[c]).strip() not in ('', '0', 'nan')
                     for c in marker_cols)
        if not marked:
            continue
        nm = _normalize_name(row[name_col])
        player = by_name.get(nm)
        if not player:
            not_found.append(str(row[name_col]))
            continue
        role = player['role']
        if player['out_of_list']:
            not_found.append(f"{row[name_col]} (fuori lista)")
            continue
        if repair:
            if player['id'] in acquired:
                not_found.append(f"{row[name_col]} (non svincolato)")
                continue
            if sum(cur_by_role.values()) >= max_tot:
                skipped_limit += 1
                continue
        elif cur_by_role.get(role, 0) >= max_by_role.get(role, 99):
            skipped_limit += 1
            continue
        cur = db.execute("INSERT OR IGNORE INTO nominations (user_id, player_id) VALUES (?,?)",
                         [user_id, player['id']])
        if cur.rowcount:
            added += 1
            cur_by_role[role] = cur_by_role.get(role, 0) + 1
    db.commit()
    db.close()
    return added, skipped_limit, not_found


@app.route('/nominations/import', methods=['POST'])
@login_required
def import_nominations():
    if session.get('is_admin'):
        return redirect(url_for('admin_nominations'))
    if get_setting('nomination_open', '0') != '1':
        flash('Le nomination sono chiuse: non puoi importare.', 'warning')
        return redirect(url_for('nominations'))
    f = request.files.get('file')
    if not f or not f.filename:
        flash('Nessun file selezionato.', 'danger')
        return redirect(url_for('nominations'))
    try:
        added, skipped, not_found = import_nominations_from_file(f, session['user_id'])
        msg = f'Import completato: {added} nomination aggiunte.'
        if skipped:
            msg += f' {skipped} ignorate (limite ruolo raggiunto).'
        if not_found:
            msg += f' {len(not_found)} non trovate in lista: {", ".join(not_found[:8])}{"…" if len(not_found) > 8 else ""}.'
        flash(msg, 'success' if added else 'warning')
    except Exception as e:
        flash(f'Errore durante l\'import: {e}', 'danger')
    return redirect(url_for('nominations'))


@app.route('/admin/nominations/import', methods=['POST'])
@admin_required
def admin_import_nominations():
    uid = request.form.get('user_id')
    f = request.files.get('file')
    if not uid or not uid.isdigit():
        flash('Seleziona un manager.', 'danger')
        return redirect(url_for('admin_nominations'))
    if not f or not f.filename:
        flash('Nessun file selezionato.', 'danger')
        return redirect(url_for('admin_nominations'))
    try:
        added, skipped, not_found = import_nominations_from_file(f, int(uid))
        msg = f'Import completato: {added} nomination aggiunte.'
        if skipped:
            msg += f' {skipped} ignorate (limite ruolo).'
        if not_found:
            msg += f' {len(not_found)} non trovate: {", ".join(not_found[:8])}{"…" if len(not_found) > 8 else ""}.'
        flash(msg, 'success' if added else 'warning')
    except Exception as e:
        flash(f'Errore durante l\'import: {e}', 'danger')
    return redirect(url_for('admin_nominations'))


@app.route('/auctions')
@login_required
def auctions():
    if session.get('is_admin'):
        return redirect(url_for('admin_auctions'))
    uid = session['user_id']
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)

    active_sessions = query_db("SELECT * FROM auction_sessions WHERE status='bidding' ORDER BY opened_at DESC")
    sessions_data = []
    for s in active_sessions:
        items = query_db("""
            SELECT ai.id, ai.player_id, ai.status, ai.min_bid, ai.caller_id, ai.deadline,
                   p.role, p.name, p.team, p.base_value,
                   uc.team_name as caller_name,
                   (SELECT COUNT(*) FROM nominations n WHERE n.player_id=p.id) as nom_count,
                   b.amount as my_bid, b.submitted_at as my_bid_time,
                   EXISTS(SELECT 1 FROM item_renounces ir WHERE ir.item_id=ai.id AND ir.user_id=?) as my_renounce,
                   EXISTS(SELECT 1 FROM nominations n WHERE n.player_id=p.id AND n.user_id=?) as my_nominated
            FROM auction_items ai JOIN players p ON p.id=ai.player_id
            LEFT JOIN bids b ON b.auction_item_id=ai.id AND b.user_id=?
            LEFT JOIN users uc ON uc.id=ai.caller_id
            WHERE ai.session_id=? AND ai.status='pending'
            ORDER BY ai.deadline IS NULL, ai.deadline,
                     CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                     nom_count DESC, p.base_value DESC, p.name
        """, [uid, uid, uid, s['id']])
        sessions_data.append({'session': s, 'items': items})

    past_sessions = query_db("SELECT * FROM auction_sessions WHERE status='revealed' ORDER BY closed_at DESC LIMIT 10")
    past_data = []
    for s in past_sessions:
        items = query_db("""
            SELECT ai.status, ai.final_price,
                   p.role, p.name, p.team, p.base_value,
                   u.team_name as winner_name,
                   b.amount as my_bid
            FROM auction_items ai JOIN players p ON p.id=ai.player_id
            LEFT JOIN users u ON u.id=ai.winner_id
            LEFT JOIN bids b ON b.auction_item_id=ai.id AND b.user_id=?
            WHERE ai.session_id=?
            ORDER BY ai.status DESC, p.role, p.name
        """, [uid, s['id']])
        past_data.append({'session': s, 'items': items})

    # contesto fase liberi a turni
    ph = _active_phase()
    fp = {'active': False, 'signature': 'none'}
    if ph:
        order = json.loads(ph['turn_order'])
        cur_uid = order[ph['turn_index']] if ph['turn_index'] < len(order) else None
        cur = query_db("SELECT team_name FROM users WHERE id=?", [cur_uid], one=True) if cur_uid else None
        fp = {
            'active': True, 'status': ph['status'],
            'is_my_turn': ph['status'] == 'choosing' and cur_uid == uid,
            'turn_name': cur['team_name'] if cur else None,
            'signature': f"{ph['id']}:{ph['status']}:{ph['turn_index']}:{ph['current_session_id']}",
        }

    repair = None
    if _repair_mode() and any(sd['session']['kind'] == 'repair' for sd in sessions_data):
        conn, _ = _read_conn()
        mid, mx = _repair_market_id(), _repair_params()['max_buy']
        st = _repair_state(conn, uid, mid)
        repair = {'worst': _repair_worst_final(conn, uid, mid, mx), 'won': st['won_total'], 'max_buy': mx,
                  'to_cut': sum(st['pending'].values()), 'now': now_str()}
    return render_template('manager/auctions.html',
        user=user, sessions_data=sessions_data, past_data=past_data, fp=fp, repair=repair)


def _repair_time_error(item):
    # si può offrire appena il tabellone è pubblicato, anche prima della partenza: conta solo la scadenza
    now = now_str()
    if item['deadline'] and now >= item['deadline']:
        return 'Asta scaduta.'
    return None


def _repair_place_bid(uid, item, amount):
    """Offerta nel mercato di riparazione: si può superare il budget, purché nel caso peggiore,
    dopo i tagli, si resti a zero o sopra."""
    err = _repair_time_error(item)
    if err:
        return jsonify({'error': err}), 403
    if not item['deadline']:
        return jsonify({'error': 'Su questo giocatore non c\'è asta: decidi se prenderlo o lasciarlo.'}), 400
    if not query_db("SELECT 1 FROM nominations WHERE player_id=? AND user_id=?",
                    [item['player_id'], uid], one=True):
        return jsonify({'error': 'Non puoi offrire su questo giocatore: non lo hai nominato.'}), 403
    min_required = item['min_bid'] or item['base_value'] + 1
    if amount < min_required:
        return jsonify({'error': f'Offerta minima: {min_required} crediti'}), 400
    mid, max_buy = item['market_id'], _repair_params()['max_buy']
    conn, _ = _read_conn()
    st = _repair_state(conn, uid, mid)
    if st['won_total'] >= max_buy:
        return jsonify({'error': f'Hai già fatto {max_buy} acquisti: non puoi più offrire.'}), 403
    if len(st['values'][item['role']]) <= st['pending'][item['role']]:
        return jsonify({'error': f'Non hai più giocatori da tagliare nel ruolo {item["role"]}.'}), 403
    worst = _repair_worst_final(conn, uid, mid, max_buy, (item['id'], item['role'], amount))
    if worst < 0:
        lo, hi = min_required, amount - 1      # offerta massima ammessa (ricerca binaria)
        best = None
        while lo <= hi:
            m = (lo + hi) // 2
            if _repair_worst_final(conn, uid, mid, max_buy, (item['id'], item['role'], m)) >= 0:
                best, lo = m, m + 1
            else:
                hi = m - 1
        msg = f'Offerta troppo alta: nel caso peggiore, anche dopo i tagli, finiresti a {worst} crediti.'
        msg += f' Puoi offrire al massimo {best}.' if best else ' Non puoi offrire su questo giocatore.'
        return jsonify({'error': msg}), 400
    db = get_db()
    db.execute("""
        INSERT INTO bids (auction_item_id, user_id, amount) VALUES (?,?,?)
        ON CONFLICT(auction_item_id, user_id) DO UPDATE SET amount=excluded.amount, submitted_at=CURRENT_TIMESTAMP
    """, [item['id'], uid, amount])
    db.execute("DELETE FROM item_renounces WHERE item_id=? AND user_id=?", [item['id'], uid])
    db.commit()
    margin = _repair_worst_final(db, uid, mid, max_buy)
    db.close()
    return jsonify({'success': True, 'amount': amount, 'margin': margin})


@app.route('/auctions/bid', methods=['POST'])
@login_required
def place_bid():
    if session.get('is_admin'):
        return jsonify({'error': 'Admin non può fare offerte'}), 403

    uid = session['user_id']
    item_id = int(request.form.get('auction_item_id', 0))
    amount = request.form.get('amount', '0').strip()
    if not amount.isdigit():
        return jsonify({'error': 'Importo non valido'}), 400
    amount = int(amount)

    item = query_db("""
        SELECT ai.*, s.status as sess_status, s.kind, s.market_id, s.starts_at, p.base_value, p.name, p.role
        FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id
        JOIN players p ON p.id=ai.player_id
        WHERE ai.id=? AND ai.status='pending'
    """, [item_id], one=True)

    if not item:
        return jsonify({'error': 'Asta non trovata o già chiusa'}), 404
    if item['sess_status'] != 'bidding':
        return jsonify({'error': 'La fase di offerte è chiusa'}), 403
    if item['kind'] == 'repair':
        return _repair_place_bid(uid, item, amount)
    # Limite di reparto: non si può puntare su un ruolo già completato in rosa
    if not _can_take_role(uid, item['role']):
        return jsonify({'error': f'Hai già completato il reparto {item["role"]}: non puoi puntare.'}), 403
    if not item['caller_id']:
        # Solo chi ha nominato il giocatore può offrire
        nominated = query_db("SELECT 1 FROM nominations WHERE player_id=? AND user_id=?",
                             [item['player_id'], uid], one=True)
        if not nominated:
            return jsonify({'error': 'Non puoi offrire su questo giocatore: non lo hai nominato.'}), 403
    # Min: rilancio dopo pareggio (min_bid) > prezzo di costo per chiamate liberi (caller_id) > prezzo+1
    if item['min_bid']:
        min_required = item['min_bid']
    elif item['caller_id']:
        min_required = item['base_value']
    else:
        min_required = item['base_value'] + 1
    if amount < min_required:
        return jsonify({'error': f'Offerta minima: {min_required} crediti'}), 400

    user = query_db("SELECT budget FROM users WHERE id=?", [uid], one=True)
    committed = query_db("""
        SELECT COALESCE(SUM(b.amount),0) as total
        FROM bids b JOIN auction_items ai ON ai.id=b.auction_item_id
        JOIN auction_sessions s ON s.id=ai.session_id
        WHERE b.user_id=? AND s.status='bidding' AND ai.status='pending' AND b.auction_item_id!=?
    """, [uid, item_id], one=True)['total']

    available = user['budget'] - committed
    if amount > available:
        return jsonify({'error': f'Budget insufficiente. Disponibile: {available} crediti'}), 400

    db = get_db()
    db.execute("""
        INSERT INTO bids (auction_item_id, user_id, amount) VALUES (?,?,?)
        ON CONFLICT(auction_item_id, user_id) DO UPDATE SET amount=excluded.amount, submitted_at=CURRENT_TIMESTAMP
    """, [item_id, uid, amount])
    # offrire annulla un'eventuale rinuncia
    db.execute("DELETE FROM item_renounces WHERE item_id=? AND user_id=?", [item_id, uid])
    db.commit()
    db.close()
    return jsonify({'success': True, 'amount': amount})


@app.route('/auctions/renounce', methods=['POST'])
@login_required
def renounce_bid():
    if session.get('is_admin'):
        return jsonify({'error': 'Admin non può rinunciare'}), 403
    uid = session['user_id']
    item_id = int(request.form.get('auction_item_id', 0))
    item = query_db("""
        SELECT ai.id, ai.player_id, ai.caller_id, ai.session_id, ai.deadline, s.status as sess_status,
               s.kind, s.starts_at FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id
        WHERE ai.id=? AND ai.status='pending'
    """, [item_id], one=True)
    if not item:
        return jsonify({'error': 'Asta non trovata o già chiusa'}), 404
    if item['sess_status'] != 'bidding':
        return jsonify({'error': 'La fase di offerte è chiusa'}), 403
    if item['kind'] == 'repair':
        err = _repair_time_error(item)
        if err:
            return jsonify({'error': err}), 403
    if not item['caller_id']:
        nominated = query_db("SELECT 1 FROM nominations WHERE player_id=? AND user_id=?",
                             [item['player_id'], uid], one=True)
        if not nominated:
            return jsonify({'error': 'Non sei tra chi può puntare su questo giocatore.'}), 403

    db = get_db()
    existing = db.execute("SELECT 1 FROM item_renounces WHERE item_id=? AND user_id=?",
                          [item_id, uid]).fetchone()
    if existing:
        # annulla la rinuncia (torna a "in attesa")
        db.execute("DELETE FROM item_renounces WHERE item_id=? AND user_id=?", [item_id, uid])
        action = 'cancelled'
    else:
        # rinuncia: rimuove anche un'eventuale offerta
        db.execute("DELETE FROM bids WHERE auction_item_id=? AND user_id=?", [item_id, uid])
        db.execute("INSERT OR IGNORE INTO item_renounces (item_id, user_id) VALUES (?,?)", [item_id, uid])
        action = 'renounced'
    db.commit()
    db.close()
    return jsonify({'success': True, 'action': action})


@app.route('/team')
@login_required
def my_team():
    uid = session['user_id']
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)
    players = query_db("""
        SELECT a.price, a.session_name, p.role, p.name, p.team, p.base_value
        FROM acquisitions a JOIN players p ON p.id=a.player_id
        WHERE a.user_id=? ORDER BY p.role, p.name
    """, [uid])
    by_role = {'P': [], 'D': [], 'C': [], 'A': []}
    for p in players:
        by_role.get(p['role'], []).append(p)
    total_spent = sum(p['price'] for p in players)
    return render_template('manager/team.html',
        user=user, by_role=by_role, total_spent=total_spent, total_players=len(players))


@app.route('/rose')
@login_required
def all_rosters():
    """Vista di tutte le rose: ogni squadra con i giocatori per ruolo, spesa e budget residuo."""
    initial_budget = int(get_setting('initial_budget', '500'))
    users = query_db("SELECT id, team_name, username, budget FROM users WHERE is_admin=0 ORDER BY team_name")
    rows = query_db(f"""
        SELECT a.user_id, a.price, p.role, p.name, p.team, p.base_value
        FROM acquisitions a JOIN players p ON p.id=a.player_id
        ORDER BY {ROLE_ORDER_SQL}, a.price DESC, p.name
    """)
    teams = []
    for u in users:
        by_role = {'P': [], 'D': [], 'C': [], 'A': []}
        for r in rows:
            if r['user_id'] == u['id']:
                by_role.get(r['role'], []).append(r)
        spent = sum(x['price'] for v in by_role.values() for x in v)
        n = sum(len(v) for v in by_role.values())
        teams.append({'user': u, 'by_role': by_role, 'spent': spent, 'n': n})
    return render_template('manager/rose_tutte.html',
        teams=teams, initial_budget=initial_budget,
        roles=[('P', 'Portieri'), ('D', 'Difensori'), ('C', 'Centrocampisti'), ('A', 'Attaccanti')])


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    uid = session['user_id']
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'team_name':
            name = request.form.get('team_name', '').strip()
            short = request.form.get('short_name', '').strip()[:4].upper() or name[:4].upper()
            if not name:
                flash('Il nome squadra non può essere vuoto.', 'danger')
            else:
                execute_db("UPDATE users SET team_name=?, short_name=? WHERE id=?", [name, short, uid])
                session['team_name'] = name
                flash('Nome squadra aggiornato.', 'success')
        elif action == 'password':
            cur = request.form.get('current_password', '')
            new = request.form.get('new_password', '')
            if not check_password_hash(user['password'], cur):
                flash('Password attuale errata.', 'danger')
            elif len(new) < 4:
                flash('La nuova password deve avere almeno 4 caratteri.', 'danger')
            else:
                execute_db("UPDATE users SET password=? WHERE id=?", [generate_password_hash(new), uid])
                flash('Password aggiornata.', 'success')
        return redirect(url_for('profile'))
    return render_template('profile.html', user=user)


@app.route('/pronostici', methods=['GET', 'POST'])
@login_required
def pronostici():
    uid = session['user_id']
    teams = query_db("SELECT id, team_name, short_name FROM users WHERE is_admin=0 ORDER BY team_name")
    valid_ids = {t['id'] for t in teams}
    locked = get_setting('predictions_locked', '0') == '1'

    if request.method == 'POST':
        if session.get('is_admin'):
            flash("L'amministratore non fa pronostici.", 'warning')
            return redirect(url_for('pronostici'))
        if locked:
            flash('I pronostici sono chiusi: non è più possibile modificarli.', 'warning')
            return redirect(url_for('pronostici'))
        order = request.form.getlist('order')
        db = get_db()
        db.execute("DELETE FROM predictions WHERE user_id=?", [uid])
        pos = 0
        for pid in order:
            if pid.isdigit() and int(pid) in valid_ids:
                pos += 1
                db.execute("INSERT INTO predictions (user_id, predicted_user_id, position) VALUES (?,?,?)",
                           [uid, int(pid), pos])
        db.commit()
        db.close()
        flash('Pronostico salvato!', 'success')
        return redirect(url_for('pronostici'))

    team_by_id = {t['id']: dict(t) for t in teams}
    # il mio pronostico (ordine salvato + eventuali squadre nuove in coda)
    my_order = []
    present = set()
    for r in query_db("SELECT predicted_user_id FROM predictions WHERE user_id=? ORDER BY position", [uid]):
        t = team_by_id.get(r['predicted_user_id'])
        if t:
            my_order.append(t)
            present.add(t['id'])
    for t in teams:
        if t['id'] not in present:
            my_order.append(dict(t))

    # pronostici di tutti (per il confronto)
    allpred = {}
    for r in query_db("""SELECT p.user_id, p.position, u2.team_name, u2.short_name
                         FROM predictions p JOIN users u2 ON u2.id=p.predicted_user_id
                         ORDER BY p.user_id, p.position"""):
        allpred.setdefault(r['user_id'], []).append(dict(r))
    authors = query_db("""SELECT id, team_name FROM users
                          WHERE is_admin=0 AND id IN (SELECT DISTINCT user_id FROM predictions)
                          ORDER BY team_name""")

    # pronostico di Claude (analisi delle rose), salvato come impostazione
    claude = None
    raw = get_setting('claude_prediction')
    if raw:
        try:
            data = json.loads(raw)
            order = []
            for s in data.get('order', []):
                t = team_by_id.get(s['id'])
                if t:
                    order.append({'team_name': t['team_name'], 'value': s.get('value'), 'n': s.get('n')})
            if order:
                claude = {'ts': data.get('ts'), 'order': order}
        except Exception:
            claude = None

    # ── Pronostici vs realtà: confronto con la classifica ufficiale importata ──
    scoreboard = None
    real = query_db("SELECT team_name, pos FROM champ_standings ORDER BY pos")
    if real:
        umap = {_norm_name(t['team_name']): t['id'] for t in teams}
        real_pos = {}
        for r in real:
            u = umap.get(_norm_name(r['team_name']))
            if u:
                real_pos[u] = r['pos']
        # posizione prevista per ogni autore
        pred_pos = {}  # author_id -> {team_id: pos}
        for r in query_db("SELECT user_id, predicted_user_id, position FROM predictions"):
            pred_pos.setdefault(r['user_id'], {})[r['predicted_user_id']] = r['position']

        def _score(pmap):
            err = hits = n = 0
            for tid, rp in real_pos.items():
                if tid in pmap:
                    n += 1
                    d = abs(pmap[tid] - rp)
                    err += d
                    if d == 0:
                        hits += 1
            return err, hits, n

        entries = []
        aname = {t['id']: t['team_name'] for t in teams}
        for aid, pmap in pred_pos.items():
            if aid in aname:
                err, hits, n = _score(pmap)
                if n:
                    entries.append({'name': aname[aid], 'err': err, 'hits': hits, 'n': n, 'claude': False})
        if claude:
            cmap = {}
            try:
                for i, s in enumerate(json.loads(raw).get('order', []), start=1):
                    cmap[s['id']] = i
            except Exception:
                cmap = {}
            if cmap:
                err, hits, n = _score(cmap)
                if n:
                    entries.append({'name': 'Claude', 'err': err, 'hits': hits, 'n': n, 'claude': True})
        entries.sort(key=lambda x: (x['err'], -x['hits']))
        if entries:
            scoreboard = entries

    return render_template('manager/pronostici.html',
        my_order=my_order, allpred=allpred, authors=authors, claude=claude,
        is_admin=session.get('is_admin'), has_mine=bool(present),
        locked=locked, scoreboard=scoreboard)


@app.route('/admin/pronostici/export')
@admin_required
def export_pronostici():
    import openpyxl, io
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    from flask import send_file
    authors = query_db("""SELECT id, team_name FROM users
                          WHERE is_admin=0 AND id IN (SELECT DISTINCT user_id FROM predictions)
                          ORDER BY team_name""")
    if not authors:
        flash('Nessun pronostico da esportare.', 'warning')
        return redirect(url_for('pronostici'))
    pred = {}   # user_id -> {position: team_name}
    maxpos = 0
    for r in query_db("""SELECT p.user_id, p.position, u2.team_name
                         FROM predictions p JOIN users u2 ON u2.id=p.predicted_user_id"""):
        pred.setdefault(r['user_id'], {})[r['position']] = r['team_name']
        maxpos = max(maxpos, r['position'])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Pronostici'
    ws.append(['Pos.'] + [a['team_name'] for a in authors])
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2E7D32')
        cell.alignment = Alignment(horizontal='center')
    for pos in range(1, maxpos + 1):
        ws.append([pos] + [pred.get(a['id'], {}).get(pos, '') for a in authors])
    ws.column_dimensions['A'].width = 6
    for i in range(len(authors)):
        ws.column_dimensions[get_column_letter(2 + i)].width = 20
    ws.freeze_panes = 'B2'
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return send_file(bio, as_attachment=True,
                     download_name=f"pronostici_{datetime.now():%Y%m%d}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def _compute_claude_ranking():
    """Analizza le rose e produce un pronostico di classifica finale.
    Punteggio = somma quotazioni (Qt) + 30% della somma dei 5 giocatori più forti
    (premia chi ha i top player oltre al valore complessivo). Ritorna lista ordinata."""
    teams = query_db("SELECT id, team_name FROM users WHERE is_admin=0 ORDER BY team_name")
    scored = []
    for t in teams:
        vals = [r['base_value'] for r in query_db(
            "SELECT p.base_value FROM acquisitions a JOIN players p ON p.id=a.player_id WHERE a.user_id=?", [t['id']])]
        total = sum(vals)
        top5 = sum(sorted(vals, reverse=True)[:5])
        scored.append({'id': t['id'], 'value': total, 'n': len(vals), 'score': round(total + 0.30 * top5, 1)})
    scored.sort(key=lambda x: (-x['score'], -x['value']))
    return scored


@app.route('/admin/pronostici/genera-claude', methods=['POST'])
@admin_required
def genera_pronostico_claude():
    import json
    scored = _compute_claude_ranking()
    if not any(s['n'] for s in scored):
        flash('Nessuna rosa caricata: importa prima le rose.', 'warning')
        return redirect(url_for('pronostici'))
    set_setting('claude_prediction',
                json.dumps({'order': scored, 'ts': datetime.now().strftime('%Y-%m-%d %H:%M')}))
    flash('Pronostico di Claude generato dall\'analisi delle rose (somma quotazioni + qualità dei top player).', 'success')
    return redirect(url_for('pronostici'))


@app.route('/admin/pronostici/toggle-lock', methods=['POST'])
@admin_required
def toggle_pronostici_lock():
    locked = get_setting('predictions_locked', '0') == '1'
    set_setting('predictions_locked', '0' if locked else '1')
    flash('Pronostici ' + ('riaperti: i manager possono modificarli.' if locked
                           else 'chiusi: i manager non possono più modificarli.'), 'success')
    return redirect(url_for('pronostici'))


@app.route('/admin/pronostici/claude-edit', methods=['GET', 'POST'])
@admin_required
def edit_pronostico_claude():
    """Editor manuale del pronostico di Claude: l'admin ordina le squadre 1->ultima e salva."""
    teams = query_db("SELECT id, team_name FROM users WHERE is_admin=0 ORDER BY team_name")
    team_by_id = {t['id']: dict(t) for t in teams}
    stats = {s['id']: s for s in _compute_claude_ranking()}

    if request.method == 'POST':
        valid = set(team_by_id)
        order, present = [], set()
        for x in request.form.getlist('order'):
            if x.isdigit() and int(x) in valid and int(x) not in present:
                pid = int(x); present.add(pid)
                s = stats.get(pid, {})
                order.append({'id': pid, 'value': s.get('value', 0), 'n': s.get('n', 0), 'score': s.get('score', 0)})
        for t in teams:  # accoda eventuali squadre non incluse
            if t['id'] not in present:
                s = stats.get(t['id'], {})
                order.append({'id': t['id'], 'value': s.get('value', 0), 'n': s.get('n', 0), 'score': s.get('score', 0)})
        set_setting('claude_prediction',
                    json.dumps({'order': order, 'ts': datetime.now().strftime('%Y-%m-%d %H:%M'), 'method': 'manual'}))
        flash('Pronostico di Claude salvato.', 'success')
        return redirect(url_for('pronostici'))

    # GET: ordine iniziale = pronostico salvato, altrimenti per valore rosa
    order, present = [], set()
    raw = get_setting('claude_prediction')
    if raw:
        try:
            for s in json.loads(raw).get('order', []):
                if s['id'] in team_by_id and s['id'] not in present:
                    order.append(team_by_id[s['id']]); present.add(s['id'])
        except Exception:
            order = []
    if not order:
        for s in _compute_claude_ranking():
            if s['id'] in team_by_id:
                order.append(team_by_id[s['id']]); present.add(s['id'])
    for t in teams:
        if t['id'] not in present:
            order.append(dict(t))
    return render_template('admin/claude_pred_edit.html', order=order, stats=stats)


# ── Campionato: import classifica/calendario da Fantacalcio + statistiche ──────

def _parse_classifica(data):
    """Legge il file 'Classifica' esportato da lega Fantacalcio (header con 'Pos')."""
    import openpyxl, io
    ws = openpyxl.load_workbook(io.BytesIO(data), data_only=True).active
    def i(x):
        try: return int(x)
        except (ValueError, TypeError): return 0
    def fl(x):
        try: return float(x)
        except (ValueError, TypeError): return 0.0
    out, started = [], False
    for row in ws.iter_rows(values_only=True):
        if not started:
            if row and isinstance(row[0], str) and row[0].strip().lower() == 'pos':
                started = True
            continue
        if not row or row[0] is None:
            continue
        try:
            pos = int(row[0])
        except (ValueError, TypeError):
            continue
        out.append((pos, str(row[1]).strip(), i(row[3]), i(row[4]), i(row[5]), i(row[6]),
                    i(row[7]), i(row[8]), i(row[9]), fl(row[10]), fl(row[11])))
    return out


def _parse_calendario(data):
    """Legge il file 'Calendario': due giornate per banda, ogni partita è
    casa | fp casa | fp trasferta | ospite | risultato (es. '2-3' o '-')."""
    import openpyxl, io, re
    grid = list(openpyxl.load_workbook(io.BytesIO(data), data_only=True).active.iter_rows(values_only=True))
    def fl(x):
        try: return float(x)
        except (ValueError, TypeError): return 0.0
    out = []
    for r, row in enumerate(grid):
        for cb in (0, 6):  # due blocchi affiancati
            cell = row[cb] if cb < len(row) else None
            if isinstance(cell, str) and 'giornata lega' in cell.lower():
                mm = re.search(r'(\d+)', cell)
                g = int(mm.group(1)) if mm else 0
                rr = r + 1
                while rr < len(grid):
                    mr = grid[rr]
                    home = mr[cb] if cb < len(mr) else None
                    away = mr[cb + 3] if cb + 3 < len(mr) else None
                    if not isinstance(home, str) or not home.strip() or 'giornata' in home.lower():
                        break
                    if not isinstance(away, str) or not away.strip():
                        break
                    res = mr[cb + 4] if cb + 4 < len(mr) else None
                    hg = ag = None
                    played = 0
                    if isinstance(res, str) and re.match(r'\s*\d+\s*-\s*\d+', res):
                        a, b = res.split('-', 1)
                        try:
                            hg, ag, played = int(a.strip()), int(b.strip()), 1
                        except ValueError:
                            pass
                    out.append({'g': g, 'home': home.strip(), 'away': away.strip(),
                                'hfp': fl(mr[cb + 1]), 'afp': fl(mr[cb + 2]),
                                'hg': hg, 'ag': ag, 'played': played})
                    rr += 1
    return out


@app.route('/admin/campionato/import', methods=['POST'])
@admin_required
def import_campionato():
    fc = request.files.get('classifica')
    fk = request.files.get('calendario')
    if (not fc or not fc.filename) and (not fk or not fk.filename):
        flash('Seleziona almeno un file (classifica o calendario).', 'warning')
        return redirect(url_for('campionato'))
    cmap = {_norm_name(u['team_name']): u['team_name']
            for u in query_db("SELECT team_name FROM users WHERE is_admin=0")}
    def canon(nm):
        return cmap.get(_norm_name(nm), str(nm).strip())
    db = get_db()
    msg = []
    try:
        if fc and fc.filename:
            rows = _parse_classifica(fc.read())
            db.execute("DELETE FROM champ_standings")
            for r in rows:
                r = list(r); r[1] = canon(r[1])
                db.execute("""INSERT INTO champ_standings
                    (pos,team_name,g,v,n,p,gf,gs,dr,pt,pt_totali) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", r)
            msg.append(f'{len(rows)} righe classifica')
        if fk and fk.filename:
            ms = _parse_calendario(fk.read())
            db.execute("DELETE FROM champ_matches")
            for m in ms:
                db.execute("""INSERT INTO champ_matches
                    (giornata,home,away,home_fp,away_fp,home_g,away_g,played) VALUES (?,?,?,?,?,?,?,?)""",
                    [m['g'], canon(m['home']), canon(m['away']), m['hfp'], m['afp'], m['hg'], m['ag'], m['played']])
            played = sum(1 for m in ms if m['played'])
            msg.append(f'{len(ms)} partite ({played} giocate)')
    except Exception as e:
        db.close()
        flash(f'Errore durante l\'import: {e}', 'danger')
        return redirect(url_for('campionato'))
    db.commit(); db.close()
    set_setting('champ_import_ts', datetime.now().strftime('%Y-%m-%d %H:%M'))
    flash('Import campionato: ' + ', '.join(msg) + '.', 'success')
    return redirect(url_for('campionato'))


@app.route('/campionato')
@login_required
def campionato():
    standings = query_db("SELECT * FROM champ_standings ORDER BY pos")
    matches = query_db("SELECT rowid, * FROM champ_matches ORDER BY giornata, rowid")
    smap = {_norm_name(u['team_name']): (u['short_name'] or u['team_name'])
            for u in query_db("SELECT team_name, short_name FROM users WHERE is_admin=0")}
    def short(nm):
        return smap.get(_norm_name(nm or ''), nm)

    # aggregati dai match giocati
    agg = {}
    per_round = {}
    played_matches = []
    for m in matches:
        if not m['played']:
            continue
        played_matches.append(m)
        per_round.setdefault(m['giornata'], []).append((m['home'], m['home_g']))
        per_round[m['giornata']].append((m['away'], m['away_g']))
        for team, own, opp, gf, gs in [(m['home'], m['home_fp'], m['away_fp'], m['home_g'], m['away_g']),
                                       (m['away'], m['away_fp'], m['home_fp'], m['away_g'], m['home_g'])]:
            a = agg.setdefault(team, {'team': team, 'pg': 0, 'v': 0, 'n': 0, 'p': 0,
                                      'fp': 0.0, 'gf': 0, 'gs': 0, 'pt': 0, 'best': None, 'worst': None, 'mer': 0.0})
            a['pg'] += 1; a['fp'] += own or 0; a['gf'] += gf or 0; a['gs'] += gs or 0
            if gf > gs: a['v'] += 1; a['pt'] += 3
            elif gf == gs: a['n'] += 1; a['pt'] += 1
            else: a['p'] += 1
            if a['best'] is None or (own or 0) > a['best']: a['best'] = own or 0
            if a['worst'] is None or (own or 0) < a['worst']: a['worst'] = own or 0
            # merito "testa a testa": scarto fp sull'avversario diretto (saturazione ±3 fp = mezzo gol)
            a['mer'] += min(3.0, max(0.0, 1.5 + ((own or 0) - (opp or 0)) / 2.0))

    # classifica a fantapunti totali
    punti_totali = sorted(agg.values(), key=lambda x: -x['fp'])
    for a in punti_totali:
        a['media'] = round(a['fp'] / a['pg'], 2) if a['pg'] else 0

    # classifica culo: due fortune distinte.
    # 📅 Calendario = reali − meritati tutti-contro-tutti sui gol (avresti battuto il resto del campo?).
    # 🎯 Risultato  = reali − meritati testa a testa (hai vinto/perso di un soffio col tuo avversario?).
    expected = {t: 0.0 for t in agg}
    for g, lst in per_round.items():
        n = len(lst)
        if n < 2:
            continue
        for team, gl in lst:
            beat = sum(1 for t2, g2 in lst if t2 != team and (g2 or 0) < (gl or 0))
            tie = sum(1 for t2, g2 in lst if t2 != team and (g2 or 0) == (gl or 0))
            expected[team] += 3.0 * beat / (n - 1) + 1.0 * tie / (n - 1)
    culo = []
    for t, a in agg.items():
        cal = round(a['pt'] - expected[t], 1)
        ris = round(a['pt'] - a['mer'], 1)
        culo.append({'team': t, 'reali': a['pt'], 'cal': cal, 'ris': ris, 'tot': round(cal + ris, 1)})
    culo.sort(key=lambda x: -x['tot'])

    # curiosità
    records = None
    if played_matches:
        perf = []  # (team, giornata, fp, gf, gs, avversario)
        for m in played_matches:
            perf.append((m['home'], m['giornata'], m['home_fp'], m['home_g'], m['away_g'], m['away']))
            perf.append((m['away'], m['giornata'], m['away_fp'], m['away_g'], m['home_g'], m['home']))
        wins = [x for x in perf if x[3] > x[4]]
        losses = [x for x in perf if x[3] < x[4]]
        records = {
            'best': max(perf, key=lambda x: x[2]),
            'worst': min(perf, key=lambda x: x[2]),
            'lucky': min(wins, key=lambda x: x[2]) if wins else None,
            'unlucky': max(losses, key=lambda x: x[2]) if losses else None,
            'rout': max(played_matches, key=lambda m: abs((m['home_g'] or 0) - (m['away_g'] or 0))),
            'goals': max(played_matches, key=lambda m: (m['home_g'] or 0) + (m['away_g'] or 0)),
        }
        # esito per squadra in ordine di giornata (V/N/P) per le strisce
        seq = {}
        for team, g, fp, gf, gs, opp in sorted(perf, key=lambda x: x[1]):
            seq.setdefault(team, []).append('V' if gf > gs else ('N' if gf == gs else 'P'))
        def _streak(res, ok):
            best = cur = 0
            for r in res:
                cur = cur + 1 if r in ok else 0
                best = max(best, cur)
            return best
        unbeaten = {t: _streak(r, 'VN') for t, r in seq.items()}
        losing = {t: _streak(r, 'P') for t, r in seq.items()}
        best_unb = max(unbeaten.items(), key=lambda x: x[1]) if unbeaten else None
        worst_los = max(losing.items(), key=lambda x: x[1]) if losing else None
        # regolarità: deviazione standard dei fantapunti (min giocate 2)
        import statistics
        fps = {}
        for team, g, fp, gf, gs, opp in perf:
            fps.setdefault(team, []).append(fp or 0)
        devs = {t: statistics.pstdev(v) for t, v in fps.items() if len(v) >= 2}
        records['streak_unb'] = best_unb if best_unb and best_unb[1] >= 2 else None
        records['streak_los'] = worst_los if worst_los and worst_los[1] >= 2 else None
        records['regular'] = min(devs.items(), key=lambda x: x[1]) if devs else None
        records['volatile'] = max(devs.items(), key=lambda x: x[1]) if devs else None

    giornate = {}
    for m in matches:
        giornate.setdefault(m['giornata'], []).append(m)
    giornate = sorted(giornate.items())

    # andamento: posizione in classifica giornata per giornata (solo giornate giocate)
    played_g = sorted({m['giornata'] for m in played_matches})
    running = {t: {'pt': 0, 'dr': 0, 'fp': 0.0} for t in agg}
    and_labels, andamento = [], {t: [] for t in agg}
    for g in played_g:
        for m in played_matches:
            if m['giornata'] != g:
                continue
            for team, own, gf, gs in [(m['home'], m['home_fp'], m['home_g'], m['away_g']),
                                      (m['away'], m['away_fp'], m['away_g'], m['home_g'])]:
                r = running[team]
                r['fp'] += own or 0; r['dr'] += (gf or 0) - (gs or 0)
                if gf > gs: r['pt'] += 3
                elif gf == gs: r['pt'] += 1
        order = sorted(running.keys(), key=lambda t: (-running[t]['pt'], -running[t]['dr'], -running[t]['fp']))
        and_labels.append(f'G{g}')
        for pos, t in enumerate(order, start=1):
            andamento[t].append(pos)
    andamento_ds = [{'label': t, 'data': andamento[t]} for t in sorted(andamento)]

    # dati per testa a testa (solo partite giocate)
    t2t = [{'g': m['giornata'], 'home': m['home'], 'away': m['away'],
            'hfp': m['home_fp'], 'afp': m['away_fp'], 'hg': m['home_g'], 'ag': m['away_g']}
           for m in played_matches]
    all_teams = sorted({m['home'] for m in matches} | {m['away'] for m in matches})

    return render_template('campionato.html',
        standings=standings, punti_totali=punti_totali, culo=culo, records=records,
        giornate=giornate, short=short, last_import=get_setting('champ_import_ts'),
        has_data=bool(standings or matches), is_admin=session.get('is_admin'),
        and_labels=and_labels, andamento_ds=andamento_ds, t2t=t2t, all_teams=all_teams)


# ── Admin ─────────────────────────────────────────────────────────────────────

@app.route('/admin')
@admin_required
def admin_dashboard():
    stats = {
        'users': query_db("SELECT COUNT(*) as c FROM users WHERE is_admin=0", one=True)['c'],
        'players': query_db("SELECT COUNT(*) as c FROM players", one=True)['c'],
        'nominations': query_db("SELECT COUNT(*) as c FROM nominations", one=True)['c'],
        'active': query_db("SELECT COUNT(*) as c FROM auction_sessions WHERE status='bidding'", one=True)['c'],
        'acquisitions': query_db("SELECT COUNT(*) as c FROM acquisitions", one=True)['c'],
    }
    users = query_db("""
        SELECT u.id, u.username, u.team_name, u.budget,
               COUNT(DISTINCT n.id) as nominations,
               COUNT(DISTINCT a.id) as players_won
        FROM users u
        LEFT JOIN nominations n ON n.user_id=u.id
        LEFT JOIN acquisitions a ON a.user_id=u.id
        WHERE u.is_admin=0
        GROUP BY u.id ORDER BY u.team_name
    """)
    sessions = query_db("SELECT * FROM auction_sessions ORDER BY created_at DESC LIMIT 5")
    return render_template('admin/dashboard.html', stats=stats, users=users, sessions=sessions)


@app.route('/admin/users')
@admin_required
def admin_users():
    users = query_db("""
        SELECT u.id, u.username, u.team_name, u.short_name, u.budget, u.is_admin, u.created_at,
               COUNT(DISTINCT n.id) as nominations,
               COUNT(DISTINCT a.id) as players_won
        FROM users u
        LEFT JOIN nominations n ON n.user_id=u.id
        LEFT JOIN acquisitions a ON a.user_id=u.id
        GROUP BY u.id ORDER BY u.is_admin DESC, u.team_name
    """)
    initial_budget = int(get_setting('initial_budget', '500'))
    return render_template('admin/users.html', users=users, initial_budget=initial_budget)

@app.route('/admin/users/create', methods=['POST'])
@admin_required
def create_user():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    team_name = request.form.get('team_name', '').strip()
    short_name = request.form.get('short_name', '').strip()[:4].upper() or team_name[:4].upper()
    if not all([username, password, team_name]):
        flash('Tutti i campi sono obbligatori.', 'danger')
        return redirect(url_for('admin_users'))
    try:
        budget = int(get_setting('initial_budget', '500'))
        execute_db("INSERT INTO users (username,password,team_name,short_name,budget) VALUES (?,?,?,?,?)",
                   [username, generate_password_hash(password), team_name, short_name, budget])
        flash(f'Utente "{username}" ({team_name}) creato con budget {budget} crediti.', 'success')
    except Exception as e:
        flash('Username già esistente.' if 'UNIQUE' in str(e) else str(e), 'danger')
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:uid>/reset-password', methods=['POST'])
@admin_required
def reset_password(uid):
    pw = request.form.get('new_password', '')
    if not pw:
        flash('Inserisci una nuova password.', 'danger')
        return redirect(url_for('admin_users'))
    execute_db("UPDATE users SET password=? WHERE id=?", [generate_password_hash(pw), uid])
    flash('Password aggiornata.', 'success')
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:uid>/budget', methods=['POST'])
@admin_required
def edit_budget(uid):
    budget = request.form.get('budget', '0')
    if not budget.isdigit():
        flash('Importo non valido.', 'danger')
        return redirect(url_for('admin_users'))
    execute_db("UPDATE users SET budget=? WHERE id=?", [int(budget), uid])
    flash('Budget aggiornato.', 'success')
    return redirect(url_for('admin_users'))

@app.route('/admin/users/<int:uid>/team-name', methods=['POST'])
@admin_required
def edit_team_name(uid):
    name = request.form.get('team_name', '').strip()
    short = request.form.get('short_name', '').strip()[:4].upper()
    if not name:
        flash('Il nome squadra non può essere vuoto.', 'danger')
        return redirect(url_for('admin_users'))
    if not short:
        short = name[:4].upper()
    execute_db("UPDATE users SET team_name=?, short_name=? WHERE id=?", [name, short, uid])
    if uid == session.get('user_id'):
        session['team_name'] = name
    flash('Nome squadra aggiornato.', 'success')
    return redirect(url_for('admin_users'))


@app.route('/admin/users/<int:uid>/delete', methods=['POST'])
@admin_required
def delete_user(uid):
    execute_db("DELETE FROM nominations WHERE user_id=?", [uid])
    execute_db("DELETE FROM bids WHERE user_id=?", [uid])
    execute_db("DELETE FROM users WHERE id=? AND is_admin=0", [uid])
    flash('Utente eliminato.', 'success')
    return redirect(url_for('admin_users'))


# ── Acquisti: annulla un'assegnazione (rimborso + giocatore libero) ──────────

@app.route('/admin/acquisti')
@admin_required
def admin_acquisti():
    rows = query_db("""
        SELECT a.id, a.price, a.session_name, a.acquired_at,
               u.id as uid, u.team_name,
               p.role, p.name, p.team
        FROM acquisitions a
        JOIN users u ON u.id=a.user_id
        JOIN players p ON p.id=a.player_id
        ORDER BY u.team_name,
                 CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 a.acquired_at
    """)
    by_user = {}
    for r in rows:
        by_user.setdefault((r['uid'], r['team_name']), []).append(r)
    managers = [{'uid': k[0], 'team_name': k[1], 'players': v,
                 'spent': sum(x['price'] for x in v)} for k, v in by_user.items()]
    return render_template('admin/acquisti.html', managers=managers, total=len(rows))


@app.route('/admin/acquisti/<int:acq_id>/cancel', methods=['POST'])
@admin_required
def cancel_acquisition(acq_id):
    acq = query_db("""SELECT a.*, p.name as pname, u.team_name FROM acquisitions a
                      JOIN players p ON p.id=a.player_id JOIN users u ON u.id=a.user_id
                      WHERE a.id=?""", [acq_id], one=True)
    if not acq:
        flash('Acquisto non trovato.', 'danger')
        return redirect(request.referrer or url_for('admin_acquisti'))
    db = get_db()
    # rimborso al manager
    db.execute("UPDATE users SET budget=budget+? WHERE id=?", [acq['price'], acq['user_id']])
    # elimina l'acquisto
    db.execute("DELETE FROM acquisitions WHERE id=?", [acq_id])
    # libera il giocatore: l'eventuale item venduto torna 'unsold' (disponibile)
    db.execute("""UPDATE auction_items SET status='unsold', winner_id=NULL, final_price=NULL
                  WHERE player_id=? AND status='sold'""", [acq['player_id']])
    db.commit()
    db.close()
    flash(f'Acquisto annullato: {acq["pname"]} torna libero e {acq["price"]} crediti '
          f'restituiti a {acq["team_name"]}.', 'success')
    return redirect(request.referrer or url_for('admin_acquisti'))


@app.route('/admin/players')
@admin_required
def admin_players():
    players = query_db("SELECT * FROM players ORDER BY role, base_value DESC, name")
    revealed = get_setting('nominations_revealed', '0') == '1'
    try:
        roster_diff = json.loads(get_setting('roster_diff', '') or '[]')
    except ValueError:
        roster_diff = []
    return render_template('admin/players.html', players=players, revealed=revealed, roster_diff=roster_diff)

@app.route('/admin/players/load', methods=['POST'])
@admin_required
def load_players():
    import pandas as pd, io
    if query_db("""SELECT 1 FROM auction_sessions WHERE kind='repair'
                    AND status IN ('bidding','resolving')""", one=True):
        flash('Aste di riparazione in corso: il listone non si può ricaricare fino alla fine '
              '(le quotazioni servono per calcolare i tagli).', 'danger')
        return redirect(url_for('admin_players'))
    f = request.files.get('file')
    # sorgente: file caricato dall'utente, altrimenti fallback al file in Documenti (se presente)
    if f and f.filename:
        data = f.read()
    else:
        bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'Documenti', '0-Quotazioni_Fantacalcio_Stagione_2025_26.xlsx')
        if not os.path.exists(bundled):
            flash('Seleziona un file Excel della quotazione da caricare.', 'warning')
            return redirect(url_for('admin_players'))
        with open(bundled, 'rb') as fh:
            data = fh.read()

    # rileva la riga di intestazione (il file Gazzetta a volte ha un titolo in cima)
    df = None
    for hdr in (0, 1, 2):
        try:
            tmp = pd.read_excel(io.BytesIO(data), header=hdr)
            # il listone di leghe.fantacalcio.it usa intestazioni diverse: #, R., Sq., QUOT.
            alias = {'#': 'Id', 'R.': 'R', 'Sq.': 'Squadra', 'QUOT.': 'Qt.A'}
            cols = [alias.get(str(c).strip(), str(c).strip()) for c in tmp.columns]
            if 'Nome' in cols and 'R' in cols and 'Squadra' in cols:
                tmp.columns = cols
                df = tmp
                break
        except Exception:
            continue
    if df is None:
        flash('Formato non riconosciuto: servono le colonne Id, R, Nome, Squadra, Qt.A.', 'danger')
        return redirect(url_for('admin_players'))

    try:
        # colonna del valore: preferisci Qt.A (attuale), poi Qt.I (iniziale), poi qualsiasi "Qt*", infine FVM
        norm = {str(c).strip().lower(): c for c in df.columns}
        qcol = None
        for cand in ('qt.a', 'qt.i', 'qta', 'qti', 'quotazione'):
            if cand in norm:
                qcol = norm[cand]
                break
        if qcol is None:
            qcol = next((c for c in df.columns if str(c).strip().lower().startswith('qt')), None)
        if qcol is None:
            qcol = next((c for c in df.columns if str(c).strip().lower() in ('fvm', 'fvm m')), None)
        has_id = 'Id' in df.columns
        df = df.dropna(subset=['Nome'])
        # mode: 'replace' = cancella tutto (nomination incluse); 'merge' = aggiorna mantenendo le nomination
        mode = request.form.get('mode', 'merge')
        if request.form.get('replace') == '1':  # retrocompatibilità
            mode = 'replace'
        db = get_db()
        if mode == 'replace':
            db.execute("DELETE FROM nominations")
            db.execute("DELETE FROM players")

        count = 0
        new_ids = set()
        next_id = (db.execute("SELECT COALESCE(MAX(id),0) FROM players").fetchone()[0] or 0) + 1
        for _, row in df.iterrows():
            role = str(row['R']).strip().upper()
            if role not in ('P', 'D', 'C', 'A'):
                continue
            pid = int(row['Id']) if has_id and pd.notna(row.get('Id')) else next_id
            next_id = max(next_id, pid + 1)
            try:
                base = int(row[qcol]) if qcol and pd.notna(row.get(qcol)) else 1
            except (ValueError, TypeError):
                base = 1
            fl = row.get('Fuori lista') if 'Fuori lista' in df.columns else None
            out = 1 if pd.notna(fl) and str(fl).strip() else 0
            db.execute("INSERT OR REPLACE INTO players (id,role,name,team,base_value,out_of_list) VALUES (?,?,?,?,?,?)",
                       [pid, role, str(row['Nome']).strip(), str(row['Squadra']).strip(), max(base, 1), out])
            new_ids.add(pid)
            count += 1

        removed = 0
        kept_departed = 0
        if mode == 'merge':
            # giocatori referenziati da nomination/acquisti/aste: da mantenere sempre
            referenced = set()
            for t, col in [('nominations', 'player_id'), ('acquisitions', 'player_id'), ('auction_items', 'player_id')]:
                for r in db.execute(f"SELECT DISTINCT {col} pid FROM {t}").fetchall():
                    if r['pid'] is not None:
                        referenced.add(r['pid'])
            # rimuovi i giocatori spariti dalla nuova lista che nessuno ha nominato/acquistato
            for r in db.execute("SELECT id FROM players").fetchall():
                if r['id'] not in new_ids:
                    if r['id'] in referenced:
                        kept_departed += 1
                    else:
                        db.execute("DELETE FROM players WHERE id=?", [r['id']])
                        removed += 1

        db.commit()
        db.close()
        if mode == 'replace':
            flash(f'{count} giocatori caricati. Lista e nomination precedenti azzerate.', 'success')
        else:
            msg = f'Lista aggiornata: {count} giocatori nel file. {removed} non più in lista rimossi.'
            if kept_departed:
                msg += f' {kept_departed} giocatori non più in lista sono stati mantenuti perché già nominati.'
            msg += ' Le nomination sono state conservate.'
            flash(msg, 'success')
        if 'FantaSquadra' in df.columns and has_id:
            _check_rosters_against_file(df)
    except Exception as e:
        flash(f'Errore durante la lettura del file: {e}', 'danger')
    return redirect(url_for('admin_players'))


def _check_rosters_against_file(df):
    """Il listone di leghe.fantacalcio.it dice anche a chi appartiene ogni giocatore (FantaSquadra):
    lo confronta con le rose dell'app e segnala le differenze (gli svincolati nominabili dipendono dalle rose).
    Le differenze restano salvate, così l'admin può allinearle con un clic dalla pagina Giocatori."""
    import pandas as pd
    users = {_norm_name(u['team_name']): u for u in query_db("SELECT id, team_name FROM users WHERE is_admin=0")}
    in_file, unknown = {}, set()
    for _, row in df.iterrows():
        t = row.get('FantaSquadra')
        if pd.notna(row.get('Id')) and pd.notna(t) and str(t).strip():
            u = users.get(_norm_name(t))
            if u is None:
                unknown.add(str(t).strip())
                continue
            try:
                cost = int(float(row.get('Costo')))
            except (ValueError, TypeError):
                cost = 0
            in_file[int(row['Id'])] = {'uid': u['id'], 'team': u['team_name'], 'cost': cost}
    in_app = {r['player_id']: r for r in query_db(
        """SELECT a.player_id, a.user_id, a.price, u.team_name FROM acquisitions a
           JOIN users u ON u.id=a.user_id""")}
    names = {r['id']: r['name'] for r in query_db("SELECT id, name FROM players")}
    diff = []
    for pid in set(in_file) | set(in_app):
        f, a = in_file.get(pid), in_app.get(pid)
        if (f and f['uid']) != (a and a['user_id']):
            diff.append({'pid': pid, 'name': names.get(pid, str(pid)),
                         'file_uid': f['uid'] if f else None, 'file_team': f['team'] if f else None,
                         'file_cost': f['cost'] if f else 0,
                         'app_team': a['team_name'] if a else None, 'app_price': a['price'] if a else 0})
    diff.sort(key=lambda d: d['name'])
    set_setting('roster_diff', json.dumps(diff) if diff else '')
    if unknown:
        flash('Squadre del file senza un manager con lo stesso nome: ' + ', '.join(sorted(unknown)) + '.', 'warning')
    if diff:
        txt = [f"{d['name']}: file {d['file_team'] or 'svincolato'}, app {d['app_team'] or 'svincolato'}" for d in diff]
        flash(f'Rose diverse da quelle del file per {len(diff)} giocatori: ' + '; '.join(txt[:12])
              + ('…' if len(txt) > 12 else '') + '. Puoi allinearle con il pulsante qui sotto.', 'warning')
    elif not unknown:
        flash(f'Rose controllate: tutti i {len(in_file)} giocatori in rosa coincidono con il file.', 'success')


@app.route('/admin/rose/allinea', methods=['POST'])
@admin_required
def align_rosters():
    """Porta le rose dell'app come nel listone: toglie i giocatori che nel file non sono di quella squadra
    e aggiunge quelli che lo sono (al costo del file). I budget non vengono toccati."""
    if query_db("SELECT 1 FROM auction_sessions WHERE status IN ('bidding','resolving')", one=True):
        flash('Ci sono aste in corso: le rose non si possono modificare adesso.', 'danger')
        return redirect(url_for('admin_players'))
    try:
        diff = json.loads(get_setting('roster_diff', '') or '[]')
    except ValueError:
        diff = []
    if not diff:
        flash('Nessuna differenza da allineare.', 'info')
        return redirect(url_for('admin_players'))
    db = get_db()
    delta = {}   # squadra -> [crediti tolti, crediti aggiunti]
    for d in diff:
        db.execute("DELETE FROM acquisitions WHERE player_id=?", [d['pid']])
        if d['app_team']:
            delta.setdefault(d['app_team'], [0, 0])[0] += d['app_price']
        if d['file_uid']:
            db.execute("INSERT INTO acquisitions (user_id, player_id, price, session_name) VALUES (?,?,?,?)",
                       [d['file_uid'], d['pid'], d['file_cost'], 'Allineamento listone'])
            delta.setdefault(d['file_team'], [0, 0])[1] += d['file_cost']
    db.execute("INSERT OR REPLACE INTO settings VALUES ('roster_diff','')")
    db.commit()
    db.close()
    msg = f'Rose allineate al file: {len(diff)} giocatori sistemati. I budget non sono stati modificati.'
    check = [f"{t} (tolti {a} cr., aggiunti {b} cr.)" for t, (a, b) in sorted(delta.items()) if a != b]
    if check:
        msg += ' Controlla il budget di: ' + ', '.join(check) + '.'
    flash(msg, 'success')
    return redirect(url_for('admin_players'))


@app.route('/admin/players/clear', methods=['POST'])
@admin_required
def clear_players():
    execute_db("DELETE FROM nominations")
    execute_db("DELETE FROM players")
    flash('Giocatori e nomination cancellati.', 'success')
    return redirect(url_for('admin_players'))


@app.route('/admin/nominations')
@admin_required
def admin_nominations():
    nom_open = get_setting('nomination_open', '0') == '1'
    # Le nomination sono SEGRETE (anche per l'admin, che è un partecipante) finché non pubblica il tabellone
    revealed = get_setting('nominations_revealed', '0') == '1'
    nominated = query_db("""
        SELECT p.id, p.role, p.name, p.team, p.base_value,
               COUNT(n.id) as nom_count,
               GROUP_CONCAT(u.team_name, ', ') as nominators
        FROM players p JOIN nominations n ON n.player_id=p.id
        JOIN users u ON u.id=n.user_id
        GROUP BY p.id ORDER BY nom_count DESC, p.role, p.name
    """) if revealed else []
    users = query_db("""
        SELECT u.id, u.username, u.team_name,
               COUNT(n.id) as total,
               SUM(CASE WHEN p.role='P' THEN 1 ELSE 0 END) as nP,
               SUM(CASE WHEN p.role='D' THEN 1 ELSE 0 END) as nD,
               SUM(CASE WHEN p.role='C' THEN 1 ELSE 0 END) as nC,
               SUM(CASE WHEN p.role='A' THEN 1 ELSE 0 END) as nA
        FROM users u
        LEFT JOIN nominations n ON n.user_id=u.id
        LEFT JOIN players p ON p.id=n.player_id
        WHERE u.is_admin=0 GROUP BY u.id ORDER BY u.team_name
    """)
    settings = {k: int(get_setting(k, v)) for k, v in
                [('max_nom_P','5'),('max_nom_D','15'),('max_nom_C','15'),('max_nom_A','12')]}
    return render_template('admin/nominations.html',
        repair_max=_repair_params()['max_nom'] if _repair_mode() else None,
        nominated=nominated, users=users, settings=settings, nom_open=nom_open, revealed=revealed)

@app.route('/admin/nominations/toggle', methods=['POST'])
@admin_required
def toggle_nominations():
    cur = get_setting('nomination_open', '0')
    new = '0' if cur == '1' else '1'
    set_setting('nomination_open', new)
    if new == '1':
        # riaprendo le nomination, il tabellone torna non pubblicato
        set_setting('nominations_revealed', '0')
    flash(f'Nomination {"aperte" if new=="1" else "chiuse"}.', 'success')
    return redirect(url_for('admin_nominations'))


@app.route('/admin/nominations/reveal', methods=['POST'])
@admin_required
def reveal_nominations():
    cur = get_setting('nominations_revealed', '0')
    new = '0' if cur == '1' else '1'
    set_setting('nominations_revealed', new)
    if new == '1':
        flash('Tabellone nomination PUBBLICATO: ora i manager vedono chi ha nominato chi.', 'success')
    else:
        flash('Tabellone nomination nascosto ai manager.', 'success')
    return redirect(url_for('admin_nominations'))

@app.route('/admin/nominations/clear-user', methods=['POST'])
@admin_required
def clear_user_nominations():
    uid = int(request.form.get('user_id', 0))
    execute_db("DELETE FROM nominations WHERE user_id=?", [uid])
    flash('Nomination utente cancellate.', 'success')
    return redirect(url_for('admin_nominations'))


@app.route('/admin/auctions')
@admin_required
def admin_auctions():
    sessions = query_db("""
        SELECT s.*, u.team_name as creator,
               COUNT(ai.id) as total,
               SUM(CASE WHEN ai.status='sold' THEN 1 ELSE 0 END) as sold,
               SUM(CASE WHEN ai.status='unsold' THEN 1 ELSE 0 END) as unsold,
               SUM(CASE WHEN ai.status='pending' THEN 1 ELSE 0 END) as pending
        FROM auction_sessions s
        LEFT JOIN users u ON u.id=s.created_by
        LEFT JOIN auction_items ai ON ai.session_id=s.id
        GROUP BY s.id ORDER BY s.created_at DESC
    """)
    return render_template('admin/auctions.html', sessions=sessions)

@app.route('/admin/auctions/create', methods=['GET', 'POST'])
@admin_required
def create_auction():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        pids = request.form.getlist('player_ids')
        if not name or not pids:
            flash('Nome e almeno un giocatore sono obbligatori.', 'danger')
            return redirect(url_for('create_auction'))
        open_now = request.form.get('open_now') == '1'
        db = get_db()
        if open_now:
            sid = db.execute(
                "INSERT INTO auction_sessions (name,created_by,status,opened_at) VALUES (?,?,'bidding',CURRENT_TIMESTAMP)",
                [name, session['user_id']]).lastrowid
        else:
            sid = db.execute("INSERT INTO auction_sessions (name,created_by) VALUES (?,?)",
                             [name, session['user_id']]).lastrowid
        for pid in pids:
            db.execute("INSERT INTO auction_items (session_id,player_id) VALUES (?,?)", [sid, int(pid)])
        db.commit()
        db.close()
        # creando il tabellone delle aste, il tabellone nomination diventa pubblico
        set_setting('nominations_revealed', '1')
        if open_now:
            flash(f'Asta "{name}" creata e APERTA con {len(pids)} giocatori. I manager possono già fare offerte.', 'success')
        else:
            flash(f'Asta "{name}" creata con {len(pids)} giocatori. Clicca "Apri Offerte" per renderla visibile ai manager.', 'success')
        return redirect(url_for('manage_auction', session_id=sid))

    in_session = {r['player_id'] for r in query_db("""
        SELECT DISTINCT ai.player_id FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id WHERE s.status IN ('pending','bidding')
    """)}
    acquired = {r['player_id'] for r in query_db("SELECT player_id FROM acquisitions")}
    excluded = in_session | acquired

    nominated = query_db("""
        SELECT p.id, p.role, p.name, p.team, p.base_value, COUNT(n.id) as nom_count
        FROM players p JOIN nominations n ON n.player_id=p.id
        GROUP BY p.id
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 nom_count DESC, p.base_value DESC, p.name
    """)

    return render_template('admin/auction_create.html', nominated=nominated, excluded=excluded)


@app.route('/admin/auctions/<int:session_id>')
@admin_required
def manage_auction(session_id):
    s = query_db("SELECT * FROM auction_sessions WHERE id=?", [session_id], one=True)
    if not s:
        abort(404)
    items = query_db("""
        SELECT ai.id, ai.status, ai.final_price, ai.winner_id, ai.caller_id,
               p.id as pid, p.role, p.name, p.team, p.base_value,
               uw.team_name as winner_name, uc.team_name as caller_name,
               COUNT(b.id) as bid_count,
               (SELECT COUNT(*) FROM nominations n WHERE n.player_id=p.id) as nom_count,
               (SELECT acq.id FROM acquisitions acq WHERE acq.player_id=p.id AND acq.user_id=ai.winner_id) as acq_id
        FROM auction_items ai JOIN players p ON p.id=ai.player_id
        LEFT JOIN users uw ON uw.id=ai.winner_id
        LEFT JOIN users uc ON uc.id=ai.caller_id
        LEFT JOIN bids b ON b.auction_item_id=ai.id
        WHERE ai.session_id=? GROUP BY ai.id
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 nom_count DESC, p.base_value DESC, p.name
    """, [session_id])

    items_with_bids = []
    for item in items:
        bids = query_db("""
            SELECT b.amount, b.submitted_at, u.team_name
            FROM bids b JOIN users u ON u.id=b.user_id
            WHERE b.auction_item_id=? ORDER BY b.amount DESC, b.submitted_at ASC
        """, [item['id']])
        items_with_bids.append({'item': item, 'bids': bids})

    # ── Prontezza alla chiusura ──
    # Possono puntare su un giocatore SOLO i manager che lo hanno nominato (item normali);
    # per i giocatori liberi (caller_id) sono coinvolti il chiamante e chi ha mostrato interesse.
    pending_items = [it for it in items if it['status'] == 'pending']
    total_pending = len(pending_items)
    item_ids = [it['id'] for it in pending_items]
    pids = [it['pid'] for it in pending_items]

    bidders, renouncers = {}, {}
    if item_ids:
        qm = ','.join('?' * len(item_ids))
        for r in query_db(f"SELECT auction_item_id aid, user_id uid FROM bids WHERE auction_item_id IN ({qm})", item_ids):
            bidders.setdefault(r['aid'], set()).add(r['uid'])
        for r in query_db(f"SELECT item_id aid, user_id uid FROM item_renounces WHERE item_id IN ({qm})", item_ids):
            renouncers.setdefault(r['aid'], set()).add(r['uid'])
    noms = {}
    if pids:
        qm = ','.join('?' * len(pids))
        for r in query_db(f"SELECT player_id pid, user_id uid FROM nominations WHERE player_id IN ({qm})", pids):
            noms.setdefault(r['pid'], set()).add(r['uid'])

    def eligible_for(uid, it):
        if it['caller_id']:
            return (uid == it['caller_id'] or uid in bidders.get(it['id'], set())
                    or uid in renouncers.get(it['id'], set()))
        return uid in noms.get(it['pid'], set())

    # Prontezza: ogni item normale è pronto se tutti i suoi nominatori hanno agito.
    waiting_ids = set()
    all_ready = True
    for it in pending_items:
        if it['caller_id']:
            continue  # i liberi non bloccano la chiusura (interesse dichiarato dall'offerta)
        elig = noms.get(it['pid'], set())
        acted = bidders.get(it['id'], set()) | renouncers.get(it['id'], set())
        not_acted = elig - acted
        if not_acted:
            all_ready = False
            waiting_ids |= not_acted
    all_acted = total_pending > 0 and all_ready

    urows = query_db("SELECT id, team_name, budget FROM users WHERE is_admin=0 ORDER BY team_name")
    users = []
    for u in urows:
        elig_cnt = acted_cnt = nb = nr = 0
        for it in pending_items:
            if not eligible_for(u['id'], it):
                continue
            elig_cnt += 1
            did_bid = u['id'] in bidders.get(it['id'], set())
            did_ren = u['id'] in renouncers.get(it['id'], set())
            nb += 1 if did_bid else 0
            nr += 1 if did_ren else 0
            if did_bid or did_ren:
                acted_cnt += 1
        if elig_cnt == 0:
            continue  # questo manager non può puntare su nessun giocatore in asta
        users.append({'id': u['id'], 'team_name': u['team_name'], 'budget': u['budget'],
                      'eligible': elig_cnt, 'acted': acted_cnt, 'n_bids': nb, 'n_renounces': nr,
                      'complete': acted_cnt >= elig_cnt})
    waiting = [u['team_name'] for u in urows if u['id'] in waiting_ids]

    return render_template('admin/auction_manage.html',
        s=s, items_with_bids=items_with_bids, users=users,
        total_pending=total_pending, all_acted=all_acted, waiting=waiting)


@app.route('/admin/auctions/<int:session_id>/status')
@admin_required
def auction_status(session_id):
    """Firma dello stato della sessione: cambia quando un manager offre/rinuncia o cambia stato."""
    s = query_db("SELECT status FROM auction_sessions WHERE id=?", [session_id], one=True)
    if not s:
        return jsonify({'signature': 'none'})
    b = query_db("""SELECT COUNT(*) n, COALESCE(MAX(submitted_at),'') last
                    FROM bids b JOIN auction_items ai ON ai.id=b.auction_item_id
                    WHERE ai.session_id=?""", [session_id], one=True)
    r = query_db("""SELECT COUNT(*) n FROM item_renounces ir
                    JOIN auction_items ai ON ai.id=ir.item_id WHERE ai.session_id=?""", [session_id], one=True)
    return jsonify({'signature': f"{s['status']}:{b['n']}:{r['n']}:{b['last']}"})


@app.route('/admin/auctions/<int:session_id>/open', methods=['POST'])
@admin_required
def open_auction(session_id):
    execute_db("UPDATE auction_sessions SET status='bidding', opened_at=CURRENT_TIMESTAMP WHERE id=?",
               [session_id])
    flash('Fase di offerte aperta! I manager possono inserire le loro offerte.', 'success')
    return redirect(url_for('manage_auction', session_id=session_id))

@app.route('/admin/auctions/<int:session_id>/reopen', methods=['POST'])
@admin_required
def reopen_auction(session_id):
    s = query_db("SELECT status FROM auction_sessions WHERE id=?", [session_id], one=True)
    if s and s['status'] == 'pending':
        execute_db("UPDATE auction_sessions SET status='bidding', opened_at=CURRENT_TIMESTAMP WHERE id=?",
                   [session_id])
        flash('Asta riaperta.', 'success')
    return redirect(url_for('manage_auction', session_id=session_id))

@app.route('/admin/auctions/<int:session_id>/close', methods=['POST'])
@admin_required
def close_auction(session_id):
    s = query_db("SELECT kind FROM auction_sessions WHERE id=?", [session_id], one=True)
    if s and s['kind'] == 'repair':
        flash('Le aste di riparazione si chiudono da sole alla loro scadenza.', 'warning')
        return redirect(url_for('repair_hub'))
    db = get_db()
    items = db.execute("""
        SELECT ai.*, p.base_value FROM auction_items ai JOIN players p ON p.id=ai.player_id
        WHERE ai.session_id=? AND ai.status='pending'
    """, [session_id]).fetchall()
    sess_name = db.execute("SELECT name FROM auction_sessions WHERE id=?", [session_id]).fetchone()['name']

    def _sell(item, user_id, price):
        db.execute("UPDATE auction_items SET status='sold', winner_id=?, final_price=? WHERE id=?",
                   [user_id, price, item['id']])
        db.execute("UPDATE users SET budget=budget-? WHERE id=?", [price, user_id])
        db.execute("INSERT INTO acquisitions (user_id,player_id,price,session_name) VALUES (?,?,?,?)",
                   [user_id, item['player_id'], price, sess_name])

    sold, ties = 0, 0
    for item in items:
        bids = db.execute("""
            SELECT b.user_id, b.amount FROM bids b
            WHERE b.auction_item_id=? ORDER BY b.amount DESC, b.submitted_at ASC
        """, [item['id']]).fetchall()

        if not bids:
            # nessuna offerta (tutti hanno rinunciato): il giocatore resta libero
            db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [item['id']])
            continue

        base = item['base_value']
        top_amount = bids[0]['amount']
        top_bidders = [b for b in bids if b['amount'] == top_amount]
        caller_id = item['caller_id']
        caller_in_top = caller_id and any(b['user_id'] == caller_id for b in top_bidders)

        if caller_id:
            # Giocatori liberi: in caso di parità vince chi ha chiamato; uno solo paga la sua offerta
            if len(top_bidders) == 1 or caller_in_top:
                w = next((b for b in top_bidders if b['user_id'] == caller_id), top_bidders[0])
                _sell(item, w['user_id'], w['amount'])
                sold += 1
            else:
                db.execute("UPDATE auction_items SET status='tie', final_price=? WHERE id=?",
                           [top_amount, item['id']])
                ties += 1
        else:
            if len(bids) == 1:
                # unico offerente (tutti gli altri hanno rinunciato): si aggiudica a prezzo +1
                _sell(item, bids[0]['user_id'], base + 1)
                sold += 1
            elif len(top_bidders) == 1:
                _sell(item, top_bidders[0]['user_id'], top_amount)
                sold += 1
            else:
                # pareggio: monetina o rilancio. final_price = importo pareggio.
                db.execute("UPDATE auction_items SET status='tie', final_price=? WHERE id=?",
                           [top_amount, item['id']])
                ties += 1

    new_status = 'resolving' if ties else 'revealed'
    db.execute("UPDATE auction_sessions SET status=?, closed_at=CURRENT_TIMESTAMP WHERE id=?",
               [new_status, session_id])
    db.commit()
    db.close()
    if ties:
        flash(f'Offerte chiuse: {sold} aggiudicati, {ties} pareggi da risolvere (monetina o rilancio).', 'warning')
        return redirect(url_for('manage_auction', session_id=session_id))
    flash(f'Asta chiusa! {sold} giocatori aggiudicati. Budget aggiornati.', 'success')
    # mostra subito l'animazione di rivelazione vincitori
    return redirect(url_for('manage_auction', session_id=session_id, reveal=1))


def _maybe_finalize_session(db, session_id):
    """Se non ci sono più pareggi aperti, la sessione passa a 'revealed'."""
    remaining = db.execute(
        "SELECT COUNT(*) c FROM auction_items WHERE session_id=? AND status='tie'",
        [session_id]).fetchone()['c']
    if remaining == 0:
        db.execute("UPDATE auction_sessions SET status='revealed' WHERE id=?", [session_id])
    return remaining


@app.route('/admin/auctions/item/<int:item_id>/coinflip', methods=['POST'])
@admin_required
def coinflip_item(item_id):
    db = get_db()
    item = db.execute("""
        SELECT ai.*, s.name as sess_name, s.kind, s.market_id, p.name as player_name
        FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
        JOIN players p ON p.id=ai.player_id WHERE ai.id=? AND ai.status='tie'
    """, [item_id]).fetchone()
    if not item:
        db.close()
        return jsonify({'error': 'Pareggio non trovato o già risolto'}), 404

    tie_amount = item['final_price']
    bidders = db.execute("""
        SELECT b.user_id, u.team_name FROM bids b JOIN users u ON u.id=b.user_id
        WHERE b.auction_item_id=? AND b.amount=? ORDER BY u.team_name
    """, [item_id, tie_amount]).fetchall()

    import random
    if item['kind'] == 'repair':
        # chi nel frattempo ha finito gli acquisti o i giocatori da tagliare non partecipa
        role = db.execute("SELECT role FROM players WHERE id=?", [item['player_id']]).fetchone()['role']
        mx = _repair_params()['max_buy']
        bidders = [b for b in bidders if _repair_can_win(db, b['user_id'], role, item['market_id'], mx)] or bidders
    winner = random.choice(bidders)
    final_price = tie_amount + 1

    if item['kind'] == 'repair':
        _repair_assign(db, item, winner['user_id'], final_price)
        _repair_finalize_session(db, item['session_id'])
    else:
        db.execute("UPDATE auction_items SET status='sold', winner_id=?, final_price=? WHERE id=?",
                   [winner['user_id'], final_price, item_id])
        db.execute("UPDATE users SET budget=budget-? WHERE id=?", [final_price, winner['user_id']])
        db.execute("INSERT INTO acquisitions (user_id,player_id,price,session_name) VALUES (?,?,?,?)",
                   [winner['user_id'], item['player_id'], final_price, item['sess_name']])
        _maybe_finalize_session(db, item['session_id'])
    db.commit()
    db.close()
    return jsonify({
        'player': item['player_name'],
        'participants': [b['team_name'] for b in bidders],
        'winner': winner['team_name'],
        'amount': final_price,
        'tie_amount': tie_amount,
    })


@app.route('/admin/auctions/item/<int:item_id>/continue', methods=['POST'])
@admin_required
def continue_item(item_id):
    db = get_db()
    item = db.execute("SELECT * FROM auction_items WHERE id=? AND status='tie'", [item_id]).fetchone()
    if not item:
        db.close()
        flash('Pareggio non trovato o già risolto.', 'danger')
        return redirect(url_for('admin_auctions'))
    tie_amount = item['final_price']
    new_min = tie_amount + 1
    # riapri il giocatore: i partecipanti dovranno rilanciare di almeno +1
    db.execute("UPDATE auction_items SET status='pending', min_bid=?, final_price=NULL, winner_id=NULL WHERE id=?",
               [new_min, item_id])
    if item['deadline']:
        # asta di riparazione: nuova scadenza a un intervallo da adesso
        from datetime import timedelta
        new_dl = now_local() + timedelta(minutes=_repair_params()['interval'])
        db.execute("UPDATE auction_items SET deadline=? WHERE id=?", [new_dl.strftime(TS_FMT), item_id])
    db.execute("DELETE FROM bids WHERE auction_item_id=?", [item_id])
    db.execute("UPDATE auction_sessions SET status='bidding' WHERE id=?", [item['session_id']])
    db.commit()
    db.close()
    flash(f'Asta riaperta per il giocatore: offerta minima {new_min} crediti. I manager possono rilanciare.', 'success')
    return redirect(url_for('manage_auction', session_id=item['session_id']))

# ── Assegnazione diretta (giocatori nominati da un solo allenatore) ──────────

def _free_player_filter():
    """ID di giocatori già acquistati o in sessioni attive (da escludere)."""
    acquired = {r['player_id'] for r in query_db("SELECT player_id FROM acquisitions")}
    in_sess = {r['player_id'] for r in query_db("""
        SELECT DISTINCT ai.player_id FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id WHERE s.status IN ('pending','bidding','resolving')
    """)}
    return acquired | in_sess


@app.route('/admin/single-noms')
@admin_required
def single_noms():
    in_sess = {r['player_id'] for r in query_db("""
        SELECT DISTINCT ai.player_id FROM auction_items ai
        JOIN auction_sessions s ON s.id=ai.session_id WHERE s.status IN ('pending','bidding','resolving')
    """)}
    # info acquisti (per mostrare la riga "comprato")
    acq = {r['player_id']: r for r in query_db("""
        SELECT a.player_id, a.price, u.team_name FROM acquisitions a JOIN users u ON u.id=a.user_id
    """)}
    rows = query_db("""
        SELECT p.id, p.role, p.name, p.team, p.base_value,
               COUNT(n.id) as nom_count,
               MIN(u.id) as nominator_id, MIN(u.team_name) as nominator_name
        FROM players p JOIN nominations n ON n.player_id=p.id
        JOIN users u ON u.id=n.user_id
        GROUP BY p.id HAVING COUNT(n.id)=1
        ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                 p.base_value DESC, p.name
    """)
    by_role = {'P': [], 'D': [], 'C': [], 'A': []}
    for r in rows:
        if r['id'] in in_sess:
            continue  # in asta: non gestire qui
        d = dict(r)
        bought = acq.get(r['id'])
        d['bought_by'] = bought['team_name'] if bought else None
        d['bought_price'] = bought['price'] if bought else None
        by_role[r['role']].append(d)
    return render_template('admin/single_noms.html', by_role=by_role)


@app.route('/admin/single-noms/release', methods=['POST'])
@admin_required
def release_single_nom():
    pid = int(request.form.get('player_id', 0))
    player = query_db("SELECT * FROM players WHERE id=?", [pid], one=True)
    if not player:
        flash('Giocatore non trovato.', 'danger')
        return redirect(url_for('single_noms'))
    if pid in _free_player_filter():
        flash(f'{player["name"]} non è più disponibile.', 'warning')
        return redirect(url_for('single_noms'))
    # abbandono: rimuove la nomination → il giocatore diventa libero per tutti
    execute_db("DELETE FROM nominations WHERE player_id=?", [pid])
    flash(f'{player["name"]} lasciato libero: ora è acquistabile da tutti nella fase Giocatori liberi.', 'success')
    return redirect(url_for('single_noms'))


@app.route('/admin/single-noms/assign', methods=['POST'])
@admin_required
def assign_single_nom():
    pid = int(request.form.get('player_id', 0))
    uid = int(request.form.get('user_id', 0))
    player = query_db("SELECT * FROM players WHERE id=?", [pid], one=True)
    user = query_db("SELECT * FROM users WHERE id=?", [uid], one=True)
    if not player or not user:
        flash('Dati non validi.', 'danger')
        return redirect(url_for('single_noms'))
    if pid in _free_player_filter():
        flash(f'{player["name"]} non è più disponibile.', 'warning')
        return redirect(url_for('single_noms'))
    # limite di reparto (es. max 3 portieri): non assegnare se la rosa del ruolo è già piena
    if not _can_take_role(uid, player['role']):
        slots = _roster_slots()
        rc = _roster_counts(uid)
        if rc.get('total', 0) >= sum(slots.values()):
            flash(f'{user["team_name"]} ha già la rosa completa.', 'warning')
        else:
            flash(f'{user["team_name"]} ha già {rc.get(player["role"], 0)}/{slots.get(player["role"], 0)} '
                  f'nel reparto {player["role"]}: non può prenderne altri.', 'warning')
        return redirect(url_for('single_noms'))
    db = get_db()
    db.execute("UPDATE users SET budget=budget-? WHERE id=?", [player['base_value'], uid])
    db.execute("INSERT INTO acquisitions (user_id,player_id,price,session_name) VALUES (?,?,?,?)",
               [uid, pid, player['base_value'], 'Nomination singola'])
    db.commit()
    db.close()
    flash(f'{player["name"]} assegnato a {user["team_name"]} per {player["base_value"]} crediti.', 'success')
    return redirect(url_for('single_noms'))


# ── Fase giocatori liberi (chiamata + monetina ordine + asta) ────────────────

@app.route('/admin/free-players')
@admin_required
def free_players():
    excluded = _free_player_filter()
    nominated = {r['player_id'] for r in query_db("SELECT DISTINCT player_id FROM nominations")}
    # giocatori andati all'asta ma invenduti (tutti hanno rinunciato): tornano liberi
    unsold = {r['player_id'] for r in query_db("SELECT DISTINCT player_id FROM auction_items WHERE status='unsold'")}
    role_filter = request.args.get('role', 'P')
    sql = "SELECT id, role, name, team, base_value FROM players"
    params = []
    if role_filter in ('P', 'D', 'C', 'A'):
        sql += " WHERE role=?"
        params.append(role_filter)
    sql += " ORDER BY base_value DESC, name"
    # liberi = non acquistati, non in sessione attiva, e (mai nominati OPPURE andati invenduti)
    players = [p for p in query_db(sql, params)
               if p['id'] not in excluded and (p['id'] not in nominated or p['id'] in unsold)]
    coaches = query_db("SELECT id, team_name FROM users WHERE is_admin=0 ORDER BY team_name")

    ph = _active_phase()
    phase = None
    label = {'P': 'Portieri', 'D': 'Difensori', 'C': 'Centrocampisti', 'A': 'Attaccanti'}
    if ph:
        order = json.loads(ph['turn_order'])
        names = {u['id']: u['team_name'] for u in query_db("SELECT id, team_name FROM users")}
        cur_uid = order[ph['turn_index']] if ph['turn_index'] < len(order) else None
        call = None
        if ph['status'] == 'bidding' and ph['current_session_id']:
            call = _free_call_state(ph['current_session_id'], ph['role'], cur_uid)
        # quanti hanno ancora bisogno di questo reparto
        remaining = [names.get(i) for i in order if ph['role'] and _can_take_role(i, ph['role'])]
        phase = {
            'status': ph['status'],
            'role': ph['role'],
            'role_label': label.get(ph['role'], ph['role']),
            'order': [names.get(i, '?') for i in order],
            'turn_name': names.get(cur_uid),
            'session_id': ph['current_session_id'],
            'call': call,
            'remaining': remaining,
            'signature': f"{ph['id']}:{ph['status']}:{ph['turn_index']}:{ph['current_session_id']}",
        }
    return render_template('admin/free_players.html',
        players=players, coaches=coaches, role_filter=role_filter, phase=phase)


@app.route('/admin/free-players/call-order', methods=['POST'])
@admin_required
def call_order():
    import random
    coaches = [dict(c) for c in query_db("SELECT id, team_name FROM users WHERE is_admin=0")]
    random.shuffle(coaches)
    return jsonify({'order': coaches})


@app.route('/admin/free-players/call', methods=['POST'])
@admin_required
def free_call():
    pid = int(request.form.get('player_id', 0))
    caller_id = int(request.form.get('caller_id', 0))
    player = query_db("SELECT * FROM players WHERE id=?", [pid], one=True)
    caller = query_db("SELECT * FROM users WHERE id=?", [caller_id], one=True)
    if not player or not caller:
        flash('Seleziona giocatore e allenatore chiamante.', 'danger')
        return redirect(url_for('free_players'))
    if pid in _free_player_filter():
        flash(f'{player["name"]} non è più disponibile.', 'warning')
        return redirect(url_for('free_players'))
    db = get_db()
    sid = db.execute(
        "INSERT INTO auction_sessions (name,created_by,status,opened_at) VALUES (?,?,'bidding',CURRENT_TIMESTAMP)",
        [f'Chiamata: {player["name"]} ({caller["team_name"]})', session['user_id']]).lastrowid
    db.execute("INSERT INTO auction_items (session_id,player_id,caller_id,min_bid) VALUES (?,?,?,?)",
               [sid, pid, caller_id, player['base_value']])
    db.commit()
    db.close()
    flash(f'Chiamata aperta su {player["name"]} da {caller["team_name"]}. '
          f'Gli interessati possono offrire (min {player["base_value"]}); '
          f'in caso di parità vince il chiamante.', 'success')
    return redirect(url_for('manage_auction', session_id=sid))


# ── Fase liberi a turni (guidata dai manager, polling) ───────────────────────

def _roster_slots():
    return {r: int(get_setting(f'slots_{r}', '0')) for r in ['P', 'D', 'C', 'A']}

def _roster_counts(uid):
    rows = query_db("""SELECT p.role, COUNT(*) c FROM acquisitions a JOIN players p ON p.id=a.player_id
                       WHERE a.user_id=? GROUP BY p.role""", [uid])
    d = {r['role']: r['c'] for r in rows}
    d['total'] = sum(r['c'] for r in rows)
    return d

def _roster_complete(uid):
    slots = _roster_slots()
    return _roster_counts(uid).get('total', 0) >= sum(slots.values())

def _can_take_role(uid, role):
    slots = _roster_slots()
    rc = _roster_counts(uid)
    return rc.get('total', 0) < sum(slots.values()) and rc.get(role, 0) < slots.get(role, 0)

def _eligible_ids_for_role(role):
    return [u['id'] for u in query_db("SELECT id FROM users WHERE is_admin=0 ORDER BY id")
            if _can_take_role(u['id'], role)]

def _active_phase():
    return query_db("SELECT * FROM free_phase WHERE active=1 ORDER BY id DESC LIMIT 1", one=True)

def _free_pool_ids():
    excluded = _free_player_filter()
    nominated = {r['player_id'] for r in query_db("SELECT DISTINCT player_id FROM nominations")}
    unsold = {r['player_id'] for r in query_db("SELECT DISTINCT player_id FROM auction_items WHERE status='unsold'")}
    return excluded, nominated, unsold


@app.route('/admin/free-phase/start', methods=['POST'])
@admin_required
def free_phase_start():
    role = (request.form.get('role') or '').strip().upper()
    if role not in ('P', 'D', 'C', 'A'):
        return jsonify({'error': 'Seleziona il reparto (P/D/C/A).'}), 400
    # ordine = manager (non-admin) che possono ancora prendere quel reparto, mescolati
    coaches = [dict(u) for u in query_db("SELECT id, team_name FROM users WHERE is_admin=0")
               if _can_take_role(u['id'], role)]
    if not coaches:
        return jsonify({'error': 'Tutti i manager hanno già completato questo reparto.'}), 400
    random.shuffle(coaches)
    order = [c['id'] for c in coaches]
    db = get_db()
    db.execute("UPDATE free_phase SET active=0 WHERE active=1")
    db.execute("INSERT INTO free_phase (status, role, turn_order, turn_index, active) VALUES ('choosing', ?, ?, 0, 1)",
               [role, json.dumps(order)])
    db.commit()
    db.close()
    return jsonify({'order': coaches, 'role': role})


@app.route('/admin/free-phase/stop', methods=['POST'])
@admin_required
def free_phase_stop():
    execute_db("UPDATE free_phase SET active=0, status='done' WHERE active=1")
    flash('Fase giocatori liberi terminata.', 'success')
    return redirect(url_for('free_players'))


@app.route('/admin/free-phase/advance', methods=['POST'])
@admin_required
def free_phase_advance():
    db = get_db()
    ph = db.execute("SELECT * FROM free_phase WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
    if ph:
        _advance_turn(db, ph)
        db.commit()
    db.close()
    return redirect(url_for('free_players'))


def _advance_turn(db, ph):
    order = json.loads(ph['turn_order'])
    role = ph['role']
    n = len(order)
    idx = ph['turn_index']
    for step in range(1, n + 1):
        cand = order[(idx + step) % n]
        # prossimo manager che può ancora prendere un giocatore di questo reparto
        if (not role) or _can_take_role(cand, role):
            db.execute("UPDATE free_phase SET status='choosing', turn_index=?, current_session_id=NULL WHERE id=?",
                       [(idx + step) % n, ph['id']])
            return True
    # tutti hanno completato il reparto → fine fase
    db.execute("UPDATE free_phase SET status='done', active=0, current_session_id=NULL WHERE id=?", [ph['id']])
    return False


@app.route('/free-phase/status')
@login_required
def free_phase_status():
    ph = _active_phase()
    if not ph:
        return jsonify({'active': False, 'signature': 'none'})
    order = json.loads(ph['turn_order'])
    uid = session['user_id']
    cur_uid = order[ph['turn_index']] if ph['turn_index'] < len(order) else None
    cur = query_db("SELECT team_name FROM users WHERE id=?", [cur_uid], one=True) if cur_uid else None
    sig = f"{ph['id']}:{ph['status']}:{ph['turn_index']}:{ph['current_session_id']}"
    return jsonify({
        'active': True,
        'status': ph['status'],
        'is_my_turn': (ph['status'] == 'choosing' and cur_uid == uid and not session.get('is_admin')),
        'current_turn_name': cur['team_name'] if cur else None,
        'session_id': ph['current_session_id'],
        'signature': sig,
    })


@app.route('/free-phase/choose', methods=['GET', 'POST'])
@login_required
def free_phase_choose():
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    uid = session['user_id']
    ph = _active_phase()
    if not ph or ph['status'] != 'choosing':
        flash('Non è il momento di scegliere un giocatore.', 'warning')
        return redirect(url_for('auctions'))
    order = json.loads(ph['turn_order'])
    if order[ph['turn_index']] != uid:
        flash('Non è il tuo turno.', 'warning')
        return redirect(url_for('auctions'))

    phase_role = ph['role']
    if request.method == 'POST':
        pid = int(request.form.get('player_id', 0))
        player = query_db("SELECT * FROM players WHERE id=?", [pid], one=True)
        excluded, nominated, unsold = _free_pool_ids()
        is_free = player and pid not in excluded and (pid not in nominated or pid in unsold)
        if not player or not is_free:
            flash('Giocatore non disponibile.', 'danger')
            return redirect(url_for('free_phase_choose'))
        if phase_role and player['role'] != phase_role:
            flash('Devi chiamare un giocatore del reparto in corso.', 'warning')
            return redirect(url_for('free_phase_choose'))
        if not _can_take_role(uid, player['role']):
            flash('Hai già completato questo reparto.', 'warning')
            return redirect(url_for('free_phase_choose'))
        db = get_db()
        sid = db.execute(
            "INSERT INTO auction_sessions (name,created_by,status,opened_at) VALUES (?,?,'bidding',CURRENT_TIMESTAMP)",
            [f'Chiamata: {player["name"]}', uid]).lastrowid
        db.execute("INSERT INTO auction_items (session_id,player_id,caller_id,min_bid) VALUES (?,?,?,?)",
                   [sid, pid, uid, player['base_value']])
        db.execute("UPDATE free_phase SET status='bidding', current_session_id=? WHERE id=?", [sid, ph['id']])
        db.commit()
        db.close()
        flash(f'Hai chiamato {player["name"]}! Gli altri possono puntare o rinunciare.', 'success')
        return redirect(url_for('auctions'))

    # GET: lista giocatori liberi del reparto in corso
    excluded, nominated, unsold = _free_pool_ids()
    label = {'P': 'Portieri', 'D': 'Difensori', 'C': 'Centrocampisti', 'A': 'Attaccanti'}
    rows = query_db("SELECT id, role, name, team, base_value FROM players WHERE role=? ORDER BY base_value DESC, name",
                    [phase_role])
    free = [p for p in rows if p['id'] not in excluded and (p['id'] not in nominated or p['id'] in unsold)]
    return render_template('manager/free_choose.html', players=free,
                           role=phase_role, role_label=label.get(phase_role, phase_role))


def _free_call_state(session_id, role, caller_id):
    """Stato della chiamata in corso: giocatore, manager idonei e loro stato, prontezza."""
    item = query_db("""SELECT ai.id, ai.player_id, p.name, p.team, p.base_value
                       FROM auction_items ai JOIN players p ON p.id=ai.player_id
                       WHERE ai.session_id=? AND ai.status='pending'""", [session_id], one=True)
    if not item:
        return None
    bidders = {r['user_id'] for r in query_db("SELECT user_id FROM bids WHERE auction_item_id=?", [item['id']])}
    renouncers = {r['user_id'] for r in query_db("SELECT user_id FROM item_renounces WHERE item_id=?", [item['id']])}
    eligible_ids = set(_eligible_ids_for_role(role)) | ({caller_id} if caller_id else set())
    managers = []
    for u in query_db("SELECT id, team_name FROM users WHERE is_admin=0 ORDER BY team_name"):
        if u['id'] not in eligible_ids:
            continue
        if u['id'] in bidders:
            st = 'offerta'
        elif u['id'] in renouncers:
            st = 'rinuncia'
        else:
            st = 'attesa'
        managers.append({'id': u['id'], 'team_name': u['team_name'],
                         'is_caller': u['id'] == caller_id, 'status': st})
    all_responded = bool(managers) and all(m['status'] != 'attesa' for m in managers)
    waiting = [m['team_name'] for m in managers if m['status'] == 'attesa']
    n_bids = sum(1 for m in managers if m['status'] == 'offerta')
    return {'item': item, 'managers': managers, 'all_responded': all_responded,
            'waiting': waiting, 'n_bids': n_bids}


@app.route('/admin/free-phase/close', methods=['POST'])
@admin_required
def free_phase_close():
    db = get_db()
    ph = db.execute("SELECT * FROM free_phase WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
    if not ph or ph['status'] != 'bidding' or not ph['current_session_id']:
        db.close()
        flash('Nessuna chiamata da chiudere.', 'warning')
        return redirect(url_for('free_players'))
    sid = ph['current_session_id']
    _conclude_call_session(db, sid)
    # esito
    res = db.execute("""SELECT ai.status, ai.final_price, p.name as player, u.team_name as winner
                        FROM auction_items ai JOIN players p ON p.id=ai.player_id
                        LEFT JOIN users u ON u.id=ai.winner_id WHERE ai.session_id=?""", [sid]).fetchone()
    still_tie = res and res['status'] == 'tie'
    if not still_tie:
        ph2 = db.execute("SELECT * FROM free_phase WHERE id=?", [ph['id']]).fetchone()
        _advance_turn(db, ph2)
    db.commit()
    db.close()
    if still_tie:
        flash('Pareggio da risolvere con la monetina.', 'warning')
        return redirect(url_for('manage_auction', session_id=sid))
    # parametri per l'animazione di rivelazione sulla pagina
    from urllib.parse import urlencode
    if res and res['status'] == 'sold':
        q = urlencode({'rv_player': res['player'], 'rv_winner': res['winner'] or '—', 'rv_price': res['final_price']})
        return redirect(url_for('free_players') + '?' + q)
    flash(f'{res["player"] if res else "Giocatore"} è rimasto libero (nessuna offerta).', 'info')
    return redirect(url_for('free_players'))


def _conclude_call_session(db, session_id):
    """Chiude una sessione-chiamata (1 item). Offerta unica → prezzo di mercato (base);
       parità → vince il chiamante (caller); altrimenti la più alta."""
    sess_name = db.execute("SELECT name FROM auction_sessions WHERE id=?", [session_id]).fetchone()['name']
    item = db.execute("""SELECT ai.*, p.base_value FROM auction_items ai JOIN players p ON p.id=ai.player_id
                         WHERE ai.session_id=? AND ai.status='pending'""", [session_id]).fetchone()
    if not item:
        db.execute("UPDATE auction_sessions SET status='revealed', closed_at=CURRENT_TIMESTAMP WHERE id=?", [session_id])
        return
    bids = db.execute("""SELECT user_id, amount FROM bids WHERE auction_item_id=?
                         ORDER BY amount DESC, submitted_at ASC""", [item['id']]).fetchall()
    base = item['base_value']
    caller_id = item['caller_id']

    def _sell(uid, price):
        db.execute("UPDATE auction_items SET status='sold', winner_id=?, final_price=? WHERE id=?",
                   [uid, price, item['id']])
        db.execute("UPDATE users SET budget=budget-? WHERE id=?", [price, uid])
        db.execute("INSERT INTO acquisitions (user_id,player_id,price,session_name) VALUES (?,?,?,?)",
                   [uid, item['player_id'], price, sess_name])

    status = 'revealed'
    if not bids:
        db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [item['id']])
    elif len(bids) == 1:
        # un solo offerente → prezzo di mercato (base), non l'offerta
        _sell(bids[0]['user_id'], base)
    else:
        top = bids[0]['amount']
        top_bidders = [b for b in bids if b['amount'] == top]
        caller_in_top = caller_id and any(b['user_id'] == caller_id for b in top_bidders)
        if caller_in_top:
            _sell(caller_id, top)
        elif len(top_bidders) == 1:
            _sell(top_bidders[0]['user_id'], top)
        else:
            db.execute("UPDATE auction_items SET status='tie', final_price=? WHERE id=?", [top, item['id']])
            status = 'resolving'
    db.execute("UPDATE auction_sessions SET status=?, closed_at=CURRENT_TIMESTAMP WHERE id=?", [status, session_id])


# ── Reset stagione ───────────────────────────────────────────────────────────

@app.route('/admin/reset-season', methods=['POST'])
@admin_required
def reset_season():
    if request.form.get('confirm', '') != 'RESET':
        flash('Reset annullato: digita RESET per confermare.', 'warning')
        return redirect(url_for('admin_settings'))
    db = get_db()
    db.execute("DELETE FROM bids")
    db.execute("DELETE FROM item_renounces")
    db.execute("DELETE FROM auction_items")
    db.execute("DELETE FROM auction_sessions")
    db.execute("DELETE FROM acquisitions")
    db.execute("DELETE FROM nominations")
    db.execute("DELETE FROM player_targets")
    db.execute("DELETE FROM user_strategy")
    db.execute("DELETE FROM free_phase")
    db.execute("DELETE FROM repair_bonus")
    db.execute("DELETE FROM repair_cuts")
    db.execute("INSERT OR REPLACE INTO settings VALUES ('market_mode','main')")
    ib = int(get_setting('initial_budget', '500'))
    db.execute("UPDATE users SET budget=? WHERE is_admin=0", [ib])
    db.execute("INSERT OR REPLACE INTO settings VALUES ('nomination_open','0')")
    db.commit()
    db.close()
    flash('Stagione resettata: aste, offerte, acquisti, nomination e strategie azzerati, budget ripristinati. '
          'Giocatori, utenti e storico mantenuti.', 'success')
    return redirect(url_for('admin_settings'))


@app.route('/admin/auctions/<int:session_id>/delete', methods=['POST'])
@admin_required
def delete_auction(session_id):
    s = query_db("SELECT status FROM auction_sessions WHERE id=?", [session_id], one=True)
    if s and s['status'] == 'revealed':
        flash('Non puoi eliminare un\'asta già completata.', 'danger')
        return redirect(url_for('admin_auctions'))
    db = get_db()
    db.execute("DELETE FROM bids WHERE auction_item_id IN (SELECT id FROM auction_items WHERE session_id=?)", [session_id])
    db.execute("DELETE FROM auction_items WHERE session_id=?", [session_id])
    db.execute("DELETE FROM auction_sessions WHERE id=?", [session_id])
    db.commit()
    db.close()
    flash('Asta eliminata.', 'success')
    return redirect(url_for('admin_auctions'))


@app.route('/admin/settings', methods=['GET', 'POST'])
@admin_required
def admin_settings():
    if request.method == 'POST':
        old_budget = int(get_setting('initial_budget', '500'))
        for key in ['max_nom_P','max_nom_D','max_nom_C','max_nom_A',
                    'slots_P','slots_D','slots_C','slots_A',
                    'initial_budget','max_players','league_name','tie_rule','season_label']:
            v = request.form.get(key)
            if v is not None:
                set_setting(key, v.strip())
        flash('Impostazioni salvate.', 'success')

        # Se il budget iniziale è cambiato e nessuno ha ancora speso, aggiorna tutti i manager
        new_budget = int(get_setting('initial_budget', '500'))
        if new_budget != old_budget:
            spent = query_db("SELECT COUNT(*) c FROM acquisitions", one=True)['c']
            active = query_db("SELECT COUNT(*) c FROM auction_sessions WHERE status IN ('bidding','resolving')",
                              one=True)['c']
            if spent == 0 and active == 0:
                execute_db("UPDATE users SET budget=? WHERE is_admin=0", [new_budget])
                flash(f'Budget di tutti i manager aggiornato a {new_budget} crediti.', 'success')
            else:
                flash('Budget iniziale salvato, ma i budget dei manager NON sono stati modificati '
                      'perché ci sono già aste in corso o acquisti effettuati.', 'warning')
        return redirect(url_for('admin_settings'))
    settings = {k: get_setting(k, v) for k, v in [
        ('max_nom_P','5'),('max_nom_D','15'),('max_nom_C','15'),('max_nom_A','12'),
        ('slots_P','3'),('slots_D','8'),('slots_C','8'),('slots_A','6'),
        ('initial_budget','500'),('max_players','25'),('league_name','Fantabirra'),('tie_rule','first'),
        ('season_label','2026-27'),
    ]}
    return render_template('admin/settings.html', settings=settings)


@app.route('/admin/settings/apply-budget', methods=['POST'])
@admin_required
def apply_budget():
    spent = query_db("SELECT COUNT(*) c FROM acquisitions", one=True)['c']
    active = query_db("SELECT COUNT(*) c FROM auction_sessions WHERE status IN ('bidding','resolving')",
                      one=True)['c']
    ib = int(get_setting('initial_budget', '500'))
    if spent == 0 and active == 0:
        execute_db("UPDATE users SET budget=? WHERE is_admin=0", [ib])
        flash(f'Budget di tutti i manager impostato a {ib} crediti.', 'success')
    else:
        flash('Operazione annullata: ci sono già aste in corso o acquisti effettuati. '
              'I budget NON sono stati modificati.', 'warning')
    return redirect(url_for('admin_settings'))


# ── Mercato di riparazione: bonus crediti ─────────────────────────────────────
# Bonus = 2 per ogni gol fatto + 3 per ogni gol subito nelle giornate del girone concluso.

BONUS_GF, BONUS_GS = 2, 3


def _repair_range():
    def i(x, d):
        try: return int(x)
        except (ValueError, TypeError): return d
    g_from = i(request.values.get('da'), i(get_setting('rip_from', '1'), 1))
    g_to = i(request.values.get('a'), i(get_setting('rip_to', '11'), 11))
    return min(g_from, g_to), max(g_from, g_to)


def _repair_bonus_rows(g_from, g_to):
    """Gol fatti/subiti e bonus per manager nelle giornate g_from..g_to (da champ_matches)."""
    users = query_db("SELECT id, team_name, budget FROM users WHERE is_admin=0 ORDER BY team_name")
    umap = {_norm_name(u['team_name']): u['id'] for u in users}
    tot = {u['id']: {'gf': 0, 'gs': 0, 'pg': 0} for u in users}
    unknown = set()
    rounds = {}  # giornata -> [partite totali, giocate]
    for m in query_db("""SELECT giornata, home, away, home_g, away_g, played FROM champ_matches
                         WHERE giornata BETWEEN ? AND ?""", [g_from, g_to]):
        r = rounds.setdefault(m['giornata'], [0, 0])
        r[0] += 1
        if not m['played']:
            continue
        r[1] += 1
        for team, gf, gs in [(m['home'], m['home_g'], m['away_g']), (m['away'], m['away_g'], m['home_g'])]:
            uid = umap.get(_norm_name(team))
            if uid is None:
                unknown.add(team)
                continue
            t = tot[uid]
            t['gf'] += gf or 0; t['gs'] += gs or 0; t['pg'] += 1
    incomplete = [g for g in range(g_from, g_to + 1)
                  if g not in rounds or rounds[g][1] < rounds[g][0]]

    applied = {r['user_id']: r for r in query_db(
        "SELECT * FROM repair_bonus WHERE g_from=? AND g_to=?", [g_from, g_to])}
    rows = []
    for u in users:
        t = tot[u['id']]
        a = applied.get(u['id'])
        bonus = BONUS_GF * t['gf'] + BONUS_GS * t['gs']
        rows.append({'id': u['id'], 'team_name': u['team_name'], 'budget': u['budget'],
                     'pg': t['pg'], 'gf': t['gf'], 'gs': t['gs'], 'bonus': bonus,
                     'applied': a['bonus'] if a else None,
                     'applied_at': a['applied_at'] if a else None})
    rows.sort(key=lambda r: -r['bonus'])
    return rows, incomplete, sorted(unknown), bool(applied)


@app.route('/riparazione/bonus')
@app.route('/admin/riparazione/bonus')
@login_required
def repair_bonus():
    # visibile a tutti in sola lettura; i manager vedono sempre le giornate impostate dall'admin
    is_admin = bool(session.get('is_admin'))
    if is_admin:
        g_from, g_to = _repair_range()
    else:
        g_from, g_to = int(get_setting('rip_from', '1')), int(get_setting('rip_to', '11'))
    rows, incomplete, unknown, applied = _repair_bonus_rows(g_from, g_to)
    history = query_db("""SELECT g_from, g_to, COUNT(*) n, SUM(bonus) tot, MAX(applied_at) ts
                          FROM repair_bonus GROUP BY g_from, g_to ORDER BY ts DESC""")
    return render_template('admin/repair_bonus.html',
        rows=rows, g_from=g_from, g_to=g_to, incomplete=incomplete, unknown=unknown,
        applied=applied, history=history, bonus_gf=BONUS_GF, bonus_gs=BONUS_GS,
        last_import=get_setting('champ_import_ts'), is_admin=is_admin,
        my_id=session.get('user_id'))


@app.route('/admin/riparazione/bonus/apply', methods=['POST'])
@admin_required
def repair_bonus_apply():
    g_from, g_to = _repair_range()
    back = redirect(url_for('repair_bonus', da=g_from, a=g_to))
    rows, incomplete, unknown, applied = _repair_bonus_rows(g_from, g_to)
    if applied:
        flash(f'Bonus G{g_from}–G{g_to} già applicato: annullalo prima di riapplicarlo.', 'warning')
        return back
    if incomplete:
        flash('Giornate non complete nel calendario importato: ' + ', '.join(f'G{g}' for g in incomplete)
              + '. Reimporta il calendario aggiornato da Campionato.', 'danger')
        return back
    db = get_db()
    for r in rows:
        db.execute("UPDATE users SET budget=budget+? WHERE id=?", [r['bonus'], r['id']])
        db.execute("INSERT INTO repair_bonus (user_id,g_from,g_to,gf,gs,bonus) VALUES (?,?,?,?,?,?)",
                   [r['id'], g_from, g_to, r['gf'], r['gs'], r['bonus']])
    db.commit()
    db.close()
    set_setting('rip_from', g_from)
    set_setting('rip_to', g_to)
    flash(f'Bonus G{g_from}–G{g_to} applicato a {len(rows)} manager '
          f'(totale {sum(r["bonus"] for r in rows)} crediti).', 'success')
    return back


@app.route('/admin/riparazione/bonus/revert', methods=['POST'])
@admin_required
def repair_bonus_revert():
    g_from, g_to = _repair_range()
    db = get_db()
    rows = db.execute("SELECT user_id, bonus FROM repair_bonus WHERE g_from=? AND g_to=?",
                      [g_from, g_to]).fetchall()
    for r in rows:
        db.execute("UPDATE users SET budget=budget-? WHERE id=?", [r['bonus'], r['user_id']])
    db.execute("DELETE FROM repair_bonus WHERE g_from=? AND g_to=?", [g_from, g_to])
    db.commit()
    db.close()
    if rows:
        flash(f'Bonus G{g_from}–G{g_to} annullato: budget riportati ai valori precedenti.', 'success')
    else:
        flash('Nessun bonus da annullare per queste giornate.', 'info')
    return redirect(url_for('repair_bonus', da=g_from, a=g_to))


# ── Mercato di riparazione: fasi, aste a scadenza, tagli ─────────────────────
# Flusso: avvio mercato (archivia nomination) → listone aggiornato → nomination libere (max 10,
# solo svincolati) → tabellone con una scadenza per giocatore → offerte fino alla scadenza →
# chiusura automatica alla scadenza → tagli (stesso ruolo, si recupera la quotazione) → fine mercato.
# Si può offrire oltre il budget: l'importante è che nel caso peggiore, dopo i tagli, resti >= 0.

TS_FMT = '%Y-%m-%d %H:%M:%S'


def now_local():
    """Ora italiana senza fuso (il server PythonAnywhere è in UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo('Europe/Rome')).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def now_str():
    return now_local().strftime(TS_FMT)


def _repair_mode():
    return get_setting('market_mode', 'main') == 'repair'


def _repair_market_id():
    return int(get_setting('rip_market_id', '0') or 0)


def _repair_params():
    def i(k, d):
        try: return max(1, int(get_setting(k, d)))
        except (ValueError, TypeError): return int(d)
    return {'max_nom': i('rip_max_nom', '10'), 'max_buy': i('rip_max_buy', '5'),
            'interval': i('rip_interval_min', '120'), 'per_slot': i('rip_per_slot', '1'),
            'day_start': get_setting('rip_day_start', '14:00'), 'day_end': get_setting('rip_day_end', '22:00')}


def _hm(s, default):
    try:
        h, m = str(s).split(':')[:2]
        return int(h), int(m)
    except (ValueError, TypeError):
        return default


def _repair_schedule(start, n, interval, per_slot, day_start, day_end):
    """Scadenze per n aste: dall'apertura, ogni `interval` minuti scadono `per_slot` aste,
    solo nella fascia giornaliera day_start–day_end (poi si riprende il giorno dopo)."""
    from datetime import timedelta
    sh, sm = _hm(day_start, (14, 0))
    eh, em = _hm(day_end, (22, 0))
    step = timedelta(minutes=interval)
    out, t = [], start
    while len(out) < n:
        t = t + step
        day_open = t.replace(hour=sh, minute=sm, second=0, microsecond=0)
        day_close = t.replace(hour=eh, minute=em, second=0, microsecond=0)
        if t <= day_open:                    # prima dell'orario: prima scadenza del giorno
            t = day_open + step
        elif t > day_close:                  # oltre l'orario: si riprende il giorno dopo
            t = day_open + timedelta(days=1) + step
        day_close = t.replace(hour=eh, minute=em, second=0, microsecond=0)
        if t > day_close:                    # fascia più corta dell'intervallo: una scadenza al giorno
            t = day_close
        for _ in range(per_slot):
            if len(out) < n:
                out.append(t)
    return out


def _repair_state(conn, uid, mid):
    """Situazione di un manager nel mercato `mid`: budget, giocatori tagliabili, acquisti e tagli per ruolo."""
    budget = conn.execute("SELECT budget FROM users WHERE id=?", [uid]).fetchone()['budget']
    values = {r: [] for r in 'PDCA'}
    for r in conn.execute("""SELECT p.role, p.base_value FROM acquisitions a JOIN players p ON p.id=a.player_id
                             WHERE a.user_id=? AND (a.market_id IS NULL OR a.market_id!=?)
                             ORDER BY p.base_value DESC""", [uid, mid]).fetchall():
        values[r['role']].append(r['base_value'])
    won = {r: 0 for r in 'PDCA'}
    for r in conn.execute("""SELECT p.role, COUNT(*) c FROM acquisitions a JOIN players p ON p.id=a.player_id
                             WHERE a.user_id=? AND a.market_id=? GROUP BY p.role""", [uid, mid]).fetchall():
        won[r['role']] = r['c']
    cuts = {r: 0 for r in 'PDCA'}
    for r in conn.execute("SELECT role, COUNT(*) c FROM repair_cuts WHERE user_id=? AND market_id=? GROUP BY role",
                          [uid, mid]).fetchall():
        cuts[r['role']] = r['c']
    pending = {r: max(0, won[r] - cuts[r]) for r in 'PDCA'}
    return {'budget': budget, 'values': values, 'won': won, 'cuts': cuts, 'pending': pending,
            'won_total': sum(won.values())}


def _repair_can_win(conn, uid, role, mid, max_buy):
    st = _repair_state(conn, uid, mid)
    return st['won_total'] < max_buy and len(st['values'][role]) > st['pending'][role]


def _repair_worst_final(conn, uid, mid, max_buy, override=None):
    """Budget finale nel caso peggiore: il manager vince la combinazione più cara delle aste su cui
    ha un'offerta aperta (al massimo i suoi acquisti residui) e taglia, per ogni ruolo, i giocatori
    che valgono di più. override=(item_id, role, amount) simula una nuova offerta."""
    st = _repair_state(conn, uid, mid)
    reserved = sum(sum(st['values'][r][:st['pending'][r]]) for r in 'PDCA')
    bids = {}
    for r in conn.execute("""
        SELECT ai.id, p.role, b.amount, ai.status, ai.final_price FROM bids b
        JOIN auction_items ai ON ai.id=b.auction_item_id
        JOIN auction_sessions s ON s.id=ai.session_id
        JOIN players p ON p.id=ai.player_id
        WHERE b.user_id=? AND s.kind='repair' AND s.market_id=?
          AND ((ai.status='pending' AND ai.deadline IS NOT NULL)
               OR (ai.status='tie' AND b.amount=ai.final_price))""", [uid, mid]).fetchall():
        # pareggio aperto: con la monetina si paga +1
        bids[r['id']] = (r['role'], r['amount'] + 1 if r['status'] == 'tie' else r['amount'])
    if override:
        bids[override[0]] = (override[1], override[2])
    remaining = max(0, max_buy - st['won_total'])
    # per ogni ruolo: eccedenza (costo − recupero) vincendo le k offerte più alte
    excess = {}
    for role in 'PDCA':
        amounts = sorted((a for rr, a in bids.values() if rr == role), reverse=True)
        avail = st['values'][role][st['pending'][role]:]
        ex, c, v = [0], 0, 0
        for k in range(min(len(amounts), len(avail))):
            c += amounts[k]; v += avail[k]
            ex.append(c - v)
        excess[role] = ex
    best = [0] + [float('-inf')] * remaining   # best[t] = eccedenza massima con t vittorie
    for role in 'PDCA':
        new = list(best)
        for t in range(remaining + 1):
            if best[t] == float('-inf'):
                continue
            for k in range(1, len(excess[role])):
                if t + k > remaining:
                    break
                new[t + k] = max(new[t + k], best[t] + excess[role][k])
        best = new
    return st['budget'] + reserved - max(best)


def _repair_finalize_session(db, session_id):
    left = db.execute("SELECT COUNT(*) c FROM auction_items WHERE session_id=? AND status IN ('pending','tie')",
                      [session_id]).fetchone()['c']
    if left == 0:
        db.execute("UPDATE auction_sessions SET status='revealed', closed_at=CURRENT_TIMESTAMP WHERE id=?",
                   [session_id])
        return
    ties = db.execute("SELECT COUNT(*) c FROM auction_items WHERE session_id=? AND status='tie'",
                      [session_id]).fetchone()['c']
    db.execute("UPDATE auction_sessions SET status=? WHERE id=?",
               ['bidding' if left > ties else 'resolving', session_id])


def _close_repair_item(db, item_id):
    """Chiude un'asta di riparazione scaduta. Le offerte di chi ha già fatto tutti gli acquisti
    o non ha più giocatori da tagliare in quel ruolo vengono ignorate."""
    it = db.execute("""SELECT ai.*, p.base_value, p.role, s.name sess_name, s.market_id
                       FROM auction_items ai JOIN players p ON p.id=ai.player_id
                       JOIN auction_sessions s ON s.id=ai.session_id
                       WHERE ai.id=? AND ai.status='pending'""", [item_id]).fetchone()
    if not it:
        return
    mid, max_buy = it['market_id'], _repair_params()['max_buy']
    bids = db.execute("""SELECT user_id, amount FROM bids WHERE auction_item_id=?
                         ORDER BY amount DESC, submitted_at ASC""", [item_id]).fetchall()
    valid = [b for b in bids if _repair_can_win(db, b['user_id'], it['role'], mid, max_buy)]
    if not valid:
        db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [item_id])
    else:
        top = valid[0]['amount']
        tops = [b for b in valid if b['amount'] == top]
        if len(tops) > 1:
            db.execute("UPDATE auction_items SET status='tie', final_price=? WHERE id=?", [top, item_id])
        else:
            # unico offerente rimasto: si aggiudica a prezzo +1 (come all'asta iniziale)
            price = it['base_value'] + 1 if len(valid) == 1 else top
            _repair_assign(db, it, tops[0]['user_id'], price)
    _repair_finalize_session(db, it['session_id'])


def _repair_assign(db, it, uid, price):
    db.execute("UPDATE auction_items SET status='sold', winner_id=?, final_price=? WHERE id=?",
               [uid, price, it['id']])
    db.execute("UPDATE users SET budget=budget-? WHERE id=?", [price, uid])
    db.execute("INSERT INTO acquisitions (user_id,player_id,price,session_name,market_id) VALUES (?,?,?,?,?)",
               [uid, it['player_id'], price, it['sess_name'], it['market_id']])


def _repair_tick():
    """Chiude le aste di riparazione scadute (non c'è un cron: lo fa la prima richiesta utile)."""
    due = query_db("""SELECT ai.id FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                      WHERE s.kind='repair' AND ai.status='pending' AND ai.deadline IS NOT NULL
                        AND ai.deadline<=? ORDER BY ai.deadline, ai.id""", [now_str()])
    if not due:
        return
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")   # una sola richiesta alla volta chiude le aste
        for r in due:
            _close_repair_item(db, r['id'])
        db.commit()
    finally:
        db.close()


@app.before_request
def _before_repair_tick():
    if request.endpoint in (None, 'static', 'service_worker'):
        return
    try:
        _repair_tick()
    except Exception as e:  # un errore di chiusura non deve mai bloccare la navigazione
        app.logger.exception('repair tick: %s', e)


def _repair_sessions(mid):
    return query_db("SELECT * FROM auction_sessions WHERE kind='repair' AND market_id=? ORDER BY id", [mid])


def _repair_candidates():
    """Giocatori nominati ancora svincolati e non già in un tabellone, dal più nominato."""
    return query_db("""
        SELECT p.id, p.role, p.name, p.team, p.base_value, COUNT(n.id) nom_count
        FROM players p JOIN nominations n ON n.player_id=p.id
        WHERE p.id NOT IN (SELECT player_id FROM acquisitions) AND COALESCE(p.out_of_list, 0)=0
          AND p.id NOT IN (SELECT ai.player_id FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                           WHERE s.status IN ('pending','bidding','resolving'))
        GROUP BY p.id ORDER BY nom_count DESC, p.base_value DESC, p.name""")


def _next_weekday_at(weekday, hhmm):
    """Prossimo giorno della settimana (0=lunedì) all'ora indicata, da adesso."""
    from datetime import timedelta
    h, m = _hm(hhmm, (14, 0))
    now = now_local()
    d = now + timedelta(days=(weekday - now.weekday()) % 7)
    d = d.replace(hour=h, minute=m, second=0, microsecond=0)
    return d if d > now else d + timedelta(days=7)


def _parse_local(s):
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', TS_FMT):
        try:
            return datetime.strptime(str(s).strip(), fmt)
        except ValueError:
            continue
    return None


@app.route('/riparazione')
@login_required
def repair_hub():
    is_admin = bool(session.get('is_admin'))
    uid = session.get('user_id')
    mid = _repair_market_id()
    params = _repair_params()
    mode = _repair_mode()
    now = now_str()
    sessions = _repair_sessions(mid) if mid else []
    sids = [s['id'] for s in sessions]

    # tabellone: tutte le aste del mercato in ordine di scadenza
    board = []
    if sids:
        qm = ','.join('?' * len(sids))
        rows = query_db(f"""
            SELECT ai.id, ai.status, ai.deadline, ai.final_price, ai.min_bid, ai.player_id, ai.session_id,
                   p.role, p.name, p.team, p.base_value, uw.team_name winner_name, ai.winner_id,
                   (SELECT COUNT(*) FROM nominations n WHERE n.player_id=p.id) nom_count,
                   EXISTS(SELECT 1 FROM nominations n WHERE n.player_id=p.id AND n.user_id=?) my_nom,
                   (SELECT amount FROM bids b WHERE b.auction_item_id=ai.id AND b.user_id=?) my_bid,
                   (SELECT u.team_name FROM nominations n JOIN users u ON u.id=n.user_id
                    WHERE n.player_id=p.id LIMIT 1) first_nominator
            FROM auction_items ai JOIN players p ON p.id=ai.player_id
            LEFT JOIN users uw ON uw.id=ai.winner_id
            WHERE ai.session_id IN ({qm}) ORDER BY ai.deadline, ai.id""", [uid, uid] + sids)
        bids_by = {}
        closed_ids = [r['id'] for r in rows if r['status'] != 'pending']
        if closed_ids:
            qc = ','.join('?' * len(closed_ids))
            for b in query_db(f"""SELECT b.auction_item_id iid, b.amount, u.short_name, u.team_name
                                  FROM bids b JOIN users u ON u.id=b.user_id
                                  WHERE b.auction_item_id IN ({qc}) ORDER BY b.amount DESC""", closed_ids):
                bids_by.setdefault(b['iid'], []).append(b)
        for r in rows:
            d = dict(r)
            d['bids'] = bids_by.get(r['id'], [])   # le offerte si vedono solo ad asta chiusa
            board.append(d)
    starts_at = min((s['starts_at'] for s in sessions if s['starts_at']), default=None)

    # anteprima del tabellone per l'admin (nomination chiuse, nessun tabellone ancora)
    preview, start_val = [], None
    nom_open = get_setting('nomination_open', '0') == '1'
    if is_admin and mode and not nom_open:
        start_dt = _parse_local(request.args.get('start', '')) or _next_weekday_at(2, params['day_start'])
        start_val = start_dt.strftime('%Y-%m-%dT%H:%M')
        cands = _repair_candidates()
        multi = [c for c in cands if c['nom_count'] > 1]
        sched = _repair_schedule(start_dt, len(multi), params['interval'], params['per_slot'],
                                 params['day_start'], params['day_end'])
        preview = [dict(c, deadline=d.strftime(TS_FMT)) for c, d in zip(multi, sched)]
        preview += [dict(c, deadline=None) for c in cands if c['nom_count'] == 1]

    # situazione del manager collegato
    me = None
    free_buy_open = mode and get_setting('rip_free_buy', '0') == '1'
    if not is_admin and mid:
        conn, _ = _read_conn()
        st = _repair_state(conn, uid, mid)
        worst = _repair_worst_final(conn, uid, mid, params['max_buy'])
        roster = query_db("""SELECT p.id, p.role, p.name, p.team, p.base_value, a.price
                             FROM acquisitions a JOIN players p ON p.id=a.player_id
                             WHERE a.user_id=? AND (a.market_id IS NULL OR a.market_id!=?)
                             ORDER BY p.base_value DESC, p.name""", [uid, mid])
        bought = query_db("""SELECT p.role, p.name, p.team, a.price FROM acquisitions a JOIN players p ON p.id=a.player_id
                             WHERE a.user_id=? AND a.market_id=? ORDER BY a.acquired_at""", [uid, mid])
        cuts = query_db("""SELECT c.id, c.role, c.value, p.name, p.team FROM repair_cuts c
                           JOIN players p ON p.id=c.player_id WHERE c.user_id=? AND c.market_id=?
                           ORDER BY c.cut_at""", [uid, mid])
        me = {'st': st, 'worst': worst, 'roster': roster, 'bought': bought, 'cuts': cuts,
              'to_cut': sum(st['pending'].values())}
        if free_buy_open:
            me['free'] = _repair_free_players()

    # riepilogo per l'admin: acquisti e tagli mancanti di ogni manager
    summary = []
    if is_admin and mid:
        conn, _ = _read_conn()
        for u in query_db("SELECT id, team_name, budget FROM users WHERE is_admin=0 ORDER BY team_name"):
            st = _repair_state(conn, u['id'], mid)
            summary.append({'team_name': u['team_name'], 'budget': u['budget'], 'won': st['won_total'],
                            'to_cut': {r: n for r, n in st['pending'].items() if n},
                            'worst': _repair_worst_final(conn, u['id'], mid, params['max_buy'])})

    counts = {k: sum(1 for b in board if b['status'] == k) for k in ('pending', 'sold', 'tie', 'unsold')}
    counts['singles_with_deadline'] = sum(1 for b in board if b['status'] == 'pending'
                                          and b['deadline'] and b['nom_count'] == 1)
    pending_dl = [b['deadline'] for b in board if b['status'] == 'pending' and b['deadline']]
    next_deadline = min(pending_dl) if pending_dl else None
    return render_template('repair.html',
        is_admin=is_admin, mode=mode, mid=mid, params=params, now=now, board=board, counts=counts,
        starts_at=starts_at, sessions=sessions, preview=preview, start_val=start_val, nom_open=nom_open,
        revealed=get_setting('nominations_revealed', '0') == '1',
        n_noms=query_db("SELECT COUNT(*) c FROM nominations", one=True)['c'],
        bonus_applied=bool(query_db("SELECT 1 FROM repair_bonus WHERE g_from=? AND g_to=?",
                                    [int(get_setting('rip_from', '1')), int(get_setting('rip_to', '11'))], one=True)),
        me=me, summary=summary, my_id=uid, next_deadline=next_deadline, free_buy_open=free_buy_open)


@app.route('/admin/riparazione/start', methods=['POST'])
@admin_required
def repair_start():
    if _repair_mode():
        flash('Il mercato di riparazione è già in corso.', 'warning')
        return redirect(url_for('repair_hub'))
    active = query_db("SELECT COUNT(*) c FROM auction_sessions WHERE status IN ('pending','bidding','resolving')",
                      one=True)['c']
    if active:
        flash('Ci sono ancora aste aperte: chiudile prima di avviare il mercato di riparazione.', 'danger')
        return redirect(url_for('repair_hub'))
    mid = _repair_market_id() + 1
    db = get_db()
    # le nomination precedenti non vanno perse: si archiviano
    db.execute("""INSERT INTO nominations_archive (user_id, player_id, created_at, label)
                  SELECT user_id, player_id, created_at, ? FROM nominations""",
               [f'prima della riparazione {mid}'])
    db.execute("DELETE FROM nominations")
    for k, v in [('market_mode', 'repair'), ('rip_market_id', str(mid)),
                 ('nomination_open', '0'), ('nominations_revealed', '0')]:
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", [k, v])
    db.commit()
    db.close()
    flash('Mercato di riparazione avviato: nomination precedenti archiviate. '
          'Ora carica il listone aggiornato e apri le nomination.', 'success')
    return redirect(url_for('repair_hub'))


@app.route('/admin/riparazione/params', methods=['POST'])
@admin_required
def repair_params_save():
    for k in ['rip_max_nom', 'rip_max_buy', 'rip_interval_min', 'rip_per_slot']:
        v = request.form.get(k, '').strip()
        if v.isdigit() and int(v) > 0:
            set_setting(k, v)
    for k in ['rip_day_start', 'rip_day_end']:
        v = request.form.get(k, '').strip()
        if _hm(v, None):
            set_setting(k, v)
    flash('Parametri del mercato di riparazione salvati.', 'success')
    return redirect(url_for('repair_hub', start=request.form.get('start', '')))


@app.route('/admin/riparazione/tabellone', methods=['POST'])
@admin_required
def repair_create_board():
    if not _repair_mode():
        flash('Avvia prima il mercato di riparazione.', 'warning')
        return redirect(url_for('repair_hub'))
    if get_setting('nomination_open', '0') == '1':
        flash('Chiudi prima le nomination.', 'warning')
        return redirect(url_for('repair_hub'))
    start = _parse_local(request.form.get('start', ''))
    if not start:
        flash('Data e ora di partenza non valide.', 'danger')
        return redirect(url_for('repair_hub'))
    cands = _repair_candidates()
    if not cands:
        flash('Nessun giocatore nominato da mettere all\'asta.', 'warning')
        return redirect(url_for('repair_hub'))
    p = _repair_params()
    # i giocatori nominati da uno solo non hanno asta né scadenza: decide lui se prenderli o lasciarli
    multi = [c for c in cands if c['nom_count'] > 1]
    singles = [c for c in cands if c['nom_count'] == 1]
    sched = _repair_schedule(start, len(multi), p['interval'], p['per_slot'], p['day_start'], p['day_end'])
    mid = _repair_market_id()
    db = get_db()
    sid = db.execute("""INSERT INTO auction_sessions (name, created_by, status, opened_at, kind, market_id, starts_at)
                        VALUES (?,?,'bidding',CURRENT_TIMESTAMP,'repair',?,?)""",
                     [f'Riparazione {start.strftime("%d/%m")}', session['user_id'], mid,
                      start.strftime(TS_FMT)]).lastrowid
    for c, d in zip(multi, sched):
        db.execute("INSERT INTO auction_items (session_id, player_id, deadline) VALUES (?,?,?)",
                   [sid, c['id'], d.strftime(TS_FMT)])
    for c in singles:
        db.execute("INSERT INTO auction_items (session_id, player_id, deadline) VALUES (?,?,NULL)", [sid, c['id']])
    db.execute("INSERT OR REPLACE INTO settings VALUES ('nominations_revealed','1')")
    db.commit()
    db.close()
    msg = f'Tabellone creato: {len(multi)} aste'
    if sched:
        msg += (f', la prima scade il {sched[0].strftime("%d/%m alle %H:%M")}, '
                f'l\'ultima il {sched[-1].strftime("%d/%m alle %H:%M")}')
    msg += f'. {len(singles)} giocatori nominati da uno solo: decide lui se prenderli o lasciarli.'
    flash(msg, 'success')
    return redirect(url_for('repair_hub'))


@app.route('/admin/riparazione/ricalcola', methods=['POST'])
@admin_required
def repair_reschedule():
    """Toglie la scadenza ai giocatori con un solo nominatore e ridistribuisce le altre aste ancora aperte
    sulle scadenze future, partendo dalla partenza impostata (le aste già chiuse non si toccano).
    Con `dopo` (data e ora) le aste che scadono fino a quel momento restano come sono e le successive
    vengono ripianificate da lì, con l'intervallo indicato (es. per velocizzare il mercato)."""
    mid = _repair_market_id()
    iv = request.form.get('interval', '').strip()
    if iv.isdigit() and int(iv) > 0:
        set_setting('rip_interval_min', iv)
    p = _repair_params()
    after = _parse_local(request.form.get('dopo', ''))
    if after and after.strftime(TS_FMT) < now_str():
        flash('L\'ora indicata è già passata: scegli un\'asta che deve ancora scadere.', 'danger')
        return redirect(url_for('repair_hub'))
    db = get_db()
    moved = singles = 0
    for s_ in db.execute("SELECT * FROM auction_sessions WHERE kind='repair' AND market_id=? AND status!='revealed'",
                         [mid]).fetchall():
        items = db.execute("""SELECT ai.id, ai.deadline,
                                     (SELECT COUNT(*) FROM nominations n WHERE n.player_id=ai.player_id) nom_count
                              FROM auction_items ai WHERE ai.session_id=? AND ai.status='pending'
                              ORDER BY ai.deadline IS NULL, ai.deadline, ai.id""", [s_['id']]).fetchall()
        multi = [it for it in items if it['nom_count'] > 1]
        for it in items:
            if it['nom_count'] <= 1 and it['deadline']:
                db.execute("UPDATE auction_items SET deadline=NULL WHERE id=?", [it['id']])
                singles += 1
        if after:
            # le aste fino a `dopo` restano dove sono, le altre ripartono da lì
            limit = after.strftime(TS_FMT)
            multi = [it for it in multi if not it['deadline'] or it['deadline'] > limit]
            slots = _repair_schedule(after, len(multi), p['interval'], p['per_slot'], p['day_start'], p['day_end'])
        else:
            start = _parse_local(s_['starts_at'] or '') or now_local()
            now = now_str()
            slots, n, n_try = [], len(multi), len(multi) + 50
            while n and len(slots) < n:      # scadenze sulla griglia della partenza, solo quelle future
                slots = [d for d in _repair_schedule(start, n_try, p['interval'], p['per_slot'],
                                                     p['day_start'], p['day_end']) if d.strftime(TS_FMT) > now]
                n_try *= 2
        for it, d in zip(multi, slots):
            if it['deadline'] != d.strftime(TS_FMT):
                db.execute("UPDATE auction_items SET deadline=? WHERE id=?", [d.strftime(TS_FMT), it['id']])
                moved += 1
    db.commit()
    db.close()
    if after:
        flash(f'Scadenze ricalcolate: dopo le {after.strftime("%H:%M del %d/%m")} un\'asta ogni '
              f'{p["interval"]} minuti, {moved} aste spostate.', 'success')
    else:
        flash(f'Scadenze ricalcolate: {singles} giocatori con un solo nominatore senza scadenza, '
              f'{moved} aste spostate.', 'success')
    return redirect(url_for('repair_hub'))


def _repair_free_players(conn=None):
    """Svincolati acquistabili dopo le aste: non in rosa, non fuori lista, non in un'asta ancora aperta."""
    sql = """SELECT p.id, p.role, p.name, p.team, p.base_value FROM players p
               WHERE p.id NOT IN (SELECT player_id FROM acquisitions) AND COALESCE(p.out_of_list, 0)=0
                 AND p.id NOT IN (SELECT ai.player_id FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                                  WHERE ai.status IN ('pending','tie'))
               ORDER BY CASE p.role WHEN 'P' THEN 1 WHEN 'D' THEN 2 WHEN 'C' THEN 3 ELSE 4 END,
                        p.base_value DESC, p.name"""
    return conn.execute(sql).fetchall() if conn else query_db(sql)


@app.route('/admin/riparazione/svincolati', methods=['POST'])
@admin_required
def repair_free_toggle():
    new = '0' if get_setting('rip_free_buy', '0') == '1' else '1'
    set_setting('rip_free_buy', new)
    flash('Acquisto degli svincolati ' + ('APERTO: i manager possono comprare dalla pagina Riparazione.'
                                          if new == '1' else 'chiuso.'), 'success')
    return redirect(url_for('repair_hub'))


@app.route('/riparazione/compra-libero', methods=['POST'])
@login_required
def repair_buy_free():
    """Dopo le aste: compra uno svincolato alla quotazione e taglia subito un giocatore dello stesso ruolo."""
    back = redirect(url_for('repair_hub') + '#svincolati')
    if session.get('is_admin') or not _repair_mode() or get_setting('rip_free_buy', '0') != '1':
        flash('L\'acquisto degli svincolati non è aperto.', 'warning')
        return back
    uid, mid = session['user_id'], _repair_market_id()
    pid, cid = request.form.get('player_id', ''), request.form.get('cut_id', '')
    if not pid.isdigit() or not cid.isdigit():
        flash('Scegli il giocatore da comprare e quello da tagliare.', 'warning')
        return back
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")      # due manager sullo stesso giocatore: vince il primo
        new = next((r for r in _repair_free_players(db) if r['id'] == int(pid)), None)
        if not new:
            flash('Giocatore non più disponibile.', 'danger')
            return back
        cut = db.execute("""SELECT a.*, p.role, p.base_value, p.name FROM acquisitions a JOIN players p ON p.id=a.player_id
                             WHERE a.user_id=? AND a.player_id=? AND (a.market_id IS NULL OR a.market_id!=?)""",
                         [uid, int(cid), mid]).fetchone()
        if not cut or cut['role'] != new['role']:
            flash('Devi tagliare un giocatore della tua rosa dello stesso ruolo.', 'danger')
            return back
        max_buy = _repair_params()['max_buy']
        if _repair_state(db, uid, mid)['won_total'] >= max_buy:
            flash(f'Hai già fatto {max_buy} acquisti.', 'danger')
            return back
        db.execute("""INSERT INTO acquisitions (user_id,player_id,price,session_name,market_id)
                      VALUES (?,?,?,'Svincolato',?)""", [uid, new['id'], new['base_value'], mid])
        db.execute("UPDATE users SET budget=budget-? WHERE id=?", [new['base_value'], uid])
        db.execute("DELETE FROM acquisitions WHERE id=?", [cut['id']])
        db.execute("UPDATE users SET budget=budget+? WHERE id=?", [cut['base_value'], uid])
        db.execute("""INSERT INTO repair_cuts (market_id,user_id,player_id,role,value,orig_price,orig_session,orig_market)
                      VALUES (?,?,?,?,?,?,?,?)""",
                   [mid, uid, cut['player_id'], cut['role'], cut['base_value'], cut['price'],
                    cut['session_name'], cut['market_id']])
        worst = _repair_worst_final(db, uid, mid, max_buy)
        if worst < 0:
            flash(f'Operazione non possibile: finiresti a {worst} crediti (contando le offerte e i tagli che '
                  'ti restano). Taglia un giocatore che vale di più o scegline uno meno caro.', 'danger')
            return back
        db.commit()
        flash(f'Hai preso {new["name"]} per {new["base_value"]} crediti e tagliato {cut["name"]} '
              f'(recuperi {cut["base_value"]}).', 'success')
        return back
    finally:
        db.rollback()   # nessun effetto dopo il commit; annulla tutto se si esce prima
        db.close()


@app.route('/riparazione/singola', methods=['POST'])
@login_required
def repair_single():
    """Giocatore nominato da un solo manager: lo prende (alla quotazione) o lo lascia, quando vuole."""
    back = redirect(request.form.get('next') or url_for('repair_hub'))
    if session.get('is_admin') or not _repair_mode():
        return back
    uid, mid = session['user_id'], _repair_market_id()
    iid = request.form.get('item_id', '')
    action = request.form.get('action')
    db = get_db()
    it = db.execute("""SELECT ai.*, p.base_value, p.role, p.name, s.name sess_name, s.market_id
                       FROM auction_items ai JOIN players p ON p.id=ai.player_id
                       JOIN auction_sessions s ON s.id=ai.session_id
                       WHERE ai.id=? AND ai.status='pending' AND ai.deadline IS NULL
                         AND s.kind='repair' AND s.market_id=?""", [int(iid) if iid.isdigit() else 0, mid]).fetchone()
    noms = [r['user_id'] for r in db.execute("SELECT user_id FROM nominations WHERE player_id=?",
                                             [it['player_id'] if it else 0]).fetchall()]
    if not it or noms != [uid]:
        db.close()
        flash('Decisione non disponibile per questo giocatore.', 'warning')
        return back
    if action == 'leave':
        db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [it['id']])
        _repair_finalize_session(db, it['session_id'])
        db.commit()
        db.close()
        flash(f'Hai lasciato {it["name"]}: resta svincolato.', 'info')
        return back
    if action != 'take':
        db.close()
        return back
    max_buy = _repair_params()['max_buy']
    st = _repair_state(db, uid, mid)
    if st['won_total'] >= max_buy:
        db.close()
        flash(f'Hai già fatto {max_buy} acquisti.', 'danger')
        return back
    if len(st['values'][it['role']]) <= st['pending'][it['role']]:
        db.close()
        flash(f'Non hai più giocatori da tagliare nel ruolo {it["role"]}.', 'danger')
        return back
    _repair_assign(db, it, uid, it['base_value'])
    worst = _repair_worst_final(db, uid, mid, max_buy)
    if worst < 0:
        db.rollback()
        db.close()
        flash(f'Non puoi prendere {it["name"]}: con le tue offerte aperte, nel caso peggiore finiresti a '
              f'{worst} crediti anche dopo i tagli.', 'danger')
        return back
    _repair_finalize_session(db, it['session_id'])
    db.commit()
    db.close()
    flash(f'{it["name"]} è tuo per {it["base_value"]} crediti. Ricordati di tagliare un giocatore dello stesso ruolo.',
          'success')
    return back


@app.route('/admin/riparazione/end', methods=['POST'])
@admin_required
def repair_end():
    mid = _repair_market_id()
    open_items = query_db("""SELECT COUNT(*) c FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                             WHERE s.kind='repair' AND s.market_id=?
                               AND (ai.status='tie' OR (ai.status='pending' AND ai.deadline IS NOT NULL))""",
                          [mid], one=True)['c']
    undecided = query_db("""SELECT ai.id, p.name, u.team_name FROM auction_items ai
                             JOIN auction_sessions s ON s.id=ai.session_id JOIN players p ON p.id=ai.player_id
                             JOIN nominations n ON n.player_id=ai.player_id JOIN users u ON u.id=n.user_id
                             WHERE s.kind='repair' AND s.market_id=? AND ai.status='pending' AND ai.deadline IS NULL""",
                         [mid])
    if undecided and request.form.get('force') != '1':
        flash('Decisioni mancanti sui giocatori nominati da uno solo: '
              + ', '.join(f"{r['name']} ({r['team_name']})" for r in undecided) + '.', 'danger')
        return redirect(url_for('repair_hub'))
    if open_items:
        flash(f'Ci sono ancora {open_items} aste aperte o pareggi da risolvere.', 'danger')
        return redirect(url_for('repair_hub'))
    conn, _ = _read_conn()
    missing = []
    for u in query_db("SELECT id, team_name FROM users WHERE is_admin=0 ORDER BY team_name"):
        n = sum(_repair_state(conn, u['id'], mid)['pending'].values())
        if n:
            missing.append(f"{u['team_name']} ({n})")
    if missing and request.form.get('force') != '1':
        flash('Tagli ancora da fare: ' + ', '.join(missing) + '.', 'danger')
        return redirect(url_for('repair_hub'))
    if undecided:   # chiusura forzata: chi non ha deciso lascia il giocatore
        db = get_db()
        for r in undecided:
            db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [r['id']])
        for s_ in db.execute("SELECT id FROM auction_sessions WHERE kind='repair' AND market_id=?", [mid]).fetchall():
            _repair_finalize_session(db, s_['id'])
        db.commit()
        db.close()
    for k, v in [('market_mode', 'main'), ('nomination_open', '0')]:
        set_setting(k, v)
    flash('Mercato di riparazione chiuso. Ora puoi esportare le rose aggiornate.', 'success')
    return redirect(url_for('repair_hub'))


@app.route('/riparazione/taglia', methods=['POST'])
@login_required
def repair_cut():
    if session.get('is_admin') or not _repair_mode():
        flash('Tagli non disponibili.', 'warning')
        return redirect(url_for('repair_hub'))
    uid, mid = session['user_id'], _repair_market_id()
    pid = request.form.get('player_id', '')
    db = get_db()
    acq = db.execute("""SELECT a.*, p.role, p.base_value, p.name FROM acquisitions a JOIN players p ON p.id=a.player_id
                        WHERE a.user_id=? AND a.player_id=? AND (a.market_id IS NULL OR a.market_id!=?)""",
                     [uid, int(pid) if pid.isdigit() else 0, mid]).fetchone()
    if not acq:
        db.close()
        flash('Giocatore non trovato nella tua rosa.', 'danger')
        return redirect(url_for('repair_hub'))
    st = _repair_state(db, uid, mid)
    if st['pending'][acq['role']] <= 0:
        db.close()
        flash(f'Non hai acquisti da compensare nel ruolo {acq["role"]}.', 'warning')
        return redirect(url_for('repair_hub'))
    db.execute("DELETE FROM acquisitions WHERE id=?", [acq['id']])
    db.execute("UPDATE users SET budget=budget+? WHERE id=?", [acq['base_value'], uid])
    db.execute("""INSERT INTO repair_cuts (market_id,user_id,player_id,role,value,orig_price,orig_session,orig_market)
                  VALUES (?,?,?,?,?,?,?,?)""",
               [mid, uid, acq['player_id'], acq['role'], acq['base_value'], acq['price'],
                acq['session_name'], acq['market_id']])
    worst = _repair_worst_final(db, uid, mid, _repair_params()['max_buy'])
    if worst < 0:
        db.rollback()
        db.close()
        flash(f'Taglio non possibile: con le tue offerte aperte, nel caso peggiore finiresti a {worst} crediti. '
              'Taglia un giocatore che vale di più.', 'danger')
        return redirect(url_for('repair_hub'))
    db.commit()
    db.close()
    flash(f'{acq["name"]} tagliato: recuperi {acq["base_value"]} crediti.', 'success')
    return redirect(url_for('repair_hub'))


@app.route('/riparazione/annulla-taglio', methods=['POST'])
@login_required
def repair_uncut():
    if session.get('is_admin') or not _repair_mode():
        return redirect(url_for('repair_hub'))
    uid, mid = session['user_id'], _repair_market_id()
    cid = request.form.get('cut_id', '')
    db = get_db()
    c = db.execute("SELECT * FROM repair_cuts WHERE id=? AND user_id=? AND market_id=?",
                   [int(cid) if cid.isdigit() else 0, uid, mid]).fetchone()
    if not c or db.execute("SELECT 1 FROM acquisitions WHERE player_id=?", [c['player_id']]).fetchone():
        db.close()
        flash('Taglio non annullabile.', 'warning')
        return redirect(url_for('repair_hub'))
    db.execute("""INSERT INTO acquisitions (user_id,player_id,price,session_name,market_id) VALUES (?,?,?,?,?)""",
               [uid, c['player_id'], c['orig_price'] or 0, c['orig_session'], c['orig_market']])
    db.execute("UPDATE users SET budget=budget-? WHERE id=?", [c['value'], uid])
    db.execute("DELETE FROM repair_cuts WHERE id=?", [c['id']])
    if _repair_worst_final(db, uid, mid, _repair_params()['max_buy']) < 0:
        db.rollback()
        db.close()
        flash('Non puoi annullare questo taglio: con le offerte aperte andresti sotto zero.', 'danger')
        return redirect(url_for('repair_hub'))
    db.commit()
    db.close()
    flash('Taglio annullato: il giocatore torna nella tua rosa.', 'success')
    return redirect(url_for('repair_hub'))


# ── Storico / Albo d'Oro ────────────────────────────────────────────────────

@app.route('/storico')
@login_required
def storico():
    seasons = query_db("SELECT * FROM history_seasons ORDER BY sort_order DESC")

    # Albo: conteggio trofei per presidente
    camp = query_db("""
        SELECT champion as pres, COUNT(*) as c FROM history_seasons
        WHERE champion IS NOT NULL AND champion != '' GROUP BY champion
    """)
    cup = query_db("""
        SELECT champion_cup as pres, COUNT(*) as c FROM history_seasons
        WHERE champion_cup IS NOT NULL AND champion_cup != '' GROUP BY champion_cup
    """)
    albo = {}
    for r in camp:
        albo.setdefault(r['pres'], {'camp': 0, 'cup': 0})['camp'] = r['c']
    for r in cup:
        albo.setdefault(r['pres'], {'camp': 0, 'cup': 0})['cup'] = r['c']
    albo_list = sorted(
        [{'pres': p, 'camp': v['camp'], 'cup': v['cup'], 'tot': v['camp'] + v['cup']}
         for p, v in albo.items()],
        key=lambda x: (-x['tot'], -x['camp'], x['pres'])
    )

    return render_template('history/storico.html', seasons=seasons, albo=albo_list)


@app.route('/storico/<int:season_id>')
@login_required
def storico_stagione(season_id):
    s = query_db("SELECT * FROM history_seasons WHERE id=?", [season_id], one=True)
    if not s:
        abort(404)
    standings = query_db(
        "SELECT * FROM history_standings WHERE season_id=? ORDER BY position", [season_id])
    return render_template('history/stagione.html', s=s, standings=standings)


@app.route('/statistiche')
@login_required
def statistiche():
    seasons = query_db("SELECT * FROM history_seasons")
    standings = query_db("SELECT * FROM history_standings")

    season_by_id = {s['id']: s for s in seasons}
    stats = {}

    def ensure(p):
        if p not in stats:
            stats[p] = {'pres': p, 'presenze': 0, 'camp': 0, 'cup': 0,
                        'podi': 0, 'vittorie_pos': 0, 'punti_tot': 0, 'punti_n': 0,
                        'best': None, 'worst': None, 'positions': []}
        return stats[p]

    for s in seasons:
        if s['champion']:
            ensure(s['champion'])['camp'] += 1
        if s['champion_cup']:
            ensure(s['champion_cup'])['cup'] += 1

    for r in standings:
        p = r['presidente']
        if not p:
            continue
        d = ensure(p)
        d['presenze'] += 1
        pos = r['position']
        d['positions'].append(pos)
        if pos == 1:
            d['vittorie_pos'] += 1
        if pos and pos <= 3:
            d['podi'] += 1
        if d['best'] is None or pos < d['best']:
            d['best'] = pos
        if d['worst'] is None or pos > d['worst']:
            d['worst'] = pos
        if r['points'] is not None:
            d['punti_tot'] += r['points']
            d['punti_n'] += 1

    rows = []
    for d in stats.values():
        d['trofei'] = d['camp'] + d['cup']
        d['pos_media'] = round(sum(d['positions']) / len(d['positions']), 1) if d['positions'] else None
        d['punti_media'] = round(d['punti_tot'] / d['punti_n'], 1) if d['punti_n'] else None
        rows.append(d)
    rows.sort(key=lambda x: (-x['trofei'], -x['camp'], -(x['podi']), x['pres']))

    return render_template('history/statistiche.html', rows=rows, n_stagioni=len(seasons))


@app.route('/curiosita')
@login_required
def curiosita():
    items = query_db("SELECT * FROM curiosita ORDER BY sort_order, id")

    # curiosità calcolate dai dati
    derived = []
    top_pres = query_db("""
        SELECT champion as p, COUNT(*) c FROM history_seasons
        WHERE champion IS NOT NULL GROUP BY champion ORDER BY c DESC LIMIT 1
    """, one=True)
    if top_pres:
        derived.append(('Presidente più titolato (Campionato)', f"{top_pres['p']}",
                        f"{top_pres['c']} titoli di FantaCampionato vinti."))
    top_cup = query_db("""
        SELECT champion_cup as p, COUNT(*) c FROM history_seasons
        WHERE champion_cup IS NOT NULL GROUP BY champion_cup ORDER BY c DESC LIMIT 1
    """, one=True)
    if top_cup:
        derived.append(('Re della FantaChampion', f"{top_cup['p']}",
                        f"{top_cup['c']} FantaChampion vinte."))
    rec = query_db("""
        SELECT s.season, st.team, st.presidente, st.points
        FROM history_standings st JOIN history_seasons s ON s.id=st.season_id
        WHERE st.points IS NOT NULL ORDER BY st.points DESC LIMIT 1
    """, one=True)
    if rec:
        derived.append(('Record di punti in una stagione', f"{rec['points']} punti",
                        f"{rec['team']} ({rec['presidente']}) nella stagione {rec['season']}."))

    return render_template('history/curiosita.html', items=items, derived=derived)


@app.route('/regolamento')
@login_required
def regolamento():
    html = get_setting('regolamento_html', '')
    version = get_setting('regolamento_version', '')
    return render_template('history/regolamento.html', regolamento_html=html, version=version)


# ── Admin: dati storici e regolamento ───────────────────────────────────────

@app.route('/admin/storico/load', methods=['POST'])
@admin_required
def load_history():
    import seed_history
    txt = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       'Documenti', '_regolamento_utf8.txt')
    db = get_db()
    seed_history.seed(db, regolamento_txt=txt if os.path.exists(txt) else None)
    db.close()
    flash('Dati storici e regolamento caricati con successo.', 'success')
    return redirect(url_for('admin_storico'))

@app.route('/admin/storico')
@admin_required
def admin_storico():
    seasons = query_db("""
        SELECT s.*, COUNT(st.id) as n_teams
        FROM history_seasons s LEFT JOIN history_standings st ON st.season_id=s.id
        GROUP BY s.id ORDER BY s.sort_order DESC
    """)
    return render_template('admin/storico.html', seasons=seasons)

@app.route('/admin/storico/season', methods=['POST'])
@admin_required
def save_season():
    sid = request.form.get('season_id')
    fields = ['season', 'champion', 'champion_team', 'champion_cup', 'champion_cup_team', 'note']
    vals = {f: request.form.get(f, '').strip() for f in fields}
    if not vals['season']:
        flash('Il campo "Stagione" è obbligatorio.', 'danger')
        return redirect(url_for('admin_storico'))
    if sid:
        execute_db("""UPDATE history_seasons SET season=?, champion=?, champion_team=?,
                      champion_cup=?, champion_cup_team=?, note=? WHERE id=?""",
                   [vals['season'], vals['champion'], vals['champion_team'],
                    vals['champion_cup'], vals['champion_cup_team'], vals['note'], int(sid)])
        flash('Stagione aggiornata.', 'success')
    else:
        order = request.form.get('sort_order', '0')
        execute_db("""INSERT INTO history_seasons (season, sort_order, champion, champion_team,
                      champion_cup, champion_cup_team, note) VALUES (?,?,?,?,?,?,?)""",
                   [vals['season'], int(order) if order.isdigit() else 0, vals['champion'],
                    vals['champion_team'], vals['champion_cup'], vals['champion_cup_team'], vals['note']])
        flash('Stagione aggiunta.', 'success')
    return redirect(url_for('admin_storico'))

@app.route('/admin/storico/season/<int:sid>/delete', methods=['POST'])
@admin_required
def delete_season(sid):
    execute_db("DELETE FROM history_standings WHERE season_id=?", [sid])
    execute_db("DELETE FROM history_seasons WHERE id=?", [sid])
    flash('Stagione eliminata.', 'success')
    return redirect(url_for('admin_storico'))

@app.route('/admin/storico/season/<int:sid>/standings', methods=['GET', 'POST'])
@admin_required
def edit_standings(sid):
    s = query_db("SELECT * FROM history_seasons WHERE id=?", [sid], one=True)
    if not s:
        abort(404)
    if request.method == 'POST':
        rows = request.form.get('standings_data', '').strip()
        db = get_db()
        db.execute("DELETE FROM history_standings WHERE season_id=?", [sid])
        pos = 0
        for line in rows.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [x.strip() for x in line.split('|')]
            team = parts[0] if len(parts) > 0 else ''
            pres = parts[1] if len(parts) > 1 else ''
            pts = parts[2] if len(parts) > 2 else ''
            if not team:
                continue
            pos += 1
            db.execute("INSERT INTO history_standings (season_id, position, team, presidente, points) VALUES (?,?,?,?,?)",
                       [sid, pos, team, pres, int(pts) if pts.isdigit() else None])
        db.commit()
        db.close()
        flash('Classifica salvata.', 'success')
        return redirect(url_for('admin_storico'))
    standings = query_db("SELECT * FROM history_standings WHERE season_id=? ORDER BY position", [sid])
    return render_template('admin/standings_edit.html', s=s, standings=standings)

@app.route('/admin/regolamento', methods=['GET', 'POST'])
@admin_required
def admin_regolamento():
    if request.method == 'POST':
        set_setting('regolamento_html', request.form.get('regolamento_html', ''))
        set_setting('regolamento_version', request.form.get('regolamento_version', '').strip())
        flash('Regolamento aggiornato.', 'success')
        return redirect(url_for('admin_regolamento'))
    html = get_setting('regolamento_html', '')
    version = get_setting('regolamento_version', '')
    return render_template('admin/regolamento_edit.html', regolamento_html=html, version=version)

@app.route('/admin/curiosita', methods=['GET', 'POST'])
@admin_required
def admin_curiosita():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add':
            execute_db("INSERT INTO curiosita (title, value, detail, sort_order) VALUES (?,?,?,?)",
                       [request.form.get('title', '').strip(), request.form.get('value', '').strip(),
                        request.form.get('detail', '').strip(),
                        query_db("SELECT COALESCE(MAX(sort_order),0)+1 c FROM curiosita", one=True)['c']])
            flash('Curiosità aggiunta.', 'success')
        elif action == 'delete':
            execute_db("DELETE FROM curiosita WHERE id=?", [request.form.get('id')])
            flash('Curiosità eliminata.', 'success')
        return redirect(url_for('admin_curiosita'))
    items = query_db("SELECT * FROM curiosita ORDER BY sort_order, id")
    return render_template('admin/curiosita_edit.html', items=items)


if __name__ == '__main__':
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)
