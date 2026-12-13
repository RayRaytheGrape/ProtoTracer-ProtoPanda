import CoreLocation
import Foundation

/// The phone's position for the planes radar. Browsers only share location with https pages, and the Pi
/// is plain http, so the page asks the app instead: {"location": "once" | "follow" | "stop"}.
/// Every fix (or an error) goes back to the page, which sends it on to the Pi.
/// "follow" keeps sending while the app is open and you move (every ~100 m), so the radar
/// stays centred on you at a con or on a walk. Only "when in use": nothing runs in the background.
final class LocationFeeder: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var following = false
    private var wantOne = false
    /// (latitude, longitude, accuracy in metres) or an error word: "denied", "unavailable".
    var onFix: ((Double, Double, Double) -> Void)?
    var onError: ((String) -> Void)?

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        manager.distanceFilter = 100
        manager.pausesLocationUpdatesAutomatically = true
    }

    func handle(_ command: String) {
        switch command {
        case "once":
            wantOne = true
            start()
        case "follow":
            following = true
            start()
        default:
            following = false
            wantOne = false
            manager.stopUpdatingLocation()
        }
    }

    func stop() { handle("stop") }

    private func start() {
        switch authorization {
        case .notDetermined:
            manager.requestWhenInUseAuthorization()       // continues in locationManagerDidChangeAuthorization
        case .denied, .restricted:
            onError?("denied")
        default:
            if following { manager.startUpdatingLocation() } else { manager.requestLocation() }
        }
    }

    private var authorization: CLAuthorizationStatus {
        if #available(iOS 14.0, *) { return manager.authorizationStatus }
        return CLLocationManager.authorizationStatus()
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard wantOne || following else { return }
        switch authorization {
        case .authorizedWhenInUse, .authorizedAlways: start()
        case .denied, .restricted: onError?("denied")
        default: break
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let loc = locations.last, loc.horizontalAccuracy >= 0 else { return }
        wantOne = false
        if !following { manager.stopUpdatingLocation() }
        onFix?(loc.coordinate.latitude, loc.coordinate.longitude, loc.horizontalAccuracy)
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        if let e = error as? CLError, e.code == .locationUnknown { return }   // still looking: keep trying
        wantOne = false
        onError?((error as? CLError)?.code == .denied ? "denied" : "unavailable")
    }
}
