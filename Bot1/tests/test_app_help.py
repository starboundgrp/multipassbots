import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app_help import APP_ROLE_IDS, AppHelpView, find_app_roles


class AppHelpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.roles = [SimpleNamespace(id=1, name="Video Star", mention="<@&1>", mentionable=True),
                      SimpleNamespace(id=2, name="After Effects", mention="<@&2>", mentionable=True)]
        by_id = {APP_ROLE_IDS["videostar"]: self.roles[0], APP_ROLE_IDS["after effects"]: self.roles[1]}
        self.guild = SimpleNamespace(id=10, get_role=by_id.get)

    def test_aliases_boundaries_and_multiple_apps(self):
        self.assertEqual([app for app, _ in find_app_roles("VS or ae?", self.guild)], ["videostar", "after effects"])
        self.assertEqual(find_app_roles("saving a video", self.guild), [])
        self.assertEqual(find_app_roles("capcut", self.guild), [])

    async def test_only_author_can_press_and_one_role_is_pinged(self):
        view = AppHelpView(42, [("videostar", self.roles[0])])
        view.message = SimpleNamespace(delete=AsyncMock())
        response = SimpleNamespace(send_message=AsyncMock())
        interaction = SimpleNamespace(user=SimpleNamespace(id=99), response=response)
        self.assertFalse(await view.interaction_check(interaction))
        response.send_message.assert_awaited_once()

        response.send_message.reset_mock()
        interaction.user.id = 42
        interaction.guild = SimpleNamespace(get_role=lambda role_id: self.roles[0], me=object())
        interaction.channel = SimpleNamespace(permissions_for=lambda member: SimpleNamespace(mention_everyone=False))
        self.assertTrue(await view.interaction_check(interaction))
        await view.children[0].callback(interaction)
        self.assertEqual(response.send_message.await_args.kwargs["content"], "a <@&1> user needs help!")
        self.assertEqual(response.send_message.await_args.kwargs["allowed_mentions"].roles, [self.roles[0]])
        view.message.delete.assert_awaited_once()

    async def test_timeout_removes_prompt(self):
        view = AppHelpView(42, [("videostar", self.roles[0])])
        view.message = SimpleNamespace(delete=AsyncMock())
        await view.on_timeout()
        view.message.delete.assert_awaited_once()

    async def test_no_button_deletes_prompt(self):
        view = AppHelpView(42, [("videostar", self.roles[0])])
        interaction = SimpleNamespace(
            response=SimpleNamespace(defer=AsyncMock()),
            delete_original_response=AsyncMock(),
        )
        await view.children[-1].callback(interaction)
        interaction.response.defer.assert_awaited_once()
        interaction.delete_original_response.assert_awaited_once()
        self.assertTrue(view.claimed)


if __name__ == "__main__":
    unittest.main()
