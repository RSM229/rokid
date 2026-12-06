import asyncio
import unittest

from app.services.unit_of_work import UnitOfWork


class FakeSession:
    def __init__(self, fail_commit: bool = False):
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0
        self.fail_commit = fail_commit

    async def commit(self):
        self.commits += 1
        if self.fail_commit:
            raise RuntimeError("commit failed")

    async def rollback(self):
        self.rollbacks += 1

    async def flush(self):
        self.flushes += 1


class UnitOfWorkTest(unittest.TestCase):
    def test_commit_runs_after_commit_once(self):
        async def run():
            session = FakeSession()
            calls = []

            async def hook():
                calls.append("hook")

            async with UnitOfWork(session) as uow:
                uow.after_commit(hook)
                await uow.flush()
                await uow.commit()

            return session, calls

        session, calls = asyncio.run(run())
        self.assertEqual(session.commits, 1)
        self.assertEqual(session.flushes, 1)
        self.assertEqual(calls, ["hook"])

    def test_exception_rolls_back_without_commit(self):
        async def run():
            session = FakeSession()
            with self.assertRaises(RuntimeError):
                async with UnitOfWork(session):
                    raise RuntimeError("boom")
            return session

        session = asyncio.run(run())
        self.assertEqual(session.commits, 0)
        self.assertEqual(session.rollbacks, 1)

    def test_missing_commit_rolls_back(self):
        async def run():
            session = FakeSession()
            async with UnitOfWork(session):
                pass
            return session

        session = asyncio.run(run())
        self.assertEqual(session.commits, 0)
        self.assertEqual(session.rollbacks, 1)

    def test_commit_failure_rolls_back_and_skips_hook(self):
        async def run():
            session = FakeSession(fail_commit=True)
            calls = []

            async def hook():
                calls.append("hook")

            with self.assertRaises(RuntimeError):
                async with UnitOfWork(session) as uow:
                    uow.after_commit(hook)
                    await uow.commit()
            return session, calls

        session, calls = asyncio.run(run())
        self.assertEqual(session.commits, 1)
        self.assertEqual(session.rollbacks, 1)
        self.assertEqual(calls, [])
