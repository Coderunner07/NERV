import SwiftUI

extension Color {
    static let ground = Color(red: 0.02, green: 0.016, blue: 0.012)  // the web UI's --bg
    static let nerv = Color(red: 1, green: 0.48, blue: 0.10)
}

@main
struct NERVApp: App {
    @StateObject private var client = Client()
    var body: some Scene {
        WindowGroup {
            Root()
                .environmentObject(client)
                .preferredColorScheme(.dark)
                .tint(.nerv)
            #if os(macOS)
                .frame(minWidth: 760, minHeight: 520)
            #endif
        }
        #if os(macOS)
        .defaultSize(width: 1040, height: 780)
        #endif
    }
}

struct Root: View {
    @EnvironmentObject var client: Client
    var body: some View {
        if client.server == nil { Connect() } else { Main() }
    }
}

struct Connect: View {
    @EnvironmentObject var client: Client
    @State private var link = ""
    @State private var wrong = false
    var body: some View {
        VStack(spacing: 16) {
            Text("NERV").font(.system(size: 54, weight: .black, design: .serif)).foregroundStyle(Color.nerv)
            Text("On your Mac run  local-agent ui --phone  and paste the iPhone link here. Tailscale must be on.")
                .font(.callout).multilineTextAlignment(.center)
            SecureField("http://100.…:8078/#…", text: $link)
                .textFieldStyle(.roundedBorder)
                .autocorrectionDisabled()
                #if os(iOS)
                .textInputAutocapitalization(.never)
                #endif
                .onSubmit(connect)
            PasteButton(payloadType: String.self) { values in
                link = values.first ?? ""
                connect()
            }
            Button("Connect", action: connect).buttonStyle(.borderedProminent)
            if wrong { Text("That is not a Mac or Tailscale link with a key.").foregroundStyle(.red).font(.footnote) }
        }
        .padding(28)
        .frame(maxWidth: 460)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.ground)
    }
    private func connect() { wrong = !client.connect(link) }
}

struct Main: View {
    @EnvironmentObject var client: Client
    @Environment(\.scenePhase) private var phase
    @State private var saved: URL?
    var body: some View {
        VStack(spacing: 0) {
            if let server = client.server { Web(server: server, saved: $saved).id(client.generation) }
            if let saved {
                HStack(spacing: 16) {
                    #if os(macOS)
                    Button("Show \(saved.lastPathComponent) in Downloads") { NSWorkspace.shared.activateFileViewerSelecting([saved]) }
                    #else
                    ShareLink(item: saved) { Label("Share \(saved.lastPathComponent)", systemImage: "square.and.arrow.up") }
                    #endif
                    Button("Dismiss") { self.saved = nil }
                }
                .padding(8)
            }
        }
        .background(Color.ground)
        .overlay {
            if let problem = client.problem {
                VStack(spacing: 14) {
                    Text(problem).multilineTextAlignment(.center)
                    Button("Use another link") { client.disconnect() }
                }
                .padding(24).frame(maxWidth: .infinity, maxHeight: .infinity).background(Color.ground)
            }
        }
        // also runs once when the app is left, so a reminder just added still gets its notification
        .task(id: phase) {
            await client.refresh()
            while phase == .active && !Task.isCancelled {
                try? await Task.sleep(for: .seconds(client.problem == nil ? 30 : 3))
                await client.refresh()
            }
        }
    }
}
