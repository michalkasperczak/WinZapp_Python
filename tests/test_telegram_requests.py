import pytest

from telegram.media_files import OutgoingFile
from telegram.models import ChatKey
from telegram.requests import (add_reaction, available_reactions, close_chat,
                               download_file, get_history, open_chat, send_file, send_text,
                               send_voice_note, view_messages)


TG = ChatKey("telegram", "account", 444)
WA = ChatKey("whatsapp", "account", "444@c.us")


def test_text_reply_targets_only_telegram_id():
    payload = send_text(TG, "Hello", reply_to=90)
    assert payload["chat_id"] == 444
    assert payload["reply_to"]["message_id"] == 90
    assert payload["input_message_content"]["text"]["text"] == "Hello"
    with pytest.raises(ValueError):
        send_text(WA, "Hello")


def test_history_and_reaction_reject_other_provider():
    assert get_history(TG)["chat_id"] == 444
    assert add_reaction(TG, 90, "👍")["reaction_type"]["emoji"] == "👍"
    with pytest.raises(ValueError):
        get_history(WA)
    with pytest.raises(ValueError):
        add_reaction(WA, 90, "👍")


def test_text_reply_stays_in_the_selected_topic():
    topic = ChatKey("telegram", "account", 444, 7)
    payload = send_text(topic, "Reply in forum", reply_to=90)
    assert payload["chat_id"] == 444
    assert payload["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 7}
    assert payload["reply_to"]["message_id"] == 90
    assert "topic_id" not in send_text(TG, "Outside a forum")


def test_document_is_local_file_and_never_uses_jid(tmp_path):
    file = tmp_path / "sample.txt"
    file.write_text("x")
    payload = send_file(TG, OutgoingFile(str(file)))
    document = payload["input_message_content"]["document"]
    assert document["@type"] == "inputDocument"
    assert document["document"] == {"@type": "inputFileLocal", "path": str(file)}
    assert "reply_to" not in payload
    assert send_file(TG, OutgoingFile(str(file)), reply_to=90)["reply_to"] == send_text(TG, "x", reply_to=90)["reply_to"]
    with pytest.raises(ValueError):
        send_file(WA, OutgoingFile(str(file)))


def test_read_receipt_and_available_reactions():
    assert view_messages(TG, [4, 5])["message_ids"] == [4, 5]
    assert not view_messages(TG, [4])["force_read"]
    assert available_reactions(TG, 4)["row_size"] == 8
    assert download_file(7)["file_id"] == 7
    with pytest.raises(ValueError):
        view_messages(WA, [4])
    assert open_chat(TG) == {"@type": "openChat", "chat_id": 444}
    assert close_chat(TG) == {"@type": "closeChat", "chat_id": 444}


def test_voice_note_requires_encoded_file(tmp_path):
    path = tmp_path / "note.ogg"
    path.write_bytes(b"OggS")
    payload = send_voice_note(TG, str(path), 2)
    assert payload["input_message_content"]["@type"] == "inputMessageVoiceNote"
    assert payload["input_message_content"]["voice_note"] == {
        "@type": "inputVoiceNote", "voice_note": {"@type": "inputFileLocal", "path": str(path)},
        "duration": 2, "waveform": "",
    }
    with pytest.raises(ValueError):
        send_voice_note(TG, str(tmp_path / "note.wav"), 2)
