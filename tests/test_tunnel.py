import unittest

from tunnel import extract_cloudflared_url, extract_ngrok_url


class TunnelTests(unittest.TestCase):
    def test_extract_cloudflared_url(self):
        line = "2026-12-16T20:00:00Z INF |  https://silver-fox-123.trycloudflare.com  |"
        self.assertEqual(
            extract_cloudflared_url(line),
            "https://silver-fox-123.trycloudflare.com",
        )
        self.assertIsNone(extract_cloudflared_url("Starting tunnel..."))

    def test_extract_ngrok_url(self):
        payload = {
            "tunnels": [
                {"public_url": "http://abc.ngrok-free.app"},
                {"public_url": "https://abc.ngrok-free.app"},
            ]
        }
        self.assertEqual(extract_ngrok_url(payload), "https://abc.ngrok-free.app")
        self.assertIsNone(extract_ngrok_url({"tunnels": []}))


if __name__ == "__main__":
    unittest.main()
