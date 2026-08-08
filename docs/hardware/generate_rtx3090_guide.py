#!/usr/bin/env python3
"""Generate the verified RTX 3090 budget build guide PDFs."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


ROOT = Path(__file__).resolve().parent
OUTPUTS = (
    ROOT / "RTX3090_가성비_조립_가이드.pdf",
    ROOT / "RTX3090_budget_build_guide.pdf",
)

FONT_PATH = Path("/System/Library/Fonts/Supplemental/AppleGothic.ttf")
FONT_NAME = "AppleGothic"

NAVY = colors.HexColor("#17375E")
BLUE = colors.HexColor("#2F6FED")
PALE_BLUE = colors.HexColor("#EDF3FA")
PALE_ORANGE = colors.HexColor("#FFF3E8")
ORANGE = colors.HexColor("#D85B16")
RED = colors.HexColor("#B42318")
GREEN = colors.HexColor("#16794A")
INK = colors.HexColor("#1E293B")
MUTED = colors.HexColor("#667085")
GRID = colors.HexColor("#8EA1B7")


def register_fonts() -> None:
    if not FONT_PATH.exists():
        raise FileNotFoundError(f"Korean font not found: {FONT_PATH}")
    pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))


def styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "TitleKo",
            parent=base["Title"],
            fontName=FONT_NAME,
            fontSize=23,
            leading=29,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#172033"),
            spaceAfter=4 * mm,
        ),
        "subtitle": ParagraphStyle(
            "SubtitleKo",
            parent=base["Normal"],
            fontName=FONT_NAME,
            fontSize=10.5,
            leading=15,
            alignment=TA_CENTER,
            textColor=MUTED,
            spaceAfter=5 * mm,
        ),
        "h1": ParagraphStyle(
            "H1Ko",
            parent=base["Heading1"],
            fontName=FONT_NAME,
            fontSize=15.5,
            leading=20,
            textColor=NAVY,
            spaceBefore=3.5 * mm,
            spaceAfter=2.2 * mm,
        ),
        "h2": ParagraphStyle(
            "H2Ko",
            parent=base["Heading2"],
            fontName=FONT_NAME,
            fontSize=11.5,
            leading=15,
            textColor=BLUE,
            spaceBefore=2.5 * mm,
            spaceAfter=1.5 * mm,
        ),
        "body": ParagraphStyle(
            "BodyKo",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=8.7,
            leading=13.2,
            textColor=INK,
            spaceAfter=1.5 * mm,
            wordWrap="CJK",
        ),
        "small": ParagraphStyle(
            "SmallKo",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.5,
            leading=10.5,
            textColor=MUTED,
            wordWrap="CJK",
        ),
        "cell": ParagraphStyle(
            "CellKo",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.7,
            leading=10.5,
            textColor=INK,
            wordWrap="CJK",
        ),
        "cell_head": ParagraphStyle(
            "CellHeadKo",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=7.8,
            leading=10.5,
            textColor=colors.white,
            wordWrap="CJK",
        ),
        "notice": ParagraphStyle(
            "NoticeKo",
            parent=base["BodyText"],
            fontName=FONT_NAME,
            fontSize=8.4,
            leading=12.5,
            textColor=INK,
            leftIndent=2 * mm,
            rightIndent=2 * mm,
            wordWrap="CJK",
        ),
    }


def p(text: str, style) -> Paragraph:
    return Paragraph(text, style)


def table(data, widths, s, *, header=True, font_size=7.7):
    converted = []
    for row_index, row in enumerate(data):
        row_style = s["cell_head"] if header and row_index == 0 else s["cell"]
        converted.append([p(str(value), row_style) for value in row])
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.45, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("ROWBACKGROUNDS", (0, 1 if header else 0), (-1, -1), [colors.white, PALE_BLUE]),
    ]
    if header:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    return Table(data=converted, colWidths=widths, repeatRows=1 if header else 0, style=TableStyle(commands))


def notice(text: str, s, color=PALE_ORANGE, border=ORANGE):
    box = Table([[p(text, s["notice"])]], colWidths=[174 * mm])
    box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), color),
                ("BOX", (0, 0), (-1, -1), 0.8, border),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return box


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(FONT_NAME, 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(18 * mm, 10 * mm, "CRYPTO_PROJECT - RTX 3090 검증 조립 가이드")
    canvas.drawCentredString(A4[0] / 2, 10 * mm, f"- {doc.page} -")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, "검증 반영 2026-08-05")
    canvas.restoreState()


def build_story(s):
    story = []
    story += [
        p("CRYPTO_PROJECT - 로컬 LLM / 백테스트 / 조립 PC", s["subtitle"]),
        p("RTX 3090 가성비 조립 가이드", s["title"]),
        p("예산 300만 원 이하 - 중고 RTX 3090 - AM5 업그레이드 경로 - 검증 반영판", s["subtitle"]),
        notice(
            "<b>판정:</b> Ryzen 5 7600 + B650 + RTX 3090 + 850W 구성은 성립한다. "
            "단, 정확한 GPU/보드/파워/케이스 SKU를 확정하기 전에는 최종 호환 판정이 불가능하다. "
            "이 문서는 구매 후보를 좁히는 기준이며, 결제 직전 각 제조사 매뉴얼과 실매물을 다시 대조한다.",
            s,
            PALE_BLUE,
            BLUE,
        ),
        p("1. 구매 원칙", s["h1"]),
        table(
            [
                ["원칙", "검증된 기준", "피해야 할 판단"],
                ["GPU 먼저 확정", "RTX 3090 정확한 모델/리비전/크기/전원 단자를 먼저 확인", "'3090이면 다 같다'고 가정"],
                ["RAM 용량 선결정", "64GB가 필요하면 처음부터 32GB x 2", "16GB x 2를 사고 나중에 2장 추가"],
                ["파워는 모델로 선택", "850W급 + 보호회로 + 충분한 12V + 독립 PCIe 케이블", "80 PLUS Gold 문구만 보고 선택"],
                ["케이스는 실측 대조", "GPU 길이/두께/전원선/전면팬 간섭까지 확인", "GPU 320mm 지원 숫자만 확인"],
            ],
            [31 * mm, 78 * mm, 65 * mm],
            s,
        ),
        p("2. 권장 최소 구성과 예산", s["h1"]),
        p(
            "가격은 2026-08-05 확인 호가 기준의 구매 탐색 범위다. 판매완료 실거래가가 아니며 상태/보증/판매자에 따라 달라진다.",
            s["small"],
        ),
        table(
            [
                ["부품", "권장", "탐색 범위", "구매 조건"],
                ["GPU", "중고 RTX 3090 24GB", "110~150만", "120~135만 우선 탐색. 150만은 보증/상태/상급 SKU 근거 필요"],
                ["CPU", "Ryzen 5 7600", "26~32만", "6코어/12스레드, AM5, 65W. 중고면 접점과 보증 확인"],
                ["보드", "B650", "15~22만", "M.2 2개 이상, BIOS Flashback, CPU 지원표, RAM QVL 확인"],
                ["RAM", "64GB (32GB x 2) EXPO", "구매 직전 확인", "32GB로 충분하다고 확정된 경우만 16GB x 2 선택"],
                ["SSD", "NVMe Gen4 1TB 이상", "8~15만", "중고는 SMART/TBW/오류/사용시간 확인"],
                ["파워", "검증된 850W급", "12~20만", "80+ Gold급, 보호회로, 보증, GPU 독립 케이블 2~3개"],
                ["케이스", "전면 메시 미들/빅타워", "6~12만", "실제 GPU보다 20~30mm 이상 여유, 두께/지지대/팬 간섭 확인"],
                ["CPU 냉각", "기본 쿨러 또는 AM5 공랭", "0~5만", "7600은 기본 쿨러 사용 가능. 저소음 원하면 타워형"],
                ["OS", "Linux 또는 이전 가능한 정품", "0~15만", "Windows OEM은 새 PC 이전이 제한될 수 있음"],
            ],
            [21 * mm, 41 * mm, 27 * mm, 85 * mm],
            s,
        ),
        Spacer(1, 2 * mm),
        notice(
            "<b>예산 판단:</b> 300만 원 이하는 가능하지만 RTX 3090을 150만 원 이하에 확보하고, "
            "RAM/SSD 시세와 Windows 비용을 재확인해야 한다. '250만 원 확정'이 아니라 조건부 목표다.",
            s,
        ),
        PageBreak(),
        p("3. 호환성 체크 - 결제 전에 정확한 SKU로 대조", s["h1"]),
        p("RAM", s["h2"]),
        table(
            [
                ["판정", "사실", "구매 기준"],
                ["수정 필수", "Ryzen 5 7600 공식 최대 속도는 2-DIMM DDR5-5200, 4-DIMM DDR5-3600. DDR5-6000 EXPO는 오버클럭", "64GB 계획이면 32GB x 2를 우선하고 보드 QVL 확인"],
                ["주의", "서로 다른 시기에 산 2개 키트의 혼용 안정성은 보장되지 않음", "세트 단위 구매. EXPO 적용 후 메모리 안정성 검사"],
            ],
            [25 * mm, 88 * mm, 61 * mm],
            s,
        ),
        p("GPU - 케이스", s["h2"]),
        table(
            [
                ["공식 예시", "크기/전원", "의미"],
                ["ZOTAC Trinity", "317.8mm, 2.5-slot, 2 x 8-pin", "320mm 케이스에서도 팬/전원선 여유 별도 확인"],
                ["ASUS ROG Strix", "318.5mm, 2.9-slot, 3 x 8-pin", "850W 권장. 폭과 케이블 굽힘 공간 확인"],
                ["MSI SUPRIM X", "336mm, 61mm, 3 x 8-pin", "320mm 지원 케이스에는 장착 불가. 850W 권장"],
            ],
            [41 * mm, 62 * mm, 71 * mm],
            s,
        ),
        p("파워", s["h2"]),
        table(
            [
                ["항목", "판정"],
                ["용량", "Ryzen 5 7600 + RTX 3090에는 검증된 850W급이 합리적. FE 기준 NVIDIA 권장은 750W지만 AIB 일부는 850W"],
                ["효율 등급", "80 PLUS Gold는 효율 등급이지 부품 품질이나 보호회로 보증이 아님"],
                ["케이블", "PSU에서 나온 독립 PCIe 케이블 2~3개 사용. 한 케이블의 데이지체인만으로 고부하 연결하지 않음"],
                ["업그레이드", "차세대 GPU에서도 850W가 유지된다고 가정하지 말고 해당 GPU 제조사 요구사항을 다시 확인"],
            ],
            [34 * mm, 140 * mm],
            s,
        ),
        p("보드/CPU/SSD", s["h2"]),
        table(
            [
                ["항목", "확인 사항"],
                ["AM5 CPU", "CPU에는 핀이 아니라 접점이 있다. CPU 접점 손상/오염과 메인보드 소켓 핀 휨을 구분해 검사"],
                ["Ryzen 9000 업그레이드", "B650에서 가능하지만 정확한 보드의 CPU 지원 목록, 요구 BIOS 버전, Flashback 유무 확인"],
                ["M.2 2개", "B650이라는 이름만으로 슬롯 수/방열판/레인 공유를 확정할 수 없음. 보드 매뉴얼의 저장장치 표 확인"],
                ["중고 SSD", "수명 퍼센트뿐 아니라 SMART 경고, 총 기록량, 미디어 오류, 사용시간, 비정상 종료 횟수 확인"],
            ],
            [42 * mm, 132 * mm],
            s,
        ),
        PageBreak(),
        p("4. 중고 RTX 3090 현장 체크리스트", s["h1"]),
        p("판매 정보와 외관", s["h2"]),
        table(
            [
                ["확인", "검사 내용", "거절/보류 신호"],
                ["[ ]", "정확한 모델명, 리비전, 24GB, 시리얼, 영수증, 보증 이전 가능 여부", "사진/실물/표기 불일치"],
                ["[ ]", "수리, 침수, 채굴, 장기 풀로드, 써멀패드/써멀그리스 교체 이력", "답변 회피 또는 봉인/나사 흔적과 설명 불일치"],
                ["[ ]", "PCB 휨, 부식, 탄 자국, 커넥터 변색, 팬 균열, 방열판 손상", "전원부/커넥터 탄 흔적, 심한 PCB 휨"],
                ["[ ]", "케이스 장착 길이/두께와 GPU 지지대 사용 가능 여부", "실측 없이 '대충 들어감'"],
            ],
            [13 * mm, 105 * mm, 56 * mm],
            s,
        ),
        p("전원과 기능", s["h2"]),
        table(
            [
                ["확인", "검사 내용", "통과 기준"],
                ["[ ]", "모델별 2 x 8-pin 또는 3 x 8-pin/FE 어댑터와 PSU 케이블 확인", "독립 케이블 수 충족, 커넥터 완전 체결"],
                ["[ ]", "nvidia-smi와 GPU-Z로 GPU/VRAM/PCIe/BIOS 정보 확인", "RTX 3090, 24GB, 예상 사양과 일치"],
                ["[ ]", "사용할 출력 포트와 팬을 각각 확인", "화면 끊김/팬 정지/비정상 베어링음 없음"],
            ],
            [13 * mm, 105 * mm, 56 * mm],
            s,
        ),
        p("부하/온도/VRAM 검사", s["h2"]),
        table(
            [
                ["확인", "실행", "판정"],
                ["[ ]", "20~30분 실제 부하 또는 검증 도구 실행", "아티팩트, 드라이버 리셋, 화면 꺼짐, 비정상 클럭 급락 없음"],
                ["[ ]", "GPU core, hotspot, memory junction, 클럭, 전력, 팬 RPM 기록", "제조사 한계 내에서 열 스로틀링 없이 안정. 주변 온도 함께 기록"],
                ["[ ]", "OCCT 등으로 VRAM 오류 검사", "오류 0. 오류가 있거나 검사를 거부하면 구매 보류"],
                ["[ ]", "부하 종료 후 재부팅/재인식 확인", "장치 누락, Code 43, 반복 크래시 없음"],
            ],
            [13 * mm, 105 * mm, 56 * mm],
            s,
        ),
        Spacer(1, 2 * mm),
        notice(
            "<b>채굴 이력보다 현재 상태가 우선:</b> 판매자의 '채굴 안 함' 답변은 검증할 수 없다. "
            "실물 상태, 부하 안정성, VRAM 오류, 온도/스로틀링, 보증과 반품 조건을 근거로 판단한다. "
            "택배 거래는 안전결제와 수령 즉시 테스트 조건을 명확히 한다.",
            s,
        ),
        p("5. 냉각 구성", s["h1"]),
        table(
            [
                ["부품", "기준"],
                ["CPU", "Ryzen 5 7600은 65W 제품이며 기본 Wraith Stealth 또는 일반 AM5 타워 공랭 사용 가능"],
                ["GPU", "RTX 3090은 FE 350W, 일부 AIB는 420W급. 전면 메시만으로 끝내지 말고 전면 흡기/후면 배기와 GPU 주변 공간 확보"],
                ["지지", "무거운 3090은 GPU 지지대 사용. 하단 슬롯/케이블/팬과 간섭 확인"],
            ],
            [38 * mm, 136 * mm],
            s,
        ),
        PageBreak(),
        p("6. 업그레이드 로드맵", s["h1"]),
        table(
            [
                ["단계", "권장 경로", "재검증 사항"],
                ["지금", "3090 + 7600 + B650 + 64GB(32 x 2) + NVMe 1TB+ + 검증된 850W + 메시 케이스", "정확한 SKU 호환, QVL, BIOS, 전원 케이블"],
                ["1차", "두 번째 M.2에 2TB 이상 추가", "M.2 슬롯/방열판/레인 공유와 SSD 작업량"],
                ["2차", "CPU를 7700/9700급 이상으로 교체", "보드 VRM, CPU 지원 BIOS, 냉각, 실제 백테 병목"],
                ["3차", "3090 매각 후 차세대 24~32GB급 GPU", "파워 용량/커넥터/케이스 크기를 새 GPU 기준으로 다시 계산"],
            ],
            [24 * mm, 91 * mm, 59 * mm],
            s,
        ),
        p("7. 이 PC로 가능한 일과 한계", s["h1"]),
        table(
            [
                ["영역", "가능", "한계/조건"],
                ["로컬 LLM", "14B급과 일부 24B~32B 양자화 모델", "32B 전체를 의미하지 않음. Q4 모델도 본체가 약 19GB인 사례가 있어 긴 context/KV cache 여유가 제한"],
                ["백테스트", "리플레이, 벡터화/병렬 백테스트, paper-shadow 분석", "6코어 7600이 CPU 중심 대규모 탐색에서 병목일 수 있음. 대표 워크로드 측정 후 CPU 업그레이드"],
                ["스토리지", "1TB로 시작 후 M.2 확장", "원시 틱/오더북 장기 보관은 빠르게 증가. 데이터 보존량을 먼저 계산"],
                ["실거래", "해당 없음", "이 PC 구매가 메인넷 주문 capability나 수익성을 보장하지 않음"],
            ],
            [30 * mm, 65 * mm, 79 * mm],
            s,
        ),
        p("8. 결제 직전 최종 게이트", s["h1"]),
        table(
            [
                ["확인", "완료 조건"],
                ["[ ]", "3090/보드/파워/케이스/RAM의 정확한 제품명과 리비전 기록"],
                ["[ ]", "GPU 길이/두께/전원선/팬/지지대 공간을 케이스 도면과 대조"],
                ["[ ]", "RAM QVL, CPU 지원 BIOS, M.2 레인 공유, 파워 독립 케이블 확인"],
                ["[ ]", "중고 GPU 부하/VRAM/온도 검사 결과와 보증/반품 조건 확보"],
                ["[ ]", "배송비/OS/추가 팬/지지대까지 포함한 최종 합계가 300만 원 이하인지 재계산"],
            ],
            [14 * mm, 160 * mm],
            s,
        ),
        p("검증 출처", s["h1"]),
        p(
            "AMD Ryzen 5 7600 공식 사양 - https://www.amd.com/en/products/processors/desktops/ryzen/7000-series/amd-ryzen-5-7600.html<br/>"
            "NVIDIA RTX 3090 사용자 가이드 - https://www.nvidia.com/content/geforce-gtx/GEFORCE_RTX_3090_USER_GUIDE_v02.pdf<br/>"
            "ASUS ROG Strix RTX 3090 사양 - https://rog.asus.com/us/graphics-cards/graphics-cards/rog-strix/rog-strix-rtx3090-24g-gaming-model/spec/<br/>"
            "MSI RTX 3090 SUPRIM X 사양 - https://www.msi.com/Graphics-Card/GeForce-RTX-3090-SUPRIM-X-24G/Specification<br/>"
            "ZOTAC RTX 3090 Trinity 사양 - https://www.zotac.com/us-store/product/graphics_card/zotac-gaming-geforce-rtx-3090-trinity<br/>"
            "다나와 RTX 3090 중고 가격비교 - https://prod.danawa.com/info/?pcode=17305142<br/>"
            "중고나라 RTX 3090 검색 - https://web.joongna.com/search/Rtx3090<br/>"
            "Ollama 32B Q4 모델 크기 사례 - https://ollama.com/library/olmo-3.1:32b-instruct-q4_K_M",
            s["small"],
        ),
        Spacer(1, 3 * mm),
        notice(
            "<b>최종 한 줄:</b> RTX 3090의 정확한 SKU를 먼저 고르고, 64GB는 32GB x 2로 시작하며, "
            "검증된 850W급 파워와 실측 호환 케이스를 선택한다. 가격표보다 부하/VRAM/온도 검사와 보증 조건을 우선한다.",
            s,
            PALE_BLUE,
            GREEN,
        ),
    ]
    return story


def generate(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = Path("/tmp") / f"{output.stem}.tmp.pdf"
    doc = BaseDocTemplate(
        str(temp),
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=17 * mm,
        title="RTX 3090 가성비 조립 가이드 - 검증 반영판",
        author="CRYPTO_PROJECT",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="main")
    doc.addPageTemplates([PageTemplate(id="guide", frames=[frame], onPage=footer)])
    doc.build(build_story(styles()))
    os.replace(temp, output)


def main() -> None:
    register_fonts()
    primary, alias = OUTPUTS
    generate(primary)
    shutil.copyfile(primary, alias)
    print(primary)
    print(alias)


if __name__ == "__main__":
    main()
