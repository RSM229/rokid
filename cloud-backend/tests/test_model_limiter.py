import asyncio
import unittest

from app.services.model_limiter import ModelLimiter


class ModelLimiterTests(unittest.TestCase):
    def test_local_fallback_caps_concurrency(self):
        limiter = ModelLimiter("")
        active = 0
        peak = 0

        async def worker():
            nonlocal active, peak
            async with limiter.slot("", "demo", 2, timeout_s=5):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.05)
                active -= 1

        async def main():
            await asyncio.gather(*[worker() for _ in range(6)])

        asyncio.run(main())
        self.assertLessEqual(peak, 2)
        self.assertGreaterEqual(peak, 1)

    def test_release_after_exception(self):
        limiter = ModelLimiter("")

        async def main():
            with self.assertRaises(RuntimeError):
                async with limiter.slot("", "demo", 1, timeout_s=2):
                    raise RuntimeError("boom")
            async with limiter.slot("", "demo", 1, timeout_s=2):
                return True

        self.assertTrue(asyncio.run(main()))

    def test_queue_timeout(self):
        limiter = ModelLimiter("")

        async def main():
            async with limiter.slot("", "demo", 1, timeout_s=2):
                with self.assertRaises(TimeoutError):
                    async with limiter.slot("", "demo", 1, timeout_s=0.1):
                        pass

        asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
