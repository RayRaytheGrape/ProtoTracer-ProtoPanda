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

    override func layoutSubviews() {
        super.layoutSubviews()
        let w = bounds.width, h = bounds.height
        guard w > 0, h > 0 else { return }
        let edge: CGFloat = 8
        let shoulderH = min(44, max(30, h * 0.14))
        let shoulderW = min(w * 0.3, 170)
        var k: [Key] = [
            Key(bit: PadBit.l, title: "L", frame: CGRect(x: edge, y: edge, width: shoulderW, height: shoulderH), shape: .pill),
            Key(bit: PadBit.r, title: "R", frame: CGRect(x: w - edge - shoulderW, y: edge, width: shoulderW, height: shoulderH), shape: .pill),
        ]
        let top = edge + shoulderH + 12
        let areaH = max(40, h - top - edge)
        let s = max(60, min(w * 0.4, areaH))           // size of the d-pad and of the A B X Y diamond
        let cy = top + areaH / 2
        dpad = CGRect(x: edge + 4, y: cy - s / 2, width: s, height: s)
        let face = CGRect(x: w - edge - 4 - s, y: cy - s / 2, width: s, height: s)
        let d = s * 0.36
        func circle(_ x: CGFloat, _ y: CGFloat) -> CGRect { CGRect(x: x - d / 2, y: y - d / 2, width: d, height: d) }
        k.append(Key(bit: PadBit.x, title: "X", frame: circle(face.midX, face.minY + d / 2), shape: .round))
        k.append(Key(bit: PadBit.a, title: "A", frame: circle(face.maxX - d / 2, face.midY), shape: .round))
        k.append(Key(bit: PadBit.b, title: "B", frame: circle(face.midX, face.maxY - d / 2), shape: .round))
        k.append(Key(bit: PadBit.y, title: "Y", frame: circle(face.minX + d / 2, face.midY), shape: .round))
        let gap = face.minX - dpad.maxX
        let bw = max(48, min(96, gap - 12))
        let bh: CGFloat = 32
        let mx = (dpad.maxX + face.minX) / 2
        k.append(Key(bit: PadBit.select, title: "Select", frame: CGRect(x: mx - bw / 2, y: cy - bh - 6, width: bw, height: bh), shape: .pill))
        k.append(Key(bit: PadBit.start, title: "Start", frame: CGRect(x: mx - bw / 2, y: cy + 6, width: bw, height: bh), shape: .pill))
        keys = k
        setNeedsDisplay()
    }

    // MARK: touches

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        haptic.prepare()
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
            update()
        }
    }

    private func track(_ touches: Set<UITouch>) {
        for t in touches { fingers[ObjectIdentifier(t)] = buttons(at: t.location(in: self)) }
        update()
    }

    private func lift(_ touches: Set<UITouch>) {
        for t in touches { fingers.removeValue(forKey: ObjectIdentifier(t)) }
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

        let r = Double(dpad.width / 2)
        let dx = Double(p.x - dpad.midX), dy = Double(p.y - dpad.midY)
        let dist = (dx * dx + dy * dy).squareRoot()
        if r > 0, dist < r * 1.35 {
            guard dist > r * 0.18 else { return 0 }                    // the middle: nothing
            let a = atan2(-dy, dx) * 180 / Double.pi                    // 0 = right, 90 = up
            if a > -67.5 && a < 67.5 { m |= PadBit.right }
            if a > 22.5 && a < 157.5 { m |= PadBit.up }
            if a > 112.5 || a < -112.5 { m |= PadBit.left }
            if a < -22.5 && a > -157.5 { m |= PadBit.down }
            return m
        }

        for k in keys where hits(k, p, near: true) { m |= k.bit }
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
    let changed: (UInt16) -> Void

    func makeUIView(context: Context) -> GamepadTouchView {
        let v = GamepadTouchView(frame: .zero)
        v.changed = changed
        return v
    }

    func updateUIView(_ v: GamepadTouchView, context: Context) {
        v.changed = changed
    }
}
