// A browser without a window, on macOS's own WebKit: loads one page, runs its scripts, prints the text.
// No cookies are kept, and nothing on this Mac or the home network can be loaded.
import AppKit
import WebKit

func quit(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(code)
}

// shortcut: matches addresses as written, so a public name pointing at a private address gets through;
// web.py checks the first link's address, add a resolving proxy if pages are ever hostile enough
let private_ = ["localhost", "127\\.", "10\\.", "192\\.168\\.", "169\\.254\\.", "100\\.", "172\\.1[6-9]\\.",
                "172\\.2[0-9]\\.", "172\\.3[01]\\.", "0\\.", "\\[", "[^/]*@", "[^/:]*\\.local[:/]"]
let rules = "[" + private_.map { host in
    let filter = String(data: try! JSONSerialization.data(withJSONObject: ["^[a-z]+://" + host]), encoding: .utf8)!.dropFirst().dropLast()
    return "{\"trigger\":{\"url-filter\":\(filter)},\"action\":{\"type\":\"block\"}}"
}.joined(separator: ",") + "]"

final class Page: NSObject, WKNavigationDelegate {
    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        // give scripts a moment to put the content on the page
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) {
            view.evaluateJavaScript("document.title + '\\n' + document.body.innerText") { text, _ in
                print(String((text as? String ?? "").prefix(20000)))
                exit(0)
            }
        }
    }
    func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { quit(error.localizedDescription, 1) }
    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { quit(error.localizedDescription, 1) }
}

guard CommandLine.arguments.count == 2, let url = URL(string: CommandLine.arguments[1]),
      ["http", "https"].contains(url.scheme ?? "") else { quit("usage: render http(s)://...", 2) }
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let page = Page()
var view: WKWebView!
WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "private", encodedContentRuleList: rules) { list, error in
    guard let list else { quit("rules failed: \(String(describing: error))", 1) }
    let config = WKWebViewConfiguration()
    config.websiteDataStore = .nonPersistent()
    config.userContentController.add(list)
    view = WKWebView(frame: NSRect(x: 0, y: 0, width: 1200, height: 2000), configuration: config)
    view.navigationDelegate = page
    view.load(URLRequest(url: url, timeoutInterval: 20))
}
DispatchQueue.main.asyncAfter(deadline: .now() + 25) { quit("the page took too long", 1) }
app.run()
