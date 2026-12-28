from bot import features


def test_features_follow_their_module():
    assert features.on({}, "forms") and features.command_on({}, "lockdown")
    assert features.on({"features": {"forms": False}}, "forms")
