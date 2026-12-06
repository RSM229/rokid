import unittest

from app.services import model_gateway


class ModelGatewayHttpClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await model_gateway.close_model_gateway_http_client()

    async def test_same_timeout_reuses_client(self):
        first = model_gateway._model_http_client("https://example.com", 120.0)
        second = model_gateway._model_http_client("https://example.com", 120.0)
        self.assertIs(first, second)

    async def test_different_timeout_uses_separate_pool(self):
        fast = model_gateway._model_http_client("https://example.com", 90.0)
        slow = model_gateway._model_http_client("https://example.com", 300.0)
        self.assertIsNot(fast, slow)

    async def test_different_host_uses_separate_pool(self):
        first = model_gateway._model_http_client("https://a.example.com", 120.0)
        second = model_gateway._model_http_client("https://b.example.com", 120.0)
        self.assertIsNot(first, second)

    async def test_close_clears_pool(self):
        first = model_gateway._model_http_client("https://example.com", 120.0)
        await model_gateway.close_model_gateway_http_client()
        second = model_gateway._model_http_client("https://example.com", 120.0)
        self.assertIsNot(first, second)


if __name__ == "__main__":
    unittest.main()
