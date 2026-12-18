"""Small, proxy-authenticated map onboarding and access administration."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape
import hmac
import os
import re
import secrets
import sqlite3
from urllib.parse import parse_qs, urlsplit

import aqx_access
import geoip
from generate_aqx import render_aqx
from generate_onlinemap import render_onlinemap

CSRF_SECRET = secrets.token_bytes(32)
ORIGIN = os.getenv('AQX_PUBLIC_ORIGIN', 'http://localhost:18084')
TILES_ORIGIN = escape(os.getenv('TILES_PUBLIC_ORIGIN', 'http://localhost:18082').rstrip('/'), quote=True)
GRAFANA_ORIGIN = escape(os.getenv('GRAFANA_PUBLIC_ORIGIN', 'https://grafana.example.invalid').rstrip('/'), quote=True)
STYLE = '''*{box-sizing:border-box}body{margin:0;background:#f4f6f2;color:#203329;font:17px/1.6 system-ui,sans-serif}main{max-width:820px;margin:48px auto;padding:28px}header{color:#52705a;font-size:14px;letter-spacing:.12em;text-transform:uppercase}h1{font-size:clamp(30px,6vw,46px);line-height:1.15;letter-spacing:-.03em}h2{font-size:23px}section,article{background:white;border:1px solid #dce4da;border-radius:16px;padding:24px;margin:24px 0}label{display:block;font-weight:600}input{display:block;width:100%;padding:14px;border:1px solid #9bac9d;border-radius:8px;font:inherit;margin:8px 0 18px}button{background:#28563d;color:white;padding:13px 20px;margin:6px 8px 6px 0;border:0;border-radius:8px;font:inherit;cursor:pointer}button.danger{background:#8a3535}a{color:#28563d}small,.muted{color:#586b5c}dl{display:grid;grid-template-columns:1fr 1fr;gap:8px}dt{color:#586b5c}dd{margin:0;overflow-wrap:anywhere}.status{font-weight:600}.table-wrap{overflow-x:auto;background:white;border:1px solid #dce4da;border-radius:12px;margin:24px 0}table{border-collapse:collapse;width:100%;min-width:1050px;font-size:14px}th,td{text-align:left;padding:14px 16px;vertical-align:top;border-bottom:1px solid #e4e9e1}th{background:#e9efe5;white-space:nowrap}td small{display:block}td:first-child{position:relative;min-width:230px;padding-right:50px}.rename-menu>summary{position:absolute;top:10px;right:12px;list-style:none;cursor:pointer;border:1px solid #dce4da;border-radius:6px;padding:0 10px;font-size:22px;line-height:32px;color:#28563d}.rename-menu>summary::-webkit-details-marker{display:none}.rename-menu>summary:focus-visible{outline:2px solid #28563d;outline-offset:2px}.rename-menu[open]>summary{background:#e9efe5}.rename-menu form{padding-top:12px}.rename-menu input{padding:9px;margin-bottom:8px}td button{font-size:14px;padding:9px 12px}main.wide{max-width:1500px}.ip{font-family:monospace;white-space:nowrap}footer{font-size:14px;color:#586b5c}ul,ol{padding-left:24px}@media(max-width:540px){main{margin:12px auto;padding:16px}section,article{padding:18px}dl{grid-template-columns:1fr}dd{margin-bottom:8px}}'''


def csrf(user):
    return hmac.digest(CSRF_SECRET, user.encode(), 'sha256').hex()


def page(title, content, wide=False):
    return (f'<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)} · b8n</title><style>{STYLE}</style><main class="{'wide' if wide else ''}"><header>b8n · Vos cartes</header>{content}<footer>Usage personnel · Ne partagez pas vos fichiers de cartes. <a href="{TILES_ORIGIN}/">Sources et attributions</a></footer></main></html>').encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # No form contents, credential headers or URL query strings in access logs.
        pass

    def send(self, status, content=b'', content_type='text/html; charset=utf-8', extra=None):
        self.send_response(status)
        for key, value in {
            'Content-Type': content_type, 'Content-Length': str(len(content)),
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
            'Referrer-Policy': 'same-origin',
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            **(extra or {}),
        }.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(content)

    def identity(self, admin=False):
        # The dedicated Traefik ForwardAuth middleware overwrites both headers.
        user = self.headers.get('Remote-User', '')
        groups = self.headers.get('Remote-Groups', '').split(',')
        if not user:
            self.send(401, page('Connexion nécessaire', '<h1>Connexion nécessaire</h1>'))
            return None
        if admin and 'admins' not in [group.strip() for group in groups]:
            self.send(403, page('Accès réservé', '<h1>Administration réservée</h1><p>Connectez-vous avec votre compte administrateur.</p>'))
            return None
        return user

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/healthz':
            try:
                with aqx_access.connect() as db:
                    db.execute('SELECT id FROM accesses LIMIT 1').fetchone()
                self.send(200, b'ok', 'text/plain')
            except sqlite3.Error:
                self.send(503, b'unavailable', 'text/plain')
            return
        if path not in ('/', '/admin', '/admin/'):
            self.send(404)
            return
        user = self.identity(admin=path.startswith('/admin'))
        if user is None:
            return
        if path == '/':
            self.send(200, page('Vos cartes dans AlpineQuest et Cartograph', f'''
<h1>Vos cartes dans AlpineQuest et Cartograph</h1>
<p>Un fichier à importer pour retrouver les fonds topographiques et les pentes de b8n dans votre application : AlpineQuest sur Android ou Cartograph Maps 3 sur Android et iPhone.</p>
<section><h2>1. Téléchargez votre accès personnel</h2>
<p>Indiquez votre nom ou un pseudo reconnaissable. Aucun compte personnel à créer.</p>
<form action="/download" method="post"><input type="hidden" name="csrf" value="{csrf(user)}">
<label for="name">Votre nom ou pseudo</label><input id="name" name="name" autocomplete="name" maxlength="80" required placeholder="Ex. Camille · Pixel">
<button type="submit" name="format" value="aqx">AlpineQuest · Télécharger mon AQX</button>
<button type="submit" name="format" value="cartograph">Cartograph · Télécharger mon Online Map</button></form>
<p><small>Le nom déclaré, la dernière adresse IP, les dates d’utilisation, les couches consultées et les volumes servis sont conservés pour gérer les accès. Les zones de cartes téléchargées sont mesurées sur une grille d’environ 25 à 40 km et conservées 400 jours. Elles ne représentent pas votre position réelle. Chaque téléchargement crée un accès distinct, désactivable individuellement. Choisissez un nom unique pour chaque installation (ex. Camille · iPhone).</small></p></section>
<section><h2>2. Importez le fichier dans votre application</h2><h3>AlpineQuest · Android</h3><ol><li>Sur votre téléphone Android, téléchargez le fichier <strong>.AQX</strong>.</li><li>Ouvrez-le depuis les téléchargements et choisissez <strong>AlpineQuest</strong>. Vous pouvez aussi le placer dans le dossier des cartes de l’application.</li><li>Sélectionnez le fond <strong>b8n — IGN + Sorbetto + pentes</strong>, puis ouvrez une carte avec une connexion Internet.</li><li>Activez le calque <strong>Terrain avalancheux ATHM</strong> si vous le souhaitez.</li></ol>
<p>La première carte reçue confirme que votre accès fonctionne. Si le téléchargement ne démarre pas, vérifiez le champ ci-dessus avant de réessayer.</p>
<h3>Cartograph Maps 3 · Android et iPhone</h3><ol><li>Téléchargez le fichier <strong>b8n.onlinemap</strong> avec le bouton Cartograph.</li><li>Depuis vos téléchargements, ouvrez ou partagez le fichier avec <strong>Cartograph Maps 3</strong>.</li><li>Dans les cartes disponibles, ouvrez le dossier <strong>B8N</strong> et sélectionnez <strong>b8n — IGN + Sorbetto + pentes</strong>.</li><li>Pour ajouter <strong>Terrain avalancheux ATHM</strong> par-dessus le fond, utilisez la superposition des cartes (fonction Pro).</li></ol><p>La configuration contient déjà votre accès personnel. Aucun jeton à recopier.</p></section>
<section><h2>Avant de partir</h2><p>Les cartes couvrent la France et plusieurs pays voisins, selon les sources disponibles. Les couches de pentes et ATHM décrivent le terrain ; elles ne remplacent pas le bulletin avalanche.</p><p>Pour un usage hors connexion, téléchargez votre zone dans votre application avant le départ. Dans Cartograph, le téléchargement des tuiles nécessite la version Pro. Le cache du serveur ne rend pas votre téléphone autonome.</p><p>Gardez vos fichiers AQX et Online Map privés : une copie utilise le même accès. Un accès désactivé ne peut plus télécharger de cartes ; les cartes déjà enregistrées sur le téléphone restent disponibles.</p></section>'''))
            return
        try:
            accesses = aqx_access.list_accesses()
        except sqlite3.Error:
            self.send(503, page('Indisponible', '<h1>Registre temporairement indisponible</h1>'))
            return
        locations = geoip.lookup_many(access['last_ip'] for access in accesses)
        rows = []
        for access in accesses:
            status = 'Désactivé' if not access['enabled'] else 'Utilisé' if access['first_used_at'] else 'Jamais utilisé'
            action = 'disable' if access['enabled'] else 'enable'
            label = 'Désactiver' if access['enabled'] else 'Réactiver'
            rows.append(f'''<tr><td><strong>{escape(access['name'])}</strong><small>Accès #{access['id']}</small><small>Créé : {escape(access['created_at'])}</small>
<details class="rename-menu"><summary aria-label="Renommer l’accès #{access['id']}">⋮</summary><form action="/admin/{access['id']}/rename" method="post"><input type="hidden" name="csrf" value="{csrf(user)}"><label for="name-{access['id']}">Nom de l’accès #{access['id']}</label><input id="name-{access['id']}" name="name" value="{escape(access['name'], quote=True)}" maxlength="80" required><button aria-label="Renommer l’accès #{access['id']}">Renommer</button></form></details></td>
<td class="status">{status}</td><td>{escape(access['last_used_at'] or '—')}<small>Première : {escape(access['first_used_at'] or '—')}</small></td>
<td class="ip">{escape(access['last_ip'] or '—')}<small style="font-family:system-ui;white-space:normal">{escape(locations[access['last_ip']])}</small></td><td><a href="{GRAFANA_ORIGIN}/d/aqx-usage?var-key={access['id']}">Voir les statistiques</a></td>
<td><form action="/admin/{access['id']}/{action}" method="post"><input type="hidden" name="csrf" value="{csrf(user)}"><button class="{'danger' if action == 'disable' else ''}" aria-label="{label} l’accès de {escape(access['name'], quote=True)}">{label}</button></form><form action="/admin/{access['id']}/delete" method="post" onsubmit="return confirm('Supprimer définitivement l’accès de {escape(access['name'], quote=True)} ? Cette action est irréversible.')"><input type="hidden" name="csrf" value="{csrf(user)}"><button class="danger" aria-label="Supprimer définitivement l’accès de {escape(access['name'], quote=True)}">Supprimer</button></form></td></tr>''')
        table = '<div class="table-wrap" tabindex="0" role="region" aria-label="Tableau des accès"><table><thead><tr><th scope="col">Nom / installation</th><th scope="col">État</th><th scope="col">Dernière activité (UTC)</th><th scope="col">Dernière IP · localisation estimée</th><th scope="col">Usage</th><th scope="col">Action</th></tr></thead><tbody>' + (''.join(rows) or '<tr><td colspan="6">Aucun accès pour le moment.</td></tr>') + '</tbody></table></div>'
        self.send(200, page('Administration des accès', '<h1>Accès aux cartes</h1><p>Un accès par téléchargement. Les noms sont déclaratifs. Les statistiques comptent les requêtes réussies reçues par Tiles, y compris celles servies depuis son cache. La dernière IP correspond au dernier accès réussi (mise à jour sous 30 secondes). La localisation GeoIP est approximative : elle peut indiquer la sortie d’un opérateur ou d’un VPN, et non la commune réelle. <a href="https://db-ip.com">IP Geolocation by DB-IP</a>.</p><p><a href="/">Ouvrir la page de téléchargement</a> · <a href="' + GRAFANA_ORIGIN + '/d/aqx-usage">Statistiques et carte d’usage</a></p>' + table, wide=True))

    def do_POST(self):
        path = urlsplit(self.path).path
        match = re.fullmatch(r'/admin/([1-9][0-9]*)/(enable|disable|rename|delete)', path)
        if path != '/download' and not match:
            self.send(404)
            return
        user = self.identity(admin=bool(match))
        if user is None:
            return
        if self.headers.get('Origin') not in (None, ORIGIN) or self.headers.get('Sec-Fetch-Site') == 'cross-site':
            self.send(403)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2048 or self.headers.get('Content-Type', '').split(';')[0] != 'application/x-www-form-urlencoded':
                raise ValueError()
            fields = parse_qs(self.rfile.read(length).decode('utf-8'), max_num_fields=5)
        except (ValueError, UnicodeError):
            self.send(400)
            return
        if not hmac.compare_digest(fields.get('csrf', [''])[0].encode('utf-8'), csrf(user).encode('ascii')):
            self.send(403)
            return
        try:
            if match:
                if match[2] == 'rename':
                    changed = aqx_access.rename(int(match[1]), fields.get('name', [''])[0])
                elif match[2] == 'delete':
                    changed = aqx_access.delete(int(match[1]))
                else:
                    changed = aqx_access.set_enabled(int(match[1]), match[2] == 'enable')
                if not changed:
                    self.send(404)
                    return
                self.send(303, extra={'Location': '/admin'})
                return
            name = fields.get('name', [''])[0]
            format_name = fields.get('format', ['aqx'])[0]
            if format_name not in ('aqx', 'cartograph'):
                self.send(400)
                return
            token = aqx_access.issue(name, 'cartograph' if format_name == 'cartograph' else 'alpinequest')
            if format_name == 'cartograph':
                content, filename = render_onlinemap(token), 'b8n.onlinemap'
            else:
                content, filename = render_aqx(token), 'b8n.aqx'
            self.send(200, content, 'application/octet-stream',
                      {'Content-Disposition': f'attachment; filename="{filename}"'})
        except aqx_access.DuplicateName:
            back = '/admin' if match else '/'
            self.send(409, page('Nom déjà utilisé', f'<h1>Ce nom est déjà utilisé</h1><p>Choisissez un nom différent pour cette installation, même si l’autre accès est désactivé. Vous pouvez demander à l’administrateur de renommer un accès existant.</p><a href="{back}">Revenir au formulaire</a>'))
        except ValueError:
            back = '/admin' if match else '/'
            self.send(400, page('Nom manquant', f'<h1>Indiquez votre nom ou pseudo</h1><p>Entre 1 et 80 caractères.</p><a href="{back}">Revenir au formulaire</a>'))
        except sqlite3.Error:
            self.send(503, page('Indisponible', '<h1>Réessayez dans un instant</h1>'))


class Server(ThreadingHTTPServer):
    # Accept a burst of simultaneous device onboarding requests.
    request_queue_size = 32


if __name__ == '__main__':
    Server(('0.0.0.0', 8000), Handler).serve_forever()
