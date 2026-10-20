// Display adapter only. Prices, review, lifecycle and targets belong to the native card.
const e8 = v => v == null ? null : Number(v) / 1e8;
const NAMES = { SbR: '지지 반등 롱', SbS: '지지 회복 롱', SbF: '지지 반전 롱',
  SxA: '지지 붕괴 숏', SxC: '지지 이탈 숏', RbR: '저항 회복 롱', RbC: '저항 돌파 롱',
  RfR: '저항 반락 숏', RfU: '저항 돌파 실패 숏', RfF: '저항 반전 숏' };
// Rust Debug variant (SbR) → canon code (SB-R); family = SB·SX·RB·RF.
// D-71 지표 보조 구간 카드(IND_PULLBACK): 구조 이름 대신 선 이름으로 부른다.
export const LINE_KO = { EMA20: 'EMA20', EMA50: 'EMA50', SESSION_VWAP: '당일 VWAP', WEEKLY_VWAP: '주간 VWAP', AVWAP_HIGH: '앵커 VWAP(고점)', AVWAP_LOW: '앵커 VWAP(저점)' };
// D-74 진입 점수(카드북 score_*): 마지막 판독. 거절된 판독도 나온다(score_enter).
// 등급 = 크기 단계(SizeTier ×0.5·1·2·3, D-63) · 플레이북 P1~P5 · 국면(score/regime.rs)
const GRADE_KO = { Top: '최상(×3)', High: '상(×2)', Base: '기본(×1)', Low: '하(×0.5)' };
const PLAYBOOK_KO = { TrendPullback: '추세 눌림', CounterTrend: '역추세', FailedBreak: '돌파 실패', Breakout: '돌파' };
const REGIME_KO = { HighVol: '고변동', Trend: '추세', Range: '박스' };
function readScore(row) {
  if (row.score_at_us == null) return null;
  return { grade: row.score_grade, gradeKo: GRADE_KO[row.score_grade] || row.score_grade, playbook: PLAYBOOK_KO[row.score_playbook] || row.score_playbook,
    regime: REGIME_KO[row.score_regime] || row.score_regime, stage: row.score_stage, p: e8(row.score_p_e8), er: e8(row.score_expected_r_e8),
    features: row.score_features && row.score_features !== '-' ? row.score_features : null, enter: row.score_enter, at: row.score_at_us };
}
const variantCode = v => /^(Sb|Sx|Rb|Rf)[A-Z]$/.test(v || '') ? `${v.slice(0, 2).toUpperCase()}-${v[2]}` : (v || '—');
// Display state: a filled stage = ENTERED; otherwise the native lifecycle (Created · Armed · Triggered · …).
export const cardState = (status, stages) => stages.some(t => t.filled) ? 'ENTERED'
  : ({ Created: 'CREATED', Armed: 'ARMED', Triggered: 'TRIGGERED' })[status] || String(status || 'UNKNOWN').toUpperCase();
const sideOf = v => /^(SHORT|SELL)$/i.test(String(v || '')) ? 'short' : /^(LONG|BUY)$/i.test(String(v || '')) ? 'long' : null;

export function readScenarioCards(rm, symbol, price) {
  const axis = rm.cardbook;
  const stageRows = new Map(), reasonRows = new Map();
  const group = (index, row) => {
    const rows = index.get(row.card_id);
    if (rows) rows.push(row); else index.set(row.card_id, [row]);
  };
  for (const row of axis?.rows || []) if (row.kind === 'STAGE') group(stageRows, row);
  for (const row of rm.whynot?.rows || []) if (row.card_id != null) group(reasonRows, row);
  return (axis?.rows || []).filter(r => r.kind === 'SUMMARY' && r.symbol === symbol)
    .map(row => {
      const entry = e8(row.entry_e8);
      const stages = (stageRows.get(row.card_id) || [])
        .sort((a, b) => a.ordinal - b.ordinal);
      const reasons = reasonRows.get(row.card_id) || [];
      const line = row.anchor_line || null, side = String(row.side).toLowerCase();
      const name = line ? `${LINE_KO[line] || line} 눌림 ${side === 'short' ? '숏' : '롱'}` : NAMES[row.variant] || row.variant;
      return { key: row.card_id, native: row, name, code: variantCode(row.variant), line, score: readScore(row),
        layer: row.tf, side: String(row.side).toLowerCase(), entry, limit: e8(row.order_limit_e8),
        stop: e8(row.thesis_e8), emerg: e8(row.emergency_e8), t1: e8(row.t1_e8), t2: e8(row.t2_e8),
        r: e8(row.net_room_e8), zone: { lo: e8(row.lo_e8), hi: e8(row.hi_e8), tf: row.tf },
        state: cardState(row.status, stages), createdAt: row.created_at_us ?? null, ttl: row.ttl_deadline_us ?? null,
        status: row.status, revision: row.card_revision, package: `${row.package_id || '—'} ${row.package_version || ''}`.trim(),
        align: row.alignment, rank: row.rank, stages, reasons,
        trig: row.trigger_source || '확정 발화 기록 없음', entryAllowed: row.entry_allowed,
        roomVerdict: row.room_verdict, asOf: axis.as_of, ledgerRef: axis.ledger_ref,
        stale: Boolean(axis.error || rm.whynot?.error || axis.state === 'STALE'),
        dist: price > 0 && entry != null ? (entry / price - 1) * 100 : null };
    });
}

