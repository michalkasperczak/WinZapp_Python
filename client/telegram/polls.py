"""A Telegram poll as it was received, and what its row and window say. No wx."""

from __future__ import annotations

from dataclasses import dataclass

from core.polls import option_label, poll_row_text


@dataclass(frozen=True, slots=True)
class PollOption:
    text: str
    votes: int | None = None  # None while Telegram does not show the results.
    percent: int = 0
    chosen: bool = False
    id: str = ""

    @property
    def key(self) -> str:
        """Which option this is, wherever it stands: options come and go."""
        return self.id or self.text


@dataclass(frozen=True, slots=True)
class Poll:
    question: str
    options: tuple[PollOption, ...]
    description: str = ""
    order: tuple[int, ...] = ()
    voters: int = 0
    anonymous: bool = True
    multiple: bool = False
    quiz: bool = False
    once: bool = False  # A vote cannot be changed or retracted.
    correct: tuple[int, ...] = ()
    explanation: str = ""
    closed: bool = False
    closes: int = 0
    restriction: str = ""  # Why the user cannot vote, a pollVoteRestrictionReason.
    can_list_voters: bool = False

    @property
    def answered(self) -> bool:
        return any(option.chosen for option in self.options)


def _text(value) -> str:
    return str((value.get("text") if isinstance(value, dict) else value) or "")


def poll_from_td(content) -> Poll | None:
    if content.get("@type") != "messagePoll":
        return None
    raw = content.get("poll") or {}
    options = raw.get("options") or ()
    voters = int(raw.get("total_voter_count") or 0)
    # Not shown is not the same as no votes: no counts of somebody's votes are none at all.
    shown = bool(raw.get("can_see_results")) and (not voters or any(option.get("voter_count") for option in options))
    kind = raw.get("type") or {}
    quiz = kind.get("@type") == "pollTypeQuiz"
    return Poll(
        question=_text(raw.get("question")),
        options=tuple(PollOption(_text(option.get("text")), int(option.get("voter_count") or 0) if shown else None,
                                 int(option.get("vote_percentage") or 0), bool(option.get("is_chosen")),
                                 option.get("id") or "")
                      for option in options),
        description=_text(content.get("description")),
        order=tuple(raw.get("option_order") or ()),
        voters=voters,
        anonymous=bool(raw.get("is_anonymous")),
        multiple=bool(raw.get("allows_multiple_answers")),
        quiz=quiz,
        once=quiz or not raw.get("allows_revoting", True),
        correct=tuple(kind.get("correct_option_ids") or ()),
        explanation=_text(kind.get("explanation")),
        closed=bool(raw.get("is_closed")),
        closes=int(raw.get("close_date") or 0),
        restriction=(raw.get("vote_restriction_reason") or {}).get("@type", ""),
        can_list_voters=bool(raw.get("can_get_voters")),
    )


def option_order(poll) -> list[int]:
    """Where the options stand: most voted first, as in a WhatsApp poll, and
    otherwise as Telegram has them."""
    numbers = range(len(poll.options))
    order = poll.order if sorted(poll.order) == list(numbers) else numbers
    return sorted(order, key=lambda number: -(poll.options[number].votes or 0))


def poll_row(i18n, poll, *, counts=True) -> str:
    """The row of a poll, as in a WhatsApp chat."""
    return poll_row_text(i18n, {"name": poll.question, "options": [
        {"name": option.text, "votes": option.votes if counts else None}
        for option in (poll.options[number] for number in option_order(poll))]})


def option_text(i18n, poll, number) -> str:
    option = poll.options[number]
    text = option_label(i18n, {"name": option.text, "votes": option.votes},
                        None if option.votes is None else option.percent)
    return f"{text}, {i18n.t('telegram_poll_correct')}" if number in poll.correct else text


def vote_refusal(poll) -> str:
    """The string that says why the user cannot vote, or ""."""
    if poll.closed or poll.restriction == "pollVoteRestrictionReasonClosed":
        return "telegram_poll_closed"
    if poll.answered and poll.once:
        return "telegram_poll_once"
    if poll.restriction == "pollVoteRestrictionReasonMembershipRequired":
        return "telegram_poll_members"
    return "telegram_poll_no_vote" if poll.restriction else ""


def poll_details(i18n, poll, closes="") -> str:
    """The question, and below it what there is to know about the poll."""
    t = i18n.t
    lines = [poll.question, poll.description,
             t("telegram_poll_quiz") if poll.quiz else "",
             t("telegram_poll_anonymous" if poll.anonymous else "telegram_poll_public"),
             t("poll_allows_several" if poll.multiple else "poll_allows_one"),
             t("telegram_poll_voters").format(count=poll.voters)]
    refusal = vote_refusal(poll)
    if refusal or poll.once:
        lines.append(t(refusal or "telegram_poll_once"))
    if closes and not poll.closed:
        lines.append(t("telegram_poll_until").format(date=closes))
    if poll.explanation:
        lines.append(t("telegram_poll_explanation").format(text=poll.explanation))
    return "\n".join(filter(None, lines))


def vote_result(i18n, poll, answers) -> str:
    """What to say once the *answers*, keys of options, have been accepted."""
    if not answers:
        return i18n.t("telegram_poll_retracted")
    if not (poll.quiz and poll.correct):
        return i18n.t("poll_vote_sent")
    correct = [poll.options[number] for number in poll.correct if number < len(poll.options)]
    if set(answers) == {option.key for option in correct}:
        return i18n.t("telegram_poll_right")
    return i18n.t("telegram_poll_wrong").format(answer=", ".join(option.text for option in correct))
