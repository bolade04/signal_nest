import type { components, operations } from './schema';

type S = components['schemas'];

export type SessionOut = S['SessionOut'];
export type UserOut = S['UserOut'];
export type MembershipOut = S['MembershipOut'];
export type LoginRequest = S['LoginRequest'];
export type RegisterRequest = S['RegisterRequest'];

export type OrganizationOut = S['OrganizationOut'];
export type WorkspaceOut = S['WorkspaceOut'];
export type WorkspaceCreate = S['WorkspaceCreate'];
export type BrandOut = S['BrandOut'];

// 6B-3A organization members and invitations (P6-AUTH-1). A role is
// organization-wide; there is no per-workspace membership.
export type Role = S['Role'];
export type OrganizationMemberOut = S['OrganizationMemberOut'];
export type MemberRoleUpdate = S['MemberRoleUpdate'];
export type InvitationCreate = S['InvitationCreate'];
/** The only response that carries the raw invitation token; it is never returned again. */
export type InvitationCreatedOut = S['InvitationCreatedOut'];
/** A pending invitation as administrators list it. Never carries the token. */
export type InvitationOut = S['InvitationOut'];
/** The roles an invitation may carry: every role except OWNER. */
export type InvitationRole = InvitationCreate['role'];
export type InvitationPreviewOut = S['InvitationPreviewOut'];
export type InvitationTokenRequest = S['InvitationTokenRequest'];
export type InvitationRegisterRequest = S['InvitationRegisterRequest'];

// 6B-4A password reset and email verification (P6-AUTH-2). Every answer is an
// empty 204; a token travels only in the JSON body.
export type PasswordResetRequest = S['PasswordResetRequest'];
export type PasswordResetConfirmRequest = S['PasswordResetConfirmRequest'];
/** Deliberately empty: the address is the signed-in account's own. */
export type EmailVerificationRequest = S['EmailVerificationRequest'];
export type EmailVerificationConfirmRequest = S['EmailVerificationConfirmRequest'];

// P6-UI-017 authenticated password change. The answer is an empty 204; the confirm
// field is the client's own and is never sent.
export type ChangePasswordRequest = S['ChangePasswordRequest'];

// P6-PRIV-1 data export and deletion. A deletion answers with a receipt that carries the
// independent verification report; the account deletion's receipt is the last answer the
// account ever gets (every token of it is refused afterwards).
export type AccountExportOut = S['AccountExportOut'];
export type OrganizationExportOut = S['OrganizationExportOut'];
export type OrganizationExportPageOut = S['OrganizationExportPageOut'];
export type AccountDeletionPreviewOut = S['AccountDeletionPreviewOut'];
export type MembershipImpactOut = S['MembershipImpactOut'];
export type AccountDeletionRequest = S['AccountDeletionRequest'];
export type AccountDeletionOut = S['AccountDeletionOut'];
export type OrganizationDeletionRequest = S['OrganizationDeletionRequest'];
export type OrganizationDeletionOut = S['OrganizationDeletionOut'];

export type BusinessProfileBase = S['BusinessProfileBase'];
export type BusinessProfileOut = S['BusinessProfileOut'];

export type OnboardingRequest = S['OnboardingRequest'];
export type OnboardingResult = S['OnboardingResult'];

export type LocationBase = S['LocationBase'];
export type LocationOut = S['LocationOut'];
export type GeoCoverageBase = S['GeoCoverageBase'];
export type GeoCoverageOut = S['GeoCoverageOut'];
/** W21 ADDR: confirm or withdraw that the business town lies within the location's area. */
export type LocalityConfirmationIn = S['LocalityConfirmationIn'];
export type GeocodeRequest = S['GeocodeRequest'];
export type GeocodeResponse = S['GeocodeResponse'];

export type ScoutRequestCreate = S['ScoutRequestCreate'];
export type ScoutRequestUpdate = S['ScoutRequestUpdate'];
export type ScoutRequestOut = S['ScoutRequestOut'];
export type ScoutRunResult = S['ScoutRunResult'];

// SB-C scouting schedule (dark-deployed recurrence controls).
export type ScoutScheduleOut = S['ScoutScheduleOut'];
export type ScoutScheduleCreate = S['ScoutScheduleCreate'];
export type ScheduleInterval = S['ScheduleInterval'];
export type ScheduleState = S['ScheduleState'];
export type SchedulingCapability = S['SchedulingCapabilityOut'];

export type JobOut = S['JobOut'];
export type JobListOut = S['JobListOut'];
export type JobEventOut = S['JobEventOut'];

