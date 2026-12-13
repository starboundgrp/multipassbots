import unittest
from types import SimpleNamespace

from sticky_utils import sync_sticky_message_pin


class FakeMessage(SimpleNamespace):
    def __init__(self, message_id, pinned=False):
        super().__init__(id=message_id, pinned=pinned)
        self.pinned = pinned
        self.pin_calls = 0
        self.unpin_calls = 0

    async def pin(self, reason=None):
        self.pin_calls += 1
        self.pinned = True

    async def unpin(self, reason=None):
        self.unpin_calls += 1
        self.pinned = False


class StickyPinTests(unittest.IsolatedAsyncioTestCase):
    async def test_pins_new_message_and_unpins_previous(self):
        previous = FakeMessage(101, pinned=True)
        current = FakeMessage(102, pinned=False)

        await sync_sticky_message_pin(current, previous)

        self.assertEqual(previous.unpin_calls, 1)
        self.assertEqual(current.pin_calls, 1)
        self.assertTrue(current.pinned)

    async def test_skips_pin_when_message_already_pinned(self):
        previous = FakeMessage(201, pinned=False)
        current = FakeMessage(202, pinned=True)

        await sync_sticky_message_pin(current, previous)

        self.assertEqual(previous.unpin_calls, 1)
        self.assertEqual(current.pin_calls, 0)


if __name__ == "__main__":
    unittest.main()
