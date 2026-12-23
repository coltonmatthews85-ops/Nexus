from bot import server_management as management


def test_firebase_key_encoding_round_trips_user_supplied_names():
    source = {
        "mr.smith": {
            "technique/name": {"$damage": 42, "loot[rare]": "yes"},
            "control\nname": "value",
        }
    }
    encoded = management._firebase_keys(source, management._encode_key)
    assert "mr.smith" not in encoded
    assert management._firebase_keys(encoded, management._decode_key) == source
