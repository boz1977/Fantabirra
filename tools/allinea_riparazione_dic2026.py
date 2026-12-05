"""Allinea le rose dell'app a quelle ufficiali di leghe.fantacalcio.it (riparazione dicembre 2026)
e chiude il mercato di riparazione.

Uso (dalla cartella del progetto, su PythonAnywhere):
    python3 tools/allinea_riparazione_dic2026.py            # prova: mostra cosa cambierebbe, non salva
    python3 tools/allinea_riparazione_dic2026.py --apply    # applica e chiude il mercato

Regole usate per i crediti (come nel mercato di riparazione):
- giocatore tolto che era un acquisto di questo mercato: si annulla l'acquisto, torna il prezzo pagato;
- giocatore tolto della rosa precedente: è un taglio, si recupera la quotazione attuale;
- giocatore aggiunto: acquisto di questo mercato al prezzo del sito ufficiale;
- prezzo corretto su un acquisto di questo mercato: si paga/recupera la differenza.
Ogni operazione controlla prima che la situazione sia quella attesa; se no non salva niente.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402

OPS = [
    # (azione, squadra, id giocatore, prezzo, nome[, prezzo attuale nell'app])
    ('remove', 'Atletico Codroipo PM', 7615, 1, 'Drobnic'),
    ('remove', 'Atletico Codroipo PM', 7604, 1, 'Maye'),
    ('remove', 'Atletico Codroipo PM', 5007, 1, 'Ilic'),
    ('remove', 'Atletico Codroipo PM', 7575, 1, 'Mout'),
    ('remove', 'Atletico Codroipo PM', 7568, 1, 'De Martis'),
    ('remove', 'Lord Cavallo FC', 7268, 5, 'Rodriguez Ju.'),
    ('remove', 'Red Cull Salisbullo', 6990, 5, 'Veiga D.'),
    ('add', 'Atletico Codroipo PM', 5498, 12, 'Casale'),
    ('add', 'Atletico Codroipo PM', 7610, 9, 'Birligea'),
    ('add', 'Lord Cavallo FC', 6990, 7, 'Veiga D.'),
    ('price', 'Atletico Codroipo PM', 795, 11, 'El Shaarawy', 10),
    ('price', 'Atletico Codroipo PM', 6680, 10, 'Karlstrom', 9),
    ('price', 'Atletico Gufo', 6020, 12, 'Ellertsson', 13),
    ('price', 'Horto Muso', 6047, 9, 'Ehizibue', 8),
]
SESSION_NAME = 'Allineamento Fantacalcio'


class Stop(Exception):
    pass


def main(apply):
    db = A.get_db()
    mid = int(A.get_setting('rip_market_id', '0') or 0)
    if A.get_setting('market_mode', 'main') != 'repair' or not mid:
        raise Stop('Il mercato di riparazione non è in corso.')
    users = {u['team_name'].strip().lower(): u for u in db.execute(
        "SELECT id, team_name, budget FROM users WHERE is_admin=0").fetchall()}
    before = {u['id']: u['budget'] for u in users.values()}

    def uid_of(team):
        u = users.get(team.lower())
        if not u:
            raise Stop(f'Squadra non trovata: {team}')
        return u['id']

    def acq_of(uid, pid):
        return db.execute("""SELECT a.*, p.base_value, p.role, p.name FROM acquisitions a
                             JOIN players p ON p.id=a.player_id WHERE a.user_id=? AND a.player_id=?""",
                          [uid, pid]).fetchone()

    db.execute("BEGIN IMMEDIATE")
    try:
        for op in OPS:
            kind, team, pid, price, name = op[:5]
            uid = uid_of(team)
            if kind == 'remove':
                a = acq_of(uid, pid)
                if not a or a['price'] != price:
                    raise Stop(f'{name}: atteso in {team} a {price}, trovato {dict(a) if a else "niente"}')
                db.execute("DELETE FROM acquisitions WHERE id=?", [a['id']])
                if a['market_id'] == mid:
                    db.execute("UPDATE users SET budget=budget+? WHERE id=?", [a['price'], uid])
                    print(f'  {team}: tolto {name} (acquisto annullato, tornano {a["price"]})')
                else:
                    db.execute("UPDATE users SET budget=budget+? WHERE id=?", [a['base_value'], uid])
                    db.execute("""INSERT INTO repair_cuts (market_id,user_id,player_id,role,value,orig_price,
                                  orig_session,orig_market) VALUES (?,?,?,?,?,?,?,?)""",
                               [mid, uid, pid, a['role'], a['base_value'], a['price'], a['session_name'], a['market_id']])
                    print(f'  {team}: tagliato {name} (recupera la quotazione {a["base_value"]})')
            elif kind == 'add':
                other = db.execute("SELECT user_id FROM acquisitions WHERE player_id=?", [pid]).fetchone()
                if other:
                    raise Stop(f'{name} è ancora in una rosa (utente {other["user_id"]})')
                db.execute("""INSERT INTO acquisitions (user_id,player_id,price,session_name,market_id)
                              VALUES (?,?,?,?,?)""", [uid, pid, price, SESSION_NAME, mid])
                db.execute("UPDATE users SET budget=budget-? WHERE id=?", [price, uid])
                print(f'  {team}: aggiunto {name} a {price}')
            elif kind == 'price':
                old = op[5]
                a = acq_of(uid, pid)
                if not a or a['price'] != old:
                    raise Stop(f'{name}: atteso in {team} a {old}, trovato {dict(a) if a else "niente"}')
                db.execute("UPDATE acquisitions SET price=? WHERE id=?", [price, a['id']])
                db.execute("""UPDATE auction_items SET final_price=? WHERE player_id=? AND winner_id=? AND status='sold'
                              AND session_id IN (SELECT id FROM auction_sessions WHERE kind='repair' AND market_id=?)""",
                           [price, pid, uid, mid])
                if a['market_id'] == mid:
                    db.execute("UPDATE users SET budget=budget-? WHERE id=?", [price - old, uid])
                print(f'  {team}: {name} da {old} a {price}'
                      + ('' if a['market_id'] == mid else ' (rosa precedente: budget invariato)'))

        # chiusura del mercato: chi non ha deciso sui nominati da uno solo li lascia
        open_items = db.execute("""SELECT COUNT(*) c FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                                   WHERE s.kind='repair' AND s.market_id=?
                                     AND (ai.status='tie' OR (ai.status='pending' AND ai.deadline IS NOT NULL))""",
                                [mid]).fetchone()['c']
        if open_items:
            raise Stop(f'Ci sono ancora {open_items} aste aperte o pareggi.')
        und = db.execute("""SELECT ai.id, p.name FROM auction_items ai JOIN auction_sessions s ON s.id=ai.session_id
                            JOIN players p ON p.id=ai.player_id
                            WHERE s.kind='repair' AND s.market_id=? AND ai.status='pending'""", [mid]).fetchall()
        for r in und:
            db.execute("UPDATE auction_items SET status='unsold' WHERE id=?", [r['id']])
            print(f'  non deciso, resta svincolato: {r["name"]}')
        for s in db.execute("SELECT id FROM auction_sessions WHERE kind='repair' AND market_id=?", [mid]).fetchall():
            A._repair_finalize_session(db, s['id'])

        # controlli finali
        print('\nSquadra                  giocatori  budget prima -> dopo')
        bad = []
        for u in sorted(users.values(), key=lambda u: u['team_name'].lower()):
            n = db.execute("SELECT COUNT(*) c FROM acquisitions WHERE user_id=?", [u['id']]).fetchone()['c']
            b = db.execute("SELECT budget FROM users WHERE id=?", [u['id']]).fetchone()['budget']
            mark = '' if before[u['id']] == b else '  *'
            print(f'  {u["team_name"]:<24}{n:>5}   {before[u["id"]]:>6} -> {b}{mark}')
            if n != 25 or b < 0:
                bad.append(u['team_name'])
        if bad:
            print('\nATTENZIONE, rose non da 25 o budget negativo: ' + ', '.join(bad))

        if apply:
            for k, v in [('market_mode', 'main'), ('nomination_open', '0'), ('rip_free_buy', '0')]:
                db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", [k, v])
            db.commit()
            print('\nFATTO: rose allineate e mercato di riparazione chiuso.')
        else:
            db.rollback()
            print('\nPROVA: niente salvato. Per applicare: aggiungi --apply')
    except Stop:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == '__main__':
    try:
        with A.app.app_context():
            main('--apply' in sys.argv)
    except Stop as e:
        print('FERMATO, niente salvato:', e)
        sys.exit(1)
