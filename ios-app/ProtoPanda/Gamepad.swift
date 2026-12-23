import SwiftUI
import UIKit

/// The on-screen game pad: d-pad, A B X Y, L R, Select and Start. A plain UIView that follows every finger
/// itself, so several buttons can be held at once and a thumb can slide across the d-pad (diagonals too)
/// or from one button to the next. Reports the held buttons as PadBit bits whenever they change.
final class GamepadTouchView: UIView {
    var changed: ((UInt16) -> Void)?

    private enum KeyShape { case round, pill }
    private enum Arrow { case up, down, left, right }
    private struct Key {
        let bit: UInt16
        let title: String
        let frame: CGRect
        let shape: KeyShape
    }

    private var keys: [Key] = []
    private var dpad: CGRect = .zero
    private var leftArea: CGRect = .zero
    private var steering: ObjectIdentifier?          // the finger that owns the d-pad
    private var fingers: [ObjectIdentifier: UInt16] = [:]
    private var held: UInt16 = 0
    private let haptic = UIImpactFeedbackGenerator(style: .light)

    private let buttonFill = UIColor.pp(light: UIColor(red: 0.902, green: 0.871, blue: 0.820, alpha: 1),   // warm grey on cream
                                        dark: UIColor(white: 0.22, alpha: 1))

    override init(frame: CGRect) {
        super.init(frame: frame)
        isMultipleTouchEnabled = true
        isOpaque = false
        backgroundColor = .clear
        contentMode = .redraw
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        isMultipleTouchEnabled = true
    }

    // MARK: layout

    /// 1 = normal size. The pad always sits at the bottom, `lift` points up from there.
    var scale: CGFloat = 1 { didSet { if scale != oldValue { setNeedsLayout() } } }
    var lift: CGFloat = 0 { didSet { if lift != oldValue { setNeedsLayout() } } }
    /// Touching the left half next to the d-pad brings the d-pad to the thumb.
    var follows = true { didSet { if follows != oldValue { setNeedsLayout() } } }

    override func layoutSubviews() {
        super.layoutSubviews()
        let w = bounds.width, h = bounds.height
        guard w > 0, h > 0 else { return }
        let wide = w > h * 1.2
        let edge: CGFloat = 10
        let rowH: CGFloat = wide ? 40 : 46              // L / R (and Select / Start when upright)
        let gap: CGFloat = 14
        // size of the d-pad and of the A B X Y diamond
        let most = min((w - edge * 2 - 16) / 2, h - rowH - gap - edge)
        let normal: CGFloat = wide ? min(w * 0.27, 230) : w * 0.44
        let s: CGFloat = max(90, min(normal * scale, most))
        let up = max(0, min(lift, h - s - rowH - gap - edge))
        let bottom = h - edge - up
        let top = bottom - s
        dpad = CGRect(x: edge, y: top, width: s, height: s)
        let areaTop: CGFloat = max(0, top - gap / 2)
        leftArea = CGRect(x: 0, y: areaTop, width: w / 2, height: h - areaTop)
        let face = CGRect(x: w - edge - s, y: top, width: s, height: s)
        let d = s * 0.38
        func circle(_ x: CGFloat, _ y: CGFloat) -> CGRect { CGRect(x: x - d / 2, y: y - d / 2, width: d, height: d) }
        var k: [Key] = [
            Key(bit: PadBit.x, title: "X", frame: circle(face.midX, face.minY + d / 2), shape: .round),
            Key(bit: PadBit.a, title: "A", frame: circle(face.maxX - d / 2, face.midY), shape: .round),
            Key(bit: PadBit.b, title: "B", frame: circle(face.midX, face.maxY - d / 2), shape: .round),
            Key(bit: PadBit.y, title: "Y", frame: circle(face.minX + d / 2, face.midY), shape: .round),
        ]
        let rowY = top - gap - rowH
        if wide {
            k.append(Key(bit: PadBit.l, title: "L", frame: CGRect(x: edge, y: rowY, width: s, height: rowH), shape: .pill))
            k.append(Key(bit: PadBit.r, title: "R", frame: CGRect(x: w - edge - s, y: rowY, width: s, height: rowH), shape: .pill))
            let room = face.minX - dpad.maxX - 48
            let bw = max(56, min(110, (room - 12) / 2))
            k.append(Key(bit: PadBit.select, title: "Select", frame: CGRect(x: w / 2 - 6 - bw, y: bottom - 44, width: bw, height: 40), shape: .pill))
            k.append(Key(bit: PadBit.start, title: "Start", frame: CGRect(x: w / 2 + 6, y: bottom - 44, width: bw, height: 40), shape: .pill))
        } else {
            // one row right above the thumbs: L, Select, Start, R
            let bw = (w - edge * 2 - 24) / 4
            let row: [(UInt16, String)] = [(PadBit.l, "L"), (PadBit.select, "Select"), (PadBit.start, "Start"), (PadBit.r, "R")]
            for (i, item) in row.enumerated() {
                k.append(Key(bit: item.0, title: item.1,
                             frame: CGRect(x: edge + CGFloat(i) * (bw + 8), y: rowY, width: bw, height: rowH), shape: .pill))
            }
        }
        keys = k
        setNeedsDisplay()
    }

