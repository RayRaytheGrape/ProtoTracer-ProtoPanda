import CoreLocation
import UIKit

/// The phone's GPS for the head's planes radar, sent straight to the Pi (no page needs to be open).
/// The Radio page asks for it: {"location": "once" | "follow" | "stop" | "state"}.
/// "follow" carries on with the phone locked or another app open; iOS shows its location sign meanwhile.
/// It is remembered and starts again with the app. When the head hasn't answered for 15 minutes the GPS
/// rests, to save the battery, until the app is opened again.
final class LocationFeeder: NSObject, CLLocationManagerDelegate {
    static let shared = LocationFeeder()

    /// For the open page: a position that was sent to the Pi, or what went wrong
    /// ("denied", "unavailable", "head" = the Pi didn't answer).
    var onFix: ((CLLocation) -> Void)?
    var onError: ((String) -> Void)?

    private static let key = "followLocation"
    private static let repeatEvery: TimeInterval = 300      // standing still: the Pi hears from us anyway
    private static let giveUpAfter: TimeInterval = 900

    private let manager = CLLocationManager()
    private var wantOne = false
    private var running = false
    private var inFront = true
    private var last: CLLocation?
    private var sentAt = Date.distantPast
    private var answeredAt = Date()
    private var timer: Timer?

    /// nil: never chosen in this app.
    var following: Bool? { UserDefaults.standard.object(forKey: Self.key) as? Bool }

    private override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        manager.distanceFilter = 50
        manager.pausesLocationUpdatesAutomatically = false      // iOS wouldn't start it again by itself
        NotificationCenter.default.addObserver(self, selector: #selector(resume),
                                               name: UIApplication.didBecomeActiveNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(leftFront),
                                               name: UIApplication.didEnterBackgroundNotification, object: nil)
    }

    func handle(_ command: String) {
        switch command {
        case "once":
            wantOne = true
            start()
        case "follow":
            UserDefaults.standard.set(true, forKey: Self.key)
            resume()
        case "stop":
            UserDefaults.standard.set(false, forKey: Self.key)
            wantOne = false
            rest()
        default:
            break
        }
    }

    /// The app came to the front (or "follow" was switched on).
    @objc func resume() {
        inFront = true
        guard following == true, !running else { return }
        answeredAt = Date()
        start()
    }

    @objc private func leftFront() { inFront = false }

    private func start() {
        switch manager.authorizationStatus {
        case .notDetermined:
            manager.requestWhenInUseAuthorization()       // continues in locationManagerDidChangeAuthorization
        case .denied, .restricted:
            wantOne = false
            onError?("denied")
        default:
            if following == true { run() }
            if wantOne {
                if running, let loc = last { send(loc) } else if !running { manager.requestLocation() }
            }
        }
    }

    private func run() {
        guard !running else { return }
        running = true
        // Setting this without the matching entry in Info.plist would crash the app.
        let modes = Bundle.main.object(forInfoDictionaryKey: "UIBackgroundModes") as? [String] ?? []
        if modes.contains("location") {
            manager.allowsBackgroundLocationUpdates = true
            manager.showsBackgroundLocationIndicator = true
        }
        manager.startUpdatingLocation()
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in self?.tick() }
    }

    private func rest() {
        running = false
        timer?.invalidate()
        timer = nil
        manager.stopUpdatingLocation()
        manager.allowsBackgroundLocationUpdates = false
    }

    private func tick() {
        if Date().timeIntervalSince(answeredAt) > Self.giveUpAfter, !inFront {
            rest()
        } else if let loc = last, Date().timeIntervalSince(sentAt) > Self.repeatEvery {
            send(loc)
        }
    }

    private func send(_ loc: CLLocation) {
        wantOne = false
        sentAt = Date()
        let body: [String: Any] = ["lat": loc.coordinate.latitude, "lon": loc.coordinate.longitude,
                                   "loc_acc": Int(loc.horizontalAccuracy), "loc_src": "iphone"]
        Task { @MainActor in
            let reply = await HeadAPI.saved.post("/api/sdr", body, key: "location")
            if reply.ok {
                self.answeredAt = Date()
                self.onFix?(loc)
            } else {
                self.sentAt = .distantPast          // the next tick tries again
                self.onError?("head")
            }
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        if manager.authorizationStatus == .notDetermined { return }
        if wantOne || (following == true && !running) { start() }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let loc = locations.last, loc.horizontalAccuracy >= 0,
              !running || loc.timestamp.timeIntervalSinceNow > -60 else { return }      // iOS hands out an old one first
        last = loc
        if running || wantOne { send(loc) }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        if let e = error as? CLError, e.code == .locationUnknown, running { return }   // still looking
        let asked = wantOne
        wantOne = false
        if (error as? CLError)?.code == .denied { rest(); onError?("denied") } else if asked { onError?("unavailable") }
    }
}