export type OpportunityCard = S['OpportunityCard'];
export type OpportunityDetail = S['OpportunityDetail'];
export type OpportunityStatusUpdate = S['OpportunityStatusUpdate'];
export type ScoreBreakdown = S['ScoreBreakdown'];
export type ValidationEvidenceOut = S['ValidationEvidenceOut'];

// Batch 4B read-only opportunity intelligence (consumed by the Batch 4C panel).
export type OpportunityIntelligenceResponse = S['OpportunityIntelligenceResponse'];
export type IntelligencePayload = S['IntelligencePayload'];
export type IntelligenceFacts = S['IntelligenceFacts'];
export type IntelligenceInference = S['IntelligenceInference'];
export type InferredAttribute = S['InferredAttribute'];
export type IntelligenceRelevance = S['IntelligenceRelevance'];
export type IntelligenceScoreBreakdown = S['IntelligenceScoreBreakdown'];
export type IntelligenceEvidenceItem = S['IntelligenceEvidenceItem'];
export type IntelligenceProvenance = S['IntelligenceProvenance'];
export type IntelligenceSource = S['IntelligenceSource'];
export type IntelligenceVersionInfo = S['IntelligenceVersionInfo'];
export type ScoreFactor = S['ScoreFactor'];

// 3C-C opportunity feedback (dark-deployed human feedback loop).
export type FeedbackCreate = S['FeedbackCreate'];
export type FeedbackOut = S['FeedbackOut'];
export type FeedbackHistoryOut = S['FeedbackHistoryOut'];
export type FeedbackReason = S['FeedbackReason'];

// ---- Project Phase 5A recommendation briefs (lane P5A; generated contract types) ----
export type RecommendationBriefCreate = S['RecommendationBriefCreate'];
export type RecommendationBriefOut = S['RecommendationBriefOut'];
export type RecommendationBriefListOut = S['RecommendationBriefListOut'];
export type RecommendationBriefCapability = S['RecommendationBriefCapabilityOut'];
// ---- end Phase 5A recommendation briefs ----

export type ProductIn = S['ProductIn'];
export type AudienceIn = S['AudienceIn'];
export type CompetitorIn = S['CompetitorIn'];
export type BrandVoiceIn = S['BrandVoiceIn'];
export type OfferIn = S['OfferIn'];
export type ClaimIn = S['ClaimIn'];
export type CampaignIn = S['CampaignIn'];
// ---- Project Phase 5D campaigns: the dedicated router (5D-W1; I-5D share) ----
// Generated contract types only. `CampaignOut` is projected: no tenant columns.
export type CampaignMode = S['CampaignMode'];
export type CampaignStatus = S['CampaignStatus'];
export type CampaignOut = S['CampaignOut'];
export type CampaignPatch = S['CampaignPatch'];
// ---- end Phase 5D campaigns ----
export type SourcePrefIn = S['SourcePrefIn'];
export type ChannelPrefIn = S['ChannelPrefIn'];

export type FeedbackCapability = S['FeedbackCapabilityOut'];

// ---- Phase 5B approvals (W21 lane P5B) — begin -------------------------------------
// A decision binds one exact, immutable brief version; the controlling decision is the
// one with the highest `decision_seq` (the first item of a history page). The queue is
// the approver's work list: briefs awaiting a decision, in the frozen brief projection.
export type ApprovalDecision = S['ApprovalDecision'];
export type ApprovalReason = S['ApprovalReason'];
export type ApprovalDecisionCreate = S['ApprovalDecisionCreate'];
export type ApprovalOut = S['ApprovalOut'];
export type ApprovalHistoryOut = S['ApprovalHistoryOut'];
// The brief projection (RecommendationBriefOut / RecommendationBriefListOut) is aliased once,
// in the Phase 5A block above (I-5A/I-5B integration: one alias per type).
// ---- Phase 5B approvals (W21 lane P5B) — end ---------------------------------------

// --- Project Phase 5C: text creative generation (W21 lane P5C) — BEGIN ---------
// Generated contract types only. A draft is one immutable version generated from an
// approved recommendation brief; its output-side content review is embedded.
export type CreativeChannel = S['CreativeChannel'];
export type ClaimRisk = S['ClaimRisk'];
export type CreativeDraftCreate = S['CreativeDraftCreate'];
export type CreativeDraftOut = S['CreativeDraftOut'];
export type CreativeDraftListOut = S['CreativeDraftListOut'];
export type ContentReviewOut = S['ContentReviewOut'];
export type ContentFindingOut = S['ContentFindingOut'];
export type CreativeGenerationQueuedOut = S['CreativeGenerationQueuedOut'];
export type CreativeCapability = S['CreativeGenerationCapabilityOut'];
// --- Project Phase 5C: text creative generation (W21 lane P5C) — END -----------

