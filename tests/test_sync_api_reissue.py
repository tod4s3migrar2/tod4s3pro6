import sync_api


def test_reissued_premium_code_can_move_to_new_device(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_api, "STATE_FILE", tmp_path / "sync_app.json")
    expiry = "2099-07-01T12:00:00+00:00"
    first_code = sync_api.issue_premium_activation_token(42, expiry)
    assert sync_api.claim_premium_activation_token(first_code, 42, "old-device", expiry) == (True, "verified")
    second_code = sync_api.issue_premium_activation_token(42, expiry)
    assert sync_api.claim_premium_activation_token(second_code, 42, "new-apk-device", expiry) == (True, "verified")
    assert sync_api.premium_activation_status(42, "new-apk-device", expiry) == "verified"


def test_prepared_activation_candidate_does_not_revoke_current_code_before_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_api, "STATE_FILE", tmp_path / "sync_app.json")
    expiry = "2099-07-01T12:00:00+00:00"
    current = sync_api.issue_premium_activation_token(4242, expiry)
    candidate = sync_api.prepare_premium_activation_token(4242, expiry)

    assert sync_api.premium_activation_token_matches(4242, current) is True
    assert sync_api.premium_activation_token_matches(4242, candidate) is False
    assert sync_api.claim_premium_activation_token(current, 4242, "current-device", expiry) == (
        True, "verified",
    )

    sync_api.activate_prepared_premium_activation_token(4242, candidate, expiry)

    assert sync_api.premium_activation_token_matches(4242, current) is False
    assert sync_api.premium_activation_token_matches(4242, candidate) is True
    assert sync_api.claim_premium_activation_token(candidate, 4242, "replacement-device", expiry) == (
        True, "verified",
    )
