import SwiftUI
import UIKit

@main
struct ProtoPandaApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var head = HeadFinder()

    init() {
        // iOS 15 draws List/Form on a UITableView: let our own background show through.
        UITableView.appearance().backgroundColor = .clear
        _ = LocationFeeder.shared             // Follow me carries on if it was on
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(head)
                .tint(.ppTint)
        }
    }
}

/// Only used for screen rotation: the app is portrait, except the game pad, which may turn sideways.
final class AppDelegate: NSObject, UIApplicationDelegate {
    static var landscapeAllowed = false

    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        if UIDevice.current.userInterfaceIdiom == .pad { return .all }
        return AppDelegate.landscapeAllowed ? .allButUpsideDown : .portrait
    }
}

enum ScreenRotation {
    /// Lets the current screen turn sideways (true) or puts the app back to portrait (false).
    @MainActor static func allowLandscape(_ on: Bool) {
        guard UIDevice.current.userInterfaceIdiom != .pad, AppDelegate.landscapeAllowed != on else { return }
        AppDelegate.landscapeAllowed = on
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        if #available(iOS 16.0, *) {
            for scene in scenes {
                for window in scene.windows {
                    var vc = window.rootViewController
                    while let v = vc {
                        v.setNeedsUpdateOfSupportedInterfaceOrientations()
                        vc = v.presentedViewController
                    }
                }
                if !on {
                    scene.requestGeometryUpdate(.iOS(interfaceOrientations: .portrait)) { _ in }
                }
            }
        } else {
            UIViewController.attemptRotationToDeviceOrientation()
        }
    }
}

// MARK: - Colours
// Blue #38C6FF and purple #CA75FF, on a warm cream page in light mode and a plain dark page in dark mode.

extension UIColor {
    static func pp(light: UIColor, dark: UIColor) -> UIColor {
        UIColor(dynamicProvider: { $0.userInterfaceStyle == .dark ? dark : light })
    }
    static let ppBackground = UIColor.pp(light: UIColor(red: 1.0, green: 0.973, blue: 0.933, alpha: 1),     // #FFF8EE
                                         dark: UIColor(red: 0.067, green: 0.063, blue: 0.075, alpha: 1))   // #111013
    static let ppAccent = UIColor(red: 0.220, green: 0.776, blue: 1.0, alpha: 1)                          // #38C6FF
}

extension Color {
    /// Page background.
    static let ppBackground = Color(UIColor.ppBackground)
    /// Grouped cards / list rows (white on cream, dark grey in dark mode).
    static let ppCard = Color(UIColor.secondarySystemGroupedBackground)
    /// Plain (not selected) buttons and fields on a card.
    static let ppButton = Color(UIColor.pp(light: UIColor(red: 0.953, green: 0.929, blue: 0.890, alpha: 1),  // #F3EDE3
                                           dark: UIColor(red: 0.173, green: 0.165, blue: 0.188, alpha: 1)))  // #2C2A30
    /// The blue, for filled things. Put dark text on it (.ppOnAccent).
    static let ppAccent = Color(UIColor.ppAccent)
    /// Readable text on the blue.
    static let ppOnAccent = Color.black
    /// The blue for text, icons and controls: a little deeper in light mode so it reads on cream.
    static let ppTint = Color(UIColor.pp(light: UIColor(red: 0.039, green: 0.478, blue: 0.682, alpha: 1),   // #0A7AAE
                                         dark: UIColor.ppAccent))
    static let ppPurple = Color(red: 0.792, green: 0.459, blue: 1.0)          // #CA75FF
    /// Secondary text.
    static let ppDim = Color(UIColor.secondaryLabel)
}

/// Lists and forms on the app's own background (iOS 15 and 16+ need different tricks).
struct PPListBackground: ViewModifier {
    @ViewBuilder
    func body(content: Content) -> some View {
        if #available(iOS 16.0, *) {
            content
                .scrollContentBackground(.hidden)
                .background(Color.ppBackground.ignoresSafeArea())
        } else {
            content
                .background(Color.ppBackground.ignoresSafeArea())
        }
    }
}

extension View {
    func ppListBackground() -> some View { modifier(PPListBackground()) }
}
