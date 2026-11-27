import pytest
from test_codex_app_server import peer as peer

from milo_home.codex_rpc import ProtocolError


@pytest.mark.parametrize("scenario", ["image-normal", "image-tool-failed"])
def test_image_and_tool_failure_wait_for_turn_terminal(peer, scenario):
    session, rpc, records, launches, _ = peer(scenario)
    session.resume()
    session.start("read a picture", input_id="input-1")
    assert session.wait() == "completed"
    image_events = [
        r["message"]["method"]
        for r in records
        if r["kind"] == "notification"
        and r["message"].get("params", {}).get("item", {}).get("type") == "imageView"
    ]
    assert image_events == ["item/started", "item/completed"]
    assert not rpc.broken and launches == ["input-1"]


@pytest.mark.parametrize("damage", ["foreign-turn", "missing-path", "changed-path", "no-start"])
def test_image_identity_or_lifecycle_conflict_is_a_protocol_fault(peer, damage):
    session, _, _, _, _ = peer("steer-accepted")
    session.resume()
    session.start("read", input_id="input-1")
    params = {
        "threadId": "main-thread",
        "turnId": session.turn_id,
        "item": {"id": "image-1", "type": "imageView", "path": "/synthetic/image.png"},
    }
    if damage == "foreign-turn":
        params["turnId"] = "foreign"
    if damage == "missing-path":
        params["item"].pop("path")
    with pytest.raises(ProtocolError):
        if damage != "no-start":
            session._notification({"method": "item/started", "params": params})
        if damage == "changed-path":
            params["item"]["path"] = "/synthetic/another.png"
        session._notification({"method": "item/completed", "params": params})
