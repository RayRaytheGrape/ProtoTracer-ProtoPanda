import SwiftUI

@main
struct ProtoPandaApp: App {
    @StateObject private var head = HeadFinder()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(head)
                .preferredColorScheme(.dark)
        }
    }
}

extension Color {
    static let ppBackground = Color(red: 0.055, green: 0.043, blue: 0.094)   // #0E0B18
    static let ppCard = Color(red: 0.098, green: 0.078, blue: 0.161)         // #191429
    static let ppAccent = Color(red: 0.220, green: 0.776, blue: 1.0)          // #38C6FF
    static let ppPurple = Color(red: 0.792, green: 0.459, blue: 1.0)          // #CA75FF
    static let ppDim = Color(red: 0.651, green: 0.616, blue: 0.784)
}
