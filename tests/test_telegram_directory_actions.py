import pytest

from telegram.models import ChatKey
from telegram.requests import chat_list
from telegram.service import TelegramService


class Transport:
    def __init__(self):
        self.sent = []

    def send(self, request):
        self.sent.append({k: v for k, v in request.items() if k != "@extra"})


def get_service():
    transport = Transport()
    return TelegramService(transport, "sample", {}, lambda event: None), transport


def put_user(service, user_id, **fields):
    service.process({"@type": "updateUser", "user": {"id": user_id, "first_name": "Marta",
                     "type": {"@type": "userTypeRegular"}, **fields}})


def put_chat(service, chat_id, kind, *, archived=False, pinned=False):
    service.process({"@type": "updateNewChat", "chat": {"id": chat_id, "title": "Example",
                     "positions": [{"list": chat_list(archived), "is_pinned": pinned, "order": "3"}],
                     "permissions": {"can_send_basic_messages": True, "can_invite_users": True}, "type": kind}})


def test_profile_uses_only_active_public_names_and_current_visible_phone():
    service, _ = get_service()
    put_user(service, 8, phone_number="48123456789", usernames={"active_usernames": ["not/a/user", "anna_1"],
             "disabled_usernames": ["old_name"]})
    put_chat(service, 8, {"@type": "chatTypePrivate", "user_id": 8})
    profile = service.chat_identity(ChatKey("telegram", "sample", 8))
    assert profile.phone == "+48123456789" and profile.mention == "@anna_1"
    assert profile.link == "https://t.me/anna_1"
    put_user(service, 8, usernames={"disabled_usernames": ["anna_1"], "editable_username": "private"})
    profile = service.chat_identity(ChatKey("telegram", "sample", 8))
    assert profile.phone == profile.mention == profile.link == ""


def test_regular_supergroup_is_available_and_admin_rights_follow_updates():
    service, _ = get_service()
    chat_id = -100000002
    put_chat(service, chat_id, {"@type": "chatTypeSupergroup", "supergroup_id": 2})
    assert service.chats() == []
    group = {"id": 2, "status": {"@type": "chatMemberStatusMember"}}
    service.process({"@type": "updateSupergroup", "supergroup": group})
    chat, = service.chats()
    assert chat.is_group and chat.can_send and chat.can_invite and chat.member_chat
    service.process({"@type": "updateSupergroup", "supergroup": {**group, "status": {
        "@type": "chatMemberStatusRestricted", "is_member": True, "permissions": {"can_send_voice_notes": True}}}})
    chat, = service.chats()
    assert not chat.can_send and chat.can_send_voice and not chat.can_invite
    service.process({"@type": "updateSupergroup", "supergroup": {**group, "is_forum": True}})
    assert service.chats()[0].is_forum


def test_archive_and_read_state_come_from_chat_updates():
    service, transport = get_service()
    put_user(service, 8)
    put_chat(service, 8, {"@type": "chatTypePrivate", "user_id": 8}, archived=True, pinned=True)
    service.process({"@type": "updateChatIsMarkedAsUnread", "chat_id": 8, "is_marked_as_unread": True})
    chat, = service.chats(archived=True)
    assert not service.chats() and chat.archived and chat.is_pinned and chat.is_marked_as_unread
    service.chat_action(chat.key, "addChatToList", chat_list=chat_list())
    service.view_messages(chat.key, [7], force_read=True)
    assert transport.sent == [{"@type": "addChatToList", "chat_id": 8, "chat_list": chat_list()},
                              {"@type": "viewMessages", "chat_id": 8, "message_ids": [7], "force_read": True}]


def test_exact_forward_or_copy_requests_respect_account_and_use_the_destination_topic():
    service, transport = get_service()
    source, destination = ChatKey("telegram", "sample", 9), ChatKey("telegram", "sample", 8)
    for as_copy in (False, True):
        service.forward(destination, source, 50, copy=as_copy)
        assert transport.sent[-1] == {"@type": "forwardMessages", "chat_id": 8, "from_chat_id": 9,
                                      "message_ids": [50], "send_copy": as_copy, "remove_caption": False}
    for invalid in (ChatKey("telegram", "other", 8), ChatKey("whatsapp", "sample", "test@jid")):
        with pytest.raises(ValueError):
            service.forward(invalid, source, 50, copy=True)
    assert len(transport.sent) == 2
    service.forward(ChatKey("telegram", "sample", 8, topic_id=123), source, 50, copy=True)
    assert transport.sent[-1]["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 123}
