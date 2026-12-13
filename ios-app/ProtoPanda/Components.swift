import SwiftUI
import UIKit

enum Haptics {
    static func tap() { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
    static func heavy() { UIImpactFeedbackGenerator(style: .medium).impactOccurred() }
    static func success() { UINotificationFeedbackGenerator().notificationOccurred(.success) }
}

/// A button that runs an async action and ignores taps until it is done: spinner while it runs,
/// quick double taps dropped. `rapid` buttons (game pad) skip all that.
struct TapButton<Label: View>: View {
    var selected = false
    var prominent = false
    var rapid = false
    var height: CGFloat = 48
    let action: () async -> Void
    @ViewBuilder let label: () -> Label
    @State private var running = false
    @State private var lastTap = Date.distantPast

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
                if running { ProgressView().tint(selected || prominent ? .black : .ppAccent) }
            }
            .frame(maxWidth: .infinity, minHeight: height)
            .padding(.horizontal, 6)
            .foregroundColor(selected || prominent ? .black : .white)
            .background(background)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Color.white.opacity(selected || prominent ? 0 : 0.08)))
        }
        .buttonStyle(PressStyle())
        .disabled(running)
    }

    @ViewBuilder private var background: some View {
        if prominent {
            LinearGradient(colors: [.ppAccent, Color(red: 0.47, green: 0.65, blue: 1)], startPoint: .topLeading, endPoint: .bottomTrailing)
        } else if selected {
            Color.ppAccent
        } else {
            Color(red: 0.114, green: 0.145, blue: 0.208)
        }
    }
}

struct PressStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .animation(.easeOut(duration: 0.08), value: configuration.isPressed)
    }
}

/// Card with a small uppercase title.
struct Card<Content: View>: View {
    var title: String? = nil
    @ViewBuilder let content: () -> Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let t = title {
                Text(t.uppercased()).font(.caption.weight(.semibold)).foregroundColor(.ppDim).kerning(0.6)
            }
            content()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.ppCard)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
}

/// Slider that sends while you drag: waits for a short pause, one request at a time, newest value only.
struct SendingSlider: View {
    let title: String
    let range: ClosedRange<Double>
    var step: Double = 1
    let current: Double
    let format: (Double) -> String
    let send: (Double) async -> Void
    @State private var value: Double = 0
    @State private var editing = false
    @State private var lastEdit = Date.distantPast
    @State private var inFlight = false
    @State private var queued: Double?
    @State private var debounce: Task<Void, Never>?

    var body: some View {
        HStack {
            Text(title).font(.subheadline).foregroundColor(.ppDim).frame(width: 86, alignment: .leading)
            Slider(value: $value, in: range, step: step) { e in
                editing = e
                lastEdit = Date()
                if !e { push(value) }
            }
            .tint(.ppAccent)
            .onChange(of: value) { v in
                guard editing else { return }
                lastEdit = Date()
                debounce?.cancel()
                debounce = Task { try? await Task.sleep(nanoseconds: 140_000_000); if !Task.isCancelled { push(v) } }
            }
            Text(format(value)).font(.footnote.monospacedDigit()).foregroundColor(.ppDim).frame(width: 44, alignment: .trailing)
        }
        .onAppear { value = current }
        .onChange(of: current) { c in
            if !editing && Date().timeIntervalSince(lastEdit) > 1.5 { value = c }
        }
    }

    private func push(_ v: Double) {
        if inFlight { queued = v; return }
        inFlight = true
        Task {
            await send(v)
            inFlight = false
            if let q = queued { queued = nil; push(q) }
        }
    }
}

struct Toast: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.subheadline)
            .padding(.horizontal, 16).padding(.vertical, 10)
            .background(Color(red: 0.165, green: 0.208, blue: 0.314))
            .clipShape(Capsule())
            .shadow(radius: 8)
            .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}
