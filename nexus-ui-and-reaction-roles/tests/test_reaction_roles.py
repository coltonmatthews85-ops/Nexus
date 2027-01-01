import asyncio
from types import SimpleNamespace

from bot import reaction_roles, server_management as management


class Role(SimpleNamespace):
    def is_default(self):
        return False

    def __ge__(self, other):
        return self.position >= other.position


def role(position=1, **permissions):
    perms = SimpleNamespace(**{name: permissions.get(name, False) for name in reaction_roles.RISKY})
    guild = SimpleNamespace(owner_id=99, me=SimpleNamespace(top_role=SimpleNamespace(position=10)))
    return Role(id=position, name="Gamer", managed=False, position=position, permissions=perms, guild=guild)


def test_dangerous_or_too_high_roles_are_never_offered():
    actor = SimpleNamespace(id=1, top_role=SimpleNamespace(position=5))
    assert reaction_roles.problem_with(role(1), actor) is None
    assert reaction_roles.problem_with(role(1, administrator=True), actor)
    assert reaction_roles.problem_with(role(6), actor)
    assert reaction_roles.problem_with(role(11), SimpleNamespace(id=99, top_role=None))


def test_one_line_per_role_for_names_and_emojis():
    roles = [role(1), role(2), role(3)]
    assert reaction_roles.read_labels("🎮 PC Gamers\nMovie night\n", roles) == {
        1: ("🎮", "PC Gamers"), 2: (None, "Movie night")}


def test_old_and_new_role_buttons_are_both_recognised():
    pattern = management.DynamicRoleButton.__discord_ui_compiled_template__
    assert pattern.fullmatch("maho_role:123")["one"] is None
    assert pattern.fullmatch("maho_role_one:123:456")["one"]
    message = SimpleNamespace(components=[SimpleNamespace(children=[
        SimpleNamespace(custom_id="maho_role_one:1"), SimpleNamespace(custom_id="maho_role:2")])])
    assert management.menu_role_ids(message) == {1, 2}


def test_builder_layout_fits_discord():
    async def build():
        view = reaction_roles.Builder(SimpleNamespace(id=1), None, management.DynamicRoleButton, None)
        return view.to_components()

    assert len(asyncio.run(build())) == 5
