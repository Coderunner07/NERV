// The web UI, shown as it is, plus what a bare web view lacks: downloads, dialogs, file picking and printing.
import SwiftUI
import WebKit

final class Coordinator: NSObject, WKNavigationDelegate, WKDownloadDelegate, WKUIDelegate, WKScriptMessageHandler {
    let server: Server
    let saved: Binding<URL?>
    private var target: URL?
    init(server: Server, saved: Binding<URL?>) { self.server = server; self.saved = saved }

    // the access key is placed in this view's storage, so the view may only ever show the assistant's own pages
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload { return decisionHandler(.download) }
        let url = action.request.url
        // "about:" is the document preview's own frame
        decisionHandler(url?.scheme == "about" || (url?.host == server.base.host && url?.port == server.base.port) ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping @MainActor (URL?) -> Void) {
        target = Files.freeName(suggestedFilename)
        completionHandler(target)
    }
    func downloadDidFinish(_ download: WKDownload) { saved.wrappedValue = target }

    // under memory pressure macOS kills the page's process, which would leave a blank window
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }
    // the app can open before the Mac's server is up: try again instead of staying blank
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard (error as NSError).code == NSURLErrorCannotConnectToHost else { return }
        let base = server.base
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak webView] in _ = webView?.load(URLRequest(url: base)) }
    }

    // the pages ask "replace?" / "discard?": without this the answer would silently be no
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor (Bool) -> Void) {
        #if os(macOS)
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
        #else
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
        var top = webView.window?.rootViewController
        while let next = top?.presentedViewController { top = next }
        if let top { top.present(alert, animated: true) } else { completionHandler(false) }
        #endif
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor () -> Void) {
        #if os(macOS)
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
        completionHandler()
        #else
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
        var top = webView.window?.rootViewController
        while let next = top?.presentedViewController { top = next }
        if let top { top.present(alert, animated: true) } else { completionHandler() }
        #endif
    }

    #if os(macOS)
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }
    #endif

    // window.print() does nothing inside an app, so the pages' PDF buttons open the system print panel instead
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let view = message.webView else { return }
        #if os(macOS)
        guard let window = view.window else { return }
        let job = view.printOperation(with: .shared)
        job.view?.frame = view.bounds
        job.runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
        #else
        let panel = UIPrintInteractionController.shared
        panel.printFormatter = view.viewPrintFormatter()
        panel.present(animated: true)
        #endif
    }

    func make() -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()  // the key is not left on disk
        let key = String(data: (try? JSONSerialization.data(withJSONObject: [server.key])) ?? Data("[\"\"]".utf8), encoding: .utf8)!
        config.userContentController.addUserScript(WKUserScript(source: "localStorage.setItem('key', \(key)[0]); window.print = () => webkit.messageHandlers.print.postMessage(0);",
                                                                injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController.add(self, name: "print")
        #if os(iOS)
        // iOS zooms into small text fields and leaves the page shifted sideways
        config.userContentController.addUserScript(WKUserScript(source: "const m = document.querySelector('meta[name=viewport]'); if (m) m.content += ', maximum-scale=1';",
                                                                injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        #endif
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.load(URLRequest(url: server.base))
        return view
    }
}

#if os(macOS)
struct Web: NSViewRepresentable {
    let server: Server
    @Binding var saved: URL?
    func makeCoordinator() -> Coordinator { Coordinator(server: server, saved: $saved) }
    func makeNSView(context: Context) -> WKWebView { context.coordinator.make() }
    func updateNSView(_ view: WKWebView, context: Context) {}
}
#else
struct Web: UIViewRepresentable {
    let server: Server
    @Binding var saved: URL?
    func makeCoordinator() -> Coordinator { Coordinator(server: server, saved: $saved) }
    func makeUIView(context: Context) -> WKWebView { context.coordinator.make() }
    func updateUIView(_ view: WKWebView, context: Context) {}
}
#endif
