---
type: research
status: measured
owner_id: research-lead
updated: 2026-09-16
tags: [crypto, dead-code, symbols]
---
# 파일 밖 참조 0 공개 심볼 (2026-09-16 실측)

> 스크립트: 최상위 `def`/`class` 2,864개를 단어 일치로 src·tests·scripts·dashboard 전수 대조. 아래 174개(77파일)는 **자기 파일 밖 어디에서도 이름이 등장하지 않는** 공개 심볼이다. 자기 파일 내부 사용(반환형·프로토콜)은 포함되므로 삭제 판정은 파일 단위 검토가 필요하다. 근거 = `STRATEGY.md` §16-13.

| 파일 | 수 | 심볼:줄 |
|---|---|---|
| `app/boot.py` | 1 | `AppLease:80` |
| `app/entry_execution.py` | 4 | `DepthBookSource:245` · `OwnerLeaseStore:259` · `EntryExecutionOutcome:278` · `EntryExecutionReport:362` |
| `app/entry_service.py` | 1 | `EffectPreparationPort:58` |
| `app/execution_capture.py` | 1 | `ExecutionCaptureBatch:25` |
| `app/exit_execution.py` | 2 | `ExitLeaseStore:140` · `ExitExecutionReport:174` |
| `app/flow_reader.py` | 1 | `FlowObservationQueries:149` |
| `app/loops/watch_loop.py` | 1 | `ClosedCandleSource:63` |
| `app/manage_execution.py` | 8 | `DepthSource:432` · `VenueBracketSource:438` · `KillExitSource:444` · `FlowReadsSource:457` · `ManageLeaseStore:752` · `ManageExecutionReport:825` · `AddAdmissionPort:948` · `CampaignAllocationPort:963` |
| `app/opportunity_gate.py` | 1 | `ManagementExposureAllocation:224` |
| `app/passive_tape.py` | 2 | `AggTradesSource:60` · `MeasurementBookSource:73` |
| `entry/execution_policy.py` | 2 | `PassiveExecutionCandidate:70` · `EntryRegionVerdict:271` |
| `entry/invalidation.py` | 1 | `closed_bar_grid_floor:29` |
| `entry/premise.py` | 5 | `birth_premise_digest:137` · `persistent_premise_digest:180` · `trigger_premise_digest:217` · `birth_breach:273` · `persistent_breach:284` |
| `execution/protection.py` | 1 | `protection_lost_event:199` |
| `market_data/conditions.py` | 1 | `OverlayProducerContract:371` |
| `market_data/horizons.py` | 2 | `policy_window_bars:337` · `sample_window_bars:351` |
| `market_data/hyperliquid_collector.py` | 1 | `HyperliquidCaptureResult:32` |
| `market_data/liquidation_estimate.py` | 4 | `LiquidationEstimatePolicy:366` · `DirectionPriorBar:561` · `direction_prior_bars:583` · `long_probabilities:620` |
| `market_data/macro_alignment.py` | 1 | `MacroAlignmentComponent:73` |
| `market_data/macro_calendar.py` | 1 | `OfficialMacroScheduleSource:381` |
| `market_data/macro_relation.py` | 2 | `MacroHistory:120` · `MarkHistory:124` |
| `market_data/source_fields.py` | 2 | `SourceCapability:105` · `SourceFieldFreshnessPolicy:172` |
| `market_data/sources/binance_streams.py` | 6 | `StreamCapabilityCensus:190` · `StreamReceipt:286` · `MarkStreamRead:308` · `BookTickerStreamRead:329` · `ClosedBarRead:382` · `StreamHealth:398` |
| `market_data/sources/deribit_options.py` | 1 | `OptionChainFetch:70` |
| `market_data/sources/exchange_clock.py` | 1 | `ClockOffsetSample:176` |
| `market_data/sources/hyperliquid_source.py` | 2 | `WalletPosition:155` · `parse_leaderboard:198` |
| `market_data/sources/macro_sources.py` | 1 | `EarningsEvent:61` |
| `market_data/us_session.py` | 1 | `regular_close_time:305` |
| `position/barrier_facts.py` | 2 | `BarrierRejectionRead:185` · `PyramidStructureReads:340` |
| `position/charter.py` | 1 | `AddLadderPlan:230` |
| `position/flow_facts.py` | 1 | `ReversalCategoryEvaluation:763` |
| `position/intent.py` | 1 | `canonical_add_intent_payload:319` |
| `position/journal.py` | 1 | `GroupEvidenceSnapshot:141` |
| `research/learn/acceptance.py` | 3 | `metric_value_problem:175` · `GrowthStageResult:438` · `GrowthTrialLedger:595` |
| `research/learn/attribution.py` | 2 | `RealizedEconomics:436` · `TradeCampaignLayerAttribution:918` |
| `research/learn/calibration.py` | 1 | `ShrinkageEstimate:195` |
| `research/learn/capture_completeness.py` | 1 | `CaptureGapInterval:170` |
| `research/learn/cross_symbol_predictive.py` | 3 | `ResidualFit:610` · `LagReading:647` · `section_moment_unit:775` |
| `research/learn/exit_review.py` | 4 | `KillEpisode:740` · `KillEpisodeReader:790` · `DecisionRecordReader:913` · `MarkSeriesReader:919` |
| `research/learn/join_closure.py` | 9 | `JoinEdgeV1:55` · `JoinClosureManifestV1:63` · `RiskDecisionReader:115` · `ManageDecisionReader:119` · `CampaignManagementReader:123` · `ExecutionTraceReader:129` · `CalibrationOutcomeReader:137` · `ExitReviewReader:145` · `CaptureManifestReader:149` |
| `research/learn/scan_disposition.py` | 3 | `scan_capture_expectation_digest:346` · `BaselineArrivalRate:645` · `ScanReasonBucket:760` |
| `research/learn/trials.py` | 1 | `GrowthLookRequest:215` |
| `research/replay/dataset.py` | 4 | `DatasetError:113` · `ArchiveSeries:131` · `DatasetFilePlan:299` · `DatasetFieldCoverage:986` |
| `research/replay/decision_audit.py` | 1 | `DecisionJournalAuditReport:24` |
| `research/replay/driver.py` | 4 | `manage_mode_note_for:260` · `ReplayFidelity:438` · `ReplayTimeAxis:471` · `ReplayReview:512` |
| `research/replay/loader.py` | 1 | `CapturedFundingCoverage:505` |
| `research/replay/report.py` | 13 | `GroupPerformance:420` · `EquityPoint:502` · `CapitalSimulation:516` · `ExecutionFunnel:560` · `ExposurePoint:604` · `AllocationCensus:634` · `TradeDistribution:860` · `SplitCohort:908` · `ConsistencyVerdict:956` · `HoldoutSplit:983` · `ExcursionCensus:1060` · `AcceptanceReadiness:1849` · `QuantReport:1992` |
| `research/replay/universe.py` | 1 | `EventAxis:129` |
| `risk/economic_geometry.py` | 1 | `BaselineComparison:290` |
| `risk/hazard_sizing_policy.py` | 1 | `news_size_multiplier:171` |
| `risk/joint_allocation.py` | 1 | `AllocationVerdict:1584` |
| `risk/portfolio_reducer.py` | 3 | `AuthoritySnapshotReader:152` · `ClaimCounter:156` · `PortfolioReduction:165` |
| `risk/sizing.py` | 1 | `open_symbol_notional:127` |
| `setup/geometry_primitives/pattern_retest.py` | 1 | `build_short_pattern_retest_candidate:368` |
| `setup/geometry_primitives/structural_stop.py` | 2 | `StructuralStopVerdict:190` · `target_bands:231` |
| `setup/structure_location.py` | 2 | `LegLocationVerdict:196` · `StructureLocationVerdict:222` |
| `setup/weights.py` | 1 | `evidence_cluster_id:265` |
| `storage/candle_history.py` | 5 | `CandleWindow:169` · `SyncReport:193` · `BackfillReport:208` · `SyncState:224` · `ClosedBarSource:233` |
| `storage/effect_store.py` | 4 | `PassiveConflictResolutionOutcome:134` · `ShadowOpenPosition:296` · `ShadowAccountState:305` · `EffectTransitionV1:785` |
| `storage/exposure_targets.py` | 3 | `ExposureSourceState:166` · `install_exposure_schema:457` · `read_legacy_parents:766` |
| `storage/hyperliquid_observations.py` | 1 | `StoredConsensus:37` |
| `storage/kill.py` | 1 | `ClaimRateCounts:1429` |
| `storage/market_data.py` | 1 | `PublicWebSocketRequest:79` |
| `storage/notify.py` | 2 | `SendOutcome:176` · `NotifierStatus:182` |
| `storage/resolver.py` | 1 | `cached_host_count:131` |
| `storage/scenario_store.py` | 4 | `ScenarioLegRuntimeReceiptV1:961` · `LegRuntimeReceiptUnavailable:975` · `read_leg_runtime_receipt:1004` · `LegRevisionMismatch:1301` |
| `storage/source_availability.py` | 2 | `RawPayloadRead:173` · `RawRetentionResult:182` |
| `storage/sqlite_conn.py` | 1 | `PooledConnection:87` |
| `storage/telegram_ssl.py` | 1 | `telegram_ssl_context:43` |
| `storage/trade_campaign_ledger.py` | 5 | `CampaignFlatObservation:1302` · `CampaignLifecycleReceipt:1330` · `CampaignFlatCandidatePage:1342` · `PendingCampaignAddOrigin:1348` · `CampaignAddDisposition:1362` |
| `strategies/migration_manifest.py` | 7 | `CouplingKind:11` · `EngineMigrationState:20` · `StrategyMigrationState:28` · `LegacyStrategyDisposition:37` · `LegacyEngineDisposition:67` · `MigrationManifest:85` · `build_legacy_migration_manifest:328` |
| `strategies/pattern_primitives.py` | 3 | `right_confirmed_pivots:883` · `fit_pattern_line:925` · `pattern_apex_index:957` |
| `strategies/promoted_parameters.py` | 2 | `ParameterAccessor:41` · `declared_names:308` |
| `strategies/requirements.py` | 1 | `frame_receive_reference:50` |
| `structure/profile.py` | 1 | `ProfileShapeFacts:23` |
| `structure/query.py` | 1 | `StructureObstacle:260` |
| `structure/swing.py` | 1 | `SwingTouch:159` |