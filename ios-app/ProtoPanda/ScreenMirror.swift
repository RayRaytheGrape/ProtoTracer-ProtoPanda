import ReplayKit
import SwiftUI

/// The system "Start Broadcast" button, pointed at the ProtoPanda Screen extension.
struct BroadcastButton: UIViewRepresentable {
    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let v = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 80, height: 80))
        v.preferredExtension = (Bundle.main.bundleIdentifier ?? "com.protopanda.remote") + ".broadcast"
        v.showsMicrophoneButton = false
        if let b = v.subviews.compactMap({ $0 as? UIButton }).first {
            b.imageView?.tintColor = UIColor.ppAccent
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
                        .background(Color.ppButton).clipShape(Circle())
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Mirror your screen").font(.headline)
                        Text("Tap the button, pick ProtoPanda Screen, then Start Broadcast. Whatever is on your phone shows on the visor.")
                            .font(.caption).foregroundColor(.ppDim)
                    }
                }
            }
            Card(title: "Tips") {
                Text("Turn the phone sideways for videos and games: landscape fills the panels.")
                Text("Stop it from the red pill at the top of the screen, or in Control Centre.")
                Text("Works on home Wi-Fi (proto.local) and on the ProtoPanda hotspot.")
                Text("Set Face → Right panel to \"Same way round\" so text reads the right way on both panels.")
            }
            .font(.subheadline)
        }
    }
}
