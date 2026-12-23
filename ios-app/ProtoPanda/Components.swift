import SwiftUI
import UIKit

enum Haptics {
    static func tap() { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
    static func heavy() { UIImpactFeedbackGenerator(style: .medium).impactOccurred() }
    static func success() { UINotificationFeedbackGenerator().notificationOccurred(.success) }
}

/// A button that runs an async action and ignores taps until it is done: spinner while it runs,
/// quick double taps dropped. `rapid` buttons (game pad) skip all that.
/// Plain look: a flat rounded button; blue with dark text when selected or prominent.
struct TapButton<Label: View>: View {
    var selected = false
    var prominent = false
    var rapid = false
    var height: CGFloat = 44
    let action: () async -> Void
    @ViewBuilder let label: () -> Label
    @State private var running = false
    @State private var lastTap = Date.distantPast

    private var filled: Bool { selected || prominent }

    var body: some View {
        Button {
            if rapid {
                Haptics.tap()
                Task { await action() }
                return
            }
            guard !running, Date().timeIntervalSince(lastTap) > 0.35 else { return }
            lastTap = Date()
            Haptics.tap()
            running = true
            Task {
                await action()
                try? await Task.sleep(nanoseconds: 120_000_000)
                running = false
            }
        } label: {
            ZStack {
                label().opacity(running ? 0 : 1)
                if running { ProgressView().tint(filled ? .ppOnAccent : .ppTint) }
            }
            .frame(maxWidth: .infinity, minHeight: height)
            .padding(.horizontal, 6)
            .foregroundColor(filled ? .ppOnAccent : .primary)
            .background(filled ? Color.ppAccent : Color.ppButton)
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
        .buttonStyle(PressStyle())
        .disabled(running)
    }
}

struct PressStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(configuration.isPressed ? 0.6 : 1)
            .animation(.easeOut(duration: 0.08), value: configuration.isPressed)
    }
}

/// A grouped section like iOS Settings: an optional small title, then a rounded card.
struct Card<Content: View>: View {
    var title: String? = nil
    @ViewBuilder let content: () -> Content
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let t = title {
                Text(t).font(.footnote).foregroundColor(.ppDim).padding(.leading, 4)
            }
            VStack(alignment: .leading, spacing: 10) {
                content()
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.ppCard)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
    }
}

