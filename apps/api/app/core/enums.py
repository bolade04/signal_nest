"""Canonical enums shared across domain modules.

These values reach the frontend through the OpenAPI document (``apps/api/openapi.json``) and
the types generated from it (``apps/web/src/api/schema.d.ts``, ``npm run gen:types``), so the
UI and backend agree on status vocabularies without duplicating business logic.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MARKETER = "marketer"
    REVIEWER = "reviewer"
    VIEWER = "viewer"
    COMPLIANCE_REVIEWER = "compliance_reviewer"


class CoverageType(StrEnum):
    CITY = "city"
    METRO = "metro"
    COUNTY = "county"
    STATE = "state"
    COUNTRY = "country"
    MULTI_CITY = "multi_city"
    MULTI_STATE = "multi_state"
    RADIUS = "radius"
    ONLINE = "online"


class CampaignMode(StrEnum):
    SAME_FOR_ALL = "same_for_all"
    PER_LOCATION = "per_location"
    GROUPED = "grouped"
    RECOMMEND = "recommend"


class ScoutRequestStatus(StrEnum):
    DRAFT = "draft"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class ScheduleInterval(StrEnum):
    """Bounded recurrence cadence for a scouting schedule (SB-B).

    Only two cadences exist and the minimum interval is 24h, so a schedule can
    never enqueue more than once per day. ``daily`` recurs every 24 hours and
    ``weekly`` every 7 days — pure fixed intervals with no clock-of-day, timezone
    or DST semantics.
    """

    DAILY = "daily"
    WEEKLY = "weekly"


class ScheduleState(StrEnum):
    """Derived lifecycle state of a scouting schedule surfaced to the customer (SB-C).

    Never persisted — always computed from the row plus the live job state so it can
    never drift from reality:

    * ``paused`` — disabled; drives no work.
    * ``active`` — enabled and a live tick chain is actually fanning out runs.
    * ``activation_required`` — enabled but not yet started. A schedule created while
      the feature was dark (or before the flag was turned on) is intentionally *not*
      auto-seeded; it stays here until an explicit resume/activate action starts it.
    * ``stalled`` — enabled, but the recurring chain stopped because its last
      finished tick *failed* and could not be re-seeded (P6-PLAT-6). Kept distinct
      from ``activation_required`` so a broken chain is visible as a failure; an
      explicit resume/activate restarts it.
    """

    PAUSED = "paused"
    ACTIVE = "active"
    ACTIVATION_REQUIRED = "activation_required"
    STALLED = "stalled"


class SourceType(StrEnum):
    MANUAL = "manual"
    WEBSITE_SCAN = "website_scan"
    COMPETITOR_SCAN = "competitor_scan"
    RSS_NEWS = "rss_news"
    REDDIT = "reddit"
    REVIEWS = "reviews"
    GOOGLE_TRENDS = "google_trends"
    META_AD_LIBRARY = "meta_ad_library"
    TIKTOK_CREATIVE_CENTER = "tiktok_creative_center"


class SignalType(StrEnum):
    COMPLAINT = "complaint"
    PAIN_POINT = "pain_point"
    QUESTION = "question"
    BUYING_INTENT = "buying_intent"
    COMPETITOR_DISSATISFACTION = "competitor_dissatisfaction"
    FEATURE_REQUEST = "feature_request"
    PRODUCT_CONFUSION = "product_confusion"
    TREND_DISCUSSION = "trend_discussion"
    POSITIVE_TREND = "positive_trend"
    LOCAL_OPPORTUNITY = "local_opportunity"
    REVIEW_COMPLAINT = "review_complaint"
    SEARCH_DEMAND_CHANGE = "search_demand_change"
    SEO_GAP = "seo_gap"
    COMPETITOR_WEBSITE_GAP = "competitor_website_gap"
    OBJECTION = "objection"
    SEASONAL_OPPORTUNITY = "seasonal_opportunity"
    FAQ = "faq"
    NEWS_TRIGGER = "news_trigger"


class PainPointDNA(StrEnum):
    TRUST_ISSUE = "trust_issue"
    PRICE_FRUSTRATION = "price_frustration"
    SPEED_COMPLAINT = "speed_complaint"
    POOR_CUSTOMER_SERVICE = "poor_customer_service"
    PRODUCT_CONFUSION = "product_confusion"
    SAFETY_CONCERN = "safety_concern"
    CONVENIENCE_PROBLEM = "convenience_problem"
    QUALITY_CONCERN = "quality_concern"
    LACK_OF_TRANSPARENCY = "lack_of_transparency"
    HIDDEN_FEES = "hidden_fees"
    BAD_USER_EXPERIENCE = "bad_user_experience"
    SOCIAL_EMBARRASSMENT = "social_embarrassment"
    FEAR_OF_BEING_SCAMMED = "fear_of_being_scammed"
    NEED_FOR_STATUS = "need_for_status"
    NEED_FOR_PROOF = "need_for_proof"
    NEED_FOR_RELIABILITY = "need_for_reliability"


class OpportunityClassification(StrEnum):
    NOISE = "noise"
    DISCUSSION_ONLY = "discussion_only"
    WEAK = "weak"
    EARLY = "early"
    EMERGING = "emerging"
    VALIDATED = "validated"
    HIGH_PRIORITY = "high_priority"
    DEAD = "dead"


class DecisionAction(StrEnum):
    ACT_NOW = "act_now"
    ACT_SOON = "act_soon"
    MONITOR = "monitor"
    ARCHIVE = "archive"
    IGNORE = "ignore"
    STAY_SILENT = "stay_silent"
    BLOCK = "block"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    BLOCKED = "blocked"


class ConfidenceLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OpportunityStatus(StrEnum):
    NEW = "new"
    SAVED = "saved"
    MONITORING = "monitoring"
    IGNORED = "ignored"
    ACTIONED = "actioned"


class ExplanationSource(StrEnum):
    """Where an opportunity's explanation text came from (P6-LLM-5).

    ``model``: validated output of the configured LLM provider (in local/demo mode
    that is the deterministic mock), screened before persistence. ``degraded``: the
    provider failed - to explain the opportunity or to classify one of its signals -
    and fixed placeholder copy was stored instead. ``rule_based``: below the
    relevance action floor; deterministic copy, no explanation requested from the
    model (which still classified the signals). ``withheld``: the model replied but
    its explanation text failed output screening (P6-LLM-3) and fixed copy was
    stored instead. ``budget_limited``: a model call the opportunity needed was not
    made because the run's call cap or the workspace's monthly budget was reached
    (P6-LLM-4). A NULL column predates the marker and means "not recorded" - it is
    never backfilled by guessing.
    """

    MODEL = "model"
    DEGRADED = "degraded"
    RULE_BASED = "rule_based"
    WITHHELD = "withheld"
    BUDGET_LIMITED = "budget_limited"


class ClaimRisk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    BLOCKED = "blocked"


class RejectionReason(StrEnum):
    """Structured, explainable reasons a signal is suppressed by the intelligence core.

    Ordered from cheapest/most-decisive to weakest. A suppressed signal always
    carries exactly one of these plus a human rationale, so a rejection is as
    auditable as an acceptance.
    """

    NOISE = "noise"
    OUT_OF_CONTEXT = "out_of_context"
    OUT_OF_MARKET = "out_of_market"
    DUPLICATE = "duplicate"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    POLICY_BLOCKED = "policy_blocked"
    WEAK_SIGNAL = "weak_signal"


class FeedbackReason(StrEnum):
    """Structured, closed-vocabulary reason a customer attaches to opportunity feedback (3C-B).

    The reason is always *optional* — feedback is a required binary
    useful/not-useful judgement plus, at most, one of these codes. There is no
    free-text alternative by design. Each code carries a fixed **polarity**:
    positive codes may only accompany useful feedback and negative codes only
    not-useful feedback (see ``POSITIVE_FEEDBACK_REASONS`` /
    ``NEGATIVE_FEEDBACK_REASONS``). ``other`` is negative — it exists to let a
    customer flag an unmodelled problem without opening free text.
    """

    # Positive — may accompany is_useful=True only.
    USEFUL_INSIGHT = "useful_insight"
    STRONG_EVIDENCE = "strong_evidence"
    COMMERCIALLY_RELEVANT = "commercially_relevant"
    CORRECT_MARKET = "correct_market"

    # Negative — may accompany is_useful=False only.
    IRRELEVANT = "irrelevant"
    WRONG_MARKET = "wrong_market"
    WEAK_EVIDENCE = "weak_evidence"
    DUPLICATE = "duplicate"
    OUTDATED = "outdated"
    NOT_COMMERCIALLY_USEFUL = "not_commercially_useful"
    OTHER = "other"


#: Reason codes that are only valid when the feedback is useful (``is_useful=True``).
POSITIVE_FEEDBACK_REASONS: frozenset[FeedbackReason] = frozenset(
    {
        FeedbackReason.USEFUL_INSIGHT,
        FeedbackReason.STRONG_EVIDENCE,
        FeedbackReason.COMMERCIALLY_RELEVANT,
        FeedbackReason.CORRECT_MARKET,
    }
)

#: Reason codes that are only valid when the feedback is not useful (``is_useful=False``).
NEGATIVE_FEEDBACK_REASONS: frozenset[FeedbackReason] = frozenset(
    {
        FeedbackReason.IRRELEVANT,
        FeedbackReason.WRONG_MARKET,
        FeedbackReason.WEAK_EVIDENCE,
        FeedbackReason.DUPLICATE,
        FeedbackReason.OUTDATED,
        FeedbackReason.NOT_COMMERCIALLY_USEFUL,
        FeedbackReason.OTHER,
    }
)


# --- Project Phase 5B approvals (W21 CF-1) -----------------------------------------
# Bare closed vocabularies join this module (Project Phase 5 plan §6.2.1); the approval
# reason codes and their polarity sets live with their domain in ``app.approvals.reasons``.


class ApprovalDecision(StrEnum):
    """The closed decision vocabulary of an append-only approval row (Phase 5B).

    A change of mind is a new row, never an edit: ``revoked`` withdraws an earlier
    approval of the same subject version. The controlling decision for a subject version
    is the row with the highest ``decision_seq``; consumers gate on that latest row,
    never on "an approved row exists".
    """

    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"


class ApprovalSubjectType(StrEnum):
    """What an approval decides on (Phase 5B).

    Closed: recommendation briefs since CF-1; ``creative_draft`` joined at CF-2 (Phase
    5C), together with the widening migration of the matching CHECK.
    """

    RECOMMENDATION_BRIEF = "recommendation_brief"
    CREATIVE_DRAFT = "creative_draft"


# --- Project Phase 5C creative generation (W21 CF-2) -------------------------------


class CreativeChannel(StrEnum):
    """The text channel a creative draft is written for (Phase 5C; text-first: no image,
    video or audio channel exists). The list is a CF-2 proposal recorded for review."""

    SOCIAL_POST = "social_post"
    EMAIL = "email"
    SEARCH_AD = "search_ad"
    SMS = "sms"
    LANDING_PAGE = "landing_page"


# --- Project Phase 5D/5E consolidated freeze (W21 CF-3) ------------------------------
# Three more bare closed vocabularies of the plan's nine (§6.2.1): campaign status,
# notification event code and export format. The jurisdiction code (+ ``UNRESOLVED``) lives
# with its domain in ``app.jurisdiction.codes``.


class CampaignStatus(StrEnum):
    """The closed lifecycle vocabulary of a campaign (Phase 5D campaign hardening).

    Validated at the schema layer and by ``ck_campaign_status``. The plan names the enum, not
    its members: these are CF-3's proposal, accepted by the coordinator and disclosed as
    PROPOSED. ``active`` is the default, as it was for the free-string column. Nothing in the
    product reads a campaign's status yet; the members are a vocabulary, not behaviour.
    """

    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class NotificationEventCode(StrEnum):
    """The closed vocabulary of in-app notification events (Phase 5E).

    Exactly the five events the 5E plan names. Each event's ``subject_id`` names one row:
    ``brief.created`` a ``recommendation_briefs`` row, ``approval.decided`` an ``approvals``
    row, ``draft.generated`` a ``creative_drafts`` row, ``review.blocked`` a
    ``content_reviews`` row and ``export.completed`` an ``exports`` row
    (:data:`NOTIFICATION_SUBJECT_TABLES`). In-app only: no event is ever mailed or texted.
    """

    BRIEF_CREATED = "brief.created"
    APPROVAL_DECIDED = "approval.decided"
    DRAFT_GENERATED = "draft.generated"
    REVIEW_BLOCKED = "review.blocked"
    EXPORT_COMPLETED = "export.completed"


#: The table whose row a notification's ``subject_id`` names, per event code.
NOTIFICATION_SUBJECT_TABLES: Mapping[NotificationEventCode, str] = MappingProxyType(
    {
        NotificationEventCode.BRIEF_CREATED: "recommendation_briefs",
        NotificationEventCode.APPROVAL_DECIDED: "approvals",
        NotificationEventCode.DRAFT_GENERATED: "creative_drafts",
        NotificationEventCode.REVIEW_BLOCKED: "content_reviews",
        NotificationEventCode.EXPORT_COMPLETED: "exports",
    }
)


class ExportFormat(StrEnum):
    """The closed set of manual-export render formats (Phase 5E). Text only."""

    TEXT_PLAIN = "text/plain"
    TEXT_MARKDOWN = "text/markdown"
    JSON = "json"


# --- Phase 7A media assets (CF-7A-0, media plan v3 §3 M0) ----------------------------
# The closed vocabularies of the four M0 media tables (``app.media.models``). Each is held by
# a database CHECK built from these members and compared, in both directions, with the
# migrated database under the ``PP5-CHK-001`` control (``test_cf7a0_contract_migration``). A
# later freeze (CF-7A-1, CF-7A-2) widens a set only with its own widening migration.


class MediaAssetKind(StrEnum):
    """What a logical media asset is (release 1, media plan v3 M0 and §2.4).

    Release 1 accepts uploads of exactly these two kinds: raster images, which are decoded
    and re-encoded on upload, and fonts, which are parsed and validated. **SVG is excluded**,
    not rasterised: no kind and no content type admits it (CF-7A-0's proposal; the plan leaves
    "excluded or rasterised on upload" to the CF-7A-0 review).
    """

    RASTER_IMAGE = "raster_image"
    FONT = "font"


class MediaContentType(StrEnum):
    """The declared and stored content types release 1 accepts, by kind.

    The raster types are the three the decode-and-re-encode path supports; the font types are
    TrueType, OpenType and WOFF 1. WOFF 2, font collections, GIF, SVG and every other type are
    refused. ``media_allowed_types`` (``Settings``) may narrow this set, never widen it.
    """

    IMAGE_PNG = "image/png"
    IMAGE_JPEG = "image/jpeg"
    IMAGE_WEBP = "image/webp"
    FONT_TTF = "font/ttf"
    FONT_OTF = "font/otf"
    FONT_WOFF = "font/woff"


#: The partition of :class:`MediaContentType` by :class:`MediaAssetKind`: every content type
#: belongs to exactly one kind. ``ck_media_object_kind_content_type`` is built from it, so a
#: stored object's type always matches its asset's kind.
MEDIA_CONTENT_TYPES_BY_KIND: Mapping[MediaAssetKind, frozenset[MediaContentType]] = (
    MappingProxyType(
        {
            MediaAssetKind.RASTER_IMAGE: frozenset(
                {
                    MediaContentType.IMAGE_PNG,
                    MediaContentType.IMAGE_JPEG,
                    MediaContentType.IMAGE_WEBP,
                }
            ),
            MediaAssetKind.FONT: frozenset(
                {
                    MediaContentType.FONT_TTF,
                    MediaContentType.FONT_OTF,
                    MediaContentType.FONT_WOFF,
                }
            ),
        }
    )
)


class MediaAssetState(StrEnum):
    """The lifecycle of a logical media asset (CF-7A-0 proposal).

    ``pending``: created with its upload session; no object has been promoted yet.
    ``active``: its checked, sanitised object is stored under the asset prefix.
    ``withdrawn``: taken out of use (for example by a takedown); new uses are refused.
    Deletion is not a state: an erased asset's rows and objects are gone.
    """

    PENDING = "pending"
    ACTIVE = "active"
    WITHDRAWN = "withdrawn"


class MediaObjectState(StrEnum):
    """The lifecycle of one stored object or upload record (CF-7A-0 proposal).

    An upload record starts ``upload_pending`` under the tenant upload prefix and ends in
    exactly one of: ``promoted`` (checked and promoted; its upload-prefix object is deleted
    with every version), ``rejected`` (refused at completion and never promoted; its
    upload-prefix object is deleted with every version) or ``aborted`` (abandoned or
    expired; an in-progress multipart upload is aborted). The promoted, sanitised bytes are a
    separate ``stored`` object under the asset prefix.
    """

    UPLOAD_PENDING = "upload_pending"
    PROMOTED = "promoted"
    REJECTED = "rejected"
    ABORTED = "aborted"
    STORED = "stored"


class MediaProvenanceOrigin(StrEnum):
    """How a stored media object was made (the provenance record, MD-4).

    Release 1's M0 has one origin: a customer upload, checked and sanitised. Generation and
    rendering origins join at CF-7A-1 and CF-7A-2 with their own widening migrations.
    """

    CUSTOMER_UPLOAD = "customer_upload"


class MediaRightsBasis(StrEnum):
    """On what basis a rights record asserts the right to use an asset (MD-4).

    Release 1's M0 has one basis: the uploading customer's attestation. A licence basis (the
    licensed default font set, library music) joins at CF-7A-1 with its own columns.
    """

    CUSTOMER_ATTESTATION = "customer_attestation"
