// The app is a native shell around ui.py: all thinking and every safety rule stay on the Mac.
import SwiftUI
import Security
import UserNotifications

struct Server: Equatable {
    let base: URL
    let key: String

    /// "http://100.x.y.z:8078/#KEY", the line `local-agent ui --phone` prints. Only this Mac or Tailscale
    /// addresses are accepted: the connection is plain http, so it must never cross an open network.
    init?(link: String) {
        let text = link.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: text), parts.scheme == "http", let host = parts.host,
              let key = parts.fragment, !key.isEmpty, Server.isPrivate(host),
              let base = URL(string: "http://\(host):\(parts.port ?? 8078)") else { return nil }
        self.base = base
        self.key = key
    }

    static func isPrivate(_ host: String) -> Bool {
        if host == "127.0.0.1" || host == "localhost" { return true }
        let n = host.split(separator: ".", omittingEmptySubsequences: false).map { UInt8($0) }
        return n.count == 4 && !n.contains(nil) && n[0] == 100 && (64...127).contains(n[1]!)
    }

    var link: String { base.absoluteString + "/#" + key }
}

enum Keychain {
    private static let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                               kSecAttrService as String: "local-agent.nerv", kSecAttrAccount as String: "link"]
    static func load() -> String? {
        var q = query
        q[kSecReturnData as String] = true
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }
    static func save(_ link: String?) {
        SecItemDelete(query as CFDictionary)
        guard let link else { return }
        var q = query
        q[kSecValueData as String] = Data(link.utf8)
        SecItemAdd(q as CFDictionary, nil)
    }
}

struct Reminder: Decodable {
    let id: Int
    let text: String
    let due: String
}
private struct ServerState: Decodable { let reminders: [Reminder] }

/// The screens are the web UI itself; this only keeps the link and watches that the Mac still answers.
@MainActor
final class Client: ObservableObject {
    @Published var server: Server?
    @Published var problem: String?
    @Published var generation = 0  // bumped to reload the page once the Mac is back
    private var lastStart = Date.distantPast

    init() {
        // a link given at launch is only for testing in the simulator
        if let link = ProcessInfo.processInfo.environment["NERV_LINK"], let s = Server(link: link) {
            server = s
            return
        }
        #if os(macOS)
        server = MacServer.local() ?? Keychain.load().flatMap(Server.init(link:))
        #else
        server = Keychain.load().flatMap(Server.init(link:))
        #endif
    }

    func connect(_ link: String) -> Bool {
        guard let s = Server(link: link) else { return false }
        Keychain.save(s.link)
        problem = nil
        server = s
        return true
    }

    func disconnect() {
        Keychain.save(nil)
        Notifications.schedule([])  // a disconnected phone must stop ringing
        server = nil
    }

    func refresh() async {
        guard let server else { return }
        var request = URLRequest(url: server.base.appendingPathComponent("api/state"))
        request.setValue(server.key, forHTTPHeaderField: "X-Key")
        request.timeoutInterval = 15
        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { problem = "The Mac refused this key."; return }
            Notifications.schedule(try JSONDecoder().decode(ServerState.self, from: data).reminders)
            if problem != nil { problem = nil; generation += 1 }
        } catch {
            if !Task.isCancelled { problem = "Mac not reachable. Retrying…" }
            #if os(macOS)
            // not more than every 30 s: a second start would replace the one still coming up
            if server.base.host == "127.0.0.1", Date().timeIntervalSince(lastStart) > 30 {
                lastStart = Date()
                MacServer.startIfDown()
            }
            #endif
        }
    }
}

enum Files {
    /// Downloads on the Mac, temporary storage on the phone; never overwrites.
    static func freeName(_ name: String) -> URL {
        #if os(macOS)
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        #else
        let folder = FileManager.default.temporaryDirectory
        #endif
        let base = (name as NSString).lastPathComponent as NSString
        var url = folder.appendingPathComponent(base as String)
        var n = 2
        while FileManager.default.fileExists(atPath: url.path) {
            url = folder.appendingPathComponent("\(base.deletingPathExtension) \(n).\(base.pathExtension)")
            n += 1
        }
        return url
    }
}

/// Reminders also ring natively on the phone, even when the app is closed. The Mac does its own.
enum Notifications {
    static func schedule(_ reminders: [Reminder]) {
        #if os(iOS)
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            center.removeAllPendingNotificationRequests()
            let format = DateFormatter()
            format.locale = Locale(identifier: "en_US_POSIX")
            format.dateFormat = "yyyy-MM-dd HH:mm"
            // shortcut: only the next occurrence is scheduled; a repeating one is renewed when the app is next opened
            for r in reminders.prefix(60) {
                guard let date = format.date(from: r.due), date > Date() else { continue }
                let content = UNMutableNotificationContent()
                content.title = "NERV"
                content.body = r.text
                content.sound = .default
                let parts = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: date)
                center.add(UNNotificationRequest(identifier: "r\(r.id)", content: content,
                                                 trigger: UNCalendarNotificationTrigger(dateMatching: parts, repeats: false)))
            }
        }
        #endif
    }
}

#if os(macOS)
/// On the Mac itself nothing has to be pasted: the app finds its own server and starts it if needed.
enum MacServer {
    static var home: String { Bundle.main.object(forInfoDictionaryKey: "AgentFolder") as? String ?? "" }

    static func local() -> Server? {
        guard let key = try? String(contentsOfFile: home + "/data/ui-key", encoding: .utf8) else { return nil }
        startIfDown()
        return Server(link: "http://127.0.0.1:8078/#" + key.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    static func startIfDown() {
        let probe = Process()
        probe.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        probe.arguments = ["-nP", "-iTCP:8078", "-sTCP:LISTEN"]
        probe.standardOutput = Pipe()
        guard (try? probe.run()) != nil else { return }
        probe.waitUntilExit()
        if probe.terminationStatus == 0 { return }
        let start = Process()
        start.executableURL = URL(fileURLWithPath: "/bin/bash")
        // with the phone address if Tailscale is up, this Mac only otherwise
        start.arguments = ["-lc", "cd \"$1\" && mkdir -p logs && (python3 ui.py --phone --no-open || python3 ui.py --no-open) >> logs/ui.log 2>&1 &", "nerv", home]
        try? start.run()
    }
}
#endif
