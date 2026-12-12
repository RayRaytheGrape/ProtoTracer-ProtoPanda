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
    static let ppBackground = Color(red: 0.043, green: 0.059, blue: 0.090)
    static let ppCard = Color(red: 0.082, green: 0.106, blue: 0.153)
    static let ppAccent = Color(red: 0.227, green: 0.839, blue: 0.769)
    static let ppDim = Color(red: 0.545, green: 0.592, blue: 0.678)
}
