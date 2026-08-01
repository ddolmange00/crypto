// CryptoTrader 네이티브 셸 — WKWebView 단일 창 (2026-08-01)
// 역할: ①관제 데스크(:9103) 보장 기동(python3 crypto_desk.py --ensure — 대시보드 자동 기동 포함,
// 봇은 절대 자동 기동 안 함) ②네이티브 창에 데스크 UI 로드. 크롬/브라우저 무관.
// 빌드: scripts/ops/build_desktop_app.sh (swiftc — 의존성 설치 0)

import Cocoa
import WebKit

let PROJECT_ROOT = "/Users/ljm/CRYPTO_PROJECT"
let DESK_PORT = ProcessInfo.processInfo.environment["CRYPTO_DESK_PORT"] ?? "9103"
let DESK_URL = "http://127.0.0.1:\(DESK_PORT)/"

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate {
    var window: NSWindow!
    var webView: WKWebView!

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        ensureDesk()

        let config = WKWebViewConfiguration()
        webView = WKWebView(frame: .zero, configuration: config)
        webView.uiDelegate = self
        // 먹빛 배경 — 로드 직전 흰 플래시 방지.
        webView.setValue(false, forKey: "drawsBackground")

        // 2026-08-01 대표님: "화면이 너무 작아" — UI 풀블리드 폭(1560) 정합.
        // 목표 1560x980, 단 화면(visibleFrame)보다 크면 화면에 맞게 클램프(작은 모니터 안전).
        let visible = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1560, height: 980)
        let w = min(1560, visible.width - 24)
        let h = min(980, visible.height - 24)
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false
        )
        window.title = "CryptoTrader"
        window.minSize = NSSize(width: 1000, height: 680)
        window.backgroundColor = NSColor.black  // 새 UI 토큰 --bg(#000) 정합 — 리사이즈 시 이질 배경 방지
        window.contentView = webView
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        webView.load(URLRequest(url: URL(string: DESK_URL)!))
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // 창 닫기 = 셸 종료. 봇·데스크 서버는 독립 프로세스라 영향 없음(구조 불변식).
        return true
    }

    /// 데스크 보장 기동 — 실패 시 창 안에 정직한 오류 페이지(검은 화면 금지).
    private func ensureDesk() {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        task.arguments = ["python3", "scripts/ops/crypto_desk.py", "--ensure"]
        task.currentDirectoryURL = URL(fileURLWithPath: PROJECT_ROOT)
        do {
            try task.run()
            task.waitUntilExit()
            if task.terminationStatus != 0 {
                showFailureNotice(code: task.terminationStatus)
            }
        } catch {
            showFailureNotice(code: -1)
        }
    }

    private func showFailureNotice(code: Int32) {
        let alert = NSAlert()
        alert.messageText = "관제 데스크 기동 실패 (exit \(code))"
        alert.informativeText = "터미널에서 확인: python3 scripts/ops/crypto_desk.py"
        alert.alertStyle = .warning
        alert.runModal()
    }

    // ── WKUIDelegate: JS confirm/prompt/alert → 네이티브 시트 ─────────────────
    // WKWebView는 이걸 구현하지 않으면 confirm()이 소리 없이 false를 반환한다 —
    // 제어 버튼(봇 시작/정지/KILL)이 전부 confirm 게이트라 필수 구현.
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "확인")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "실행")
        alert.addButton(withTitle: "취소")
        alert.beginSheetModal(for: window) { response in
            completionHandler(response == .alertFirstButtonReturn)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String,
                 defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "확인")
        alert.addButton(withTitle: "취소")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.beginSheetModal(for: window) { response in
            completionHandler(response == .alertFirstButtonReturn ? field.stringValue : nil)
        }
    }

    // ── 최소 메뉴: Quit + 편집(복사/붙여넣기 — 자연어 전략 입력에 필요) ────────
    private func buildMenu() {
        let mainMenu = NSMenu()

        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "CryptoTrader 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "편집")
        editMenu.addItem(withTitle: "잘라내기", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "복사", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "붙여넣기", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "전체 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