    /// Moves the d-pad under a thumb that came down beside it.
    private func bringDpad(to p: CGPoint) {
        let r = dpad.width / 2
        let dx = p.x - dpad.midX, dy = p.y - dpad.midY
        guard follows, leftArea.contains(p), (dx * dx + dy * dy).squareRoot() > r * 1.05,
              !keys.contains(where: { hits($0, p, near: false) }) else { return }
        let x = min(max(p.x, r + 4), max(r + 4, leftArea.maxX - r))
        let y = min(max(p.y, leftArea.minY + r), max(leftArea.minY + r, bounds.height - r - 4))
        dpad = CGRect(x: x - r, y: y - r, width: r * 2, height: r * 2)
        setNeedsDisplay()
    }

    // MARK: touches

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        haptic.prepare()
        if steering == nil {
            for t in touches {
                let p = t.location(in: self)
                bringDpad(to: p)
                if onDpad(p) { steering = ObjectIdentifier(t); break }
            }
        }
        track(touches)
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        track(touches)
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        lift(touches)
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) {
        lift(touches)
    }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil {
            fingers.removeAll()
            steering = nil
            update()
        }
    }

    private func track(_ touches: Set<UITouch>) {
        for t in touches {
            let id = ObjectIdentifier(t), p = t.location(in: self)
            // the thumb that started on the d-pad keeps steering, however far it slides
            fingers[id] = id == steering ? directions(at: p) : buttons(at: p)
        }
        update()
    }

    private func lift(_ touches: Set<UITouch>) {
        for t in touches {
            let id = ObjectIdentifier(t)
            fingers.removeValue(forKey: id)
            if id == steering { steering = nil }
        }
        update()
    }

    private func update() {
        let now = fingers.values.reduce(UInt16(0)) { $0 | $1 }
        guard now != held else { return }
        if (now & ~held) != 0 {
            haptic.impactOccurred()
            haptic.prepare()
        }
        held = now
        changed?(now)
        setNeedsDisplay()
    }

    /// Which buttons a finger at `p` presses: a button it is right on, else the d-pad (a generous circle,
    /// 8 directions), else any button it is close to (between two face buttons presses both).
    private func buttons(at p: CGPoint) -> UInt16 {
        var m: UInt16 = 0
        for k in keys where hits(k, p, near: false) { m |= k.bit }
        if m != 0 { return m }

        if onDpad(p) { return directions(at: p) }

        for k in keys where hits(k, p, near: true) { m |= k.bit }
        return m
    }

    private func onDpad(_ p: CGPoint) -> Bool {
        let dx = p.x - dpad.midX, dy = p.y - dpad.midY
        return dpad.width > 0 && (dx * dx + dy * dy).squareRoot() < dpad.width / 2 * 1.35
            && !keys.contains(where: { hits($0, p, near: false) })
    }

    /// 8 directions from the middle of the d-pad.
    private func directions(at p: CGPoint) -> UInt16 {
        let dx = Double(p.x - dpad.midX), dy = Double(p.y - dpad.midY)
        guard (dx * dx + dy * dy).squareRoot() > Double(dpad.width / 2) * 0.18 else { return 0 }
        var m: UInt16 = 0
        let a = atan2(-dy, dx) * 180 / Double.pi                    // 0 = right, 90 = up
        if a > -67.5 && a < 67.5 { m |= PadBit.right }
        if a > 22.5 && a < 157.5 { m |= PadBit.up }
        if a > 112.5 || a < -112.5 { m |= PadBit.left }
        if a < -22.5 && a > -157.5 { m |= PadBit.down }
        return m
    }

    private func hits(_ k: Key, _ p: CGPoint, near: Bool) -> Bool {
        switch k.shape {
        case .round:
            let kx = Double(p.x - k.frame.midX), ky = Double(p.y - k.frame.midY)
            return (kx * kx + ky * ky).squareRoot() < Double(k.frame.width / 2) * (near ? 1.3 : 1.0)
        case .pill:
            let slack: CGFloat = near ? -10 : 0
            return k.frame.insetBy(dx: slack, dy: slack).contains(p)
        }
    }

    // MARK: drawing

    override func draw(_ rect: CGRect) {
        // d-pad: four arms and a middle
        let s = dpad.width, aw = s * 0.34
        let c = CGPoint(x: dpad.midX, y: dpad.midY)
        let arms: [(UInt16, CGRect, Arrow)] = [
            (PadBit.up, CGRect(x: c.x - aw / 2, y: dpad.minY, width: aw, height: s / 2 - aw / 2), .up),
            (PadBit.down, CGRect(x: c.x - aw / 2, y: c.y + aw / 2, width: aw, height: s / 2 - aw / 2), .down),
            (PadBit.left, CGRect(x: dpad.minX, y: c.y - aw / 2, width: s / 2 - aw / 2, height: aw), .left),
            (PadBit.right, CGRect(x: c.x + aw / 2, y: c.y - aw / 2, width: s / 2 - aw / 2, height: aw), .right),
        ]
        buttonFill.setFill()
        UIBezierPath(rect: CGRect(x: c.x - aw / 2 - 0.5, y: c.y - aw / 2 - 0.5, width: aw + 1, height: aw + 1)).fill()
        for (bit, frame, arrow) in arms {
            let on = (held & bit) != 0
            (on ? UIColor.ppAccent : buttonFill).setFill()
            UIBezierPath(roundedRect: frame, cornerRadius: 6).fill()
            triangle(in: frame, arrow, color: on ? .black : .label)
        }

        for k in keys {
            let on = (held & k.bit) != 0
            let path: UIBezierPath
            switch k.shape {
            case .round: path = UIBezierPath(ovalIn: k.frame)
            case .pill: path = UIBezierPath(roundedRect: k.frame, cornerRadius: min(12, k.frame.height / 2))
            }
            (on ? UIColor.ppAccent : buttonFill).setFill()
            path.fill()
            let size: CGFloat = k.shape == .round ? max(14, k.frame.height * 0.38) : 15
            label(k.title, in: k.frame, size: size, color: on ? .black : .label)
        }
    }

    private func label(_ text: String, in r: CGRect, size: CGFloat, color: UIColor) {
        let attrs: [NSAttributedString.Key: Any] = [.font: UIFont.systemFont(ofSize: size, weight: .semibold), .foregroundColor: color]
        let str = NSAttributedString(string: text, attributes: attrs)
        let sz = str.size()
        str.draw(at: CGPoint(x: r.midX - sz.width / 2, y: r.midY - sz.height / 2))
    }

    private func triangle(in r: CGRect, _ arrow: Arrow, color: UIColor) {
        let t = min(r.width, r.height) * 0.22
        let c = CGPoint(x: r.midX, y: r.midY)
        let p = UIBezierPath()
        switch arrow {
        case .up:
            p.move(to: CGPoint(x: c.x, y: c.y - t)); p.addLine(to: CGPoint(x: c.x - t, y: c.y + t * 0.7)); p.addLine(to: CGPoint(x: c.x + t, y: c.y + t * 0.7))
        case .down:
            p.move(to: CGPoint(x: c.x, y: c.y + t)); p.addLine(to: CGPoint(x: c.x - t, y: c.y - t * 0.7)); p.addLine(to: CGPoint(x: c.x + t, y: c.y - t * 0.7))
        case .left:
            p.move(to: CGPoint(x: c.x - t, y: c.y)); p.addLine(to: CGPoint(x: c.x + t * 0.7, y: c.y - t)); p.addLine(to: CGPoint(x: c.x + t * 0.7, y: c.y + t))
        case .right:
            p.move(to: CGPoint(x: c.x + t, y: c.y)); p.addLine(to: CGPoint(x: c.x - t * 0.7, y: c.y - t)); p.addLine(to: CGPoint(x: c.x - t * 0.7, y: c.y + t))
        }
        p.close()
        color.setFill()
        p.fill()
    }
}

