"""Approved live sources — the egress allow-list and the per-source ToS record.

A live connector may fetch **only** a feed named by an immutable
:class:`SourceRecord` in :data:`APPROVED_SOURCES`. There is no customer-supplied
URL path anywhere: adding, approving or removing a source is a reviewed code change,
so every live source has a pull request, a reviewer and a dated approval reference.

Each record is also the source's provenance / terms-of-service record (P6-PRIV-4):
who publishes the feed, where its terms and robots policy live, which approval
covers it and when that approval was given. Every value is public and non-secret —
this repository is public, so an approval reference is a ticket or decision id,
never a person's address.

``APPROVED_SOURCES`` **ships empty.** No feed has product-owner approval or legal /
terms-of-service sign-off (``docs/project-phase-6-plan.md`` ``P6-D03``, external
prerequisite X1). A record becomes usable only when :meth:`SourceRecord.is_activatable`
holds, and even then nothing is fetched while ``connector_rss_live_enabled`` is off or
``connector_rss_kill_switch`` is on, or after an operator takedown
(:mod:`app.connectors.takedown`).
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from urllib.parse import urlsplit

from app.connectors.content import is_public_https_link


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


#: Invisible characters Unicode nevertheless counts as letters (the Hangul fillers).
_FILLERS = re.compile("[\u115f\u1160\u3164\uffa0]")
#: Words that mark a text as still to be written.
_TO_DO = ("todo", "tbc", "tbd", "tba", "fixme", "xxx")
#: How a note to oneself starts: such a word alone or before punctuation ("TBC", "todo: ask"), or
#: in capitals before a word that is not ("TODO add the notice"). "Todo el contenido ..." (all
#: the content) and "TBC News" are not notes.
_NOTE = re.compile(
    rf"[\W_]*(?:(?i:{'|'.join(_TO_DO)})\s*(?:$|[^\w\s])|(?:{'|'.join(_TO_DO).upper()})\s+[a-z])"
)
#: Whole texts that state nothing.
_NON_ANSWERS = frozenset(
    {
        "na", "none", "null", "nil", "unknown", "pending", "placeholder", "notapplicable",
        "notrequired",
    }
)


def _words(value: str | None) -> list[str]:
    """``value``'s words in lower case: letters and digits only, a placeholder giving none."""
    text = _FILLERS.sub("", value or "")
    words = re.findall(r"[^\W_]+", text.casefold())
    return [] if _NOTE.match(text) or "".join(words) in _NON_ANSWERS else words


def _is_notice(value: str | None) -> bool:
    """Whether ``value`` could be a notice at all: two letters or digits ("\u00a9 AP") and no
    placeholder. It catches slips; it never judges whether the wording is the right one."""
    return len("".join(_words(value))) >= 2


def _is_decision_id(value: str | None) -> bool:
    """Whether ``value`` could name a decision: decision and ticket ids ("DEC-0001", "D-9",
    "#1234") carry a number, which "n/a", "none" or "not needed" do not."""
    words = _words(value)
    text = "".join(words)
    return len(text) >= 2 and words[0] not in _TO_DO and any(ch.isdecimal() for ch in text)


#: Said of a licence link (:func:`~app.connectors.content.is_public_https_link`).
_LINK_RULE = (
    "must be an https URL the page can show: https://host/path with a plain ASCII host name "
    "(no xn-- name), without credentials, a port, spaces or a backslash"
)

