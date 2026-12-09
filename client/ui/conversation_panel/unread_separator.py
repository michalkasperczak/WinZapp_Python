"""UnreadSeparatorMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

import logging

import wx

from core.unread_types import counts_as_unread, unread_count_label
from core.utils import first_unread_index


def _row_id(message):
    return (message.get("key") or {}).get("id") if isinstance(message, dict) else None


def _unread_index(rows, anchor):
    if not anchor:
        return -1
    return next((index for index, row in enumerate(rows) if _row_id(row) == anchor), -1)


class UnreadSeparatorMixin:
    """Keep the unread count and reading position on a real message row."""

    @staticmethod
    def _should_dismiss_unread_separator(focused_idx: int, sep_idx: int) -> bool:
        """Remember the boundary once focus advances beyond the first unread message."""
        if sep_idx < 0 or focused_idx < 0:
            return False
        return focused_idx > sep_idx

    def _dismiss_unread_separator(self):
        """Clear the label on the first unread message without moving focus."""
        index = self._unread_sep_idx
        self._unread_sep_idx = -1
        self._sep_anchors_read_position = False
        self._first_unread_msg_id = None
        self._first_unread_count = 0
        if 0 <= index < len(self._sorted_messages):
            self.messages_list.SetItemText(index, self._render_message_line(self._sorted_messages[index]))
        if wx.GetApp() is not None:
            wx.CallAfter(getattr(self, "_update_summary_button", lambda: None))

    def _clear_empty_placeholder(self):
        """Remove the 'no messages' placeholder from the list if it is present."""
        if self._sorted_messages and isinstance(self._sorted_messages[0], dict) and self._sorted_messages[0].get("_type") == "empty_placeholder":
            self._sorted_messages.pop(0)
            self.messages_list.DeleteItem(0)
            self._recompute_unread_sep_idx()

    def _is_separator(self, msg: dict) -> bool:
        """Return True if msg is a non-message sentinel row (unread separator
        or the "no messages" placeholder) rather than a real message — every
        activation/edit/delete/etc. handler guards on this before touching
        msg["key"], so a new sentinel type just needs to be added here."""
        return isinstance(msg, dict) and msg.get("_type") in ("unread_separator", "empty_placeholder")

    def _recompute_unread_sep_idx(self):
        """Re-locate the first unread message after history or row changes."""
        self._unread_sep_idx = _unread_index(self._sorted_messages, self._first_unread_msg_id)

    def _counts_toward_unread_separator(self, msg: dict) -> bool:
        """Mesmo teste que main.py usa para incrementar o unreadCount do chat.

        O preview da lista de conversas e o separador têm de contar a MESMA
        coisa. main.py só sobe o unreadCount para mensagens que passam por
        is_countable_message(), enquanto este caminho olhava apenas fromMe: um
        evento de sistema (groupNotification, protocolMessage,
        e2e_notification, ...) chegando numa conversa aberta subia o separador
        sem subir o preview, e a divergência aparecia exatamente como os dois
        números discordando.

        Consequência aceita, e não descuido: um groupNotification é EXIBÍVEL
        mas não contável, então "o separador diz 1 e há duas linhas abaixo
        dele" continua possível — e agora está certo, porque bate com o badge
        da lista de conversas, que também não contou o evento de sistema. A
        descrição solta desse estado é idêntica à do bug relatado; a diferença
        é a linha extra ser um evento, não uma mensagem.

        O import é feito aqui dentro de propósito: main.py importa este módulo,
        então um import no topo seria circular. O fallback não protege a
        mensagem (o append acontece fora deste ramo, ela aparece de qualquer
        forma) — protege só a contagem, preferindo contar a mais a perder um
        separador. E um erro real na cadeia de import de main.py não pode ser
        enterrado mudo aqui, daí o log.
        """
        try:
            from main_window.message_rules import is_countable_message
        except Exception:
            logging.exception(
                "[_counts_toward_unread_separator] import de is_countable_message falhou"
            )
            return True
        return is_countable_message(msg)

    def _update_unread_separator_for_incoming(self, msg: dict) -> None:
        """Update the unread label immediately before appending the message."""
        msg_id = _row_id(msg)
        if not msg_id:
            return

        self._unread_sep_marked_read = False
        previous = self._unread_sep_idx
        rows = self._sorted_messages
        existing = (0 <= previous < len(rows)
                    and _row_id(rows[previous]) == self._first_unread_msg_id)
        if not existing or self._sep_anchors_read_position:
            self._unread_sep_idx = len(rows)
            self._sep_anchors_read_position = False
            self._first_unread_msg_id = msg_id
            self._first_unread_count = 1
        else:
            self._first_unread_count = max(1, self._first_unread_count) + 1
        if existing:
            self.messages_list.SetItemText(previous, self._render_message_line(rows[previous]))

        cache = getattr(self, "_messages_signature_cache", None)
        if isinstance(cache, tuple) and len(cache) == 4:
            self._messages_signature_cache = (
                cache[0], self._first_unread_msg_id, cache[2], cache[3]
            )

    def _update_unread_before_deleting(self, indices):
        """Keep the label on a surviving unread message when rows go away."""
        anchor = self._unread_sep_idx
        rows = self._sorted_messages
        if not 0 <= anchor < len(rows):
            return False
        unread_deletions = {index for index in indices
                            if index >= anchor and counts_as_unread(rows[index])}
        if not unread_deletions:
            return False
        self._first_unread_count = max(0, self._first_unread_count - len(unread_deletions))
        if not self._first_unread_count:
            self._first_unread_msg_id = None
        elif anchor in indices:
            self._first_unread_msg_id = next(
                (_row_id(row) for index, row in enumerate(rows[anchor:], start=anchor)
                 if index not in unread_deletions and counts_as_unread(row)), None,
            )
        return True

    def _place_unread_separator_for_rebuild(self, displayable: list) -> list:
        """Locate the first unread message inside the real message rows."""
        unread_count = self._pending_open_unread
        self._pending_open_unread = 0
        first = first_unread_index(displayable, unread_count)
        if first >= 0:
            self._first_unread_msg_id = _row_id(displayable[first])
            self._first_unread_count = unread_count
            self._sep_anchors_read_position = False
            self._unread_sep_marked_read = False

        self._unread_sep_idx = _unread_index(displayable, self._first_unread_msg_id)
        return displayable

    def _render_separator(self, count: int) -> str:
        return unread_count_label(count, self.main_window.i18n.t)
