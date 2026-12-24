import Network
import ReplayKit
import SwiftUI

/// Finds the ProtoPanda Screen extension inside the app. Sideloading tools rename it, so its name is read
/// from the installed files instead of guessed; some tools leave it out altogether.
enum ScreenExtension {
    static let identifier: String? = {
        guard let folder = Bundle.main.builtInPlugInsURL,
              let items = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil) else { return nil }
        for item in items where item.pathExtension == "appex" {
            guard let bundle = Bundle(url: item),
                  let ext = bundle.object(forInfoDictionaryKey: "NSExtension") as? [String: Any],
                  ext["NSExtensionPointIdentifier"] as? String == "com.apple.broadcast-services-upload" else { continue }
            return bundle.bundleIdentifier
        }
        return nil
    }()
}

/// Tells the extension where the head is, and hears from it how it is going. Only reachable inside the phone.
final class ScreenLink: ObservableObject {
    @Published private(set) var note = ""
    private let queue = DispatchQueue(label: "protopanda.screenlink")
    private var listener: NWListener?
    private var connection: NWConnection?
    private var hosts: [String] = []

    func start(base: URL) {
        var list = [base.absoluteString]
        for h in ["http://proto.local", "http://10.42.0.1"] where !list.contains(h) { list.append(h) }
        let all = list
        queue.async {
            self.hosts = all
            self.listen()
        }
    }

    func stop() {
        queue.async {
            self.listener?.cancel()
            self.listener = nil
        }
    }

    private func listen() {
        listener?.cancel()
        listener = nil
        guard let port = NWEndpoint.Port(rawValue: 47831) else { return }
        let params = NWParameters.tcp
        params.allowLocalEndpointReuse = true
        params.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: port)
        guard let l = try? NWListener(using: params) else { return }
        l.newConnectionHandler = { [weak self] c in self?.accept(c) }
        l.start(queue: queue)
        listener = l
    }

    private func accept(_ c: NWConnection) {
        connection?.cancel()
        connection = c
        c.start(queue: queue)
        let answer = (try? JSONSerialization.data(withJSONObject: ["hosts": hosts])) ?? Data()
        c.send(content: answer, completion: .contentProcessed { _ in })
        read(c)
    }

    private func read(_ c: NWConnection) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self] data, _, done, error in
            guard let self = self else { return }
            if let d = data, let text = String(data: d, encoding: .utf8),
               let line = text.split(separator: "\n").last {
                let shown = String(line)
                DispatchQueue.main.async { self.note = shown }
            }
            if !done && error == nil { self.read(c); return }
            // the broadcast ended: forget "On the visor", keep a reason why it stopped
            DispatchQueue.main.async {
                if self.note.hasPrefix("On the visor") || self.note.hasPrefix("Connected") { self.note = "" }
            }
        }
    }
}

/// The system "Start Broadcast" button, pointed at the ProtoPanda Screen extension.
struct BroadcastButton: UIViewRepresentable {
    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let v = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 64, height: 64))
        v.preferredExtension = ScreenExtension.identifier
        v.showsMicrophoneButton = false
        if let b = v.subviews.compactMap({ $0 as? UIButton }).first {
            b.imageView?.tintColor = UIColor.ppAccent
        }
        return v
    }
    func updateUIView(_ v: RPSystemBroadcastPickerView, context: Context) {}
}

struct ScreenPanel: View {
    @EnvironmentObject var store: HeadStore
    @StateObject private var link = ScreenLink()
    @State private var recording = UIScreen.main.isCaptured

    var body: some View {
        VStack(spacing: 12) {
            Card {
                if ScreenExtension.identifier == nil {
                    Text("Screen mirroring is missing").font(.headline)
                    Text("The tool that installed this app left out its screen part. Install ProtoPanda.ipa again and keep the app extensions: in SideStore or AltStore answer \"Keep App Extensions\", in Sideloadly don't remove plug-ins.")
                        .font(.subheadline).foregroundColor(.ppDim)
                } else {
                    HStack(spacing: 14) {
                        BroadcastButton().frame(width: 64, height: 64)
                            .background(Color.ppButton).clipShape(Circle())
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Mirror your screen").font(.headline)
                            Text("Tap the button, pick ProtoPanda Screen, then Start Broadcast. Whatever is on your phone shows on the visor.")
                                .font(.caption).foregroundColor(.ppDim)
                        }
                    }
                    Text(status).font(.subheadline)
                }
            }
            Card(title: "Tips") {
                Text("Start it from this page: that's how it learns where your head is.")
                Text("Turn the phone sideways for videos and games: landscape fills the panels. Upright shows the middle of the screen.")
                Text("Stop it from the red mark at the top of the screen, or in Control Centre.")
                Text("Some video apps black out their picture while the screen is shared. Nothing can be done about that here.")
                Text("Set Face → Right panel to \"Same way round\" so text reads the right way on both panels.")
            }
            .font(.subheadline)
        }
        .onAppear { link.start(base: store.api.base) }
        .onDisappear { link.stop() }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
            link.start(base: store.api.base)
            recording = UIScreen.main.isCaptured
        }
        .onReceive(NotificationCenter.default.publisher(for: UIScreen.capturedDidChangeNotification)) { _ in
            recording = UIScreen.main.isCaptured
        }
    }

    private var status: String {
        if !link.note.isEmpty { return link.note }
        return recording ? "The screen is being shared or recorded" : "Off"
    }
}