export function readScenarioState(rm, symbol) {
  if (rm.cardbook?.error || rm.whynot?.error) return '엔진 조회 실패 · 마지막 확인 결과';
  if (!rm.cardbook || rm.cardbook.state === 'UNAVAILABLE') return '엔진 결과 미확인';
  if (rm.cardbook.state === 'UNSUPPORTED') return '엔진 카드 조회 미지원';
  if (rm.cardbook.state === 'STALE') return '엔진 카드 지연 · 마지막 확인 결과';
  const count = (rm.cardbook.rows || []).filter(r => r.kind === 'SUMMARY' && r.symbol === symbol).length;
  if (count) return `엔진 카드 ${count}개 · 확정 판단 기준`;
  const evaluations = readScenarioEvaluations(rm, symbol);
  if (evaluations.some(e => e.native.evaluation_state === 'FROZEN')) return '엔진 카드 0개 · 심볼 판단 격리 · 최근 평가 근거';
  if (evaluations.some(e => e.native.evaluation_state === 'INPUTS_UNAVAILABLE')) return '엔진 카드 0개 · 최근 생성 평가의 필수 입력 부족';
  if (evaluations.some(e => Number(e.native.omitted) > 0)) return '엔진 카드 0개 · 최근 평가 근거 일부만 제공';
  if (evaluations.length) return '엔진 카드 0개 · 최근 H1/H4 생성 평가 근거';
  return '엔진 카드 0개 · 현재 심볼의 생성 거절 사유는 제공되지 않음';
}

// Last successful evaluations keep their native timestamps across newer minute cuts.
export function readScenarioEvaluations(rm, symbol) {
  const axis = rm.whynot;
  const rows = (axis?.rows || []).filter(r => r.symbol === symbol && r.plan_scope === 'LAST_SCENARIO_EVALUATION');
  return rows.filter(r => r.kind === 'SCENARIO_EVALUATION')
    .sort((a, b) => b.at_us - a.at_us || String(a.tf).localeCompare(String(b.tf)))
    .map(row => ({ native: row, asOf: axis.as_of, ledgerRef: axis.ledger_ref,
      stale: Boolean(axis.error || axis.state === 'STALE'),
      candidates: rows.filter(r => r.evaluation_ref === row.evaluation_ref
        && ['CREATION_REFUSAL', 'CREATION_PACKAGE'].includes(r.kind)).map(candidate => ({
          ...candidate, atoms: rows.filter(r => r.kind === 'CREATION_ATOM' && r.candidate_ref === candidate.candidate_ref),
        })),
    }));
}

// Chart marks of what the engine did, oldest first: entry orders (created_at) and fills. Fill direction
// comes from its order; exits are reduce-only orders. Stage trigger hits are not projected yet (the
// trigger ledger keeps digests only; crypto-8c 10-13), so the desk does not draw them.
export function readEngineMarks(rm, symbol) {
  const out = [], rows = rm.orders?.rows || [], orders = new Map(rows.filter(r => r.kind === 'ORDER').map(r => [r.intent_hash, r]));
  for (const o of orders.values())
    if (o.symbol === symbol && !o.reduce_only && o.created_at_us != null)
      out.push({ kind: 'ORDER', at: o.created_at_us / 1e6, side: sideOf(o.side), price: e8(o.limit_e8), state: o.state ?? null, card: o.card_id ?? null });
  for (const f of rows)
    if (f.kind === 'FILL' && f.symbol === symbol && f.filled_at_us != null) {
      const o = orders.get(f.intent_hash);
      out.push({ kind: o?.reduce_only ? 'EXIT_FILL' : 'FILL', at: f.filled_at_us / 1e6, side: sideOf(o?.side), price: e8(f.fill_price_e8), qty: e8(f.qty_e8), card: o?.card_id ?? null });
    }
  return out.sort((a, b) => a.at - b.at || a.kind.localeCompare(b.kind));
}

const REASONS = {
  INPUTS_UNAVAILABLE: '필수 입력 부족으로 생성 평가 불가',
  MissingViews: '확정 구역 입력 없음', MissingPrice: '평가 가격 입력 없음',
  MissingViewsAndPrice: '확정 구역·평가 가격 입력 없음',
  NO_CREATION_ATTEMPT: '이 평가에서 생성 시도 없음', CREATION_REFUSED: '생성 조건에서 거절',
  CREATION_OBSERVED: '카드 생성 기록 있음', PACKAGE_ASSESSED: '패키지 조건 평가 기록',
  NO_TARGET: '다음 목표 구역 없음', ROOM_FAIL: '비용 반영 목표 여유 부족', COST_FAIL: '진입 비용 초과',
  PACKAGE_ROOM_FAIL: '패키지의 목표 여유 기준 미달', INCOMPLETE_PROFILE: '필수 가격·비용 근거 부족',
  NOT_ACTIVE: '현재 활성 구역 조건 미충족', DUPLICATE: '기존 카드와 중복',
  PACKAGE_INELIGIBLE: '패키지 조건 미충족', PACKAGE_PRIORITY_RANKED_OUT: '패키지 우선순위에서 제외',
  PACKAGE_RECIPE_SCOPE: '패키지 레시피 범위 밖', PACKAGE_CONDITIONS_PASSED: '패키지 생성 조건 통과',
  PACKAGE_INVALIDATION_PASSED: '패키지 무효화 조건 통과', PACKAGE_ENTRY_REFUSED: '패키지 검토에서 진입 차단',
  'NOT_READY:TRACK_STATE': '구역 상태 미준비', 'NOT_READY:TREND_CONTEXT': '추세 입력 미준비',
};
export const describeScenarioReason = reason => REASONS[reason] || reason || '사유 미제공';