/// SwiftUI wrapper for the game pad.
struct GamepadPad: UIViewRepresentable {
    var scale: Double = 1
    var lift: Double = 0
    var follows = true
    let changed: (UInt16) -> Void

    func makeUIView(context: Context) -> GamepadTouchView {
        let v = GamepadTouchView(frame: .zero)
        apply(v)
        return v
    }

    func updateUIView(_ v: GamepadTouchView, context: Context) { apply(v) }

    private func apply(_ v: GamepadTouchView) {
        v.scale = CGFloat(scale)
        v.lift = CGFloat(lift)
        v.follows = follows
        v.changed = changed
    }
}

/// A full screen game pad: a bar on top, the pad at the bottom under the thumbs, and settings for its size
/// and height. Used for games on the Pi and for the head's own games. Turns sideways with the phone.
struct PadScreen<Bar: View, Info: View>: View {
    let changed: (UInt16) -> Void
    @ViewBuilder let bar: () -> Bar
    @ViewBuilder let info: () -> Info
    @AppStorage("padSize") private var size = 1.0
    @AppStorage("padLift") private var lift = 36.0
    @AppStorage("padFollows") private var follows = true
    @State private var settings = false

    var body: some View {
        GeometryReader { geo in
            let wide = geo.size.width > geo.size.height
            VStack(spacing: 8) {
                HStack(spacing: 10) {
                    bar()
                    PadBarButton(icon: "slider.horizontal.3", name: "Pad size and place") { settings.toggle() }
                }
                .padding(.horizontal, 12)
                if settings {
                    options.padding(.horizontal, 12)
                } else if !wide {
                    info().padding(.horizontal, 12)
                }
                GamepadPad(scale: size, lift: wide ? min(lift, 40) : lift, follows: follows, changed: changed)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .padding(.top, 8)
        }
        .background(Color.ppBackground.ignoresSafeArea())
        .statusBar(hidden: true)
        .modifier(DeferEdgeSwipes())
        .onAppear {
            ScreenRotation.allowLandscape(true)
            UIApplication.shared.isIdleTimerDisabled = true
        }
        .onDisappear {
            ScreenRotation.allowLandscape(false)
            UIApplication.shared.isIdleTimerDisabled = false
        }
    }

    private var options: some View {
        VStack(spacing: 4) {
            HStack {
                Text("Size").font(.subheadline).frame(width: 64, alignment: .leading)
                HeadSlider(value: $size, range: 0.7...1.15, label: "Pad size") { _, _ in }.frame(minHeight: 40)
            }
            HStack {
                Text("Height").font(.subheadline).frame(width: 64, alignment: .leading)
                HeadSlider(value: $lift, range: 0...260, label: "Pad height") { _, _ in }.frame(minHeight: 40)
            }
            Toggle("D-pad comes to my thumb", isOn: $follows).font(.subheadline)
        }
        .padding(12)
        .background(Color.ppCard)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

/// Swiping near the screen's edge while playing shouldn't leave the app at the first touch.
private struct DeferEdgeSwipes: ViewModifier {
    @ViewBuilder
    func body(content: Content) -> some View {
        if #available(iOS 16.0, *) {
            content.defersSystemGestures(on: .all)
        } else {
            content
        }
    }
}

struct PadBarButton: View {
    let icon: String
    let name: String
    let action: () -> Void

    var body: some View {
        Button {
            Haptics.tap()
            action()
        } label: {
            Image(systemName: icon)
                .font(.system(size: 16, weight: .semibold))
                .frame(width: 44, height: 44)
                .background(Color.ppButton)
                .foregroundColor(.primary)
                .clipShape(Circle())
        }
        .accessibilityLabel(name)
    }
}

/// The pad for the head's own games (Snake, Breakout, Blocks, Slots). Same buttons, same way to the Pi,
/// which hands them on to the head while one of its games is open.
struct HeadPlayView: View {
    @EnvironmentObject var store: HeadStore
    @Environment(\.dismiss) private var dismiss
    @State private var pad: PiPadSender?

    var body: some View {
        PadScreen(changed: { mask in pad?.set(mask, from: .touch) }) {
            PadBarButton(icon: "chevron.down", name: "Close") { dismiss() }
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(.headline).lineLimit(1)
                Text(scoreLine)
                    .font(.caption).foregroundColor(.ppDim).lineLimit(1)
            }
            Spacer(minLength: 0)
            PadBarButton(icon: "stop.fill", name: "Stop") {
                Task { await store.send(["cmd": "game", "stop": true]); dismiss() }
            }
        } info: {
            Text(help).font(.caption).foregroundColor(.ppDim).frame(maxWidth: .infinity, alignment: .leading)
        }
        .onAppear {
            if pad == nil { pad = PiPadSender(api: store.api) }
            pad?.begin()
            // a controller paired with the phone steers these games too
            let sender = pad
            GameControllers.shared.onMask = { [weak sender] mask in sender?.set(mask, from: .controller) }
            GameControllers.shared.start()
        }
        .onDisappear {
            pad?.set(0, from: .touch)
            pad?.set(0, from: .controller)
            pad?.end()
        }
    }

    private var scoreLine: String {
        if store.game.isEmpty { return "Starting…" }
        let over = (store.status["gameOver"] as? Bool) ?? false
        return over ? "Game over: A plays again" : "Score \(store.score)"
    }

    private var title: String { store.game == "Tetris" ? "Blocks" : (store.game.isEmpty ? "Head games" : store.game) }

    private var help: String {
        switch store.game {
        case "Snake": return "Steer with the d-pad."
        case "Breakout": return "Hold left or right to slide, A launches the ball."
        case "Tetris": return "Left and right move, up or A turns, hold down to drop faster, X drops it all the way."
        case "Slots": return "A spins, up and down change the bet, right keeps spinning."
        default: return "Select goes back, A is OK."
        }
    }
}
