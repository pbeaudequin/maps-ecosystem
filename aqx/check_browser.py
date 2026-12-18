"""Browser contract and screenshots using an isolated registry and proxy headers.

Run: PYTHONPATH=stacks/tiles:stacks/aqx python3 stacks/aqx/check_browser.py
Requires Playwright with Chromium. Outputs only disposable fixture identities.
"""
import json
from pathlib import Path
import tempfile
import threading

from playwright.sync_api import sync_playwright
import aqx_access
import server


def main():
    output = Path('/tmp/aqx-evidence')
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        aqx_access.DB_PATH = Path(temporary) / 'access.sqlite'
        aqx_access.initialize()
        aqx_access.import_legacy('pixel-placeholder-' * 4)
        http = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        server.ORIGIN = f'http://127.0.0.1:{http.server_port}'
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(extra_http_headers={'Remote-User': 'demo'})
                page = context.new_page()
                page.goto(server.ORIGIN)
                page.screenshot(path=str(output / 'onboarding-desktop.png'), full_page=True)
                page.set_viewport_size({'width': 390, 'height': 844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(output / 'onboarding-mobile.png'), full_page=True)
                page.get_by_label('Votre nom ou pseudo').fill('Camille · Android')
                with page.expect_download() as event:
                    page.get_by_role('button', name='AlpineQuest · Télécharger mon AQX').click()
                assert event.value.suggested_filename == 'b8n.aqx'
                assert len(aqx_access.list_accesses()) == 2
                page.get_by_label('Votre nom ou pseudo').fill('Camille · iPhone')
                with page.expect_download() as event:
                    page.get_by_role('button', name='Cartograph · Télécharger mon Online Map').click()
                assert event.value.suggested_filename == 'b8n.onlinemap'
                definition = json.loads(Path(event.value.path()).read_text())
                assert len(definition['maps']) == 2
                token = definition['maps'][0]['headers'][0]['value'].removeprefix('Bearer ')
                assert aqx_access.lookup(token) is not None
                assert len(aqx_access.list_accesses()) == 3
                context.set_extra_http_headers({'Remote-User': 'test-admin', 'Remote-Groups': 'admins'})
                page.goto(server.ORIGIN + '/admin')
                page.screenshot(path=str(output / 'admin-mobile.png'), full_page=True)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                card = page.get_by_role('row').filter(has_text='Camille').first
                assert not card.get_by_role('textbox').is_visible()
                closed_height = card.bounding_box()['height']
                card.locator('summary').click()
                assert card.get_by_role('textbox').is_visible()
                assert card.bounding_box()['height'] > closed_height
                card.locator('summary').click()
                assert not card.get_by_role('textbox').is_visible()
                card.locator('summary').focus()
                page.keyboard.press('Enter')
                assert card.get_by_role('textbox').is_visible()
                page.screenshot(path=str(output / 'rename-menu-mobile.png'), full_page=True)
                card.get_by_role('textbox').fill('Camille · Cartograph iPhone')
                card.get_by_role('button', name='Renommer', exact=False).click()
                card = page.get_by_role('row').filter(has_text='Camille · Cartograph iPhone')
                assert card.count() == 1
                assert aqx_access.lookup(token) is not None
                assert not card.get_by_role('textbox').is_visible()
                card.get_by_role('button', name='Désactiver l’accès de Camille · Cartograph iPhone').click()
                assert card.get_by_text('Désactivé', exact=False).count() == 1
                assert aqx_access.lookup(token) is None
                page.set_viewport_size({'width': 1280, 'height': 900})
                page.screenshot(path=str(output / 'admin-desktop.png'), full_page=True)
                browser.close()
            print('PASS: desktop/mobile layout, actual AQX + Online Map downloads, admin rename preserves access then disable revokes it; /tmp/aqx-evidence')
        finally:
            http.shutdown()
            http.server_close()


if __name__ == '__main__':
    main()
