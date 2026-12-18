import http.client
import server
import threading
import unittest

class OnboardingContract(unittest.TestCase):
    def test_home_is_documentation_not_a_shared_credential(self):
        http_server = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http_server.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection(*http_server.server_address, timeout=3)
            conn.request('GET', '/', headers={'Remote-User': 'demo'})
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, 200)
            self.assertIn('text/html', response.getheader('Content-Type'))
            self.assertIn(b'name="name"', body)
            self.assertNotIn(b'Authorization: Bearer', body)
        finally:
            http_server.shutdown()
            http_server.server_close()