/// The slider itself: UIKit's UISlider, wrapped. It keeps the drag inside scrolling pages, and says for
/// certain when a finger is on it, so an update from the head can never pull the knob away mid-drag.
struct HeadSlider: UIViewRepresentable {
    @Binding var value: Double
    let range: ClosedRange<Double>
    var label = ""
    /// (value, finished): every step of a drag, then once more with finished = true.
    let moved: (Double, Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> UISlider {
        let s = UISlider()
        s.minimumValue = Float(range.lowerBound)
        s.maximumValue = Float(range.upperBound)
        s.value = Float(value)
        s.isContinuous = true
        s.minimumTrackTintColor = UIColor.ppAccent
        s.setContentHuggingPriority(.defaultLow, for: .horizontal)
        s.addTarget(context.coordinator, action: #selector(Coordinator.changed(_:)), for: .valueChanged)
        s.addTarget(context.coordinator, action: #selector(Coordinator.finished(_:)),
                    for: [.touchUpInside, .touchUpOutside, .touchCancel])
        return s
    }

    func updateUIView(_ s: UISlider, context: Context) {
        context.coordinator.parent = self
        s.accessibilityLabel = label
        if !s.isTracking, abs(Double(s.value) - value) > 0.001 { s.setValue(Float(value), animated: false) }
    }

    final class Coordinator: NSObject {
        var parent: HeadSlider
        init(_ parent: HeadSlider) { self.parent = parent }

        @objc func changed(_ s: UISlider) {
            let v = Double(s.value)
            parent.value = v
            parent.moved(v, !s.isTracking)       // not tracking: moved with VoiceOver
        }

        @objc func finished(_ s: UISlider) {
            let v = Double(s.value)
            parent.value = v
            parent.moved(v, true)
        }
    }
}

/// Slider that sends while you drag: at most one request at a time, always ending with the newest value.
struct SendingSlider: View {
    let title: String
    let range: ClosedRange<Double>
    let current: Double
    let format: (Double) -> String
    let send: (Double) async -> Void
    @State private var value: Double = 0
    @State private var lastEdit = Date.distantPast
    @State private var inFlight = false
    @State private var queued: Double?
    @State private var lastSent: Double?

    var body: some View {
        HStack {
            Text(title).font(.subheadline).frame(width: 86, alignment: .leading)
            HeadSlider(value: $value, range: range, label: title) { v, finished in
                lastEdit = Date()
                push(v.rounded(), force: finished)
            }
            .frame(minHeight: 44)
            Text(format(value)).font(.footnote.monospacedDigit()).foregroundColor(.ppDim).frame(width: 44, alignment: .trailing)
        }
        .onAppear { value = current }
        .onChange(of: current) { c in
            if Date().timeIntervalSince(lastEdit) > 1.5 { value = c }
        }
    }

    private func push(_ v: Double, force: Bool) {
        if !force && v == lastSent { return }
        if inFlight { queued = v; return }
        inFlight = true
        lastSent = v
        Task { @MainActor in
            await send(v)
            try? await Task.sleep(nanoseconds: 60_000_000)      // leaves the head room for everything else
            inFlight = false
            if let q = queued { queued = nil; push(q, force: false) }
        }
    }
}

struct Toast: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.subheadline)
            .foregroundColor(Color(UIColor.systemBackground))
            .padding(.horizontal, 16).padding(.vertical, 10)
            .background(Color(UIColor.label).opacity(0.88))
            .clipShape(Capsule())
            .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}

/// The cat, for empty and "can't find it" screens.
struct CatPicture: View {
    var glup = false
    var size: CGFloat = 120
    var body: some View {
        Image(glup ? "CatGlup" : "Logo")
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

/// "Right panel: Same way round / Mirrored" for pictures, text, live frames and games.
/// The face is always mirrored, whatever this says.
struct LayoutPicker: View {
    @EnvironmentObject var store: HeadStore

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Right panel").font(.subheadline)
            Picker("Right panel", selection: Binding(get: { store.mediaLayout },
                                                     set: { v in Task { await store.setLayout(v) } })) {
                Text("Same way round").tag("copy")
                Text("Mirrored").tag("mirror")
            }
            .pickerStyle(.segmented)
            Text(store.layoutSupported
                 ? "For pictures, text, live drawing and games. The face always stays mirrored."
                 : "Needs the newest head firmware (More → Updates). Until then the right panel is mirrored.")
                .font(.caption).foregroundColor(.ppDim)
        }
    }
}

/// Both visor panels side by side, as people looking at you see them. In "Mirrored" mode the right one
/// is drawn flipped, which is what the head does.
struct VisorPreview: View {
    let rgb: [UInt8]
    let mirrored: Bool

    var body: some View {
        HStack(spacing: 4) {
            PanelPreview(rgb: rgb)
            PanelPreview(rgb: rgb)
                .scaleEffect(x: mirrored ? -1 : 1, y: 1)
        }
    }
}

/// Small note shown where backwards text would show up while the head is in "Mirrored" mode.
struct MirroredHint: View {
    @EnvironmentObject var store: HeadStore

    var body: some View {
        if store.mediaLayout == "mirror" && store.layoutSupported {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("The right panel shows this mirrored, so text reads backwards there.")
                    .font(.caption).foregroundColor(.ppDim)
                Spacer(minLength: 0)
                Button("Fix") { Task { await store.setLayout("copy") } }
                    .font(.caption.weight(.semibold))
            }
        }
    }
}
