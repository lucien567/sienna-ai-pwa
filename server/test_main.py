import unittest

from server.main import app, health


class HealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertIn("/health", {route.path for route in app.routes})
        self.assertEqual(
            await health(),
            {"ok": True, "service": "sienna-lucien-home"},
        )


if __name__ == "__main__":
    unittest.main()
