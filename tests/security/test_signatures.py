from security.signatures import sign, signed_by


def test_the_documented_example_from_atlassian():
    # https://developer.atlassian.com/cloud/jira/platform/webhooks/#secure-admin-webhooks
    header = "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"
    assert signed_by(["It's a Secret to Everybody"], b"Hello World!", header)


def test_rotation_and_refusals():
    body = b"{}"
    assert signed_by(["new", "old"], body, sign("old", body))
    assert not signed_by(["new"], body, sign("old", body))
    assert not signed_by(["new"], b"{ }", sign("new", body))
    assert not signed_by(["", "new"], body, sign("", body))
    assert not signed_by([], body, sign("", body))
    for header in (None, "", "sha256=", "sha1=abc", "sha256=é"):
        assert not signed_by(["new"], body, header)
