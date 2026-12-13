import ReplayKit
import SwiftUI

/// The system "Start Broadcast" button, pointed at the ProtoPanda Screen extension.
struct BroadcastButton: UIViewRepresentable {
    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let v = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 80, height: 80))
        v.preferredExtension = (Bundle.main.bundleIdentifier ?? "com.protopanda.remote") + ".broadcast"
        v.showsMicrophoneButton = false
        if let b = v.subviews.compactMap({ $0 as? UIButton }).first {
            b.imageView?.tintColor = UIColor(red: 0.227, green: 0.839, blue: 0.769, alpha: 1)
        }
        return v
    }
    func updateUIView(_ v: RPSystemBroadcastPickerView, context: Context) {}
}

struct ScreenPanel: View {
    var body: some View {
        VStack(spacing: 12) {
            Card {
                HStack(spacing: 14) {
                    BroadcastButton().frame(width: 64, height: 64)
                        .background(Color.black.opacity(0.3)).clipShape(Circle())
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Mirror your screen").font(.headline)
                        Text("Tap the button, pick ProtoPanda Screen, then Start Broadcast. Whatever is on your phone shows on the visor.")
                            .font(.caption).foregroundColor(.ppDim)
                    }
                }
            }
            Card(title: "Tips") {
                Label("Turn the phone sideways for videos and games: landscape fills the panels.", systemImage: "rectangle.landscape.rotate")
                Label("Stop it from the red pill at the top of the screen, or in Control Center.", systemImage: "stop.circle")
                Label("It works on home Wi-Fi (proto.local) and on the ProtoPanda hotspot.", systemImage: "wifi")
                Label("Everything is shrunk to 64×32 on the phone, so it's light on Wi-Fi.", systemImage: "cpu")
            }
            .font(.subheadline)
        }
    }
}