// ---- Project Phase 5E: status analytics (W21 lane 5E-W2; I-5E share) — begin -----------
// Generated contract types only (`GET /workspaces/{ws}/analytics`). Every family is a closed
// shape; a figure without a basis is `null`, never 0.
export type WorkspaceAnalytics = S['AnalyticsOut'];
export type AnalyticsOpportunityCounts = S['OpportunityStateCounts'];
export type AnalyticsSubjectCounts = S['SubjectStateCounts'];
export type AnalyticsApprovalCounts = S['ApprovalStateCounts'];
export type AnalyticsReviewCounts = S['ReviewStateCounts'];
export type AnalyticsExportCounts = S['ExportStateCounts'];
export type AnalyticsLatency = S['LatencyOut'];
export type AnalyticsOutcomes = S['OutcomesOut'];
export type AnalyticsLocationTotals = S['LocationTotalsOut'];
export type AnalyticsLocationRow = S['LocationComparisonOut'];
// ---- Project Phase 5E: status analytics (W21 lane 5E-W2; I-5E share) — end -------------

// --- Project Phase 5E: in-app notifications (W21 lane 5E-W3, I-5E share) — BEGIN ---
// Generated contract types only. A notification carries no text and names no user: the
// feed is the session user's own, and the client renders a fixed message per event code.
export type NotificationEventCode = S['NotificationEventCode'];
export type NotificationOut = S['NotificationOut'];
export type NotificationFeedOut = S['NotificationFeedOut'];
export type NotificationPreferenceItem = S['NotificationPreferenceItem'];
export type NotificationPreferencesOut = S['NotificationPreferencesOut'];
export type NotificationPreferencesUpdate = S['NotificationPreferencesUpdate'];
export type NotificationsAnalyticsCapability = S['NotificationsAnalyticsCapabilityOut'];
// --- Project Phase 5E: in-app notifications (W21 lane 5E-W3, I-5E share) — END -----

// --- Project Phase 5E: audited manual export (5E-W1's routes; added at I-5E) — BEGIN ---
// Generated contract types only. The history lists records without their text; only the
// POST answers the rendered `content`.
export type ExportFormat = S['ExportFormat'];
export type DraftExport = S['ExportOut'];
export type DraftExportSummary = S['ExportHistoryItemOut'];
export type DraftExportHistory = S['ExportHistoryOut'];
export type ExportCapability = S['ExportCapabilityOut'];
// --- Project Phase 5E: audited manual export (5E-W1's routes; added at I-5E) — END -----

export type RuntimeSummary = S['RuntimeSummaryOut'];
export type RuntimeCapability = S['CapabilityOut'];
export type RuntimeCapabilities = S['CapabilitiesOut'];

// Operator-only capability governance + observability (4A-D). All of these are
// generated contract types — no hand-written shapes for internal endpoints.
export type Capability = S['Capability'];
export type DecisionSource = S['DecisionSource'];
export type CapabilityRegistryItem = S['CapabilityRegistryItemOut'];
export type CapabilityRegistry = S['CapabilityRegistryOut'];
export type CapabilityEffective = S['CapabilityEffectiveOut'];
export type CapabilityEffectiveList = S['CapabilityEffectiveListOut'];
export type CapabilityOverride = S['CapabilityOverrideOut'];
export type CapabilityOverridePage = S['CapabilityOverridePageOut'];
export type CapabilityOverrideMutation = S['CapabilityOverrideMutationOut'];
export type CapabilityOverrideSetIn = S['CapabilityOverrideSetIn'];
export type OperationalOverview = S['OperationalOverviewOut'];
export type TelemetryStatus = S['TelemetryStatusOut'];

// Campaign-context list endpoints return loosely-typed dict rows; every row
// carries at least an id alongside its input fields.
export type ContextRow = Record<string, unknown> & { id: string };

export interface OpportunityFilters {
  location_id?: string | null;
  campaign_id?: string | null;
  scout_request_id?: string | null;
  classification?: string | null;
  decision?: string | null;
  status?: string | null;
  risk_level?: string | null;
  market?: string | null;
  min_score?: number;
  search?: string | null;
  sort?: OpportunitySort;
  order?: string;
  limit?: number;
}

/** The feed's sort keys, as the API declares them (an unknown key is a 422). */
export type OpportunitySort = NonNullable<
  NonNullable<
    operations['list_opportunities_api_v1_workspaces__workspace_id__opportunities_get']['parameters']['query']
  >['sort']
>;