#: Stable source identifier: lowercase slug, safe for logs, URLs and a DB column.
SOURCE_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class LegalStatus(StrEnum):
    """Terms-of-service / legal review state. Anything but APPROVED blocks egress."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


def normalize_market(market: str | None) -> str:
    """Canonical form for an *exact* market comparison.

    Casefolded with whitespace collapsed. Deliberately not a substring test: a
    source cleared for ``"London, ON"`` must never serve ``"London, UK"``
    (``P6-DATA-6`` records the substring-matching defect elsewhere).
    """
    return " ".join((market or "").split()).casefold()


@dataclass(frozen=True)
class SourceRecord:
    """One approved (or awaiting approval) live feed and its terms record."""

    #: Stable identifier stamped on every signal this source produces.
    source_key: str
    #: The connector that reads it (only ``rss_news`` exists).
    connector: str
    display_name: str
    #: Who owns and publishes the feed.
    publisher: str
    #: The exact feed URL. The fetcher refuses any other URL for this source.
    feed_url: str
    #: Markets this source is cleared to serve, compared exactly.
    markets: tuple[str, ...]
    #: Where the publisher's terms of use live (public URL). An operator's reference that no
    #: page renders, so any https URL will do; the licence link's stricter rule is not for it.
    tos_url: str
    #: The publisher's robots policy location and the recorded disposition for the
    #: feed path (e.g. "feed path not disallowed for generic agents, reviewed <date>").
    robots_url: str | None = None
    robots_disposition: str | None = None
    #: Reviewed decision covering this feed: a public ticket / decision id.
    approval_reference: str | None = None
    #: Date the approval was given.
    approved_on: date | None = None
    legal_status: LegalStatus = LegalStatus.PENDING
    #: A source never runs unless this is on as well as approved.
    enabled: bool = False
    #: Hosts a redirect from the feed URL may land on (exact, https only).
    allowed_redirect_hosts: tuple[str, ...] = ()
    #: The notice the publisher's licence requires beside the source's items (for the UK
    #: Open Government Licence v3.0 its default statement; the licence's own wording is a
    #: legal question and is never assumed here). Carried on every evidence entry the
    #: source produces (``app.jobs.pipeline._evidence``) and in the organization export.
    attribution: str = ""
    #: A public https link to the licence or attribution statement, shown with the notice.
    licence_url: str | None = None
    #: The public decision / ticket id recording that this source's licence asks for no
    #: notice. A blank ``attribution`` alone is refused at approval: it cannot be told from a
    #: forgotten one.
    notice_not_required: str | None = None
    #: Politeness floor for this source: never fetched more often than this.
    min_fetch_interval_seconds: float | None = None

    @property
    def host(self) -> str:
        return (urlsplit(self.feed_url).hostname or "").lower()

    def serves_market(self, market: str | None) -> bool:
        wanted = normalize_market(market)
        return bool(wanted) and any(normalize_market(m) == wanted for m in self.markets)

    def problems(self) -> list[str]:
        """Structural defects that make the record unusable, whatever its approval."""
        out: list[str] = []
        if not SOURCE_KEY_PATTERN.match(self.source_key):
            out.append("source_key is not a lowercase slug")
        if self.connector != "rss_news":
            out.append("connector must be rss_news")
        out.extend(self._feed_url_problems())
        if not self.markets or not all(normalize_market(m) for m in self.markets):
            out.append("markets must name at least one market")
        try:
            tos_scheme = urlsplit(self.tos_url).scheme
        except ValueError:  # e.g. "https://[bad"
            tos_scheme = ""
        if tos_scheme != "https":
            out.append("tos_url must be an https URL")
        # A record still awaiting approval may lack its notice: the wording is part of what
        # is being decided. From approval on (or once enabled) it must be settled.
        if self.enabled or self.legal_status is LegalStatus.APPROVED:
            out.extend(self.notice_problems())
        else:
            out.extend(self._licence_url_problems())
        return out

    def _feed_url_problems(self) -> list[str]:
        out: list[str] = []
        try:
            parts = urlsplit(self.feed_url)
        except ValueError:  # e.g. "https://[bad"
            return ["feed_url must be an absolute https URL"]
        if parts.scheme != "https" or not parts.hostname:
            out.append("feed_url must be an absolute https URL")
        if parts.username or parts.password:
            out.append("feed_url must not embed credentials")
        # The egress guard refuses both, so such a record could never be fetched.
        if parts.hostname and _is_ip_literal(parts.hostname):
            out.append("feed_url must name a host, not an IP address")
        try:
            port = parts.port
        except ValueError:
            port = -1
        if port not in (None, 443):
            out.append("feed_url must use the default https port")
        return out

    def _licence_url_problems(self) -> list[str]:
        if self.licence_url is None or is_public_https_link(self.licence_url):
            return []
        return [f"licence_url {_LINK_RULE}"]

    def notice_problems(self) -> list[str]:
        """Why the record does not settle what notice its items carry; empty when it does.

        It asks only that a notice, or the decision that none is needed, was written down.
        Whether the wording satisfies the licence is a legal question no check here answers.
        """
        out: list[str] = []
        if self.notice_not_required is not None:
            if not _is_decision_id(self.notice_not_required):
                out.append(
                    "notice_not_required must name the decision that says so (a decision or "
                    "ticket id, with its number)"
                )
            if (self.attribution or "").strip():
                out.append("attribution and notice_not_required contradict each other")
        elif not _is_notice(self.attribution):
            out.append(
                "attribution is blank or a placeholder: record the notice the licence "
                "requires, or in notice_not_required the decision that it requires none"
            )
        return out + self._licence_url_problems()

    @property
    def approval_stands(self) -> bool:
        """Approved, by a named and dated decision: what makes the record's wording more than a
        draft. Disabling a source or taking it down does not withdraw its approval."""
        return (
            self.legal_status is LegalStatus.APPROVED
            and bool(self.approval_reference)
            and self.approved_on is not None
        )

    def activation_problems(self) -> list[str]:
        """Every reason the record may not run; empty exactly when it may."""
        out: list[str] = []
        if not self.enabled:
            out.append("enabled is not set")
        if self.legal_status is not LegalStatus.APPROVED:
            out.append("legal_status is not approved")
        if not self.approval_reference:
            out.append("approval_reference is missing")
        if self.approved_on is None:
            out.append("approved_on is missing")
        out.extend(self.problems())
        out.extend(p for p in self.notice_problems() if p not in out)
        return out

    def is_activatable(self) -> bool:
        """True only for an enabled, well-formed record with a dated approval and a settled
        licence notice."""
        return not self.activation_problems()

    def terms_record(self) -> dict:
        """The public provenance / ToS record (P6-PRIV-4), as plain JSON values."""
        return {
            "source_key": self.source_key,
            "connector": self.connector,
            "display_name": self.display_name,
            "publisher": self.publisher,
            "feed_url": self.feed_url,
            "markets": list(self.markets),
            "tos_url": self.tos_url,
            "robots_url": self.robots_url,
            "robots_disposition": self.robots_disposition,
            "approval_reference": self.approval_reference,
            "approved_on": self.approved_on.isoformat() if self.approved_on else None,
            "legal_status": self.legal_status.value,
            "enabled": self.enabled,
            "attribution": self.attribution,
            "licence_url": self.licence_url,
            "notice_not_required": self.notice_not_required,
        }


#: The live-source allow-list. **Intentionally empty** until the operator records the
#: first-source decision (``P6-D03``) and its terms sign-off (X1). Adding a record is a
#: reviewed change; see ``docs/operations/live-data-sources.md``.
APPROVED_SOURCES: tuple[SourceRecord, ...] = ()


def registry_problems(sources: tuple[SourceRecord, ...]) -> list[str]:
    """Defects across a registry: per-record structure plus duplicate keys."""
    out: list[str] = []
    seen: set[str] = set()
    for source in sources:
        out.extend(f"{source.source_key}: {p}" for p in source.problems())
        if source.source_key in seen:
            out.append(f"{source.source_key}: duplicate source_key")
        seen.add(source.source_key)
    return out
