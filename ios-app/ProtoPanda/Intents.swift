import AppIntents
import Foundation

// Siri and the Shortcuts app (iOS 16+). They talk to the last Pi the app found, without opening the app,
// so you can say "Random face on ProtoPanda", or build automations (e.g. NFC tag -> expression).

@available(iOS 16.0, *)
enum HeadIntentError: Error, CustomLocalizedStringResourceConvertible {
    case unreachable
    var localizedStringResource: LocalizedStringResource {
        "Can't reach the head. Is the phone on its Wi-Fi or the ProtoPanda hotspot?"
    }
}

@available(iOS 16.0, *)
private func faces(_ api: HeadAPI) async throws -> [String] {
    let s = await api.get("/api/state", timeout: 4)
    guard s.ok else { throw HeadIntentError.unreachable }
    return s.json["faces"] as? [String] ?? []
}

@available(iOS 16.0, *)
struct SetExpressionIntent: AppIntent {
    static var title: LocalizedStringResource = "Set Expression"
    static var description = IntentDescription("Shows an expression on your ProtoPanda head.")

    @Parameter(title: "Expression", requestValueDialog: "Which expression?")
    var name: String

    static var parameterSummary: some ParameterSummary { Summary("Show \(\.$name) on the head") }

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let api = HeadAPI.saved
        let list = try await faces(api)
        let q = name.lowercased().trimmingCharacters(in: .whitespaces)
        guard let i = list.firstIndex(where: { $0.lowercased() == q }) ?? list.firstIndex(where: { $0.lowercased().contains(q) }) else {
            let some = list.prefix(8).joined(separator: ", ")
            return .result(dialog: "There's no expression called \(name). Some you have: \(some)")
        }
        let r = await api.cmd(["cmd": "face", "i": i])
        guard r.ok else { throw HeadIntentError.unreachable }
        return .result(dialog: "Showing \(list[i])")
    }
}

@available(iOS 16.0, *)
struct RandomFaceIntent: AppIntent {
    static var title: LocalizedStringResource = "Random Expression"
    static var description = IntentDescription("Shows a random expression on your ProtoPanda head.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let api = HeadAPI.saved
        let list = try await faces(api)
        guard !list.isEmpty else { return .result(dialog: "The head hasn't told me its expressions yet") }
        let i = Int.random(in: 0..<list.count)
        let r = await api.cmd(["cmd": "face", "i": i])
        guard r.ok else { throw HeadIntentError.unreachable }
        return .result(dialog: "Showing \(list[i])")
    }
}

@available(iOS 16.0, *)
struct SetBrightnessIntent: AppIntent {
    static var title: LocalizedStringResource = "Set Head Brightness"
    static var description = IntentDescription("Sets the brightness of the head's panels.")

    @Parameter(title: "Brightness (%)", inclusiveRange: (5, 100))
    var percent: Int

    static var parameterSummary: some ParameterSummary { Summary("Set head brightness to \(\.$percent)%") }

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let v = max(10, min(255, percent * 255 / 100))
        let r = await HeadAPI.saved.cmd(["cmd": "bright", "v": v])
        guard r.ok else { throw HeadIntentError.unreachable }
        return .result(dialog: "Brightness \(percent)%")
    }
}

@available(iOS 16.0, *)
struct ShowTextIntent: AppIntent {
    static var title: LocalizedStringResource = "Show Text on Head"
    static var description = IntentDescription("Scrolls a message across the head's panels.")

    @Parameter(title: "Text", requestValueDialog: "What should it say?")
    var text: String

    static var parameterSummary: some ParameterSummary { Summary("Scroll \(\.$text) on the head") }

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = await HeadAPI.saved.post("/api/media/text", ["text": String(text.prefix(200)), "color": [58, 214, 196], "speed": 30], timeout: 10)
        guard r.ok else { throw HeadIntentError.unreachable }
        return .result(dialog: "Showing your message")
    }
}

@available(iOS 16.0, *)
struct StopMediaIntent: AppIntent {
    static var title: LocalizedStringResource = "Back to the Face"
    static var description = IntentDescription("Stops any GIF, video or text and shows the face again.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let r = await HeadAPI.saved.post("/api/media/stop", [:], timeout: 6)
        guard r.ok else { throw HeadIntentError.unreachable }
        return .result(dialog: "Back to the face")
    }
}

@available(iOS 16.0, *)
struct ProtoPandaShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: RandomFaceIntent(),
                    phrases: ["Random face on \(.applicationName)", "Surprise me with \(.applicationName)"],
                    shortTitle: "Random face", systemImageName: "shuffle")
        AppShortcut(intent: SetExpressionIntent(),
                    phrases: ["Change expression on \(.applicationName)", "Set \(.applicationName) expression"],
                    shortTitle: "Set expression", systemImageName: "face.smiling")
        AppShortcut(intent: ShowTextIntent(),
                    phrases: ["Show text on \(.applicationName)"],
                    shortTitle: "Show text", systemImageName: "text.bubble")
        AppShortcut(intent: StopMediaIntent(),
                    phrases: ["Stop media on \(.applicationName)", "Show the face on \(.applicationName)"],
                    shortTitle: "Back to the face", systemImageName: "stop.circle")
    }
}
