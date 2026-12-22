from bot.games import resolve_unlocked_technique


def test_default_attack_does_not_require_a_technique_unlock():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, [], None) == (None, None, "default")


def test_locked_technique_cannot_be_selected():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, [], "Flame") == ("Flame", None, "locked")


def test_unlocked_technique_is_case_insensitive():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, ["flame"], "FLAME") == (
        "Flame", {"damage": 50}, "ok"
    )


def test_unknown_technique_is_rejected():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, ["Flame"], "Ice") == (None, None, "missing")
