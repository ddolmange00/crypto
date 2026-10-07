// 데스크 화면 골격(승인된 시안 v8의 마크업). 내용은 desk.js가 채운다.
export default `<section class="splash" id="splash" aria-label="시작"><canvas id="splCanvas" aria-hidden="true"></canvas><div class="spl-text" id="splText"><p class="spl-sub" id="splSub">CRYPTO TRADING DESK</p><ol class="boot" id="bootLines"></ol></div><p class="spl-hint">아무 키나 누르면 건너뜁니다</p></section>
<div class="mtape" id="mtape" aria-label="시세 테이프"><div class="mtape-track" id="tapeTrack"></div></div>
<div class="gbar" id="gbar"></div>
<nav class="menu" aria-label="메뉴">
  <span class="brand">CRYPTO</span>
  <div class="menu-scroll" id="menu"></div>
  <div class="right"><span class="num" id="clock"></span><button class="btn" aria-label="설정">설정</button></div>
</nav>

<main>
<section class="page" id="pg-brief">
  <div class="grid brief">
    <div class="col">
      <div class="regime-head" id="regimeHead"><div class="fx-css"></div><canvas id="fxRegime"></canvas>
        <div class="pn-h" style="margin-bottom:8px"><h2>시장 국면</h2><span class="meta">BTC 단기·중기·장기 점수 = 관찰 종합 해석 <span class="calc">시안 계산</span></span></div>
        <p class="verdict" id="briefVerdict"></p>
        <div class="regime" id="regime" style="margin-top:10px"></div>
      </div>
      <div class="pn"><div class="pn-h"><h2>주요 심볼</h2><span class="meta">행을 누르면 오른쪽 서랍</span></div>
        <div class="tbl-wrap"><table class="t" id="symTable"><thead><tr><th>심볼</th><th>현재가</th><th>24h</th><th>7일</th><th>24h 거래대금</th><th>4H 흐름(30일)</th><th>가까운 지지 · 저항 구간</th><th>위치</th><th>OI 7일</th><th>펀딩</th><th>롱숏비</th></tr></thead><tbody></tbody></table></div>
      </div>
      <div class="pn"><div class="pn-h"><h2>상대강도</h2><span class="meta">30일 1시간봉 수익률(시작 = 0%) · 기준선 위 = 시장보다 강함 <span class="real">실제</span></span></div><svg class="svgbox" id="rsChart" viewBox="0 0 900 210"></svg></div>
      <div class="pn"><div class="pn-h"><h2>알트 시즌 신호</h2><span class="meta">도미넌스 · ETH/BTC · 알트 바스켓/BTC · 메이저 초과수익 <span class="real">실제</span></span></div><div id="altBox"></div></div>
      <div class="row2">
        <div class="pn"><div class="pn-h"><h2>BTC 4시간 · 청산 군집</h2><span class="meta">오른쪽 막대 = 엔진 청산맵 <span class="real">실제</span></span></div><div class="lwbox" id="btcLiq" style="height:270px"></div></div>
        <div class="pn"><div class="pn-h"><h2>가격 × 미결제약정</h2><span class="meta"><span id="quadMeta"></span> <span class="real">실제</span></span></div><svg class="svgbox" id="quad" viewBox="0 0 360 240"></svg><p class="muted" id="quadNote" style="font-size:13px"></p></div>
      </div>
      <div class="row3">
        <div class="pn"><div class="pn-h"><h2>공포·탐욕</h2><span class="meta" id="fgMeta"></span></div><svg class="svgbox" id="fgChart" viewBox="0 0 300 120"></svg></div>
        <div class="pn"><div class="pn-h"><h2>스테이블코인 공급</h2><span class="meta" id="scMeta"></span></div><svg class="svgbox" id="scChart" viewBox="0 0 300 120"></svg></div>
        <div class="pn"><div class="pn-h"><h2>BTC 옵션</h2><span class="meta">데리비트 계산 <span class="real">실제</span></span></div><div id="optBrief"></div></div>
      </div>
    </div>
    <div class="col">
      <div class="pn"><div class="pn-h"><h2>일정</h2><span class="meta">CPI·PCE·고용·FOMC · 날짜를 누르면 과거 결과·이번 예상·해석 <span class="real">실제</span></span></div>
        <div id="calGrid"></div><button class="calnext" id="calNext"></button></div>
      <div class="pn"><div class="pn-h"><h2>자산 vs BTC</h2><span class="meta">섀도우 원장 자본 · BTC 30일 참고선</span></div>
        <div class="regime" id="eqChips"></div><div class="lwbox" id="eqMini" style="height:190px"></div></div>
      <div class="pn"><div class="pn-h"><h2>열린 포지션</h2><span class="meta">캠페인 축</span></div><div class="tbl-wrap"><table class="t" id="posMini"><thead><tr><th>심볼</th><th>평단 → 현재</th><th>ROE</th><th>RR</th></tr></thead><tbody></tbody></table></div></div>
      <div class="pn"><div class="pn-h"><h2>최근 주문·체결</h2><span class="meta">주문 축</span></div><div class="reasons" id="fillsMini"></div></div>
      <div class="pn"><div class="pn-h"><h2>뉴스 영향</h2><span class="meta">분류 0건 · 가중치 낮음</span></div><p class="faint" style="font-size:13px">분류기가 오늘 처리한 뉴스가 없습니다. 들어오면 관련 심볼·방향·중요도 표로 나옵니다.</p></div>
    </div>
  </div>
</section>

<section class="page" id="pg-obs" hidden>
  <div class="symtabs" id="symTabs" role="group" aria-label="심볼"></div>
  <div class="pn synth" id="synth" style="margin-bottom:14px"></div>
  <div class="obs">
    <div class="col" style="gap:10px">
      <div class="toolbar">
        <b id="oSym" style="font-size:18px">BTC</b><span class="num big" id="oPx"></span><span class="num" id="oChg"></span>
        <div class="chips" id="oChips"></div>
        <div class="seg" id="tfSeg" style="margin-left:auto" role="group" aria-label="봉"><button data-tf="m1">1분</button><button data-tf="m15">15분</button><button data-tf="h1">1시간</button><button data-tf="h4" aria-pressed="true">4시간</button><button data-tf="d1">1일</button></div>
      </div>
      <div class="ovs" id="ovs" role="group" aria-label="차트 겹쳐 보기"></div>
      <div class="chartbox" id="mainChart"><span class="sublabel" id="mainLabel"></span><span class="patlabel" id="patLabel" hidden></span>
        <span class="sublabel" id="paneVol" style="top:59.5%"></span><span class="sublabel" id="paneOi" style="top:72.5%"></span><span class="sublabel" id="paneFund" style="top:85.5%"></span>
        <i class="psep" style="top:59%"></i><i class="psep" style="top:72%"></i><i class="psep" style="top:85%"></i></div>
      <p class="faint" style="font-size:12px" id="dataNote"></p>
    </div>
    <aside class="col" style="gap:14px">
      <div class="pn"><div class="pn-h"><h2>호가 · 오더북</h2><span class="meta" id="obMeta"></span></div><div class="ob" id="ob"></div>
        <div><div class="pn-h" style="font-size:12px"><span class="faint">매수 잔량 비중 (20단)</span><span class="num" id="imbTxt"></span></div><div class="imb"><i id="imb"></i></div></div>
        <svg class="svgbox" id="depth" viewBox="0 0 320 110"></svg>
      </div>
    </aside>
  </div>
  <div class="pn" style="margin-top:18px"><div class="pn-h"><h2>지금 유의미한 시나리오</h2><span class="meta">장기 층(강한 구간) + 단기 층(단기 레벨) 중 여유 R 1.2↑ · 가까움 · 점수와 반대 아님만 · 누르면 자세히, "차트에 표시"로 손익비 박스 <span class="calc">시안 계산</span></span></div><div class="scen" id="scenGrid"></div></div>
  <div class="row2" style="margin-top:18px;grid-template-columns:minmax(0,440px) minmax(0,1fr)" id="obsLower">
    <div class="pn"><div class="pn-h"><h2>구조 사다리</h2><span class="meta">±15% · 왼쪽 = 제안 구조 · 오른쪽 = 엔진 지도(현재)</span></div><svg class="ladder" id="ladder" viewBox="0 0 360 420" style="max-height:520px"></svg></div>
    <div class="pn"><div class="pn-h"><h2>파생</h2><span class="meta">바이낸스 USDⓈ-M · 미니 차트 7일 <span class="real">실제</span></span></div><div id="derivBox" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px 28px"></div></div>
  </div>
  <div class="pn" id="optSection" style="margin-top:18px"><div class="pn-h"><h2>BTC 옵션</h2><span class="meta">데리비트 공개 호가 요약 944종목으로 계산 · 딜러 = 콜 매수·풋 매도 가정 <span class="real">실제</span></span></div>
    <div class="row3" id="optChips" style="grid-template-columns:repeat(6,minmax(0,1fr));gap:10px 16px"></div>
    <div class="row2" style="grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)"><div><div class="pn-h"><span class="faint" style="font-size:12.5px">행사가별 미결제(콜 위·풋 아래)와 순감마</span></div><div id="optStrike"></div></div><div><div class="pn-h"><span class="faint" style="font-size:12.5px">만기 구조</span></div><div id="optTerm"></div></div></div>
    <div class="tbl-wrap" id="optPain" style="max-width:760px"></div>
  </div>
</section>

<section class="page" id="pg-trade" hidden>
  <div class="regime" style="margin-bottom:12px" id="tradeChips"></div>
  <div class="itabs" id="tTabs" role="group"><button class="it" data-t="ovw" aria-pressed="true">개요</button><button class="it" data-t="pos">포지션</button><button class="it" data-t="why">진입 미사유</button><button class="it" data-t="ord">주문·체결</button><button class="it" data-t="closed">청산 내역</button><button class="it" data-t="risk">위험</button></div>
  <div class="ipanel" data-p="ovw" style="padding-top:14px">
    <div class="row2">
      <div class="pn"><div class="pn-h"><h2>성과</h2><span class="meta">자본 축 · 청산된 캠페인 기준</span></div><div id="perfBox"></div></div>
      <div class="pn"><div class="pn-h"><h2>신호 퍼널</h2><span class="meta">상주 기동 뒤 누적 · whynot 축</span></div><div class="funnel" id="funnel"></div></div>
    </div>
  </div>
  <div class="ipanel" data-p="pos" hidden style="padding-top:14px"><div class="grid" style="gap:16px">
    <div class="tbl-wrap"><table class="t" id="posFull"><thead><tr><th>심볼</th><th>평단</th><th>현재가</th><th>수량 · 명목</th><th>증거금</th><th>ROE</th><th>손익</th><th>RR (현재/계획)</th><th>손절 · 목표</th><th>청산가</th><th>보유</th><th>MFE · MAE</th><th>단계</th></tr></thead><tbody></tbody></table></div>
    <div class="obs" style="grid-template-columns:minmax(0,1fr) 360px"><div class="pn"><div class="pn-h"><h2 id="pcTitle">포지션 차트</h2><span class="meta">포지션이 생기면 평단·손절·목표가 그려집니다</span></div><div class="seg" id="pcSeg" style="justify-self:start"></div><div class="lwbox" id="posChart" style="height:420px"></div></div>
      <div class="pn"><div class="pn-h"><h2>관리 기록</h2><span class="meta">이 포지션의 판단 흐름</span></div><div class="reasons" id="pcLog"></div><div class="pn-h" style="margin-top:6px"><h2>다음 단계</h2></div><div id="pcPlan"></div></div></div>
  </div></div>
  <div class="ipanel" data-p="why" hidden style="padding-top:14px">
    <div class="pn" style="border:0;padding:0"><div class="pn-h"><h2>심볼별 — 지금 왜 안 들어가나</h2><span class="meta">구역 <span class="real">실제</span> · 관문 판정 <span class="calc">시안 계산</span> · 권한 <span class="real">실제</span></span></div>
      <div class="tbl-wrap"><table class="t" id="whyTable"><thead><tr><th>심볼</th><th class="l">가장 나은 시나리오</th><th>여유 R</th><th class="l">레벨</th><th class="l">패키지</th><th class="l">여유 R ≥ 1.2</th><th class="l">카드·트리거</th><th class="l">이벤트 창</th><th class="l">권한</th><th class="l">처음 막힌 곳</th></tr></thead><tbody></tbody></table></div></div>
    <div class="row2" style="margin-top:18px">
      <div class="pn"><div class="pn-h"><h2>탈락 사유 상위</h2><span class="meta">상주 기동 뒤 누적 · whynot 축</span></div><div class="reasons" id="reasons"></div></div>
      <div class="pn"><div class="pn-h"><h2>관문 순서</h2></div><p class="muted" style="font-size:13.5px">엔진 판정 순서 = 레벨 활성 → 패키지 조건(등급) → 여유 R·비용 → 카드 → 트리거(하위 TF 발화) → 이벤트 창 → 권한. 처음 막힌 관문 하나가 진입 미사유입니다.</p><p class="muted" style="font-size:13.5px" id="whyNote"></p></div>
    </div>
  </div>
  <div class="ipanel" data-p="ord" hidden style="padding-top:14px"><div class="tbl-wrap"><table class="t"><thead><tr><th>시각</th><th>심볼</th><th class="l">종류</th><th>지정가</th><th>체결가</th><th>수량</th><th>상태</th></tr></thead><tbody id="ordBody"></tbody></table></div><p class="faint" style="font-size:12.5px;margin-top:8px">섀도우 원장 주문이며 거래소로 나가지 않습니다.</p></div>
  <div class="ipanel" data-p="closed" hidden style="padding-top:14px"><div class="tbl-wrap"><table class="t"><thead><tr><th>청산</th><th>방향</th><th>평단 → 청산</th><th>RR</th><th>손익</th><th>보유</th><th class="l">사유</th></tr></thead><tbody id="closedBody"></tbody></table></div></div>
  <div class="ipanel" data-p="risk" hidden style="padding-top:14px"><div class="row2"><div id="riskGates"></div></div></div>
</section>

<section class="page" id="pg-strat" hidden>
  <div class="pn"><div class="pn-h"><h2>전략 패키지</h2><span class="meta"><code>strategies/packages</code> 번들 · 엔진 v58 호환 · 행을 누르면 아래 상세 <span class="real">실제</span></span></div>
    <div class="tbl-wrap"><table class="t" id="pkgTable"><thead><tr><th>패키지</th><th>버전</th><th class="l">상태</th><th class="l">무엇</th><th>심볼 · TF</th><th>여유 R 하한</th><th>관리 규칙</th><th>경제성</th><th>지금 실행</th><th>백테스트</th></tr></thead><tbody></tbody></table></div></div>
  <div class="row2" style="margin-top:18px">
    <div class="pn"><div class="pn-h"><h2 id="pkgTitle"></h2><span class="meta" id="pkgMeta"></span></div><div id="pkgDetail" style="display:grid;gap:14px"></div></div>
    <div class="col">
      <div class="pn"><div class="pn-h"><h2>포지션 관리 (패키지 바인딩 + 공통 매트릭스)</h2><span class="meta">번들 <code>[management]</code> + STRATEGY §6 <span class="real">실제</span></span></div><div id="pkgMgmt"></div></div>
      <div class="pn"><div class="pn-h"><h2>연결</h2><span class="meta">이 패키지가 지금 어디에 붙어 있나</span></div><div id="pkgConn"></div></div>
      <div class="pn"><div class="pn-h"><h2>트리거 레시피</h2><span class="meta" id="rcpMeta"></span></div><div id="rcpDetail"></div></div>
    </div>
  </div>
</section>

<section class="page" id="pg-bt" hidden>
  <div class="row2" style="grid-template-columns:minmax(0,380px) minmax(0,1fr)">
    <div class="pn"><div class="pn-h"><h2>백테스트 실행</h2><span class="meta">레이크 재생 · 섀도우 평가만(주문·권한 영향 0)</span></div>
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
    <div class="pn"><div class="pn-h"><h2>데이터 신선도</h2><span class="meta">마지막 수신 · 기대 주기</span></div><div class="tbl-wrap"><table class="t" id="freshTable"><thead><tr><th>데이터</th><th>마지막</th><th>기대</th><th>상태</th></tr></thead><tbody></tbody></table></div></div>
    <div class="pn"><div class="pn-h"><h2>서비스</h2><span class="meta">커맨더센터 등록 <span class="real">실제</span></span></div><div id="services"></div></div>
  </div>
</section>

<section class="page" id="pg-log" hidden>
  <div class="row2">
    <div class="pn"><div class="pn-h"><h2>통합 타임라인</h2><span class="meta">운영 조작 · 엔진 수명 · 카드·주문 · 경고</span></div>
      <div class="seg" id="tlSeg" style="justify-self:start"><button data-k="all" aria-pressed="true">전체</button><button data-k="op">운영</button><button data-k="eng">엔진</button><button data-k="card">카드·주문</button><button data-k="warn">경고</button></div>
      <div class="reasons" id="timeline"></div></div>
    <div class="pn"><div class="pn-h"><h2>리플레이</h2><span class="meta">그 시점까지의 정보만 · BTC 1분봉 최근 24시간 · 봉 <span class="real">실제</span></span></div>
      <div class="toolbar"><button class="btn" id="rpPlay">재생</button><span class="num" id="rpTime"></span><span class="faint" style="font-size:12.5px" id="rpState"></span></div>
      <input type="range" id="rpRange" min="60" max="1439" value="720" aria-label="리플레이 시점">
      <div class="lwbox" id="rpChart" style="height:340px"></div></div>
  </div>
</section>
</main>

<dialog id="dlg" aria-label="자세히"></dialog>
<div class="scrim" id="scrim"></div>
<aside class="drawer" id="drawer" aria-label="심볼 빠른 보기"></aside>
`;
