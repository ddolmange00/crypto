// 데스크 화면 골격. 2026-10-21 TERDIEN 스타일(정민님 승인 캔버스 KiSWC5cDAuttfF7mVgFX5D): 상단 바 + 상태 줄 + 접힌 아이콘 메뉴,
// 관찰 = 차트 + 오른쪽 도구 패널(추세·셋업·호가·지표·청산·옵션·파생·뉴스·일정). 내용은 desk.js가 채운다.
export default `<section class="splash" id="splash" aria-label="시작"><canvas id="splCanvas" aria-hidden="true"></canvas><div class="spl-text" id="splText"><p class="spl-sub" id="splSub">CRYPTO TRADING DESK</p><ol class="boot" id="bootLines"></ol></div><p class="spl-hint">아무 키나 누르면 건너뜁니다</p></section>
<header class="top">
  <span class="brand">CRYPTO</span>
  <div class="mtape" id="mtape" aria-label="시세 테이프"><div class="mtape-track" id="tapeTrack"></div></div>
  <div class="tr">
    <span class="num" id="clock"></span>
    <span class="badge" title="운영 모드 — 섀도우(거래소 주문 없음)"><span class="pulse" aria-hidden="true"></span>SHADOW</span>
    <button class="ib" id="themeBtn" type="button" aria-label="밝은 화면과 어두운 화면 바꾸기"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg></button>
    <button class="ib" type="button" data-go="sys" id="warnBtn" aria-label="경고"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/></svg><span class="num cnt" id="warnN" hidden></span></button>
  </div>
</header>
<div class="gbar" id="gbar"></div>
<div class="shell">
<nav class="rail" id="menu" aria-label="메뉴"></nav>
<main>
<section class="page" id="pg-brief">
  <div class="regime-head" id="regimeHead">
    <div class="verdict" id="briefVerdict"></div>
    <div class="regime" id="regime" style="margin-top:10px"></div>
  </div>
  <div class="toprow">
    <div class="pn"><div class="pn-h"><h2>주요 심볼</h2><span class="meta">엔진 구간 기준 · 줄 누르면 빠른 보기</span></div>
      <div class="tbl-wrap"><table class="t" id="symTable"><thead><tr><th>심볼</th><th>현재가</th><th>24h · 7일</th><th>4H 흐름 30일</th><th class="l">가까운 차단 구간</th><th>위치</th><th>24h 거래대금</th><th>OI 7일</th><th>펀딩</th><th>롱숏비</th></tr></thead><tbody></tbody></table></div>
    </div>
    <div class="calcell"><div class="pn calpn"><div class="pn-h"><h2>일정</h2><span class="meta" id="calMeta"></span></div>
      <div class="calscroll"><div id="calGrid"></div><button class="calnext" id="calNext"></button></div></div></div>
  </div>
  <div class="grid brief">
    <div class="col">
      <div class="pn"><div class="pn-h"><h2>상대강도</h2><span class="meta">30일</span></div><svg class="svgbox" id="rsChart" viewBox="0 0 900 210"></svg></div>
      <div class="pn"><div class="pn-h"><h2>알트 시즌 신호</h2></div><div id="altBox"></div></div>
      <div class="row2">
        <div class="pn"><div class="pn-h"><h2>BTC 4시간 · 청산 군집</h2></div><div class="lwbox" id="btcLiq" style="height:270px"></div></div>
        <div class="pn"><div class="pn-h"><h2>가격 × 미결제약정</h2><span class="meta"><span id="quadMeta"></span></span></div><svg class="svgbox" id="quad" viewBox="0 0 360 240"></svg><p class="muted" id="quadNote" style="font-size:13px"></p></div>
      </div>
      <div class="row3">
        <div class="pn"><div class="pn-h"><h2>공포·탐욕</h2><span class="meta" id="fgMeta"></span></div><svg class="svgbox" id="fgChart" viewBox="0 0 300 120"></svg></div>
        <div class="pn"><div class="pn-h"><h2>스테이블코인 공급</h2><span class="meta" id="scMeta"></span></div><svg class="svgbox" id="scChart" viewBox="0 0 300 120"></svg></div>
        <div class="pn"><div class="pn-h"><h2>BTC 옵션</h2></div><div id="optBrief"></div></div>
      </div>
    </div>
    <div class="col">
      <div class="pn"><div class="pn-h"><h2>자산 vs BTC</h2></div>
        <div class="regime" id="eqChips"></div><div class="lwbox" id="eqMini" style="height:190px"></div></div>
    </div>
  </div>
  <div class="row3 botrow" id="briefBot">
    <div class="pn"><div class="pn-h"><h2>열린 포지션</h2></div><div class="tbl-wrap"><table class="t" id="posMini"><thead><tr><th>심볼</th><th>평단 → 현재</th><th>ROE</th><th>RR</th></tr></thead><tbody></tbody></table></div></div>
    <div class="pn"><div class="pn-h"><h2>최근 주문·체결</h2></div><div class="reasons" id="fillsMini"></div></div>
    <div class="pn"><div class="pn-h"><h2>뉴스</h2><span class="meta">가중치 낮음 · 최근 6건</span></div><div id="briefNews"></div></div>
  </div>
</section>

<section class="page" id="pg-obs" hidden>
  <div class="symbar">
    <div class="seg symseg" id="symTabs" role="group" aria-label="심볼"></div>
    <div class="pxbox"><b id="oSym" class="sr">BTC</b><span class="num big" id="oPx"></span><span class="num" id="oChg"></span></div>
    <div class="chips" id="oChips"></div>
  </div>
  <div class="tool">
    <div class="seg" id="tfSeg" role="group" aria-label="봉"><button data-tf="m1">1분</button><button data-tf="m15">15분</button><button data-tf="h1">1시간</button><button data-tf="h4" aria-pressed="true">4시간</button><button data-tf="d1">1일</button></div>
    <div class="ovleg" id="ovLeg" aria-label="켜진 겹쳐 보기"></div>
    <button class="btn ghost" type="button" data-tool="ind">+ 겹쳐 보기</button>
  </div>
  <div class="work">
    <div class="chartcol">
      <div class="chartbox" id="mainChart"><span class="sublabel" id="mainLabel"></span><span class="patlabel" id="patLabel" hidden></span>
        <span class="sublabel" id="paneVol" hidden></span><span class="sublabel" id="paneOi" hidden></span><span class="sublabel" id="paneFund" hidden></span><span class="sublabel" id="paneTer" hidden></span><div class="ztip" id="zoneTip" hidden></div></div>
      <p class="faint" style="font-size:12px" id="dataNote"></p>
      <div class="synth" id="synth"></div>
    </div>
    <aside class="panel" id="obsPanel" aria-label="관찰 도구"><div class="pin">
      <section class="pp" data-pp="trend" hidden><div class="ph2"><h3>추세</h3><span class="meta">태그 = 엔진 지금 상태 · 화살표·확률 = 예측</span></div><div id="trendBox"></div>
        <p class="cap">예측 = 수집 신호 전부 × 문헌 사전 가중치(과거 데이터로 맞추지 않음). 10-12 조사에서 개별 신호 예측력이 약했으므로 적중 기록으로 판정합니다 · <button class="linkbtn" id="rulesBtn" type="button">해석 규칙</button></p></section>
      <section class="pp" data-pp="setup"><div class="ph2"><h3>셋업 <small style="font-weight:400;font-size:12px;color:var(--ink3)">엔진 카드 · 봇이 실제로 매매에 쓰는 시나리오</small></h3><div class="seg" id="setSeg" role="group" aria-label="셋업 범위"><button data-setf="0" aria-pressed="true">가까운 4</button><button data-setf="1">전체</button></div></div><div id="scenGrid"></div></section>
      <section class="pp" data-pp="book" hidden><div class="ph2"><h3>호가</h3><span class="meta" id="obMeta"></span></div><div class="ob" id="ob"></div>
        <div style="margin-top:8px"><div class="pn-h" style="font-size:12px;border:0;padding:0"><span class="faint">매수 잔량 비중 (20단)</span><span class="num" id="imbTxt"></span></div><div class="imb"><i id="imb"></i></div></div>
        <svg class="svgbox" id="depth" viewBox="0 0 320 110" style="margin-top:8px"></svg></section>
      <section class="pp" data-pp="ind" hidden><div class="ph2"><h3>겹쳐 보기</h3><span class="meta">켜고 끄기</span></div><div class="ovs" id="ovs" role="group" aria-label="차트 겹쳐 보기"></div></section>
      <section class="pp" data-pp="liq" hidden><div class="ph2"><h3>청산</h3><span class="meta" id="liqMeta"></span></div><div id="liqBox"></div></section>
      <section class="pp" data-pp="opt" hidden id="optSection"><div class="ph2"><h3>옵션 · BTC</h3><span class="meta">데리비트 공개 호가</span></div><div id="optChips"></div><div id="optStrike"></div><div id="optTerm"></div><div id="optPain"></div></section>
      <section class="pp" data-pp="der" hidden><div class="ph2"><h3>파생</h3><span class="meta">7일</span></div><div id="derivBox"></div><div id="fundHeat"></div></section>
      <section class="pp" data-pp="sig" hidden><div class="ph2"><h3>신호</h3><span class="meta" id="sigMeta"></span></div><div id="sigBox"></div></section>
      <section class="pp" data-pp="news" hidden><div class="ph2"><h3>뉴스</h3><div class="seg" id="newsSeg" role="group" aria-label="뉴스 범위"><button data-newsf="0" aria-pressed="true">전체</button><button data-newsf="1">이 심볼</button></div></div><div id="newsBox"></div></section>
      <section class="pp" data-pp="ev" hidden><div class="ph2"><h3>경제 일정</h3><div class="seg" id="evSeg" role="group" aria-label="일정 범위"><button data-evf="0" aria-pressed="true">전체</button><button data-evf="1">핵심만</button></div></div><div id="evBox"></div></section>
    </div></aside>
    <nav class="trail" id="trail" aria-label="관찰 도구 선택"></nav>
  </div>
</section>

<section class="page" id="pg-trade" hidden>
  <div class="regime" style="margin-bottom:12px" id="tradeChips"></div>
  <div class="itabs" id="tTabs" role="group"><button class="it" data-t="ovw" aria-pressed="true">개요</button><button class="it" data-t="pos">포지션</button><button class="it" data-t="why">진입 미사유</button><button class="it" data-t="ord">주문·체결</button><button class="it" data-t="closed">청산 내역</button><button class="it" data-t="risk">위험</button></div>
  <div class="ipanel" data-p="ovw" style="padding-top:14px">
    <div class="row2">
      <div class="pn"><div class="pn-h"><h2>성과</h2></div><div id="perfBox"></div></div>
      <div class="pn"><div class="pn-h"><h2>신호 퍼널</h2></div><div class="funnel" id="funnel"></div></div>
    </div>
    <div class="pn" style="margin-top:36px"><div class="pn-h"><h2>하루 진입</h2><span class="meta" id="dayMeta"></span></div><div class="funnel" id="dayBox"></div></div>
  </div>
  <div class="ipanel" data-p="pos" hidden style="padding-top:14px"><div class="grid" style="gap:16px">
    <div class="tbl-wrap"><table class="t" id="posFull"><thead><tr><th>심볼</th><th>현재가 · 평단</th><th>수량 · 명목</th><th>증거금</th><th>손익 · ROE</th><th>RR (현재/계획)</th><th>손절 · 목표</th><th>청산가</th><th>보유</th><th>MFE · MAE</th><th>단계</th></tr></thead><tbody></tbody></table></div>
    <div class="obs" style="grid-template-columns:minmax(0,1fr) 360px"><div class="pn"><div class="pn-h"><h2 id="pcTitle">포지션 차트</h2></div><div class="seg" id="pcSeg" style="justify-self:start"></div><div class="lwbox" id="posChart" style="height:420px"></div></div>
      <div class="pn"><div class="pn-h"><h2>관리 기록</h2></div><div class="reasons" id="pcLog"></div><div class="pn-h" style="margin-top:6px"><h2>다음 단계</h2></div><div id="pcPlan"></div></div></div>
  </div></div>
  <div class="ipanel" data-p="why" hidden style="padding-top:14px">
    <div class="pn" style="border:0;padding:0"><div class="pn-h"><h2>심볼별 — 지금 왜 안 들어가나</h2></div>
      <div class="tbl-wrap"><table class="t" id="whyTable"><thead><tr><th>심볼</th><th class="l">실제 카드</th><th>비용 반영 R</th><th class="l">앵커 구역</th><th class="l">패키지 판본</th><th class="l">여유 판정</th><th class="l">카드 상태</th><th class="l">패키지 검토</th><th class="l">권한</th><th class="l">기록된 사유</th></tr></thead><tbody></tbody></table></div></div>
    <div class="row2" style="margin-top:18px">
      <div class="pn"><div class="pn-h"><h2>탈락 사유 상위</h2></div><div class="reasons" id="reasons"></div></div>
      <div class="pn"><div class="pn-h"><h2>관문 순서</h2></div><p class="muted" style="font-size:13.5px">엔진 판정 순서 = 레벨 활성 → 패키지 조건(등급) → 여유 R·비용 → 카드 → 트리거(하위 TF 발화) → 이벤트 창 → 권한. 처음 막힌 관문 하나가 진입 미사유입니다.</p><p class="muted" style="font-size:13.5px" id="whyNote"></p></div>
    </div>
  </div>
  <div class="ipanel" data-p="ord" hidden style="padding-top:14px"><div class="tbl-wrap"><table class="t"><thead><tr><th>시각</th><th>심볼</th><th class="l">종류</th><th>지정가</th><th>체결가</th><th>수량</th><th>상태</th></tr></thead><tbody id="ordBody"></tbody></table></div><p class="faint" style="font-size:12.5px;margin-top:8px">섀도우 원장 주문이며 거래소로 나가지 않습니다.</p></div>
  <div class="ipanel" data-p="closed" hidden style="padding-top:14px"><div class="tbl-wrap"><table class="t"><thead><tr><th>청산</th><th>방향</th><th>평단 → 청산</th><th>RR</th><th>손익</th><th>보유</th><th class="l">사유</th></tr></thead><tbody id="closedBody"></tbody></table></div></div>
  <div class="ipanel" data-p="risk" hidden style="padding-top:14px"><div class="row2"><div id="riskGates"></div></div></div>
</section>

<section class="page" id="pg-strat" hidden>
  <div class="pn"><div class="pn-h"><h2>전략 패키지</h2></div>
    <div class="tbl-wrap"><table class="t" id="pkgTable"><thead><tr><th>패키지</th><th>버전</th><th class="l">상태</th><th class="l">무엇</th><th>심볼 · TF</th><th>여유 R 하한</th><th>관리 규칙</th><th>경제성</th><th>지금 실행</th><th>백테스트</th></tr></thead><tbody></tbody></table></div></div>
  <div class="row2" style="margin-top:18px">
    <div class="pn"><div class="pn-h"><h2 id="pkgTitle"></h2><span class="meta" id="pkgMeta"></span></div><div id="pkgDetail" style="display:grid;gap:14px"></div></div>
    <div class="col">
      <div class="pn"><div class="pn-h"><h2>포지션 관리 (패키지 바인딩 + 공통 매트릭스)</h2></div><div id="pkgMgmt"></div></div>
      <div class="pn"><div class="pn-h"><h2>연결</h2></div><div id="pkgConn"></div></div>
      <div class="pn"><div class="pn-h"><h2>트리거 레시피</h2><span class="meta" id="rcpMeta"></span></div><div id="rcpDetail"></div></div>
    </div>
  </div>
</section>

<section class="page" id="pg-bt" hidden>
  <div class="row2" style="grid-template-columns:minmax(0,380px) minmax(0,1fr)">
    <div class="pn"><div class="pn-h"><h2>백테스트 실행</h2></div>
      <div id="btForm" style="display:grid;gap:12px"></div></div>
    <div class="pn"><div class="pn-h"><h2>실행 기록</h2><span class="meta" id="btQueue"></span></div><div class="tbl-wrap"><table class="t" id="btRuns"><thead><tr><th>실행</th><th class="l">기간 · 심볼</th><th>상태</th><th>카드</th><th>캠페인</th><th>주문</th><th>체결</th><th>순손익</th><th>수수료</th><th>걸린 시간</th></tr></thead><tbody></tbody></table></div></div>
  </div>
  <div class="pn" style="margin-top:18px"><div class="pn-h"><h2 id="btTitle">결과</h2><span class="meta" id="btMeta"></span></div>
    <div class="regime" id="btChips"></div>
    <div class="bt-charts" id="btCharts" hidden>
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">평가금 곡선 · 엔진 계좌(1시간마다 + 체결·캠페인 시점)</span><span class="meta num" id="btEqMeta"></span></div><div class="bt-eq" id="btEq"></div></div>
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">가격 · 캠페인</span><div class="seg" id="btSym"></div></div><div class="bt-px" id="btPx"></div>
        <p class="faint" style="font-size:12px;margin-top:6px">▲▼ 진입 체결 · ● 청산 체결 · 점선 = 엔진 손절선 · 가격 = 그 재생이 읽은 레이크 1분봉 집계</p></div>
    </div>
    <div class="row2" style="margin-top:10px">
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">시나리오 탈락 단계</span></div><div class="funnel" id="btDrop"></div></div>
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">트리거 단계 사유</span></div><div class="funnel" id="btFunnel"></div></div>
    </div>
    <div class="row2" style="margin-top:14px">
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">엔진 사건 수</span></div><div class="tbl-wrap" style="max-width:520px"><table class="t" id="btTrans"><tbody></tbody></table></div></div>
      <div><div class="pn-h"><span class="faint" style="font-size:12.5px">캠페인 · 행을 누르면 차트가 그 구간으로</span></div><div class="tbl-wrap" id="btOrders"></div></div>
    </div>
  </div>
</section>

<section class="page" id="pg-sys" hidden>
  <div class="regime" style="margin-bottom:14px" id="sysChips"></div>
  <div class="row2">
    <div class="pn"><div class="pn-h"><h2>데이터 신선도</h2></div><div class="tbl-wrap"><table class="t" id="freshTable"><thead><tr><th>데이터</th><th>마지막</th><th>기대</th><th>상태</th></tr></thead><tbody></tbody></table></div></div>
    <div class="pn"><div class="pn-h"><h2>서비스</h2></div><div id="services"></div></div>
  </div>
</section>

<section class="page" id="pg-log" hidden>
  <div class="row2">
    <div class="pn"><div class="pn-h"><h2>통합 타임라인</h2></div>
      <div class="seg" id="tlSeg" style="justify-self:start"><button data-k="all" aria-pressed="true">전체</button><button data-k="op">운영</button><button data-k="eng">엔진</button><button data-k="card">카드·주문</button><button data-k="warn">경고</button></div>
      <div class="reasons" id="timeline"></div></div>
    <div class="pn"><div class="pn-h"><h2>리플레이</h2></div>
      <div class="toolbar"><button class="btn" id="rpPlay">재생</button><span class="num" id="rpTime"></span><span class="faint" style="font-size:12.5px" id="rpState"></span></div>
      <input type="range" id="rpRange" min="60" max="1439" value="720" aria-label="리플레이 시점">
      <div class="lwbox" id="rpChart" style="height:340px"></div></div>
  </div>
</section>
</main>
</div>

<dialog id="dlg" aria-label="자세히"></dialog>
<div class="scrim" id="scrim"></div>
<aside class="drawer" id="drawer" aria-label="심볼 빠른 보기"></aside>
`;
