"""Command palette browser contract, using the existing deterministic map fixture."""
import unittest
import sys
import os
from pathlib import Path
from multiple_traces import MultipleTraces
from playwright.sync_api import expect


class CommandPalette(MultipleTraces):
    # Reuse fixture setup, not the inherited regression cases.
    def respond(self, route):
        if '/bra/latest?' in route.request.url:
            return route.fulfill(json=getattr(self, 'bulletin', {
                'massif': 'Mercantour',
                'bulletin': {'pdf_url': '/bra/source/2026/11/14/pdf/Mercantour.pdf',
                             'valid_until': '2026-11-15T18:00:00'}
            }))
        return super().respond(route)

    def capture(self, name):
        directory=os.environ.get('MAPS_EVIDENCE')
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(Path(directory)/name))

    def palette(self, query=''):
        self.page.keyboard.press('Control+k')
        expect(self.page.locator('#command-dialog')).to_be_visible()
        expect(self.page.locator('#command-query')).to_be_focused()
        self.page.locator('#command-query').fill(query)

    def test_commands_keyboard_and_trace_preservation(self):
        self.open()
        self.page.keyboard.press('w')
        self.page.mouse.click(400, 300)
        expect(self.page.locator('.trace-vertex')).to_have_count(1)
        self.palette('gpx')
        expect(self.page.get_by_role('option', name='Exporter la trace en GPX')).to_have_attribute('aria-disabled', 'true')
        self.page.keyboard.press('Escape')
        expect(self.page.locator('#trace-toolbar')).to_be_visible()
        self.page.mouse.click(500, 400)
        expect(self.page.locator('.trace-vertex')).to_have_count(2)
        self.palette('terminer')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#trace-toolbar')).to_be_hidden()
        self.palette('terrain')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#athm-toggle')).to_be_checked()
        self.palette('terrain')
        expect(self.page.get_by_role('option', name='Masquer le terrain avalancheux')).to_be_visible()
        self.page.keyboard.press('Escape')
        self.palette('zzzzzz')
        expect(self.page.locator('#command-empty')).to_be_visible()
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#command-dialog')).to_be_visible()

    def test_help_focus_and_input_guards(self):
        self.open()
        self.page.locator('#menu-toggle').click()
        self.page.locator('#commands-toggle').click()
        self.page.locator('#command-query').fill('raccourcis')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#shortcuts-dialog')).to_be_visible()
        expect(self.page.locator('#shortcuts-dialog')).to_contain_text('Maj + glisser')
        expect(self.page.locator('#shortcuts-dialog')).to_contain_text('⌘ + Maj + flèches')
        expect(self.page.locator('#shortcuts-dialog')).to_contain_text('Déplacer la carte d’une demi-vue')
        self.capture('shortcuts-desktop.png')
        self.page.keyboard.press('Escape')
        expect(self.page.locator('#commands-toggle')).to_be_focused()
        self.page.locator('#trace-name').focus()
        self.page.keyboard.type('?w/c')
        expect(self.page.locator('#shortcuts-dialog')).to_be_hidden()
        expect(self.page.locator('#command-dialog')).to_be_hidden()
        self.page.locator('#map').focus()
        self.page.keyboard.press('?')
        expect(self.page.locator('#shortcuts-dialog')).to_be_visible()
        self.page.keyboard.press('w')
        expect(self.page.locator('#trace-toolbar')).to_be_hidden()
        self.page.keyboard.press('Escape')
        self.page.keyboard.press('Meta+k')
        expect(self.page.locator('#command-dialog')).to_be_visible()

    def test_bera_pdf_and_unavailable_zone(self):
        self.open()
        self.page.context.route('**/bra/source/**', lambda route: route.fulfill(content_type='text/html', body='<title>PDF route fixture</title>'))
        self.palette('bera')
        option=self.page.get_by_role('option', name='Ouvrir le BERA PDF de cette zone')
        expect(option).to_contain_text('Mercantour')
        self.capture('bera-command-desktop.png')
        with self.page.expect_popup() as popup:
            self.page.keyboard.press('Enter')
        self.assertIn('/bra/source/2026/11/14/pdf/Mercantour.pdf', popup.value.url)
        popup.value.close()
        self.bulletin={'massif': None, 'bulletin': None}
        self.palette('bera')
        expect(option).to_have_attribute('aria-disabled', 'true')
        expect(option).to_contain_text('Hors des massifs BRA français')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#command-dialog')).to_be_visible()

    def test_mobile_layout_and_keyboard_navigation(self):
        self.page.set_viewport_size({'width': 390, 'height': 844})
        self.open()
        self.palette('')
        self.capture('commands-mobile.png')
        self.page.keyboard.press('ArrowDown')
        self.page.keyboard.press('ArrowUp')
        expect(self.page.locator('#command-query')).to_have_attribute('aria-activedescendant', 'command-place')
        self.page.keyboard.press('Tab')
        self.page.keyboard.press('Tab')
        expect(self.page.locator('#command-query')).to_be_focused()
        self.assertTrue(self.page.locator('#command-dialog').evaluate('(e) => e.getBoundingClientRect().width <= innerWidth'))

    def test_action_handoffs_and_download(self):
        self.open()
        self.palette('lieu')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('#place-query')).to_be_focused()
        self.page.keyboard.press('Escape')
        self.palette('importer')
        with self.page.expect_file_chooser():
            self.page.keyboard.press('Enter')
        expect(self.page.locator('#command-dialog')).to_be_hidden()
        self.page.locator('#map').focus()
        self.page.keyboard.press('w')
        self.page.mouse.click(400,300)
        expect(self.page.locator('.trace-vertex')).to_have_count(1)
        self.page.mouse.click(500,400)
        expect(self.page.locator('.trace-vertex')).to_have_count(2)
        expect(self.page.locator('#trace-export')).to_be_enabled()
        self.page.keyboard.press('Escape')
        self.palette('exporter')
        with self.page.expect_download() as download:
            self.page.keyboard.press('Enter')
        self.assertTrue(download.value.suggested_filename.endswith('.gpx'))
        self.palette('calques')
        self.page.keyboard.press('Enter')
        expect(self.page.locator('[data-section=layers]')).to_be_visible()

    def test_bera_errors_and_unsafe_pdf_are_disabled(self):
        self.open()
        self.page.route('**/bra/latest?*', lambda route: route.fulfill(status=503, body='Unavailable'))
        self.palette('bera')
        option=self.page.get_by_role('option', name='Ouvrir le BERA PDF de cette zone')
        expect(option).to_contain_text('Bulletin indisponible')
        expect(option).to_have_attribute('aria-disabled','true')
        self.page.keyboard.press('Escape')
        self.page.unroute('**/bra/latest?*')
        self.bulletin={'massif':'Mercantour','bulletin':{'pdf_url':'https://example.org/untrusted.pdf'}}
        self.palette('bera')
        expect(option).to_contain_text('aucun PDF disponible')
        expect(option).to_have_attribute('aria-disabled','true')


if __name__ == '__main__':
    suite=unittest.TestSuite(CommandPalette(name) for name in CommandPalette.__dict__ if name.startswith('test_'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
