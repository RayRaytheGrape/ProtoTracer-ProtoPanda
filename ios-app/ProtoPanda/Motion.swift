import CoreMotion
import Foundation

/// The phone's own motion sensors: shake for a random face, tilt to steer games.
final class PhoneMotion: ObservableObject {
    enum Tilt: String { case none, left, right, up, down }

    @Published private(set) var tilt: Tilt = .none
    private let manager = CMMotionManager()
    private var onShake: (() -> Void)?
    private var lastShake = Date.distantPast
    private var users = 0

    var available: Bool { manager.isDeviceMotionAvailable }

    /// Calls `shake` (on the main thread) when the phone is shaken; `tilt` follows the phone's angle.
    func start(onShake: (() -> Void)? = nil) {
        if let s = onShake { self.onShake = s }
        users += 1
        guard manager.isDeviceMotionAvailable, !manager.isDeviceMotionActive else { return }
        manager.deviceMotionUpdateInterval = 1.0 / 30
        manager.startDeviceMotionUpdates(to: .main) { [weak self] motion, _ in
            guard let self = self, let m = motion else { return }
            let a = m.userAcceleration
            let g = (a.x * a.x + a.y * a.y + a.z * a.z).squareRoot()
            if g > 2.0, Date().timeIntervalSince(self.lastShake) > 1.5 {
                self.lastShake = Date()
                self.onShake?()
            }
            // phone held in portrait in front of you: roll = left/right, pitch = towards/away from you
            let roll = m.attitude.roll * 180 / .pi, pitch = m.attitude.pitch * 180 / .pi
            var t: Tilt = .none
            if roll < -22 { t = .left } else if roll > 22 { t = .right }
            else if pitch < 20 { t = .up } else if pitch > 70 { t = .down }
            if t != self.tilt { self.tilt = t }
        }
    }

    func stop() {
        users = max(0, users - 1)
        if users == 0 {
            manager.stopDeviceMotionUpdates()
            onShake = nil
            tilt = .none
        }
    }
}
